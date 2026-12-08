"""候选表每家店一个画册（视图版本 7，2026-11-03 用户定）与在画册里二次筛选：

- 「1店已选」…：只放这家店那一列勾着的原图行（视图版本 11 起直接按勾选框筛：这家店勾着、且选款结果不为空，勾上立刻
  出现，套图行不在），卡片上是主键、这家店的勾和「2D 标签」（视图版本 12 起，表里有这一列时），封面是缩略图、按「排序」排；
  新表建表时就有，之前建的表（版本 6）只补这几个画册、不动前四个，后加的店补一个；候选表模板也带上。
- 取消店铺勾当场生效（记录变更事件，不等 30 分钟巡检）：还没建箱的店去掉（排队中、已经交给 mooya 的先在 mooya 取消），
  已经建箱的勾写回去、备注写原因；一家店都不剩的款改成没选中：套图停掉、候选表那一行写「没选中」、「选中的款」删掉这一行。
"""

from __future__ import annotations

import json
import re

import pytest

from conftest import BOT_OPEN_ID, reopen, set_config
from podflow import review
from podflow import (
    books,
    candidate_stores,
    candidates,
    cli,
    feishu,
    feishu_table,
    label2d,
    scenes,
    stores,
    table_template,
    temu,
    views,
)
from test_auto_listing import _candidates as _auto_candidates
from test_auto_listing import _pending_asset, _tick
from test_candidate_views import _field, _views
from test_four_stores import COL1, COL2, FOUR, _four_auto
from test_temu import (  # noqa: F401 - spawned 是夹具
    COL3,
    COL4,
    _candidates,
    _record,
    _selected_record,
    spawned,
)
from test_weekly_books import _template_with_fit, _weekly

pytestmark = pytest.mark.usefixtures("spawned")

DEFAULT_BOARDS = ["全部", "全部画册", "已选中", "待选"]


def _table(ctx) -> str:
    return ctx.db.scalar("SELECT table_id FROM candidate_tables WHERE seed_id = 'S01'")


def _store_filter(column: str) -> dict:
    """「N店已选」（视图版本 11）：这家店那一列勾着、且选款结果不为空（v3 筛选，读回来「不为空」是三项）。"""
    return {
        "logic": "and",
        "conditions": [
            [column, "==", True],
            [candidates.STATE_FIELD, views.NON_EMPTY, None],
        ],
    }


def _pick_formula(fake, table_id: str) -> str:
    field = next(
        f
        for f in fake.bitable_tables[table_id]["fields"]
        if f["field_name"] == candidates.PICK_FIELD
    )
    assert field["type"] == 20
    return field["property"]["formula_expression"]


def _in(fake, table_id: str, record_id: str) -> list[str]:
    """这一行现在出现在哪几个画册里（按各画册的筛选现算，公式列也现算）。"""
    return [
        v["view_name"]
        for v in fake.bitable_views[table_id]
        if v["view_type"] == "gallery"
        and record_id in fake.view_records(table_id, v["view_name"])
    ]


def _renames(fake) -> int:
    """改视图名的请求有几次（PATCH …/views/:view，带 view_name；新建视图是 POST …/views）。"""
    return sum(
        1
        for r in fake.requests
        if re.search(r"/bitable/v1/apps/\w+/tables/\w+/views/\w+$", r["path"])
        and r["body"]
        and "view_name" in json.loads(r["body"])
    )


def _assert_store_board(fake, table_id: str, column: str) -> None:
    board = _views(fake, table_id)[views.store_board_name(column)]
    assert board["view_type"] == "gallery"
    assert board.get("filter_v3") == _store_filter(column)
    # 卡片上是主键（去不掉）、这家店的勾和「2D 标签」（表里有这一列时），封面是缩略图，按「排序」排
    names = {f["field_name"] for f in fake.bitable_tables[table_id]["fields"]}
    assert fake.visible_names(table_id, views.store_board_name(column)) == [
        "素材",
        column,
        *([label2d.FIELD] if label2d.FIELD in names else []),
    ]
    thumb = _field(fake, table_id, candidates.THUMB_FIELD)["field_id"]
    assert board.get("cover", thumb) == thumb
    assert fake.bitable_view_sorts[(table_id, board["view_id"])] == [
        {"field": candidates.ORDER_FIELD, "desc": False}
    ]


def test_new_table_has_one_compact_board_per_store(home, fake, seed_image) -> None:
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    assert list(_views(fake, table_id)) == [*DEFAULT_BOARDS, "3店已选", "4店已选"]
    for column in (COL3, COL4):
        _assert_store_board(fake, table_id, column)
    ids = candidates.view_ids(ctx, table_id)
    assert views.store_boards(ids) == {
        COL3: _views(fake, table_id)["3店已选"]["view_id"],
        COL4: _views(fake, table_id)["4店已选"]["view_id"],
    }
    # 要人设封面效果的画册里也有这两个；候选表链接照旧打开「待选」
    assert [name for name, _ in table_template.candidate_boards(ids)] == [
        "全部画册",
        "已选中",
        "待选",
        "3店已选",
        "4店已选",
    ]
    assert candidates.table_link(ctx, "S01").endswith(f"view={ids['pending']}")


