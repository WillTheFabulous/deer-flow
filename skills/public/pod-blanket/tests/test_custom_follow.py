"""定制款交给 mooya 以后（2026-12-24，feature-plans/pod-custom-listing 第 2 阶段）：

- 交单带上选款时人标的「是不是定制款」（开着 auto 时还有程序猜的）；交了以后又标 / 撤回的转 mooya 的 custom 动作，被退回的
  不反复试；停在「定制款」失败的不自动放，按批放。
- 跟进：备注写清要人做什么、每天一张「定制款要你处理」、「已上架的款」的「定制进度」。
- 防印错：按定制卖的款不自动出规格图，新动销不推图案原图、不带「下载图案」。"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from conftest import card_buttons, card_text, reopen, set_config
from podflow import (
    cli,
    crafted,
    custom_follow,
    custom_marks,
    digest,
    feishu_table,
    listed_table,
    listing_alerts,
    lookup,
    mooya_listing,
    size_packs,
    stores,
    temu,
)
from podflow.util import dumps, iso, loads, utcnow
from test_listing_alerts import GROUP, _confirmed, _round
from test_mooya_listing import GOOD_TITLE, S1, S3, _created_listings, _ledger_source, _listed_records, _mooya_stores, _ready_mooya
from test_rug_downstream import _designs, _home as _rug_home, _listed_row, _make_rug
from test_temu import COL3, COL4, _ready, _selected_record, spawned  # noqa: F401 — spawned 是夹具

pytestmark = pytest.mark.usefixtures("spawned")

BY = "feishu:ou_picker"


def _actions(fake) -> list[dict]:
    return [c[2] for c in fake.temu_calls if c[0] == "POST" and c[1].endswith("/actions") and c[2].get("action") == "custom"]


def _submitted(home, fake, seed_image, *, custom: dict | None = None, mark: bool | None = None, picks=(COL3,)):
    """mooya 那边已经是定制那一版：一款确认上架、交给 mooya。返回 (ctx, 款, 上架单号)。"""
    fake.temu_custom = True
    ctx, asset_id, _ = _ready_mooya(home, fake, seed_image, picks=picks)
    if custom:
        set_config(home, "temu.custom", custom)
        ctx = reopen(home)
    if mark is not None:
        custom_marks.decide(ctx, asset_id, mark, by=BY, source="table")
    temu.confirm(ctx, [asset_id], by="feishu:ou_tester", source="table")
    temu.sync(ctx)
    return ctx, asset_id, mooya_listing.mapping(ctx, asset_id, "s3")["listing_id"]


# ---------------------------------------------------------------- 交单与同步


def test_submission_carries_the_mark_and_the_guess_only_with_auto(home, fake, seed_image) -> None:
    ctx, asset_id, _ = _submitted(home, fake, seed_image, mark=False)
    body = _created_listings(fake)[0]
    assert body["custom_human"] is False and "custom_prefill" not in body
    # 交过的不再转动作：两边一样
    _round(ctx)
    assert _actions(fake) == [] and temu.has_work(ctx) is False
    assert custom_marks.submit_fields(ctx, asset_id) == {"custom_human": False}
    # 候选表上已经猜过的也不带：预填没过验收，只当提示
    assert custom_marks.ensure(ctx, [asset_id])[asset_id]["prefill"] is False
    assert custom_marks.submit_fields(ctx, asset_id) == {"custom_human": False}
    # 开着 auto：没猜过的现在猜，一起带
    set_config(home, "temu.custom", {"marks": True, "auto": True})
    ctx = reopen(home)
    assert custom_marks.submit_fields(ctx, asset_id) == {"custom_human": False, "custom_prefill": False}


def test_unmarked_listing_sends_nothing_extra(home, fake, seed_image) -> None:
    _submitted(home, fake, seed_image)
    assert not {"custom_human", "custom_prefill"} & set(_created_listings(fake)[0])


def test_marks_after_submission_become_custom_actions(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    custom_marks.decide(ctx, asset_id, True, by=BY, source="table")
    assert temu.has_work(ctx) is True
    out = _round(ctx)
    assert out["custom"] == [{"code": "Deer0001", "is_custom": True}]
    assert _actions(fake) == [{"action": "custom", "is_custom": True, "actor": BY, "reason": "选款时标的定制判定"}]
    # 两边一样了就不再转
    _round(ctx)
    assert len(_actions(fake)) == 1 and temu.has_work(ctx) is False
    # 撤回：标过又撤回的才清，别处（mooya 改标题时）定的不动
    custom_marks.decide(ctx, asset_id, None, by=BY, source="table")
    _round(ctx)
    assert _actions(fake)[-1]["clear"] is True and fake.temu_listings[listing_id]["custom"]["human"] is None
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM custom_marks")
    fake.temu_listing(listing_id, custom={**fake.temu_listings[listing_id]["custom"], "human": True})
    # 第一轮跟进到 mooya 那边定了，第二轮才会比对
    _round(ctx)
    _round(ctx)
    assert mooya_listing.mapping(ctx, asset_id, "s3")["payload"]["custom"]["human"] is True
    assert len(_actions(fake)) == 2


def test_boxed_or_old_mooya_gets_no_custom_action(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    # 已经建箱：mooya 说做不了，这边不转
    item = fake.temu_listings[listing_id]
    fake.temu_listing(listing_id, state="in_box", detailId="3500000001", actions={**item["actions"], "custom": False})
    _round(ctx)
    custom_marks.decide(ctx, asset_id, True, by=BY, source="table")
    _round(ctx)
    assert _actions(fake) == []
    # 老版本的 mooya（载荷没有 custom）：标的先记着，不转
    fake.temu_listing(listing_id, state="titled", actions={**item["actions"], "custom": True}, custom=None)
    _round(ctx)
    assert _actions(fake) == []


def test_refused_mark_is_not_retried_until_something_changes(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    ref = fake.temu_listings[listing_id]["ref"]
    fake.temu_custom_refuse[ref] = ["标题和这个判定对不上，先改标题"]
    custom_marks.decide(ctx, asset_id, True, by=BY, source="table")
    out = _round(ctx)
    assert any("定制判定没改成：标题和这个判定对不上" in e for e in out["errors"])
    assert len(_actions(fake)) == 1 and temu.has_work(ctx) is False
    _round(ctx)
    assert len(_actions(fake)) == 1
    # 那一单变了（人改了标题）：再试一次
    fake.temu_custom_refuse.clear()
    fake.temu_listing(listing_id, title=GOOD_TITLE)
    _round(ctx)
    _round(ctx)
    assert len(_actions(fake)) == 2 and fake.temu_listings[listing_id]["custom"]["human"] is True


def test_guess_changes_follow_with_auto_but_never_free_the_backlog(home, fake, seed_image, monkeypatch) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image, custom={"marks": True, "auto": True})
    assert _created_listings(fake)[0]["custom_prefill"] is False
    with ctx.db.tx() as conn:
        conn.execute("UPDATE custom_marks SET prefill = 1 WHERE asset_id = ?", (asset_id,))
    _round(ctx)
    assert _actions(fake)[-1] == {"action": "custom", "prefill": True, "actor": temu.BY_AUTO, "reason": "选款时标的定制判定"}
    # 停在「定制款」失败的：程序猜的变了也不放，人标了才放
    fake.temu_listing(listing_id, state="failed", errorKind="custom", lastError="定制款：…")
    _round(ctx)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE custom_marks SET prefill = 0 WHERE asset_id = ?", (asset_id,))
    before = len(_actions(fake))
    _round(ctx)
    assert len(_actions(fake)) == before and stores.rows(ctx)[0]["state"] == temu.STATE_FAILED
    custom_marks.decide(ctx, asset_id, True, by=BY, source="table")
    _round(ctx)
    assert _actions(fake)[-1]["is_custom"] is True and stores.rows(ctx)[0]["state"] == temu.STATE_QUEUED


def test_backlog_is_released_in_batches(home, fake, seed_image, capsys) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    item = fake.temu_listings[listing_id]
    fake.temu_listing(listing_id, state="failed", errorKind="custom", lastError="定制款：不自动上架", actions={**item["actions"], "retry": True})
    _round(ctx)
    assert [(b["code"], b["store"], b["human"]) for b in mooya_listing.custom_backlog(ctx)] == [("Deer0001", "s3", None)]
    assert mooya_listing.custom_backlog(ctx, store_key="s4") == []
    # 不写放几款 / 哪几款不让放；先看再放
    assert cli.main(["temu", "custom", "release", "--store", "3店", "--by", "tester"]) != 0
    capsys.readouterr()
    assert cli.main(["temu", "custom", "release", "--store", "3店", "--limit", "3", "--dry-run", "--by", "tester"]) == 0
    assert [t["code"] for t in json.loads(capsys.readouterr().out)["todo"]] == ["Deer0001"]
    assert fake.temu_listings[listing_id]["state"] == "failed"
    # 没标过的转重试（mooya 停在「定制待确认」等人定），标过的转 custom 动作
    assert cli.main(["temu", "custom", "release", "--store", "3店", "--limit", "3", "--by", "tester"]) == 0
    assert json.loads(capsys.readouterr().out)["released"] == ["Deer0001"]
    ctx = reopen(home)
    assert fake.temu_listings[listing_id]["state"] == "titled" and stores.rows(ctx)[0]["state"] == temu.STATE_QUEUED
    fake.temu_listing(listing_id, state="failed", errorKind="custom", lastError="定制款：不自动上架")
    _round(ctx)
    custom_marks.decide(ctx, asset_id, True, by=BY, source="cli")
    out = mooya_listing.release_custom(ctx, store_key="s3", codes=["Deer0001"], by="tester")
    assert out["released"] == ["Deer0001"] and _actions(fake)[-1]["is_custom"] is True and _actions(fake)[-1]["actor"] == "tester"
    assert mooya_listing.release_custom(ctx, store_key="s3", limit=0, by="tester")["released"] == []


def test_rug_listing_uses_the_mark_of_its_source(home, seed_image, fake) -> None:
    _rug_home(home)
    ctx, (source,) = _designs(home, seed_image)
    rug_id = _make_rug(ctx, source)
    custom_marks.decide(ctx, source, False, by=BY, source="table")
    assert custom_marks.submit_fields(ctx, rug_id) == {"custom_human": False}
    # 命令行标地毯款：标在扩图前的那张原图上
    assert custom_marks.set_marks(ctx, [rug_id], True, by="tester")["set"] == [source]
    assert custom_marks.for_listings(ctx, [rug_id, source])[rug_id]["human"] is True


def test_title_command_marks_when_mooya_lists(home, fake, seed_image, capsys) -> None:
    ctx, asset_id, _ = _submitted(home, fake, seed_image)
    # 本机还没有标题也能改判定：交给 mooya，标题对不上的它重写
    assert cli.main(["temu", "title", asset_id, "--custom", "no", "--by", "tester"]) == 0
    capsys.readouterr()
    ctx = reopen(home)
    assert custom_marks.marks(ctx, [asset_id])[asset_id]["human"] is False
    _round(ctx)
    assert _actions(fake)[-1]["is_custom"] is False


# ---------------------------------------------------------------- 备注与每天一张


def _waiting(fake, listing_id: int, kind: str) -> None:
    item = fake.temu_listings[listing_id]
    if kind == "review":
        fake.temu_listing(listing_id, state="titled", errorKind="custom_review", lastError="定制待确认：预填判「不是」定制款，写标题的模型判「是」，要人定")
    else:
        fake.temu_listing(
            listing_id,
            state="in_box",
            errorKind=None,
            lastError="",
            detailId="3500000001",
            waitReason="等人在妙手打开定制开关",
            custom={**item["custom"], "box": True, "waitingSwitch": True},
        )


def test_notes_say_what_the_person_has_to_do(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    _waiting(fake, listing_id, "review")
    _round(ctx)
    note = fake.bitable_records[_selected_record(ctx, asset_id)]["上架备注"]
    assert "在候选表这一行勾「定制款」或「不是定制」" in note and "mooya 待建箱" not in note
    _waiting(fake, listing_id, "switch")
    _round(ctx)
    assert "等人在妙手打开定制开关" in fake.bitable_records[_selected_record(ctx, asset_id)]["上架备注"]


def _at(ctx, hour: int, minute: int = 0, days: int = 0) -> dt.datetime:
    from podflow import books

    local = utcnow().astimezone(books._tz(ctx)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (local + dt.timedelta(days=days)).astimezone(dt.UTC)


def test_daily_card_once_a_day_only_when_needed(home, fake, seed_image, monkeypatch) -> None:
    ctx, asset_id = _confirmed(home, fake, seed_image)
    fake.temu_custom = True
    listing_id = mooya_listing.mapping(ctx, asset_id, "s3")["listing_id"]
    fake.temu_listing(listing_id, custom={"human": None, "prefill": None, "model": True, "box": False, "waitingSwitch": False})
    set_config(home, "temu.custom", {"follow": True, "daily_at": "10:30"})
    ctx = reopen(home)
    state: dict = {}
    # 没有要处理的：不发，也不占掉今天这一次
    assert custom_follow.daily(ctx, state, _at(ctx, 11)) == [] and state == {}
    _waiting(fake, listing_id, "review")
    _round(ctx)
    fake.feishu_cards.clear()
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, listing_alerts.META_KEY)
    # 没到点不发；到点发一张到推送群，当天不再发，第二天还在就再发
    monkeypatch.setattr(listing_alerts, "utcnow", lambda: _at(ctx, 10, 29))
    assert "alerts" not in _round(ctx) and not fake.feishu_cards
    monkeypatch.setattr(listing_alerts, "utcnow", lambda: _at(ctx, 10, 31))
    out = _round(ctx)
    assert [(a["kind"], a["sent"], a["review"], a["switch"], a["fill"]) for a in out["alerts"]] == [("custom", True, 1, 0, 0)]
    assert fake.feishu_sent[-1]["to"] == GROUP["chat_id"]
    text = card_text(fake.feishu_cards[-1])
    assert fake.feishu_cards[-1]["header"]["title"]["content"] == "定制款要你处理｜1 款"
    assert "等你定是不是定制款 1 款" in text and "Deer0001" in text and "预填判「不是」" in text and "[候选表](" in text
    assert "alerts" not in _round(ctx)
    monkeypatch.setattr(listing_alerts, "utcnow", lambda: _at(ctx, 10, 31, days=1))
    _waiting(fake, listing_id, "switch")
    out = _round(ctx)
    assert (out["alerts"][0]["review"], out["alerts"][0]["switch"]) == (0, 1)
    text = card_text(fake.feishu_cards[-1])
    assert "等你在妙手打开「定制品」 1 款" in text and "- 3店：Deer0001" in text
    # 暂停着的不催
    fake.temu_listing(listing_id, held=True)
    _round(ctx)
    assert custom_follow.todo(ctx)["switch"] == []


def test_daily_card_is_off_by_default_and_retries_when_it_fails(home, fake, seed_image, monkeypatch) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    _waiting(fake, listing_id, "switch")
    _round(ctx)
    state: dict = {}
    assert custom_follow.daily(ctx, state, _at(ctx, 23)) == []
    set_config(home, "temu.custom", {"follow": True, "daily_at": "不是时间"})
    ctx = reopen(home)
    # 时间写错按缺省的 10:30；发不出去下一轮再试
    assert custom_follow.daily(ctx, state, _at(ctx, 10, 29)) == []

    def broken(*args, **kwargs):
        raise custom_follow.notify.NotifyError("飞书不通")

    monkeypatch.setattr(custom_follow.notify, "send_pod_card", broken)
    out = custom_follow.daily(ctx, state, _at(ctx, 11))
    assert out[0]["error"] == "飞书不通" and "custom_day" not in state


# ---------------------------------------------------------------- 上线前就停在「定制款」失败的老单


def _aged(ctx, asset_id: str, *, days: float, checked_hours: float) -> None:
    """把本机记着的那一单改成 days 天前没上成、checked_hours 小时前问过 mooya；到点再轮询。"""
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE mooya_listings SET updated_at = ?, checked_at = ? WHERE asset_id = ?",
            (iso(utcnow() - dt.timedelta(days=days)), iso(utcnow() - dt.timedelta(hours=checked_hours)), asset_id),
        )
        ctx.db.set_meta(conn, mooya_listing.POLLED_META_KEY, iso(utcnow() - dt.timedelta(hours=1)))


def _failed(home, fake, seed_image, kind: str):
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    fake.temu_listing(listing_id, state="failed", errorKind=kind, lastError="没上成")
    _round(ctx)
    assert stores.rows(ctx, asset_ids=[asset_id])[0]["state"] == temu.STATE_FAILED
    return ctx, asset_id, listing_id


def test_old_custom_failure_still_follows_what_people_list_by_hand(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _failed(home, fake, seed_image, "custom")
    # 人在妙手手工上掉、mooya 认领了：没上成早过了 7 天，也要跟上
    custom = {**fake.temu_listings[listing_id]["custom"], "manual": True}
    fake.temu_listing(listing_id, state="published", errorKind=None, lastError=None, custom=custom, publishedAt=iso(utcnow()))
    # 刚问过的先不问
    _aged(ctx, asset_id, days=20, checked_hours=1)
    _round(ctx)
    assert mooya_listing.mapping(ctx, asset_id, "s3")["state"] == "failed"
    _aged(ctx, asset_id, days=20, checked_hours=mooya_listing.CUSTOM_RECHECK_HOURS + 1)
    _round(ctx)
    assert mooya_listing.mapping(ctx, asset_id, "s3")["state"] == "published"
    assert stores.rows(ctx, asset_ids=[asset_id])[0]["state"] == temu.STATE_LISTED
    assert mooya_listing.custom_backlog(ctx) == []


def test_other_old_failures_are_still_dropped(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _failed(home, fake, seed_image, "title")
    fake.temu_listing(listing_id, state="published", errorKind=None, lastError=None)
    _aged(ctx, asset_id, days=20, checked_hours=100)
    _round(ctx)
    assert mooya_listing.mapping(ctx, asset_id, "s3")["state"] == "failed"


def test_records_from_before_the_upgrade_pick_up_the_custom_field(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _failed(home, fake, seed_image, "custom")
    # 上线前存下的：没有 custom 字段；那一单在 mooya 一直没变过（updatedAt 不动）
    old = mooya_listing.mapping(ctx, asset_id, "s3")["payload"]
    old.pop("custom")
    with ctx.db.tx() as conn:
        conn.execute("UPDATE mooya_listings SET payload_json = ? WHERE asset_id = ?", (dumps(old), asset_id))
    _aged(ctx, asset_id, days=20, checked_hours=100)
    before = mooya_listing.mapping(ctx, asset_id, "s3")["updated_at"]
    custom_marks.decide(ctx, asset_id, True, by=BY, source="table")
    _round(ctx)
    found = mooya_listing.mapping(ctx, asset_id, "s3")
    # 补进来了；还跟多久由 updated_at 管，不能因为补字段又从头跟 7 天
    assert isinstance(found["payload"].get("custom"), dict) and found["updated_at"] == before
    # 人标的这才转得过去
    _round(ctx)
    assert [a["is_custom"] for a in _actions(fake)] == [True]


# ---------------------------------------------------------------- 「定制进度」


def _ledger(home, fake, seed_image, *, follow: bool = True):
    """mooya 底账里四款：按定制建的、人手工上掉认领来的、普通款、精作款里的定制款。"""
    ctx, *_ = _ready(home, fake, seed_image)
    _mooya_stores(fake)
    _ledger_source(home)
    set_config(home, "temu.custom", {"follow": follow})
    ctx = reopen(home)

    def add(tenant, code, store, **meta):
        snapshot = {"label": code, "task": "t", "store": store["column"], "prices": [], "images": [{"n": 1}], "main_kind": "其他", "title_meta": meta}
        fake.temu_add_listed(tenant, code, {**store}, snapshot=snapshot)

    add("ai_temu_deerflow", "Deer0101", S3, is_custom=True, custom_box=True)
    add("ai_temu_deerflow", "Deer0102", S3, is_custom=True, custom_manual=True)
    add("ai_temu_deerflow", "Deer0103", S3, is_custom=False)
    listed_table.pull(ctx)
    feishu_table.sync(ctx)
    return ctx


def test_custom_rows_get_progress_and_people_move_it(home, fake, seed_image) -> None:
    ctx = _ledger(home, fake, seed_image)
    records = _listed_records(fake, ctx)
    assert records["Deer0101"][custom_follow.F_PROGRESS] == "待填定制信息"
    # 人手工上掉的、普通款不填
    assert not records["Deer0102"].get(custom_follow.F_PROGRESS) and not records["Deer0103"].get(custom_follow.F_PROGRESS)
    table = listed_table._meta(ctx)["table_id"]
    spec = next(f for f in fake.bitable_tables[table]["fields"] if f["field_name"] == custom_follow.F_PROGRESS)
    assert spec["type"] == 3 and [o["name"] for o in spec["property"]["options"]] == list(custom_follow.STATES)
    # 写过的不再写，不进程序列的哈希
    assert not listed_table.has_work(ctx) and custom_follow.todo(ctx)["fill"] == [{"code": "Deer0101", "store": "s3", "state": "待填定制信息"}]
    # 人改了：回读记下，程序之后写别的列不碰它
    fake.bitable_records[records["Deer0101"]["record_id"]][custom_follow.F_PROGRESS] = "等生效"
    listed_table.read_back(ctx)
    assert custom_follow.todo(ctx)["fill"] == []
    item = fake.temu_listed[("ai_temu_deerflow", "Deer0101")]
    item["title"], item["updatedAt"] = "Custom New Title 280GSM", fake.temu_tick()
    listed_table.pull(ctx)
    feishu_table.sync(ctx)
    assert _listed_records(fake, ctx)["Deer0101"][custom_follow.F_PROGRESS] == "等生效"
    # 没填过的款人自己填了也记下
    fake.bitable_records[records["Deer0102"]["record_id"]][custom_follow.F_PROGRESS] = "待填库存"
    listed_table.read_back(ctx)
    assert [f["code"] for f in custom_follow.todo(ctx)["fill"]] == ["Deer0102"]
    text = card_text(custom_follow.card(ctx))
    assert "已发布，等你在 Temu 填 1 款" in text and "3店 待填库存：Deer0102" in text
    # 行被人删了重建：写回记着的进度
    for code in ("Deer0101", "Deer0102"):
        fake.bitable_records.pop(records[code]["record_id"])
    listed_table.read_back(ctx)
    feishu_table.sync(ctx)
    again = _listed_records(fake, ctx)
    assert again["Deer0101"]["record_id"] != records["Deer0101"]["record_id"]
    assert again["Deer0101"][custom_follow.F_PROGRESS] == "等生效"
    # 认领来的、人自己填的也一样
    assert again["Deer0102"][custom_follow.F_PROGRESS] == "待填库存"


def test_progress_column_only_when_followed_and_needed(home, fake, seed_image) -> None:
    ctx = _ledger(home, fake, seed_image, follow=False)
    table = listed_table._meta(ctx)["table_id"]
    names = {f["field_name"] for f in fake.bitable_tables[table]["fields"]}
    assert custom_follow.F_PROGRESS not in names and not custom_follow.progress_due(ctx)
    # 打开以后：已经在表里的定制款补上
    set_config(home, "temu.custom", {"follow": True})
    ctx = reopen(home)
    assert custom_follow.progress_due(ctx) and listed_table.has_work(ctx)
    feishu_table.sync(ctx)
    assert _listed_records(fake, ctx)["Deer0101"][custom_follow.F_PROGRESS] == "待填定制信息"


def test_progress_column_failure_is_counted_then_given_up(home, fake, seed_image, monkeypatch) -> None:
    ctx = _ledger(home, fake, seed_image, follow=False)
    set_config(home, "temu.custom", {"follow": True})
    ctx = reopen(home)

    def broken(*args, **kwargs):
        raise custom_follow.feishu.FeishuError("加不了列")

    monkeypatch.setattr(custom_follow.views, "list_fields", broken)
    with custom_follow.feishu.Client(ctx) as api:
        for _ in range(feishu_table.MAX_ATTEMPTS):
            errors: list = []
            assert custom_follow.sync_progress(ctx, api, errors) == 0 and "定制进度没写上" in errors[0]["error"]
    assert not custom_follow.progress_due(ctx)


def test_crafted_tables_are_left_alone(home, fake, seed_image, monkeypatch) -> None:
    ctx = _ledger(home, fake, seed_image, follow=False)
    set_config(home, "temu.custom", {"follow": True})
    ctx = reopen(home)
    real = listed_table._places(ctx)
    monkeypatch.setattr(listed_table, "_places", lambda _ctx: [("crafted:2026-10-30", *real[0][1:])])
    monkeypatch.setattr(listed_table, "place", lambda *_a, **_k: "crafted:2026-10-30")
    assert crafted.is_key("crafted:2026-10-30") and not custom_follow.progress_due(ctx)


# ---------------------------------------------------------------- 防印错


def _custom_row(ctx, code: str, asset_id: str, **meta) -> None:
    _listed_row(ctx, code, asset_id, "s1")
    snapshot = loads(ctx.db.scalar("SELECT snapshot_json FROM listed_products WHERE code = ?", (code,)), {})
    with ctx.db.tx() as conn:
        conn.execute("UPDATE listed_products SET snapshot_json = ? WHERE code = ?", (dumps({**snapshot, "title_meta": meta}), code))


def test_custom_codes_get_no_size_pack_and_no_pattern(home, fake, seed_image, capsys) -> None:
    _rug_home(home, rug_on=False)
    set_config(home, "temu.listed.sizes.enabled", True)
    set_config(home, "notify.style", "brief")
    ctx, (first, second) = _designs(home, seed_image, count=2)
    _custom_row(ctx, "FLRP0001", first, is_custom=True)
    _custom_row(ctx, "FLRP0002", second, is_custom=False)
    assert custom_follow.code_is_custom(ctx, "FLRP0001") and not custom_follow.code_is_custom(ctx, "FLRP0002")
    assert size_packs.enqueue(ctx, ["FLRP0001", "FLRP0002"]) == ["FLRP0002"]
    pack = size_packs.get(ctx, "FLRP0001")
    assert (pack["state"], pack["last_error"]) == ("skipped", custom_follow.PRINT_REASON)
    assert size_packs.enqueue(ctx, ["FLRP0001"], force=True) == [] and size_packs.due(ctx) == ["FLRP0002"]
    assert size_packs.build(ctx, "FLRP0001") == {"code": "FLRP0001", "state": "skipped", "reason": custom_follow.PRINT_REASON}
    # 对话框里要：说按订单出图；人指定做法时照出
    assert cli.main(["temu", "listed", "sizes", "flrp0001"]) != 0
    assert "FLRP0001 是定制款" in capsys.readouterr().out
    assert size_packs.refusal(ctx, "FLRP0001", method="stretch") is None
    assert size_packs.build(ctx, "FLRP0001", method="stretch")["state"] == "ok"
    # 新动销：卡片写清按订单出图，没有「下载图案」「规格图案」，不发原图文件
    when = iso(utcnow() - dt.timedelta(hours=1))
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM size_packs")
    digest.queue_first_sales(
        ctx, [{"code": "FLRP0001", "store": "1店 毛毯pod", "firstOrderAt": when, "lastOrderAt": when, "saleDays": 1, "units": 1}]
    )
    fake.feishu_cards.clear()
    out = digest.flush_first_sales(ctx)
    card = next(c for c in fake.feishu_cards if c["header"]["title"]["content"] == "新动销｜FLRP0001")
    assert custom_follow.PRINT_NOTE in card_text(card) and custom_follow.PRINT_REASON not in card_text(card)
    assert not {"下载图案", "规格图案"} & {b["text"]["content"] for b in card_buttons(card)}
    assert (out["count"], out["files"], out["packs"]) == (1, 0, 0) and not loads(ctx.db.get_meta(digest.META_SALES_PENDING), [])
    # 查款卡的规格图那一行也写原因
    assert f"- 规格图：{custom_follow.PRINT_REASON}" in lookup.find(ctx, "flrp0001")["lines"]


def test_custom_code_not_in_the_ledger_yet(home, fake, seed_image) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image)
    assert not custom_follow.code_is_custom(ctx, "Deer0001") and not custom_follow.code_is_custom(ctx, "Nope0001")
    _waiting(fake, listing_id, "switch")
    _round(ctx)
    assert custom_follow.code_is_custom(ctx, "Deer0001")


# ---------------------------------------------------------------- 体检、命令


def test_doctor_and_todo_command(home, fake, seed_image, capsys) -> None:
    ctx, asset_id, listing_id = _submitted(home, fake, seed_image, custom={"marks": True, "follow": True})
    checks = {c["check"]: c for c in mooya_listing.doctor_checks(ctx)}
    assert checks["定制款按定制发布"]["level"] == "warn" and "还没上" in checks["定制款按定制发布"]["detail"]
    for spec in fake.temu_stores["ai_temu_deerflow"]:
        spec["customPublish"] = spec["key"] == "s3"
    checks = {c["check"]: c for c in mooya_listing.doctor_checks(ctx)}
    assert checks["定制款按定制发布"]["ok"] and COL3 in checks["定制款按定制发布"]["detail"] and COL4 not in checks["定制款按定制发布"]["detail"]
    _waiting(fake, listing_id, "switch")
    _round(ctx)
    assert cli.main(["temu", "custom", "todo"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["follow"] is True and [i["code"] for i in shown["switch"]] == ["Deer0001"] and shown["review"] == []
    assert S1["key"] == "s1"
