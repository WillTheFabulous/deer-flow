"""候选表「2D 标签」（label2d.py，2026-11-10 用户定）：选款时和店铺一起勾，选中那一刻读出；勾了的款套图交 mooya 的
2D 预设、没勾的照旧；只勾它不算选中；按钮行上勾它算点了按钮；老表补列；已经交出去的那一套不跟着改。
2026-11-11 用户定：「N店已选」的卡片也放（视图版本 12，排在这家店的勾后面）；重摆视图时没归档的、新建的表先摆。"""

from __future__ import annotations

import json

import pytest

from conftest import reopen, set_config
from podflow import (
    candidate_stores,
    candidates,
    cli,
    doctor,
    feishu_table,
    label2d,
    maintenance,
    scenes,
    store,
    stores,
    week_migration,
)
from podflow.worker import Worker
from test_auto_listing import _auto_home, _pending_asset, _tick
from test_candidate_control import _action_id, _finish_set, _ready, _runs
from test_candidates import _candidate_table, _open_items, _record
from test_pipeline import bootstrap
from test_candidate_views import _views
from test_store_boards import _renames, _store_filter
from test_temu import COL3, COL4, spawned  # noqa: F401 - spawned 是夹具

pytestmark = pytest.mark.usefixtures("spawned")

PLAIN = "pod_blanket"
WITH_2D = "pod_blanket_2d"


def _ready2d(home, fake, seed_image, *, grace: float = 0, views: bool = False):
    """3店全自动、开着店铺列的候选表（views 时建默认视图）。"""
    _auto_home(home, fake, grace=grace)
    if views:
        set_config(home, "table.views", True)
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    candidates.sync(ctx)
    return ctx


def _preset(ctx, asset_id: str) -> str:
    return scenes.latest_sets(ctx, [asset_id])[asset_id]["preset"]


def _submitted(fake, asset_id: str) -> dict:
    """假 mooya 收到的这一款的 meta（label 里带素材号）。"""
    return next(
        j["meta"]
        for j in fake.mooya_jobs.values()
        if asset_id in (j["meta"].get("label") or "")
    )


def _option(ctx, asset_id: str) -> dict | None:
    row = ctx.db.q1("SELECT * FROM selection_options WHERE asset_id = ?", (asset_id,))
    return dict(row) if row else None


def test_new_table_puts_2d_right_after_the_store_columns(
    home, fake, seed_image
) -> None:
    ctx = _ready2d(home, fake, seed_image, views=True)
    table_id, table = _candidate_table(fake)
    names = [f["field_name"] for f in table["fields"]]
    cols = list(candidate_stores.column_map(ctx))
    # 建表时跟在店铺列和「货号」后面（接口改不了列序），默认视图里摆到店铺列紧后面
    assert names.index(label2d.FIELD) == names.index(candidate_stores.CODE_FIELD) + 1
    spec = next(f for f in table["fields"] if f["field_name"] == label2d.FIELD)
    assert spec["type"] == 7 and "2D flat printing" in spec["description"]["text"]
    assert label2d.columns(ctx, table_id) == (label2d.FIELD,)
    assert fake.visible_names(table_id, "全部")[2 : 4 + len(cols)] == [
        *cols,
        label2d.FIELD,
        candidate_stores.CODE_FIELD,
    ]
    for board in ("待选", "已选中", "全部画册"):
        cards = fake.visible_names(table_id, board)
        assert cards[cards.index(cols[-1]) + 1] == label2d.FIELD, board
    # 「N店已选」是这家店的勾，后面跟「2D 标签」；「算已选」只看店铺勾
    for col in cols:
        assert fake.visible_names(table_id, f"{col[:2]}已选") == ["素材", col, label2d.FIELD]
    assert label2d.FIELD not in candidates._layout_for(ctx, table_id).picks