def test_v6_table_only_gets_store_boards(home, fake, seed_image) -> None:
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    # 装成视图版本 6：没有店铺画册
    fake.bitable_views[table_id] = [
        v for v in fake.bitable_views[table_id] if v["view_name"] in DEFAULT_BOARDS
    ]
    before = {v["view_name"]: v["view_id"] for v in fake.bitable_views[table_id]}
    meta = candidates._views_meta(ctx)
    meta["done"][table_id] = {
        k: v for k, v in meta["done"][table_id].items() if not k.startswith("store:")
    }
    meta["versions"][table_id] = 6
    candidates._save_views_meta(ctx, meta)
    renames = _renames(fake)
    assert [p["table_id"] for p in candidates._views_pending(ctx)] == [table_id]
    candidates.sync(ctx)
    assert list(_views(fake, table_id)) == [*DEFAULT_BOARDS, "3店已选", "4店已选"]
    # 前四个没动：id 不变、不改名
    assert {
        n: v["view_id"]
        for n, v in _views(fake, table_id).items()
        if n in DEFAULT_BOARDS
    } == before
    assert _renames(fake) == renames
    for column in (COL3, COL4):
        _assert_store_board(fake, table_id, column)
    assert candidates._views_pending(ctx) == []
    assert set(views.store_boards(candidates.view_ids(ctx, table_id))) == {COL3, COL4}


def test_new_store_gets_its_board(home, fake, seed_image) -> None:
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    set_config(home, "temu.stores", FOUR)
    ctx = reopen(home)
    candidates.sync(ctx)
    assert list(_views(fake, table_id)) == [
        *DEFAULT_BOARDS,
        "3店已选",
        "4店已选",
        "1店已选",
        "2店已选",
    ]
    for column in (COL1, COL2, COL3, COL4):
        _assert_store_board(fake, table_id, column)
    # 公式列「算已选」也看新店的勾
    formula = _pick_formula(fake, table_id)
    for column in (COL1, COL2, COL3, COL4):
        assert f"$field[{_field(fake, table_id, column)['field_id']}]" in formula
    # 记下的店铺画册按店铺配置的先后
    assert list(views.store_boards(candidates.view_ids(ctx, table_id))) == [
        COL1,
        COL2,
        COL3,
        COL4,
    ]


def test_candidate_templates_carry_store_boards(home, fake, seed_image) -> None:
    ctx, _picked = _weekly(
        home, seed_image, **{"temu": {"enabled": True, "stores": FOUR[2:]}}
    )
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    found = books.book(ctx, "2026-W44")["templates"]["candidate"]
    assert found["views_version"] == candidates.VIEWS_VERSION
    names = list(_views(fake, found["table_id"]))
    assert names == [*DEFAULT_BOARDS, "3店已选", "4店已选"]
    assert set(views.store_boards(found["views"])) == {COL3, COL4}
    # 按名字认视图时也认得出店铺画册（周表格整本复制后重新认一遍）
    assert set(books._candidate_views(ctx)) >= {
        views.store_key(COL3),
        views.store_key(COL4),
    }
    # 从这本周表格新建的候选表直接带上店铺画册（复制件的视图 id 和模板一样，不用再建）
    candidates.sync(ctx)
    table_id = _table(ctx)
    assert list(_views(fake, table_id)) == [*DEFAULT_BOARDS, "3店已选", "4店已选"]
    assert candidates.view_ids(ctx, table_id) == found["views"]
    assert candidates._views_pending(ctx) == []


def _picked_two(home, fake, seed_image):
    """全自动、两家店都开：一款勾了 3店 + 4店，当场定为选中，「选中的款」写上这一行。"""
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"))
    asset_id = _pending_asset(ctx)
    out = _tick(ctx, fake, _record(ctx, asset_id), COL3, COL4)
    assert out["stores"]["selected_rows"] == [asset_id]
    feishu_table.sync(ctx)
    assert _selected_record(ctx, asset_id)
    return ctx, asset_id


def _untick(ctx, fake, record_id: str, *columns: str, by: str = "ou_picker") -> dict:
    """人在「N店已选」里取消了店铺勾，网关转来记录变更事件。"""
    for column in columns:
        fake.bitable_records[record_id][column] = False
    fake.bitable_modifiers[record_id] = by
    return candidates.control_event(
        ctx,
        file_token=feishu_table.base(ctx)["app_token"],
        table_id=_table(ctx),
        record_ids=[record_id],
        by=f"feishu:{by}",
    )


def test_untick_in_store_board_removes_that_store_at_once(
    home, fake, seed_image
) -> None:
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    out = _untick(ctx, fake, record, COL3)
    gone = out["stores"]["unticked"]
    assert gone["removed"] == {asset_id: ["s3"]} and gone["withdrawn"] == []
    assert [r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])] == ["s4"]
    # 还选中着：4店照旧，候选表这一行还是已选中、4店还勾着
    assert (
        ctx.db.scalar(
            "SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)
        )
        == "approved"
    )
    candidates.sync(ctx)
    row = fake.bitable_records[record]
    assert row[COL3] is False and row[COL4] is True
    assert row[candidates.STATE_FIELD] == candidates.STATE_APPROVED


