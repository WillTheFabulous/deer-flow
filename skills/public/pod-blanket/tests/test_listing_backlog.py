"""上架积压放行（2026-11-30，feature-plans/pod-listing-autopilot）：

- 2D 标签的款入包时场景图换成派生的加字副本（mooya 清单里是 file-<id>，role / title 照来源图），本机按同一套里
  标题唯一相同的管线场景图补方案 id：图位核对、勾店铺、补缺图都认得出（之前前两张永远「不是那一对」）；
- mooya 模式交单前不在本机查图位（本机清单是出完那一刻拉的，mooya 里删过重复图就旧了），交给 mooya 建单预检，
  没过照旧写进上架备注；本机引擎（temu.engine: local）照旧查；
- 确认了、套图出完超过 temu.alerts.stuck_hours 小时还没交给 mooya 的，按店铺 + 原因汇总进推送群。
"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import card_text, reopen, set_config
from podflow import candidate_stores, listing_alerts, scenes, stores, temu, temu_assets
from test_brief_notify import _brief
from test_listing_alerts import GROUP, _round, _titles
from test_mooya_listing import _created_listings, _ready_mooya
from test_temu import COL3, COL4, PLAN_IDS, _ready, spawned  # noqa: F401 — spawned 是夹具

pytestmark = pytest.mark.usefixtures("spawned")

# 线上 2D 包：前 7 张场景图换成加标的副本，第 8 / 9 张（版式卖点图）和尺码图不加
DERIVED = tuple(range(7))
SHORT = "交付清单是 9 张，点缀版应当正好 10 张"


def _set_id(ctx, asset_id: str) -> str:
    return scenes.latest_sets(ctx, [asset_id])[asset_id]["set_id"]


def _stale_manifest(ctx, set_id: str) -> None:
    """本机清单停在 mooya 删重复图之前：19 张（11-22–11-27 同一任务重复执行、各入一次包）。"""
    with ctx.db.tx() as conn:
        for seq in range(11, 20):
            conn.execute(
                "INSERT INTO scene_files(set_id, seq, image_id, file_name, role, title) VALUES(?, ?, ?, ?, ?, ?)",
                (
                    set_id,
                    seq,
                    f"file-77{seq:02d}",
                    f"{seq:03d}.png",
                    "image",
                    f"重复 {seq}",
                ),
            )


def test_derived_scene_files_get_plan_by_title(home, fake, seed_image) -> None:
    fake.mooya_delivery_derived = DERIVED
    ctx, asset_id, _, _ = _ready(home, fake, seed_image)
    set_id = _set_id(ctx, asset_id)
    files = temu_assets._delivery(ctx, set_id)
    assert [f["image_id"] for f in files[:7]] == [f"file-{8100 + i}" for i in DERIVED]
    assert [f["plan_id"] for f in files[:9]] == PLAN_IDS
    assert files[-1]["role"] == "insert" and files[-1]["plan_id"] is None
    assert temu_assets.slot_check(ctx, set_id) == []
    assert temu_assets.readiness(ctx, asset_id) is None
    # 套图出完以后才勾店铺：照样收
    assert candidate_stores._refusal(ctx, asset_id) is None
    # 同一套里两张场景图重名：认不准就不认，照旧报前两张不对、勾店铺照旧拒
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE scene_images SET title = ? WHERE set_id = ? AND image_id IN (?, ?)",
            ("同名", set_id, "scene-01", "scene-03"),
        )
        conn.execute(
            "UPDATE scene_files SET title = ? WHERE set_id = ? AND seq = 1",
            ("同名", set_id),
        )
    assert temu_assets._delivery(ctx, set_id)[0]["plan_id"] is None
    assert any("第 1–2 张" in p for p in temu_assets.slot_check(ctx, set_id))
    assert "图位对不上" in (candidate_stores._refusal(ctx, asset_id) or "")


def test_mooya_engine_submits_2d_label_set(home, fake, seed_image) -> None:
    fake.mooya_delivery_derived = DERIVED
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image)
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    out = temu.sync(ctx)
    assert out["submitted"] == ["Deer0001"]
    assert _created_listings(fake)[0]["code"] == "Deer0001"


def test_mooya_engine_leaves_slots_to_mooya_precheck(home, fake, seed_image) -> None:
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image)
    _stale_manifest(ctx, _set_id(ctx, asset_id))
    assert "交付清单是 19 张" in temu_assets.readiness(ctx, asset_id)
    assert temu_assets.readiness(ctx, asset_id, slots=False) is None
    # mooya 预检按现在的包查（已经删到 10 张）：本机不拦，交出去
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    out = temu.sync(ctx)
    assert out["submitted"] == ["Deer0001"]


def test_mooya_precheck_problem_stays_queued_with_reason(
    home, fake, seed_image
) -> None:
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image)
    fake.temu_problems[stores.code_ref(ctx, asset_id, "s3")] = [SHORT]
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    out = temu.sync(ctx)
    row = stores.rows(ctx)[0]
    assert "submitted" not in out and row["state"] == temu.STATE_QUEUED
    assert SHORT in row["last_error"] and SHORT in (temu.blocker(ctx, row) or "")


def test_local_engine_still_checks_slots(home, fake, seed_image) -> None:
    ctx, asset_id, _, _ = _ready(home, fake, seed_image)
    _stale_manifest(ctx, _set_id(ctx, asset_id))
    row = stores.rows(ctx)[0]
    assert "图位对不上：交付清单是 19 张" in (temu.blocker(ctx, row) or "")


def test_stuck_before_mooya_summarised_by_store_and_reason(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image)
    _brief(home)
    set_config(home, "notify.push_group", GROUP)
    ctx = reopen(home)
    fake.temu_problems[stores.code_ref(ctx, asset_id, "s3")] = [SHORT]
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    temu.sync(ctx)
    start = listing_alerts.utcnow()

    def at(hours: float) -> None:
        monkeypatch.setattr(
            listing_alerts, "utcnow", lambda: start + dt.timedelta(hours=hours)
        )

    # 套图出完 1 小时（过了 30 分钟、会重新算）：还不到 stuck_hours，不算卡住
    at(1)
    assert "alerts" not in _round(ctx)
    assert (
        listing_alerts._state(ctx)["stuck_checked_at"]
        == (start + dt.timedelta(hours=1)).isoformat()
    )
    fake.feishu_cards.clear()
    # 套图出完 25 小时还没交出去：按店 + 原因发一张，精简通知下也发到推送群
    at(25)
    out = _round(ctx)
    assert out["alerts"] == [
        {
            "kind": "stuck",
            "count": 1,
            "groups": 1,
            "sent": True,
            "message_id": "om_test",
        }
    ]
    assert _titles(fake) == ["上架没交出去｜1 款"]
    assert f"3店｜mooya 还不能上：{SHORT}：Deer0001" in card_text(fake.feishu_cards[0])
    assert fake.feishu_sent[-1]["to"] == GROUP["chat_id"]
    # 30 分钟内不再算；之后还卡着、没到 stuck_repeat_hours 也不重发
    checked = listing_alerts._state(ctx)["stuck_checked_at"]
    at(25.25)
    assert "alerts" not in _round(ctx)
    assert listing_alerts._state(ctx)["stuck_checked_at"] == checked
    at(26)
    assert "alerts" not in _round(ctx)
    assert listing_alerts._state(ctx)["stuck_checked_at"] != checked
    # 24 小时后还卡着：再发
    at(49.5)
    out = _round(ctx)
    assert out["alerts"][0]["kind"] == "stuck" and len(fake.feishu_cards) == 2
    # 包修好、交出去了：这一组清掉，不再发
    fake.temu_problems.clear()
    at(51)
    out = _round(ctx)
    assert out.get("submitted") == ["Deer0001"] and "alerts" not in out
    assert listing_alerts._state(ctx)["stuck"] == {}
    # stuck_hours 设成 0 = 关掉这一类
    set_config(home, "temu.alerts.stuck_hours", 0)
    assert (
        listing_alerts._stuck_alerts(reopen(home), listing_alerts._state(ctx), start)
        == []
    )


def test_stuck_second_store_waiting_for_title(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image, picks=(COL3, COL4))
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    out = temu.sync(ctx)
    # 3店交出去了、mooya 还没写好标题：4店等它（一款一个标题），这一段本机 blocker 说不出来
    assert out["submitted"] == ["Deer0001"]
    row4 = next(r for r in stores.rows(ctx) if r["store_key"] == "s4")
    assert temu.blocker(ctx, row4) is None
    later = listing_alerts.utcnow() + dt.timedelta(hours=25)
    monkeypatch.setattr(listing_alerts, "utcnow", lambda: later)
    assert listing_alerts._stuck(ctx, later) == {
        ("s4", listing_alerts.SIBLING_NOTE): ["Flow0001"]
    }