def test_v11_store_boards_get_the_2d_card(home, fake, seed_image) -> None:
    """视图版本 11 的表（11-11 线上那样）：「N店已选」的卡片只有主键和这家店的勾。同步一次每家店的画册都补上「2D 标签」、
    记成版本 12，只写这几个画册的卡片：不改名、不建删视图，人手改过的「已选中」「N店已选」「待选」筛选也不改回
    （2026-11-11 用户定）；再同步一次视图一处都不写。"""
    ctx = _ready2d(home, fake, seed_image, views=True)
    table_id, table = _candidate_table(fake)
    cols = list(candidate_stores.column_map(ctx))
    two_d = f"fld{[f['field_name'] for f in table['fields']].index(label2d.FIELD)}"
    boards = [v for v in fake.bitable_views[table_id] if v["view_name"].endswith("店已选")]
    assert sorted(v["view_name"] for v in boards) == sorted(f"{c[:2]}已选" for c in cols)
    for view in boards:
        view["visible"] = [f for f in view["visible"] if f != two_d]
    named = _views(fake, table_id)
    named["已选中"]["filter_v3"] = {"logic": "or", "conditions": [[c, "==", True] for c in cols]}
    boards[0]["filter_v3"] = {"logic": "and", "conditions": [[cols[0], "==", True]]}
    pending = json.loads(json.dumps(named["待选"].get("property") or {}))
    meta = candidates._views_meta(ctx)
    meta["versions"][table_id] = 11
    candidates._save_views_meta(ctx, meta)
    ids = {name: v["view_id"] for name, v in named.items()}
    filters = {name: v.get("filter_v3") for name, v in named.items()}
    renames, calls = _renames(fake), len(fake.bitable_calls)
    assert [p["table_id"] for p in candidates._views_pending(ctx)] == [table_id]
    assert candidates.sync(ctx)["views"] == 1
    for col in cols:
        assert fake.visible_names(table_id, f"{col[:2]}已选") == ["素材", col, label2d.FIELD]
    after = _views(fake, table_id)
    assert {name: v["view_id"] for name, v in after.items()} == ids
    assert {name: v.get("filter_v3") for name, v in after.items()} == filters
    assert (after["待选"].get("property") or {}) == pending
    assert _renames(fake) == renames
    written = [c for c in fake.bitable_calls[calls:] if c[0] != "GET" and "/views" in c[1]]
    assert written and all(c[1].endswith("/visible_fields") for c in written)
    assert len(written) == len(cols)
    assert candidates._views_meta(ctx)["versions"][table_id] == candidates.VIEWS_VERSION == 12
    assert candidates._views_pending(ctx) == []
    # 再同步：都对了，视图一处都不写
    meta = candidates._views_meta(ctx)
    meta["versions"][table_id] = 11
    candidates._save_views_meta(ctx, meta)
    calls = len(fake.bitable_calls)
    candidates.sync(ctx)
    assert not [c for c in fake.bitable_calls[calls:] if c[0] != "GET" and "/views" in c[1]]


def test_new_store_board_on_a_current_table_gets_its_filter(home, fake, seed_image) -> None:
    """版本 12 的表后来少了一家店的画册（新加的店同理）：补建的画册照样写筛选、卡片带「2D 标签」，
    别的画册人手改过的筛选不动。"""
    ctx = _ready2d(home, fake, seed_image, views=True)
    table_id, _ = _candidate_table(fake)
    cols = list(candidate_stores.column_map(ctx))
    named = _views(fake, table_id)
    named["已选中"]["filter_v3"] = {"logic": "or", "conditions": [[c, "==", True] for c in cols]}
    gone = f"{cols[-1][:2]}已选"
    fake.bitable_views[table_id] = [v for v in fake.bitable_views[table_id] if v["view_name"] != gone]
    meta = candidates._views_meta(ctx)
    meta["done"][table_id] = {
        k: v for k, v in meta["done"][table_id].items() if v != named[gone]["view_id"]
    }
    candidates._save_views_meta(ctx, meta)
    stores_meta = candidate_stores._meta(ctx)
    stores_meta["layout"][table_id] = cols[:-1]
    candidate_stores._save_meta(ctx, stores_meta)
    assert candidates._views_current(candidates._views_meta(ctx), table_id)
    assert [p["table_id"] for p in candidates._views_pending(ctx)] == [table_id]
    assert candidates.sync(ctx)["views"] == 1
    assert _views(fake, table_id)[gone]["filter_v3"] == _store_filter(cols[-1])
    assert fake.visible_names(table_id, gone) == ["素材", cols[-1], label2d.FIELD]
    assert _views(fake, table_id)["已选中"]["filter_v3"]["logic"] == "or"