def test_untick_last_store_withdraws_the_design(home, fake, seed_image) -> None:
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    selected = _selected_record(ctx, asset_id)
    assert scenes.latest_sets(ctx, [asset_id])[asset_id]["status"] not in scenes.FINAL
    out = _untick(ctx, fake, record, COL3, COL4)
    gone = out["stores"]["unticked"]
    assert sorted(gone["removed"][asset_id]) == ["s3", "s4"] and gone["withdrawn"] == [
        asset_id
    ]
    # 整款改成没选中：选款待审的决定、素材、轨迹都跟着改
    assert (
        ctx.db.scalar(
            "SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)
        )
        == "rejected"
    )
    decided = ctx.db.q1(
        "SELECT decision, decided_by, note FROM reviews WHERE subject_type = 'asset_selection' AND subject_id = ?",
        (asset_id,),
    )
    assert dict(decided) == {
        "decision": "rejected",
        "decided_by": "feishu:ou_picker",
        "note": candidate_stores.WITHDRAW_NOTE,
    }
    assert (
        ctx.db.scalar(
            "SELECT to_state FROM trace_events WHERE asset_id = ? AND stage = 'select' ORDER BY trace_id DESC LIMIT 1",
            (asset_id,),
        )
        == "rejected"
    )
    # 没出完的套图停掉
    assert scenes.latest_sets(ctx, [asset_id])[asset_id]["status"] == "cancelled"
    # 候选表这一行当场改成没选中、勾都取消、备注写一句；不再出现在「N店已选」里
    row = fake.bitable_records[record]
    assert row[candidates.STATE_FIELD] == candidates.STATE_REJECTED
    assert not any(row.get(c) for c in (COL3, COL4, candidates.CHECK_FIELD))
    assert candidate_stores.WITHDRAW_NOTE in row[candidates.NOTE_FIELD]
    assert (
        ctx.db.scalar(
            "SELECT state FROM candidate_rows WHERE asset_id = ?", (asset_id,)
        )
        == candidates.STATE_REJECTED
    )
    # 下一次表格同步：「选中的款」删掉这一行；候选表这一行不再被写回选中
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    assert (
        _selected_record(ctx, asset_id) is None and selected not in fake.bitable_records
    )
    assert (
        fake.bitable_records[record][candidates.STATE_FIELD]
        == candidates.STATE_REJECTED
    )
    assert not fake.bitable_records[record].get(COL3)
    # 之后再勾不算（不是选中的款、也不在选款里）
    again = _tick(ctx, fake, record, COL3)
    assert "stores" not in again or not (again["stores"] or {}).get("chosen")
    assert stores.rows(ctx, asset_ids=[asset_id]) == []


def test_untick_after_box_writes_tick_back_with_a_note(home, fake, seed_image) -> None:
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    fake.bitable_records[record][candidates.NOTE_FIELD] = "人写的备注"
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET state = 'in_box', detail_id = '9001' WHERE asset_id = ? AND store_key = 's3'",
            (asset_id,),
        )
    out = _untick(ctx, fake, record, COL3)
    gone = out["stores"]["unticked"]
    assert (
        gone["removed"] == {}
        and gone["reticked"] == [asset_id]
        and gone["withdrawn"] == []
    )
    note = fake.bitable_records[record][candidates.NOTE_FIELD]
    assert note == "人写的备注；" + candidate_stores.RETICK_NOTE.format(label="3店")
    # 下一次同步把勾写回去
    candidates.sync(ctx)
    assert fake.bitable_records[record][COL3] is True
    assert {r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])} == {
        "s3",
        "s4",
    }


def test_untick_queued_at_mooya_cancels_there_first(home, fake, seed_image) -> None:
    ctx = _four_auto(home, fake, seed_image)
    asset_id = _pending_asset(ctx)
    record = _record(ctx, asset_id)
    _tick(ctx, fake, record, COL1, COL3)
    scenes.sync(ctx)
    feishu_table.sync(ctx)
    temu.sync(ctx)
    listing = next(i for i in fake.temu_listings.values() if i["code"] == "FLRP0001")
    assert listing["state"] == "queued"
    s1 = next(
        r for r in stores.rows(ctx, asset_ids=[asset_id]) if r["store_key"] == "s1"
    )
    assert s1["state"] == "queued"
    out = _untick(ctx, fake, record, COL1)
    assert out["stores"]["unticked"]["removed"] == {asset_id: ["s1"]}
    # 先在 mooya 取消，再在本机去掉
    assert fake.temu_listings[listing["id"]]["state"] == "cancelled"
    assert [r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])] == ["s3"]


def test_untick_queued_mooya_cannot_cancel_keeps_the_store(
    home, fake, seed_image
) -> None:
    ctx = _four_auto(home, fake, seed_image)
    asset_id = _pending_asset(ctx)
    record = _record(ctx, asset_id)
    _tick(ctx, fake, record, COL1, COL3)
    scenes.sync(ctx)
    feishu_table.sync(ctx)
    temu.sync(ctx)
    # mooya 那边已经在建箱：取消不了（本机还记着排队中）
    with ctx.db.tx() as conn:
        row = conn.execute(
            "SELECT payload_json FROM mooya_listings WHERE asset_id = ? AND store_key = 's1'",
            (asset_id,),
        ).fetchone()
        payload = json.loads(row["payload_json"])
        payload["actions"] = {**(payload.get("actions") or {}), "cancel": False}
        conn.execute(
            "UPDATE mooya_listings SET payload_json = ? WHERE asset_id = ? AND store_key = 's1'",
            (json.dumps(payload), asset_id),
        )
    out = _untick(ctx, fake, record, COL1)
    gone = out["stores"]["unticked"]
    assert gone["removed"] == {} and gone["reticked"] == [asset_id]
    assert {r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])} == {
        "s1",
        "s3",
    }
    assert (
        candidate_stores.RETICK_NOTE.format(label="1店")
        in fake.bitable_records[record][candidates.NOTE_FIELD]
    )


def _event(ctx, record_id: str, by: str = "feishu:ou_picker") -> dict:
    return candidates.control_event(
        ctx,
        file_token=feishu_table.base(ctx)["app_token"],
        table_id=_table(ctx),
        record_ids=[record_id],
        by=by,
    )


def _store_keys(ctx, asset_id: str) -> set[str]:
    return {r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])}


def _decision(ctx, asset_id: str) -> str:
    return ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,))


