"""「上架卡住」提醒（2026-11-27，listing_alerts）：mooya 模式每轮 sync 结尾发到推送群，精简通知下也发。
样板缺必填属性整店在等 → 按店发（repeat_hours 内不重发、属性换了马上发、恢复发一行）；
mooya 重试用尽判了没上成的 → 按店铺 + 原因汇总一张卡，每单只发一次。"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import card_text, reopen, set_config
from podflow import listing_alerts, mooya_listing, stores, temu
from test_brief_notify import _brief
from test_mooya_listing import GOOD_TITLE, _ready_mooya
from test_temu import COL3, COL4, spawned  # noqa: F401 — spawned 是夹具

pytestmark = pytest.mark.usefixtures("spawned")

GROUP = {"name": "POD 推送", "chat_id": "oc_push"}
LINING = "样板缺必填属性「内衬材质」：在妙手样板店铺模式补上后自动接着建（10-30 20:40 再试一单）"


def _round(ctx) -> dict:
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, mooya_listing.POLLED_META_KEY)
    return temu.sync(ctx)


def _confirmed(home, fake, seed_image, *, picks=(COL3,)):
    """mooya 模式、精简通知、配了推送群，确认上架并交给 mooya。"""
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image, picks=picks)
    _brief(home)
    set_config(home, "notify.push_group", GROUP)
    ctx = reopen(home)
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    temu.sync(ctx)
    fake.feishu_sent.clear()
    fake.feishu_cards.clear()
    fake.feishu_messages.clear()
    return ctx, asset_id


def _blocked(
    fake, listing_id: int, reason: str = LINING, at: str = "2026-10-30T12:40:00Z"
) -> None:
    fake.temu_listing(
        listing_id,
        state="titled",
        errorKind="template_attr",
        lastError=reason,
        waitReason=reason,
        nextAttemptAt=at,
    )


def _titles(fake) -> list[str]:
    return [c["header"]["title"]["content"] for c in fake.feishu_cards]


def test_template_block_alerts_per_store_in_brief(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id = _confirmed(home, fake, seed_image)
    listing_id = mooya_listing.mapping(ctx, asset_id, "s3")["listing_id"]
    _blocked(fake, listing_id)
    out = _round(ctx)
    # 精简通知下也发，发到推送群；本机照旧排队，备注是等待原因
    assert [a["kind"] for a in out["alerts"]] == ["template"] and out["alerts"][0][
        "sent"
    ] is True
    assert _titles(fake) == ["3店建箱卡住｜样板缺属性"]
    text = card_text(fake.feishu_cards[0])
    assert "3店建箱卡住：样板缺必填属性「内衬材质」，1 款在等，补好后自动接着建" in text
    assert "Deer0001" in text and "10-30 20:40 再试一单" in text
    assert fake.feishu_sent[-1]["to"] == GROUP["chat_id"]
    row = stores.rows(ctx)[0]
    assert row["state"] == temu.STATE_QUEUED and "内衬材质" in row["last_error"]

    # 还卡着、没到 repeat_hours：不再发（mooya 那边每个窗口试一单，updatedAt 会变）
    _blocked(fake, listing_id, at="2026-10-30T13:10:00Z")
    out = _round(ctx)
    assert "alerts" not in out and len(fake.feishu_cards) == 1
    # 过了 6 小时还卡着：再发一次
    later = listing_alerts.utcnow() + dt.timedelta(hours=6, minutes=1)
    monkeypatch.setattr(listing_alerts, "utcnow", lambda: later)
    out = _round(ctx)
    assert out["alerts"][0]["kind"] == "template" and out["alerts"][0]["repeat"] is True
    assert len(fake.feishu_cards) == 2
    # 缺的属性换了：马上发
    _blocked(
        fake,
        listing_id,
        reason="样板缺必填属性「填充材质」：在妙手样板店铺模式补上后自动接着建（10-30 21:10 再试一单）",
    )
    out = _round(ctx)
    assert out["alerts"][0]["attr"] == "填充材质" and "填充材质" in card_text(
        fake.feishu_cards[-1]
    )
    # 补好了、建进采集箱：发一行「已恢复」，只发一次
    fake.temu_listing(
        listing_id,
        state="in_box",
        detailId="3500000001",
        errorKind=None,
        lastError=None,
        waitReason=None,
        nextAttemptAt=None,
    )
    out = _round(ctx)
    assert [a["kind"] for a in out["alerts"]] == ["recovered"]
    assert (
        fake.feishu_messages[-1]
        == "3店建箱已恢复：样板「填充材质」不再卡，之前等着的款接着建"
    )
    out = _round(ctx)
    assert "alerts" not in out
    assert (
        ctx.db.get_meta(listing_alerts.META_KEY)
        and listing_alerts._state(ctx)["blocks"] == {}
    )


def test_final_failures_summarised_by_store_and_reason_once(
    home, fake, seed_image
) -> None:
    ctx, asset_id = _confirmed(home, fake, seed_image, picks=(COL3, COL4))
    listing3 = mooya_listing.mapping(ctx, asset_id, "s3")["listing_id"]
    # 同一款第二家店等第一家的标题
    fake.temu_listing(listing3, state="titled", title=GOOD_TITLE, titleSource="model")
    out = _round(ctx)
    if "submitted" not in out:
        out = temu.sync(ctx)
    listing4 = mooya_listing.mapping(ctx, asset_id, "s4")["listing_id"]
    actions = {"cancel": True, "hold": False, "release": False, "retry": True}
    fake.temu_listing(
        listing3,
        state="failed",
        lastError="妙手没建成（试了 4 次）：标题含违禁词",
        errorKind="miaoshou",
        actions=actions,
    )
    fake.temu_listing(
        listing4,
        state="failed",
        lastError="定制款",
        errorKind="custom",
        actions=actions,
    )
    fake.feishu_cards.clear()
    out = _round(ctx)
    assert sorted(out["failed"]) == [asset_id, asset_id]
    assert out["alerts"] == [
        {
            "kind": "failed",
            "count": 2,
            "groups": 2,
            "sent": True,
            "message_id": "om_test",
        }
    ]
    # 精简通知下旧的红卡不发，只有这一张汇总
    assert _titles(fake) == ["上架没成｜2 单"]
    text = card_text(fake.feishu_cards[0])
    assert (
        "3店｜妙手没建成（试了 4 次）：标题含违禁词：Deer0001" in text
        and "4店｜定制款：Flow0001" in text
    )
    # 同一单同一次失败不再发
    out = _round(ctx)
    assert "alerts" not in out
    again = listing_alerts.run(
        ctx, {"failed_stores": [{"asset_id": asset_id, "store_key": "s3"}]}
    )
    assert again == [] and len(fake.feishu_cards) == 1


def test_disabled_alerts_fall_back_to_red_card_and_full_mode_sends_one(
    home, fake, seed_image
) -> None:
    ctx, asset_id = _confirmed(home, fake, seed_image)
    set_config(home, "notify.style", "full")
    ctx = reopen(home)
    listing_id = mooya_listing.mapping(ctx, asset_id, "s3")["listing_id"]
    actions = {"cancel": True, "hold": False, "release": False, "retry": True}
    fake.temu_listing(
        listing_id,
        state="failed",
        lastError="定制款",
        errorKind="custom",
        actions=actions,
    )
    out = _round(ctx)
    # 完整通知 + 提醒开着：只发汇总卡，不再叠一张旧红卡
    assert out["alerts"][0]["kind"] == "failed" and "alerted" not in out
    assert _titles(fake) == ["上架没成｜1 单"]
    # 关掉提醒：退回旧红卡；样板卡住不发
    set_config(home, "temu.alerts.enabled", False)
    ctx = reopen(home)
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    temu.sync(ctx)
    fake.temu_listing(
        listing_id,
        state="failed",
        lastError="定制款",
        errorKind="custom",
        actions=actions,
    )
    out = _round(ctx)
    assert "alerts" not in out and out["alerted"]["sent"] is True
    assert _titles(fake)[-1] == "上架没成｜1 个（款, 店）"
    _blocked(fake, listing_id)
    fake.feishu_cards.clear()
    out = _round(ctx)
    assert stores.rows(ctx)[0]["state"] == temu.STATE_QUEUED
    assert "alerts" not in out and fake.feishu_cards == []


def test_clock_and_attr_parsing(ctx) -> None:
    assert listing_alerts._clock(ctx, "2026-11-27T10:40:00Z") == "11-27 18:40"
    assert listing_alerts._clock(ctx, "2026-11-27T10:40:00+00:00") == "11-27 18:40"
    assert (
        listing_alerts._clock(ctx, "not a time") == ""
        and listing_alerts._clock(ctx, None) == ""
    )
    assert listing_alerts.ATTR_RE.search(LINING).group(1) == "内衬材质"
    assert (
        listing_alerts._codes([f"D{i}" for i in range(7)])
        == "D0、D1、D2、D3、D4 等 7 款"
    )