def test_views_pending_puts_open_and_new_tables_first(home, fake, seed_image) -> None:
    """升视图版本时一张表约 15 秒：没归档的在前、新建的在前，归档的表排在最后（各自也是新建的在前）。"""
    ctx = _ready2d(home, fake, seed_image, views=True)
    s01 = candidates.table_info(ctx, "S01")["table_id"]
    created = {
        "S01": "2026-11-11T08:00:00+00:00",
        "S02": "2026-11-01T08:00:00+00:00",
        "S03": "2026-11-09T08:00:00+00:00",
        "S04": "2026-11-10T08:00:00+00:00",
        "S05": "2026-10-20T08:00:00+00:00",
    }
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE candidate_tables SET created_at = ? WHERE seed_id = 'S01'",
            (created["S01"],),
        )
        for seed_id in ("S02", "S03", "S04", "S05"):
            at = created[seed_id]
            conn.execute(
                "INSERT INTO seeds(seed_id, sha256, original_path, status, created_at, updated_at)"
                " VALUES(?, ?, ?, 'new', ?, ?)",
                (seed_id, seed_id * 16, f"seeds/{seed_id}/original.png", at, at),
            )
            conn.execute(
                "INSERT INTO candidate_tables(seed_id, table_id, url, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?)",
                (seed_id, f"tbl{seed_id}", f"https://x/{seed_id}", at, at),
            )
        for seed_id in ("S04", "S05"):
            conn.execute(
                "INSERT INTO seed_shelf(seed_id, state, created_at, updated_at)"
                " VALUES(?, 'archived', ?, ?)",
                (seed_id, created[seed_id], created[seed_id]),
            )
    for seed_id in ("S02", "S03", "S04", "S05"):
        candidates._fields_done(ctx, f"tbl{seed_id}")
    meta = candidates._views_meta(ctx)
    meta["versions"][s01] = 11
    candidates._save_views_meta(ctx, meta)
    assert [p["seed_id"] for p in candidates._views_pending(ctx)] == [
        "S01",
        "S03",
        "S02",
        "S04",
        "S05",
    ]


def test_tick_store_with_2d_sends_the_2d_preset(home, fake, seed_image) -> None:
    ctx = _ready2d(home, fake, seed_image)
    items = _open_items(ctx)
    with_2d, plain = items[0]["subject_id"], items[1]["subject_id"]
    _tick(ctx, fake, _record(ctx, with_2d), COL3, label2d.FIELD)
    _tick(ctx, fake, _record(ctx, plain), COL3)
    # 勾店铺当场定为选中：同一行的 2D 一起读出、记下，入队时按它选预设
    assert label2d.wanted(ctx, [with_2d, plain]) == {with_2d}
    option = _option(ctx, with_2d)
    assert (option["label_2d"], option["decided_by"], option["source"]) == (
        1,
        "feishu:ou_picker",
        "table",
    )
    assert _option(ctx, plain)["label_2d"] == 0
    assert (_preset(ctx, with_2d), _preset(ctx, plain)) == (WITH_2D, PLAIN)
    queued = ctx.db.q1(
        "SELECT payload_json FROM trace_events WHERE asset_id = ? AND stage = 'scenes' AND to_state = 'queued'",
        (with_2d,),
    )
    assert json.loads(queued["payload_json"])["label_2d"] is True
    scenes.sync(ctx)
    assert (_submitted(fake, with_2d)["preset"], _submitted(fake, plain)["preset"]) == (
        WITH_2D,
        PLAIN,
    )
    status = scenes.status(ctx)
    assert status["preset_2d"] == WITH_2D
    assert {s["asset_id"]: s["label_2d"] for s in status["sets"]} == {
        with_2d: True,
        plain: False,
    }