def test_switching_store_in_one_go_keeps_the_design_selected(home, fake, seed_image) -> None:
    """同一次里取消 3店、勾上 4店（换店，2026-11-10 起）：去掉 3店、记上 4店，款还是选中，套图照出。
    之前先按「店铺全去掉」撤回成没选中、停掉套图，接着又把 4店写成排队（11-06 IMG16120、11-09 IMG19587 卡住）。"""
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"))
    asset_id = _pending_asset(ctx)
    record = _record(ctx, asset_id)
    assert _tick(ctx, fake, record, COL3)["stores"]["selected_rows"] == [asset_id]
    candidates.sync(ctx)
    fake.bitable_records[record][COL3] = False
    fake.bitable_records[record][COL4] = True
    fake.bitable_modifiers[record] = "ou_picker"
    out = _event(ctx, record)["stores"]
    assert out["unticked"]["removed"] == {asset_id: ["s3"]} and out["unticked"]["withdrawn"] == []
    assert out["chosen"] == {asset_id: ["s4"]}
    assert _store_keys(ctx, asset_id) == {"s4"} and _decision(ctx, asset_id) == "approved"
    decided = ctx.db.q1(
        "SELECT decision, decided_by FROM reviews WHERE subject_type = 'asset_selection' AND subject_id = ?",
        (asset_id,),
    )
    assert dict(decided) == {"decision": "approved", "decided_by": "feishu:ou_picker"}
    assert scenes.latest_sets(ctx, [asset_id])[asset_id]["status"] != "cancelled"
    candidates.sync(ctx)
    row = fake.bitable_records[record]
    assert row[COL3] is False and row[COL4] is True
    assert row[candidates.STATE_FIELD] == candidates.STATE_APPROVED


def test_event_from_the_app_bot_itself_is_ignored(home, fake, seed_image) -> None:
    """记录变更事件的操作人是应用机器人自己（程序写格子也发事件）：整批不处理，回给网关它是谁（2026-11-10）。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    fake.bitable_records[record][COL3] = False
    fake.bitable_records[record][COL4] = False
    fake.bitable_modifiers[record] = BOT_OPEN_ID
    out = _event(ctx, record, by=f"feishu:{BOT_OPEN_ID}")
    assert out == {"ignored": candidates.PROGRAM_EVENT_NOTE, "program_operator": BOT_OPEN_ID}
    assert _store_keys(ctx, asset_id) == {"s3", "s4"} and _decision(ctx, asset_id) == "approved"
    # 问到的记进业务库，别的进程不用再问飞书
    assert json.loads(ctx.db.get_meta(feishu.BOT_META_KEY))["open_id"] == BOT_OPEN_ID
    asked = sum(1 for r in fake.requests if r["path"].endswith("/bot/v3/info"))
    feishu._BOTS.clear()
    assert feishu.bot_open_id(reopen(home)) == BOT_OPEN_ID
    assert sum(1 for r in fake.requests if r["path"].endswith("/bot/v3/info")) == asked == 1


def test_bot_open_id_can_be_set_by_hand_when_the_api_fails(home, fake, seed_image) -> None:
    fake.bot_open_id = None
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"))
    assert feishu.bot_open_id(ctx, fetch=True) is None
    # 这个进程里问不到就不再问；照旧把它当人看，不挡流程
    assert feishu.bot_open_id(ctx, fetch=True) is None
    assert sum(1 for r in fake.requests if r["path"].endswith("/bot/v3/info")) == 1
    set_config(home, feishu.BOT_SETTING, "ou_manual_bot")
    assert feishu.bot_open_id(reopen(home)) == "ou_manual_bot"


def test_mirrored_tick_on_another_row_does_not_bring_a_store_back(home, fake, seed_image) -> None:
    """程序照店铺记录写在这一行的勾不算人新勾的：3店已经去掉（库里取消了），表里这一行还勾着，事件来了也不再加回去。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    candidates.sync(ctx)
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET state = 'cancelled' WHERE asset_id = ? AND store_key = 's3'",
            (asset_id,),
        )
    fake.bitable_modifiers[record] = "ou_picker"
    _event(ctx, record)
    assert _store_keys(ctx, asset_id) == {"s4"}
    candidates.sync(ctx)
    assert fake.bitable_records[record][COL3] is False and fake.bitable_records[record][COL4] is True


def _poll_now(ctx) -> dict:
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    return candidate_stores.poll(ctx)


def test_poll_does_not_bring_a_mirrored_store_back(home, fake, seed_image) -> None:
    """巡检回读同样：表里还勾着、却是程序上次照店铺记录写的勾，不算人新勾的。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    candidates.sync(ctx)
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET state = 'cancelled' WHERE asset_id = ? AND store_key = 's3'",
            (asset_id,),
        )
    fake.bitable_modifiers[record] = "ou_picker"
    _poll_now(ctx)
    assert _store_keys(ctx, asset_id) == {"s4"}


def test_poll_heals_a_tick_the_program_itself_cleared(home, fake, seed_image) -> None:
    """巡检回读到勾没了、最后修改人是应用机器人：不当成人取消，下一次同步把勾写回去（11-06 王小雪的 4 款就是这样被撤回的）。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    candidates.sync(ctx)
    fake.bitable_records[record][COL3] = False
    fake.bitable_modifiers[record] = BOT_OPEN_ID
    out = _poll_now(ctx)
    (gone,) = out["unticked"]
    assert gone["healed"] == [asset_id] and gone["removed"] == {} and gone["withdrawn"] == []
    assert _store_keys(ctx, asset_id) == {"s3", "s4"} and _decision(ctx, asset_id) == "approved"
    candidates.sync(ctx)
    assert fake.bitable_records[record][COL3] is True


def test_retick_right_after_untick_counts_as_a_new_tick(home, fake, seed_image) -> None:
    """取消 3店处理完、表格还没同步时又勾上：算人新勾的，3店记回来（取消时把这一行记着的勾改成没勾）。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    candidates.sync(ctx)
    gone = _untick(ctx, fake, record, COL3)["stores"]["unticked"]
    assert gone["removed"] == {asset_id: ["s3"]} and _store_keys(ctx, asset_id) == {"s4"}
    fake.bitable_records[record][COL3] = True
    out = _event(ctx, record)["stores"]
    assert out["chosen"] == {asset_id: ["s3"]}
    assert _store_keys(ctx, asset_id) == {"s3", "s4"} and _decision(ctx, asset_id) == "approved"


def test_apply_skips_designs_that_are_no_longer_selected(home, fake, seed_image) -> None:
    """记店铺只给现在是选中的款：刚改成没选中（或还没定）的款勾了店铺不写店铺记录。"""
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"))
    asset_id = _pending_asset(ctx)
    picked = {asset_id: {"keys": {"s3"}, "records": [_record(ctx, asset_id)], "by": "feishu:ou_picker"}}
    with feishu.Client(ctx) as api:
        out = candidate_stores._apply(ctx, api, feishu_table.base(ctx), _table(ctx), picked, errors=[])
    assert out["chosen"] == {} and stores.rows(ctx, asset_ids=[asset_id]) == []


BOT_BY = f"feishu:{BOT_OPEN_ID}"


def _picked_one(home, fake, seed_image):
    """全自动、两家店都开：一款只勾了 3店（ou_picker 勾的），当场定为选中，候选表和「选中的款」都写好。"""
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"))
    asset_id = _pending_asset(ctx)
    assert _tick(ctx, fake, _record(ctx, asset_id), COL3)["stores"]["selected_rows"] == [asset_id]
    candidates.sync(ctx)
    feishu_table.sync(ctx)
    return ctx, asset_id


def _old_withdraw(ctx, asset_id: str, *, by: str, rechoose: str | None = None) -> None:
    """照修之前的样子撤回：by 去掉了全部店铺、改成没选中、停掉套图、候选表那一行写没选中；rechoose 是之后同一次又写成选中的店。"""
    stores.remove(ctx, asset_id, ["s3"], by=by, source="table", reason="候选表里取消了店铺勾", allow_queued=True)
    with feishu.Client(ctx) as api:
        assert candidate_stores._withdraw(
            ctx, api, feishu_table.base(ctx), _table(ctx), asset_id, by=by, seen={}, errors=[]
        )
    if rechoose:
        stores.choose(ctx, asset_id, [rechoose], by=by, source="table")
    assert _decision(ctx, asset_id) == "rejected"


def test_restore_brings_back_a_design_the_bot_withdrew(home, fake, seed_image) -> None:
    """11-06 那样被机器人自己写的格子撤回的款：按轨迹恢复成选中，勾的人、选中时刻用当初的，套图重出、候选表改回已选中。"""
    ctx, asset_id = _picked_one(home, fake, seed_image)
    record = _record(ctx, asset_id)
    (before,) = stores.rows(ctx, asset_ids=[asset_id])
    decided = dict(
        ctx.db.q1(
            "SELECT decided_by, decided_at FROM reviews WHERE subject_type = 'asset_selection' AND subject_id = ?",
            (asset_id,),
        )
    )
    _old_withdraw(ctx, asset_id, by=BOT_BY)
    assert fake.bitable_records[record][candidates.STATE_FIELD] == candidates.STATE_REJECTED
    plan = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore", dry_run=True)
    (item,) = plan["plans"]
    assert item["action"] == "restore" and item["withdrawn"]["by"] == BOT_BY
    assert item["stores"] == [
        {
            "store": "s3",
            "code": before["code"],
            "state": ["cancelled", "chosen"],
            "chosen_by": ["feishu:ou_picker", "feishu:ou_picker"],
            "chosen_at": [before["chosen_at"], before["chosen_at"]],
        }
    ]
    assert _decision(ctx, asset_id) == "rejected"
    out = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore")
    assert out["restored"] == [asset_id] and out["notes"]["written"] == 1
    assert _decision(ctx, asset_id) == "approved"
    review_row = ctx.db.q1(
        "SELECT decision, decided_by, decided_at, note FROM reviews WHERE subject_type = 'asset_selection' AND subject_id = ?",
        (asset_id,),
    )
    assert (review_row["decision"], review_row["decided_by"], review_row["decided_at"]) == (
        "approved",
        decided["decided_by"],
        decided["decided_at"],
    )
    assert review_row["note"] == candidate_stores.AUTO_TICK_NOTE
    (row,) = stores.rows(ctx, asset_ids=[asset_id])
    assert (row["store_key"], row["code"], row["chosen_by"], row["chosen_at"]) == (
        "s3",
        before["code"],
        "feishu:ou_picker",
        before["chosen_at"],
    )
    assert row["state"] in ("chosen", "queued")
    assert scenes.latest_sets(ctx, [asset_id])[asset_id]["status"] not in scenes.FINAL
    # 候选表：下一次同步改回已选中、3店勾上；备注里撤回那句换成恢复的话
    candidates.sync(ctx)
    feishu_table.sync(ctx)
    cells = fake.bitable_records[record]
    assert cells[candidates.STATE_FIELD] == candidates.STATE_APPROVED and cells[COL3] is True
    assert candidate_stores.WITHDRAW_NOTE not in cells[candidates.NOTE_FIELD]
    assert "程序误改成没选中" in cells[candidates.NOTE_FIELD]
    assert _selected_record(ctx, asset_id)
    restored = ctx.db.q1(
        "SELECT actor, source FROM trace_events WHERE asset_id = ? AND stage = 'select' ORDER BY trace_id DESC LIMIT 1",
        (asset_id,),
    )
    assert dict(restored) == {"actor": "cursor-agent:restore", "source": "repair"}
    # 再跑一次不动
    again = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore")
    assert again["restored"] == [] and again["plans"][0]["action"] == "skip"


def test_restore_keeps_the_new_store_after_a_switch(home, fake, seed_image) -> None:
    """11-06 IMG16120 那样换店被撤回、又把新店写成排队的：恢复成选中，只留新店（人自己去掉的旧店不复活）。"""
    ctx, asset_id = _picked_one(home, fake, seed_image)
    _old_withdraw(ctx, asset_id, by="feishu:ou_picker", rechoose="s4")
    (item,) = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore", dry_run=True)["plans"]
    assert item["action"] == "restore" and item["stores"] == []
    out = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore")
    assert out["restored"] == [asset_id]
    assert _store_keys(ctx, asset_id) == {"s4"} and _decision(ctx, asset_id) == "approved"


def test_restore_leaves_a_real_withdrawal_alone(home, fake, seed_image) -> None:
    """人自己去掉了全部店铺、之后没再勾：确实是没选中，不恢复。"""
    ctx, asset_id = _picked_one(home, fake, seed_image)
    _old_withdraw(ctx, asset_id, by="feishu:ou_picker")
    out = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore")
    assert out["restored"] == [] and out["plans"][0]["action"] == "skip"
    assert _decision(ctx, asset_id) == "rejected" and _store_keys(ctx, asset_id) == set()


def test_restore_leaves_it_when_the_person_dropped_the_last_store(home, fake, seed_image) -> None:
    """机器人先误去掉了一家店，人再自己去掉了最后一家：撤回是人做的、之后也没再勾，拿不准就不恢复。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    stores.remove(ctx, asset_id, ["s4"], by=BOT_BY, source="table", reason="候选表里取消了店铺勾", allow_queued=True)
    _old_withdraw(ctx, asset_id, by="feishu:ou_picker")
    out = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore")
    assert out["restored"] == [] and out["plans"][0]["action"] == "skip"
    assert _decision(ctx, asset_id) == "rejected"