def test_purge_drops_the_2d_choice_with_the_image(home, fake, seed_image) -> None:
    ctx = _ready(home, seed_image)
    label2d.decide(
        ctx, {_open_items(ctx)[0]["subject_id"]: True}, by="ops", source="cli"
    )
    # 清理旧数据：记录跟着图一起删，不挡外键
    maintenance.purge_old(ctx, seeds=["S01"], by="tester")
    assert ctx.db.scalar("SELECT COUNT(*) FROM selection_options") == 0


def test_grace_window_reads_2d_when_it_is_due(home, fake, seed_image) -> None:
    ctx = _ready2d(home, fake, seed_image, grace=2)
    items = _open_items(ctx)
    late, dropped = items[0]["subject_id"], items[1]["subject_id"]
    _tick(ctx, fake, _record(ctx, late), COL3)
    _tick(ctx, fake, _record(ctx, dropped), COL3, label2d.FIELD)
    assert (
        label2d.wanted(ctx, [late, dropped]) == set()
        and scenes.latest_sets(ctx, [late, dropped]) == {}
    )
    # 犹豫期里补勾了一款的 2D、取消了另一款的：到点回读，以那一刻为准
    fake.bitable_records[_record(ctx, late)][label2d.FIELD] = True
    fake.bitable_records[_record(ctx, dropped)][label2d.FIELD] = False
    with ctx.db.tx() as conn:
        conn.execute("UPDATE store_tick_pending SET due_at = '2000-01-01T00:00:00Z'")
    out = candidate_stores.process_pending(ctx)
    assert sorted(out["selected"]) == sorted([late, dropped])
    assert (_preset(ctx, late), _preset(ctx, dropped)) == (WITH_2D, PLAIN)


def test_accept_reads_2d_of_the_ticked_rows(home, fake, seed_image) -> None:
    ctx = _ready2d(home, fake, seed_image, grace=5)
    items = _open_items(ctx)
    a, b = items[0]["subject_id"], items[1]["subject_id"]
    for asset_id in (a, b):
        fake.bitable_records[_record(ctx, asset_id)][candidates.CHECK_FIELD] = True
    fake.bitable_records[_record(ctx, a)][label2d.FIELD] = True
    out = candidates.accept(ctx, "S01", by="feishu:ou_x", source="table")
    assert {a, b} <= set(out["approved"])
    assert (_preset(ctx, a), _preset(ctx, b)) == (WITH_2D, PLAIN)
    assert _option(ctx, a)["source"] == "accept"
    event = ctx.db.q1(
        "SELECT payload_json FROM events WHERE event = 'selection_accepted' ORDER BY event_id DESC"
    )
    assert json.loads(event["payload_json"])["label_2d"]["saved"] >= 2


def test_2d_alone_selects_nothing(home, fake, seed_image) -> None:
    ctx = _ready2d(home, fake, seed_image)
    asset_id = _pending_asset(ctx)
    out = _tick(ctx, fake, _record(ctx, asset_id), label2d.FIELD)
    assert out.get("ignored")
    assert (
        ctx.db.scalar(
            "SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)
        )
        != "approved"
    )
    assert (
        stores.rows(ctx, asset_ids=[asset_id]) == []
        and scenes.latest_sets(ctx, [asset_id]) == {}
    )
    assert label2d.wanted(
        ctx, [asset_id]
    ) == set() and not candidate_stores.has_pending(ctx)


def test_2d_on_the_button_row_counts_as_a_click(
    home,
    fake,
    seed_image,
    spawned,  # noqa: F811
) -> None:
    ctx = _ready(home, seed_image)
    record_id = _action_id(ctx, "accept")
    fake.bitable_records[record_id][label2d.FIELD] = True
    fake.bitable_modifiers[record_id] = "ou_owner"
    out = candidates.control_event(
        ctx,
        file_token=feishu_table.base(ctx)["app_token"],
        table_id=candidates.table_info(ctx, "S01")["table_id"],
        record_ids=[record_id],
        by="feishu:ou_evt",
    )
    # 按钮行说的是「勾任意一个勾选框」：2D 也算，处理完和别的勾一起取消
    assert out["started"].startswith("BG") and len(_runs(spawned, "accept")) == 1
    assert not fake.bitable_records[record_id].get(label2d.FIELD)