def test_restore_fixes_a_chooser_recorded_as_the_bot(home, fake, seed_image) -> None:
    """还选中着、店铺那一行的选中人却记成机器人（11-04 IMG05960 那样）：改回当初选中它的人，选中时刻不动。"""
    ctx, asset_id = _picked_one(home, fake, seed_image)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE store_listings SET chosen_by = ? WHERE asset_id = ?", (BOT_BY, asset_id))
        conn.execute("DELETE FROM trace_events WHERE asset_id = ? AND stage = 'store'", (asset_id,))
    (before,) = stores.rows(ctx, asset_ids=[asset_id])
    out = candidate_stores.restore(ctx, [asset_id], by="cursor-agent:restore")
    assert out["fixed"] == [asset_id] and out["restored"] == []
    (row,) = stores.rows(ctx, asset_ids=[asset_id])
    assert (row["chosen_by"], row["chosen_at"], row["state"]) == ("feishu:ou_picker", before["chosen_at"], before["state"])


def test_cli_review_restore_dry_run(home, fake, seed_image, capsys) -> None:
    ctx, asset_id = _picked_one(home, fake, seed_image)
    _old_withdraw(ctx, asset_id, by=BOT_BY)
    assert cli.main(["review", "restore", asset_id, "--by", "cursor-agent:restore", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True and out["plans"][0]["action"] == "restore"
    assert _decision(reopen(home), asset_id) == "rejected"


@pytest.mark.parametrize("modifier", [None, BOT_OPEN_ID])
def test_untick_by_program_echo_is_ignored(home, fake, seed_image, modifier) -> None:
    """程序自己写的格子（最后修改人不是人，或是应用机器人自己）不算取消：店铺照旧，下一次同步把勾写回去（2026-11-10）。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    record = _record(ctx, asset_id)
    fake.bitable_records[record][COL3] = False
    if modifier:
        fake.bitable_modifiers[record] = modifier
    else:
        fake.bitable_modifiers.pop(record, None)
    out = candidates.control_event(
        ctx,
        file_token=feishu_table.base(ctx)["app_token"],
        table_id=_table(ctx),
        record_ids=[record],
        by="feishu:ou_picker",
    )
    gone = out["stores"]["unticked"]
    assert gone["removed"] == {} and gone["withdrawn"] == [] and gone["healed"] == [asset_id]
    assert {r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])} == {
        "s3",
        "s4",
    }
    assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)) == "approved"
    candidates.sync(ctx)
    assert fake.bitable_records[record][COL3] is True


def test_store_board_filter_rejects_bad_checkbox_value(home, fake, seed_image) -> None:
    """假飞书照 2026-11-03 实测校验勾选框筛选：value 只能写 "true" / "false"（写成选项 id 列表会被拒）。"""
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    board = _views(fake, table_id)["3店已选"]["view_id"]
    info = feishu_table.base(ctx)
    check = _field(fake, table_id, COL3)
    with feishu.Client(ctx) as api, pytest.raises(feishu.FeishuError):
        views._patch(
            api,
            info,
            table_id,
            board,
            filter_info={
                "conjunction": "and",
                "conditions": [
                    {"field_id": check["field_id"], "operator": "is", "value": "[true]"}
                ],
            },
        )


# ---------------------------------------------------------------- 视图版本 9：「已选中」「N店已选」按勾筛


def test_tick_shows_up_in_picked_and_store_board_at_once(
    home, fake, seed_image
) -> None:
    """待选的行勾上 3店：不等任何同步，同时在「待选」「已选中」「3店已选」里；犹豫期过了定为选中，离开「待选」。
    假飞书照真飞书算公式（`=TRUE` 不成立），视图版本 9 的写法在这里会挂（11-10 线上就是这样）。"""
    set_config(home, "table.views", True)
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"), grace=5)
    table_id = _table(ctx)
    asset_id = _pending_asset(ctx)
    record = _record(ctx, asset_id)
    assert _in(fake, table_id, record) == ["全部画册", "待选"]
    # 人在「待选」卡片上勾 3店：飞书当场算公式，还没有任何程序动作
    fake.bitable_records[record][COL3] = True
    assert fake.cell_value(table_id, record, candidates.PICK_FIELD) == views.PICK_YES
    assert _in(fake, table_id, record) == ["全部画册", "已选中", "待选", "3店已选"]
    # 犹豫期里取消：马上离开「已选中」「3店已选」
    fake.bitable_records[record][COL3] = False
    assert _in(fake, table_id, record) == ["全部画册", "待选"]
    # 再勾上、事件到了、犹豫期过了：定为选中，离开「待选」
    out = _tick(ctx, fake, record, COL3)
    assert out["stores"]["pending"] == [asset_id]
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_tick_pending SET due_at = '2000-01-01T00:00:00+00:00'"
        )
    assert candidate_stores.process_pending(ctx)["selected"] == [asset_id]
    candidates.sync(ctx)
    assert (
        fake.bitable_records[record][candidates.STATE_FIELD]
        == candidates.STATE_APPROVED
    )
    assert _in(fake, table_id, record) == ["全部画册", "已选中", "3店已选"]


def test_picked_board_keeps_chat_picks_without_store_ticks(
    home, fake, seed_image
) -> None:
    """对话里选中、没勾店铺的款也在「已选中」（选款结果是已选中），不在店铺画册里；没选中的不在。"""
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    items = review.list_reviews(ctx, types=["asset_selection"])
    keep, drop = items[0], items[1]
    review.decide(ctx, keep["review_id"], "approved", by="feishu:ou_tester")
    review.decide(ctx, drop["review_id"], "rejected", by="feishu:ou_tester")
    candidates.sync(ctx)
    assert _in(fake, table_id, _record(ctx, keep["subject_id"])) == [
        "全部画册",
        "已选中",
    ]
    assert _in(fake, table_id, _record(ctx, drop["subject_id"])) == ["全部画册"]


def test_scene_rows_stay_out_of_picked_board(home, fake, seed_image) -> None:
    """表顶的「套图 · IMG…」行勾着店铺，但选款结果是空的：不进「已选中」，也不进店铺画册（视图版本 11 起店铺画册直接按勾筛，
    靠「选款结果不为空」把它挡在外面）。"""
    set_config(home, "table.views", True)
    ctx, asset_id = _picked_two(home, fake, seed_image)
    table_id = _table(ctx)
    scenes.sync(ctx)
    candidates.sync(ctx)
    scene = ctx.db.scalar(
        "SELECT record_id FROM candidate_scene_rows WHERE asset_id = ?", (asset_id,)
    )
    assert scene
    # 套图行上勾着店铺（程序照店铺记录写，人也能在这一行勾）
    fake.bitable_records[scene][COL3] = True
    assert _in(fake, table_id, scene) == []
    assert "已选中" in _in(fake, table_id, _record(ctx, asset_id))


def test_v8_table_only_gets_new_filters(home, fake, seed_image) -> None:
    """视图版本 8 的表（原图案那一版）：建公式列、「已选中」和店铺画册改按它筛；不改名、不建不删视图。"""
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    # 装成视图版本 8：没有公式列（在最后一列，删掉不挪别的列号），「已选中」「N店已选」按选款结果筛
    fields = fake.bitable_tables[table_id]["fields"]
    assert fields[-1]["field_name"] == candidates.PICK_FIELD
    fields.pop()
    state = _field(fake, table_id, candidates.STATE_FIELD)
    approved = next(
        o["id"]
        for o in state["property"]["options"]
        if o["name"] == candidates.STATE_APPROVED
    )
    old = {
        "conjunction": "and",
        "conditions": [
            {
                "field_id": state["field_id"],
                "operator": "is",
                "value": json.dumps([approved]),
            }
        ],
    }
    for view in fake.bitable_views[table_id]:
        if view["view_name"] == "已选中" or view["view_name"].endswith("店已选"):
            view.pop("filter_v3", None)
            view.setdefault("property", {})["filter_info"] = old
    meta = candidates._views_meta(ctx)
    meta["versions"][table_id] = 8
    candidates._save_views_meta(ctx, meta)
    before = {v["view_name"]: v["view_id"] for v in fake.bitable_views[table_id]}
    renames = _renames(fake)
    calls = len(fake.bitable_calls)
    assert candidates.sync(ctx)["views"] == 1
    assert {
        v["view_name"]: v["view_id"] for v in fake.bitable_views[table_id]
    } == before
    assert _renames(fake) == renames
    assert not [
        c
        for c in fake.bitable_calls[calls:]
        if c[0] in ("POST", "DELETE") and "/views" in c[1]
    ]
    assert f"$table[{table_id}]" in _pick_formula(fake, table_id)
    assert _views(fake, table_id)["已选中"]["filter_v3"] == {
        "logic": "and",
        "conditions": [[candidates.PICK_FIELD, "==", views.PICK_YES]],
    }
    for column in (COL3, COL4):
        _assert_store_board(fake, table_id, column)
    # 公式列在表格「全部」里藏着、不上画册卡片
    assert candidates.PICK_FIELD not in fake.visible_names(table_id, "全部")
    assert candidates.PICK_FIELD not in fake.visible_names(table_id, "已选中")
    assert candidates._views_pending(ctx) == []
    # 再同步：都对了，不再写筛选
    calls = len(fake.bitable_calls)
    meta = candidates._views_meta(ctx)
    meta["versions"][table_id] = 8
    candidates._save_views_meta(ctx, meta)
    candidates.sync(ctx)
    assert not [
        c
        for c in fake.bitable_calls[calls:]
        if c[0] == "PUT" and c[1].endswith("/filter")
    ]


def test_v10_table_gets_working_formula_and_checkbox_store_boards(home, fake, seed_image) -> None:
    """视图版本 9 / 10 的表（11-10 线上那样）：公式里写的是 `=TRUE`，犹豫期里勾上了也算不出「是」；人把「已选中」手改成
    「或：各店勾着」、「3店已选」手改成只看勾。同步一次：公式换成勾选框直接当条件，两种画册的筛选改回统一的，记成当前版本；
    之后勾上马上同时出现在「已选中」和「3店已选」；再同步不再写筛选（「不为空」读回来是三项，照样认作一样）。"""
    set_config(home, "table.views", True)
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s3", "s4"), grace=5)
    table_id = _table(ctx)
    record = _record(ctx, _pending_asset(ctx))
    by_name = {f["field_name"]: f for f in fake.bitable_tables[table_id]["fields"]}

    def ref(name: str) -> str:
        return f"bitable::$table[{table_id}].$field[{_field(fake, table_id, name)['field_id']}]"

    state = ref(candidates.STATE_FIELD)
    ticks = ",".join(f"{ref(c)}=TRUE" for c in candidates._layout_for(ctx, table_id).picks if c in by_name)
    by_name[candidates.PICK_FIELD]["property"]["formula_expression"] = (
        f'IF(OR({state}="已选中",AND({state}="待选",OR({ticks}))),"是","")'
    )
    named = _views(fake, table_id)
    named["已选中"]["filter_v3"] = {"logic": "or", "conditions": [[COL3, "==", True], [COL4, "==", True]]}
    named["3店已选"]["filter_v3"] = {"logic": "and", "conditions": [[COL3, "==", True]]}
    meta = candidates._views_meta(ctx)
    meta["versions"][table_id] = 10
    candidates._save_views_meta(ctx, meta)
    # 旧公式：勾上 3店，「算已选」还是空的
    fake.bitable_records[record][COL3] = True
    assert fake.cell_value(table_id, record, candidates.PICK_FIELD) is None
    fake.bitable_records[record][COL3] = False

    assert [p["table_id"] for p in candidates._views_pending(ctx)] == [table_id]
    assert candidates.sync(ctx)["views"] == 1
    formula = _pick_formula(fake, table_id)
    assert "=TRUE" not in formula and f"$table[{table_id}]" in formula
    assert _views(fake, table_id)["已选中"]["filter_v3"] == {
        "logic": "and",
        "conditions": [[candidates.PICK_FIELD, "==", views.PICK_YES]],
    }
    for column in (COL3, COL4):
        _assert_store_board(fake, table_id, column)
    assert candidates._views_meta(ctx)["versions"][table_id] == candidates.VIEWS_VERSION
    # 人在「待选」卡片上勾 3店：两个画册当场都有
    fake.bitable_records[record][COL3] = True
    assert fake.cell_value(table_id, record, candidates.PICK_FIELD) == views.PICK_YES
    assert _in(fake, table_id, record) == ["全部画册", "已选中", "待选", "3店已选"]
    fake.bitable_records[record][COL3] = False
    # 再升一次：都对了，不再写筛选
    meta = candidates._views_meta(ctx)
    meta["versions"][table_id] = 10
    candidates._save_views_meta(ctx, meta)
    calls = len(fake.bitable_calls)
    candidates.sync(ctx)
    assert not [c for c in fake.bitable_calls[calls:] if c[0] == "PUT" and c[1].endswith("/filter")]


def test_picked_filter_falls_back_without_formula_layout() -> None:
    """没有公式列的 Layout（不是候选表）不写公式；公式里的勾选框直接当条件（`=TRUE` 在飞书里不成立），表里没有的列不算。"""
    layout = views.Layout(front=(), known=frozenset())
    assert layout.pick_field is None and layout.picks == ()
    fields = [
        {"field_name": "选款结果", "field_id": "fldS"},
        {"field_name": "3店", "field_id": "fldA"},
        {"field_name": "选中", "field_id": "fldC"},
    ]
    formula = views.pick_formula(
        "tblX",
        fields,
        state_field="选款结果",
        picked_option="已选中",
        pending_option="待选",
        picks=("选中", "3店", "没有这一列"),
    )
    assert formula == (
        'IF(OR(bitable::$table[tblX].$field[fldS]="已选中",AND(bitable::$table[tblX].$field[fldS]="待选",'
        'OR(bitable::$table[tblX].$field[fldC],bitable::$table[tblX].$field[fldA]))),"是","")'
    )
    assert views.pick_formula(
        "tblX",
        fields,
        state_field="选款结果",
        picked_option="已选中",
        pending_option="待选",
        picks=(),
    ) == ('IF(bitable::$table[tblX].$field[fldS]="已选中","是","")')


def test_formula_column_is_not_logged_as_human_edit(home, fake, seed_image) -> None:
    """巡检回读整张候选表时，公式列「算已选」跟着勾变了也不算人改的格子（cells.observe 不看这一列）。"""
    set_config(home, "table.views", True)
    # 3店没开全自动：待选里勾了 3店就一直是待选、勾着（等「选款完成」），公式列是「是」
    ctx = _auto_candidates(home, fake, seed_image, stores_on=("s4",), grace=5)
    table_id = _table(ctx)
    asset_id = _pending_asset(ctx)
    record = _record(ctx, asset_id)
    fake.bitable_records[record][COL3] = True
    fake.bitable_modifiers[record] = "ou_picker"

    def poll() -> None:
        with ctx.db.tx() as conn:
            ctx.db.del_meta(conn, candidate_stores.TICKS_META)
        candidate_stores.poll(ctx)

    poll()
    assert fake.cell_value(table_id, record, candidates.PICK_FIELD) == views.PICK_YES
    # 人取消了 3店：公式列跟着变回空
    fake.bitable_records[record][COL3] = False
    poll()
    logged = {r["field"] for r in ctx.db.q("SELECT field FROM table_cell_log WHERE table_id = ?", (table_id,))}
    assert COL3 in logged
    assert candidates.PICK_FIELD not in logged