def test_choice_sticks_to_the_set_and_cli_can_change_the_next_one(
    home, fake, seed_image, capsys
) -> None:
    ctx = _ready2d(home, fake, seed_image)
    asset_id = _pending_asset(ctx)
    record_id = _record(ctx, asset_id)
    _tick(ctx, fake, record_id, COL3, label2d.FIELD)
    assert _preset(ctx, asset_id) == WITH_2D
    # 交出去以后取消 2D、再勾一家店：记下的选择不改（这一套以选中那一刻为准）
    fake.bitable_records[record_id][label2d.FIELD] = False
    before = _option(ctx, asset_id)
    out = _tick(ctx, fake, record_id, COL4)
    assert out["stores"]["label_2d"]["saved"] == 0
    assert (
        label2d.wanted(ctx, [asset_id]) == {asset_id}
        and _option(ctx, asset_id) == before
    )
    # 强制重出（自愈、手动「出套图」同一个入口）沿用记下的 2D
    _finish_set(ctx, asset_id)
    scenes.enqueue(ctx, by="system:heal", asset_ids=[asset_id], force=True)
    assert _preset(ctx, asset_id) == WITH_2D
    # 手动改：--label-2d 只配 --asset，改的是之后那一套
    _finish_set(ctx, asset_id)
    assert (
        cli.main(
            ["scenes", "start", "--seed", "S01", "--label-2d", "off", "--by", "ops"]
        )
        != 0
    )
    capsys.readouterr()
    assert (
        cli.main(
            [
                "scenes",
                "start",
                "--asset",
                asset_id,
                "--force",
                "--label-2d",
                "off",
                "--by",
                "ops",
            ]
        )
        == 0
    )
    shown = json.loads(capsys.readouterr().out)
    assert [q["asset_id"] for q in shown["queued"]] == [asset_id] and shown["queued"][
        0
    ]["label_2d"] is False
    assert _preset(ctx, asset_id) == PLAIN and _option(ctx, asset_id)["source"] == "cli"


def test_old_tables_get_the_2d_column_at_the_end(home, fake, seed_image) -> None:
    ctx = _ready2d(home, fake, seed_image)
    table_id, table = _candidate_table(fake)
    # 装成版本 5 的表：没有「2D 标签」。这时读写都不带这一列（带了整行写不进去）
    table["fields"] = [f for f in table["fields"] if f["field_name"] != label2d.FIELD]
    meta = candidates._fields_meta(ctx)
    meta["versions"][table_id] = 5
    candidates._save_fields_meta(ctx, meta)
    assert label2d.columns(ctx, table_id) == ()
    assert label2d.FIELD not in candidate_stores.cleared(
        ctx, table_id, candidates.CHECK_FIELD
    )
    out = candidates.sync(ctx)
    assert out["fields"] == 1
    assert (
        table["fields"][-1]["field_name"] == label2d.FIELD
        and table["fields"][-1]["type"] == 7
    )
    assert label2d.columns(ctx, table_id) == (label2d.FIELD,)
    assert label2d.FIELD in candidate_stores.cleared(
        ctx, table_id, candidates.CHECK_FIELD
    )


def test_doctor_checks_the_2d_preset(home, fake, seed_image) -> None:
    ctx = _ready2d(home, fake, seed_image)
    name = "mooya 有「2D 标签」套图预设（mooya.preset_2d）"
    assert next(c for c in doctor.run(ctx)["checks"] if c["check"] == name)["ok"]
    fake.mooya_presets = [PLAIN]
    assert not next(
        c for c in doctor.run(reopen(home))["checks"] if c["check"] == name
    )["ok"]


def test_week_migration_carries_the_2d_tick() -> None:
    assert label2d.FIELD in week_migration.CANDIDATE_HUMAN
