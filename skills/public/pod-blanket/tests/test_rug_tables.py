"""候选表上的地毯这一层（rug_tables，2026-12-18 建，2026-12-22 改成一张表，feature-plans/pod-rug）：要地毯的任务只有一张
候选表，同一行上毛毯店、地毯店两组勾，毛毯一套视图、地毯一套视图，各自勾店、各自「选款完成」；地毯结论在 rug_items，毛毯的
reviews / assets.human_decision 不动。扩图、地毯素材（rug_canvas）是另一路做的：这里把 rug_canvas.queue / cancel 换成照契约
改 rug_items 的假函数，只看候选表这边交出去的东西。用例编号见 feature-plans/pod-rug/test-cases.md。"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from conftest import reopen, set_config
from podflow import (
    books,
    candidate_stores,
    candidates,
    feishu,
    feishu_table,
    label2d,
    review,
    rug,
    rug_canvas,
    rug_tables,
    scenes,
    shelf,
    store,
    stores,
    table_links,
    table_registry,
    tasks,
    ui,
    views,
)
from podflow.stages.seed import set_seed_name
from podflow.util import iso, now_iso, utcnow
from podflow.worker import Worker
from test_auto_listing import _auto_home
from test_candidate_views import _views
from test_pipeline import bootstrap
from test_temu import BRAND_ID, COL3, COL4, STORES, spawned  # noqa: F401 - spawned 是夹具
from test_weekly_books import _template_with_fit

pytestmark = pytest.mark.usefixtures("spawned")

SPACE = "spcW"
# 10-27 周二 11:00（Asia/Shanghai）：W44（10.26–11.01）
TUESDAY = "2026-10-27T03:00:00+00:00"
# 地毯店和毛毯 3店同一个 label：两套「3店已选」「3店地毯已选」互相带上另一品类已选的款
RUG_STORE = {
    "key": "s3rug",
    "category": "rug",
    "label": "3店",
    "name": "地毯",
    "prefix": "DTA",
    "shop_id": "v2_shop3",
    "template_detail_id": "3526944751",
}
RUG_COL = "3店 地毯"
RUG_BOARD = "3店地毯已选"
BY = "feishu:ou_picker"


def _home(home, fake, *, grace: float = 5, rug_on: bool = True, since: str = "2026-10-01T00:00:00+00:00") -> None:
    """全自动（3店 / 4店）、每周选款表、默认视图；店铺配置再加一家地毯店。"""
    _auto_home(home, fake, grace=grace, stores_on=("s3", "s4"))
    set_config(
        home,
        "temu.stores",
        [*({**s, "brand": "MIANDUDU", "brand_id": BRAND_ID} for s in STORES), RUG_STORE],
    )
    set_config(home, "table.wiki_space_id", SPACE)
    set_config(home, "table.views", True)
    set_config(home, "table.weekly", True)
    set_config(home, "rug.enabled", rug_on)
    set_config(home, "rug.since", since)


def _fake_canvas(monkeypatch) -> list[tuple]:
    """rug_canvas.queue / cancel 照接口契约只改 rug_items（扩图、地毯素材另有测试）：记下每次调用。"""
    calls: list[tuple] = []

    def queue(ctx, source_id, *, keys, by, at=None, note=None):
        calls.append(("queue", source_id, list(keys), by, at))
        now = now_iso()
        seed_id = stores._seed_of(ctx, source_id)
        item = rug.item(ctx, source_id) or {}
        merged = sorted(set(rug.picked_keys(item)) | set(keys))
        with ctx.db.tx() as conn:
            if not item:
                conn.execute(
                    "INSERT INTO rug_items(asset_id, seed_id, created_at, updated_at) VALUES(?, ?, ?, ?)",
                    (source_id, seed_id, now, now),
                )
            conn.execute(
                "UPDATE rug_items SET decision = 'approved', decided_by = ?, decided_at = ?, note = ?,"
                " stores_json = ?, picked_by = COALESCE(picked_by, ?), picked_at = COALESCE(picked_at, ?),"
                " canvas_state = COALESCE(canvas_state, 'queued'), updated_at = ? WHERE asset_id = ?",
                (by, now, note, json.dumps(merged), by, at or now, now, source_id),
            )
        return {"source_id": source_id, "rug_asset_id": item.get("rug_asset_id"), "queued": True, "applied": None}

    def cancel(ctx, source_id, *, by, reason):
        calls.append(("cancel", source_id, by, reason))
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE rug_items SET decision = 'rejected', decided_by = ?, decided_at = ?, note = ?,"
                " canvas_state = CASE WHEN rug_asset_id IS NULL THEN 'cancelled' ELSE canvas_state END"
                " WHERE asset_id = ?",
                (by, now_iso(), reason, source_id),
            )
        return {"source_id": source_id, "decision": "rejected"}

    monkeypatch.setattr(rug_canvas, "queue", queue)
    monkeypatch.setattr(rug_canvas, "cancel", cancel)
    return calls


def _setup(home, fake, seed_image, monkeypatch, **kwargs):
    """出一批图，任务上传时间拨到 10-27（周表格 W44）；模板表格先建好、人在画册里设了封面效果；同步出候选表（带地毯列）。"""
    _home(home, fake, **kwargs)
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seeds SET created_at = ?", (TUESDAY,))
    set_seed_name(ctx, "S01", "森林伙伴")
    calls = _fake_canvas(monkeypatch)
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    return ctx, calls


def _rug_table(ctx) -> str:
    """地毯这一层在哪张表上（合表后就是候选表）。"""
    return rug_tables.table_of(ctx, "S01")["table_id"]


def _blanket_table(ctx) -> str:
    return candidates.table_info(ctx, "S01")["table_id"]


def _pending_assets(ctx) -> list[str]:
    return [i["subject_id"] for i in review.list_reviews(ctx, types=["asset_selection"])]


def _rug_record(ctx, asset_id: str) -> str:
    """地毯这边记的这一款的行（合表后就是候选表上同一行）。"""
    return ctx.db.scalar("SELECT record_id FROM rug_rows WHERE asset_id = ?", (asset_id,))


def _blanket_record(ctx, asset_id: str) -> str:
    return ctx.db.scalar("SELECT record_id FROM candidate_rows WHERE asset_id = ?", (asset_id,))


def _event(ctx, table_id: str, record_id: str, by: str = BY) -> dict:
    """网关转来的记录变更事件（file_token 是这张表所在的那本表格）。"""
    return candidates.control_event(
        ctx,
        file_token=table_registry.lookup(table_id),
        table_id=table_id,
        record_ids=[record_id],
        by=by,
    )


def _tick(ctx, fake, record_id: str, *columns: str, on: bool = True, by: str = "ou_picker") -> dict:
    """人在候选表这一行勾了（或取消了）几列，网关转来记录变更事件。"""
    for column in columns:
        fake.bitable_records[record_id][column] = on
    fake.bitable_modifiers[record_id] = by
    return _event(ctx, _blanket_table(ctx), record_id, by=f"feishu:{by}")


def _due(ctx) -> None:
    """犹豫期到点（毛毯、地毯两张犹豫期表）。"""
    past = iso(utcnow() - dt.timedelta(seconds=1))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE store_tick_pending SET due_at = ?", (past,))
        conn.execute("UPDATE rug_tick_pending SET due_at = ?", (past,))


def _blanket_untouched(ctx, assets: list[str]) -> None:
    """毛毯结论没动：选款待审还开着、原图还是待审（human_decision pending）。"""
    for asset_id in assets:
        assert ctx.db.scalar(
            "SELECT status FROM reviews WHERE subject_type = 'asset_selection' AND subject_id = ?", (asset_id,)
        ) == "open"
        assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)) == "pending"


def _make_rug(ctx, source_id: str, states: dict[str, str], *, rug_id: str = "IMG99001") -> str:
    """装作扩图出完了：建地毯素材 R（status rug、slot rug@原图、选中），记上它的地毯店。"""
    row = dict(ctx.db.q1("SELECT * FROM assets WHERE asset_id = ?", (source_id,)))
    row.update(
        asset_id=rug_id,
        slot_id=f"{rug.SLOT_PREFIX}{source_id}",
        status=rug.RUG_STATUS,
        human_decision="approved",
        sha256=f"rug-{source_id}",
        parent_asset_id=None,
    )
    seed_id = stores._seed_of(ctx, source_id)
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            f"INSERT INTO assets({', '.join(row)}) VALUES({', '.join('?' for _ in row)})", tuple(row.values())
        )
        for n, (key, state) in enumerate(states.items(), 1):
            conn.execute(
                "INSERT INTO store_listings(asset_id, store_key, seed_id, state, chosen_by, chosen_at, source, code,"
                " created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, 'table', ?, ?, ?)",
                (rug_id, key, seed_id, state, BY, now, f"DTA{rug_id[-3:]}{n}", now, now),
            )
        conn.execute(
            "UPDATE rug_items SET rug_asset_id = ?, canvas_state = 'done' WHERE asset_id = ?", (rug_id, source_id)
        )
    return rug_id


def _names(fake, table_id: str) -> list[str]:
    return [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]


def _records(fake, table_id: str) -> list[str]:
    return [r for r, t in fake.bitable_record_tables.items() if t == table_id and r in fake.bitable_records]


def _accept_record(ctx, kind: str = rug_tables.KIND_ACCEPT) -> str:
    return ctx.db.scalar(
        "SELECT record_id FROM candidate_actions WHERE table_id = ? AND kind = ?", (_blanket_table(ctx), kind)
    )


# ---------------------------------------------------------------- 加地毯列


def test_new_task_gets_rug_columns_and_views_on_its_candidate_table(home, fake, seed_image, monkeypatch) -> None:
    """C1 / C3 / C4 / C5 / C6 / C7：开关打开以后上传的任务只有一张候选表，加好地毯的列、地毯那套画册和「▶ 地毯选款完成」。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    row = rug_tables.table_of(ctx, "S01")
    blanket_id = _blanket_table(ctx)
    # 合表：地毯这一层就在候选表上，不另建表；周表格里也不再补「地毯候选表模板」
    assert row["wanted_by"] == "system:rug" and row["table_id"] == blanket_id
    book = books.book(ctx, "2026-W44")
    assert "rug" not in (book.get("templates") or {})
    app = book["app_token"]
    assert not [t for t in fake.bitable_tables.values() if "地毯候选" in str(t.get("name"))]
    assert books.template(ctx)["tables"]["candidate"]["rug_mirror"] == rug_tables.MIRROR_VERSION
    # 列：毛毯店的列照旧，再有地毯店的列、地毯结果、地毯货号、两个标签、两套店铺键和地毯算已选
    names = set(_names(fake, blanket_id))
    assert {COL3, COL4, RUG_COL, rug_tables.STATE_FIELD, rug_tables.CODE_FIELD, rug_tables.MIRROR_FIELD} <= names
    assert {rug_tables.BLANKET_MIRROR_FIELD, rug_tables.KEY_FIELD, rug_tables.RUG_KEY_FIELD, rug_tables.PICK_FIELD} <= names
    # 公式写的是这张表自己（从模板复制来的改过了）
    for name in (candidates.PICK_FIELD, rug_tables.KEY_FIELD, rug_tables.PICK_FIELD, rug_tables.RUG_KEY_FIELD):
        formula = next(f for f in fake.bitable_tables[blanket_id]["fields"] if f["field_name"] == name)
        assert f"$table[{blanket_id}]" in formula["property"]["formula_expression"]
    # 视图：毛毯那套照旧（地毯的列藏着），再有「地毯待选」「地毯已选中」「3店地毯已选」
    named = _views(fake, blanket_id)
    assert {"全部", "全部画册", "已选中", "待选", "3店已选", "4店已选", "地毯待选", "地毯已选中", RUG_BOARD} <= set(named)
    grid = fake.visible_names(blanket_id, "全部")
    assert COL3 in grid and not {RUG_COL, rug_tables.STATE_FIELD, rug_tables.CODE_FIELD, rug_tables.MIRROR_FIELD} & set(grid)
    assert RUG_COL not in fake.visible_names(blanket_id, "待选")
    assert named["3店已选"]["filter_v3"]["conditions"] == [[rug_tables.KEY_FIELD, "intersects", "3店"]]
    assert named[RUG_BOARD]["filter_v3"]["conditions"] == [[rug_tables.RUG_KEY_FIELD, "intersects", "3店"]]
    assert fake.visible_names(blanket_id, RUG_BOARD) == ["素材", RUG_COL, rug_tables.MIRROR_FIELD]
    assert fake.visible_names(blanket_id, "地毯已选中")[:3] == ["素材", RUG_COL, rug_tables.CODE_FIELD]
    assert candidates.CHECK_FIELD not in fake.visible_names(blanket_id, "地毯待选")
    ids = rug_tables.view_ids(ctx, blanket_id)
    assert ids["pending"] == named["地毯待选"]["view_id"] and ids["store:" + RUG_COL] == named[RUG_BOARD]["view_id"]
    # 行：候选表上有图的候选行就是地毯的行，「地毯结果」都是待选，进「地毯待选」
    blanket_rows = {
        r["asset_id"]: r["record_id"]
        for r in ctx.db.q("SELECT asset_id, record_id FROM candidate_rows WHERE record_id IS NOT NULL")
    }
    rug_rows = {r["asset_id"]: r["record_id"] for r in ctx.db.q("SELECT asset_id, record_id FROM rug_rows")}
    assert rug_rows == blanket_rows and len(rug_rows) >= 2
    for record_id in rug_rows.values():
        assert fake.bitable_records[record_id][rug_tables.STATE_FIELD] == candidates.STATE_PENDING
    assert set(fake.view_records(blanket_id, "地毯待选")) == set(rug_rows.values())
    # 表顶两行：「▶ 毛毯选款完成」（原来的按钮行）和紧跟着的「▶ 地毯选款完成」
    blanket_accept = fake.bitable_records[_accept_record(ctx, candidates.KIND_ACCEPT)]
    rug_accept = fake.bitable_records[_accept_record(ctx)]
    assert blanket_accept["素材"].startswith("▶ 毛毯选款完成")
    assert rug_accept["素材"].startswith("▶ 地毯选款完成") and "任意一个勾选框" in rug_accept["素材"]
    assert blanket_accept[candidates.ORDER_FIELD] < rug_accept[candidates.ORDER_FIELD] < candidates.ORDER_ORIGINAL
    assert not ctx.db.scalar("SELECT COUNT(*) FROM candidate_actions WHERE kind = ?", (rug_tables.KIND_ORIGINAL,))
    # 表名：一张表，没有「毛毯候选」「地毯候选」后缀
    name = candidates.seed_name(ctx, "S01")
    assert fake.bitable_tables[blanket_id]["name"] == f"【已出完】S01 {name} 候选"
    # 毛毯这边一切照旧
    _blanket_untouched(ctx, list(rug_rows))
    assert calls == []
    assert not rug_tables.has_work(ctx)
    # 工作台的「选款表」：地毯那条是同一张表的「地毯待选」
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_uploaders(seed_id, open_id, source, created_at, updated_at) VALUES('S01', ?, 'chat', ?, ?)",
            ("ou_uploader", TUESDAY, TUESDAY),
        )
    monkeypatch.setattr(table_links, "now_iso", lambda: "2026-10-27T05:00:00+00:00")
    link = table_links.selection(ctx, "feishu:ou_uploader")
    assert link["url"] == candidates.table_link(ctx, "S01") and link["rug_url"] == rug_tables.table_link(ctx, "S01")
    assert f"table={blanket_id}" in link["rug_url"] and f"view={ids['pending']}" in link["rug_url"]
    assert ui.dashboard(ctx, viewer="feishu:ou_uploader")["rug_table_url"] == link["rug_url"]
    assert app == table_registry.lookup(blanket_id)


def test_task_with_only_reserved_rows_gets_rug_columns_in_the_same_sync(home, fake, seed_image, monkeypatch) -> None:
    """C2：方向确认了、还没出图的新任务：候选表在预留行那一步才建（_sync_slot_rows 排在地毯那一步后面），地毯列要在同一次
    同步里跟着加，不等下一轮（2026-12-21 线上一轮要跑 50–80 分钟）。"""
    _home(home, fake)
    # 线上没写这一项、缺省开着；测试的配置缺省关着，所以别的用例走的都是「有图才建表」那条路
    set_config(home, "table.reserve_rows", True)
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seeds SET created_at = ?", (TUESDAY,))
    set_seed_name(ctx, "S01", "森林伙伴")
    _fake_canvas(monkeypatch)
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    out = candidates.sync(ctx)
    assert not ctx.db.scalar("SELECT COUNT(*) FROM candidate_rows WHERE record_id IS NOT NULL")
    assert ctx.db.scalar("SELECT COUNT(*) FROM candidate_slots WHERE record_id IS NOT NULL")
    blanket_id = _blanket_table(ctx)
    assert rug_tables.table_of(ctx, "S01")["table_id"] == blanket_id
    assert out["rug"]["overlays"] == 1
    assert RUG_COL in _names(fake, blanket_id) and "地毯待选" in _views(fake, blanket_id)
    assert not rug_tables.has_work(ctx)


def test_old_task_gets_rug_columns_only_when_added(home, fake, seed_image, monkeypatch) -> None:
    """C8：开关打开以前的老任务没有地毯列，候选表一格都不改；点「加地毯列」后才加。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, rug_on=False)
    blanket_id = _blanket_table(ctx)
    before = json.dumps(
        {"table": fake.bitable_tables[blanket_id], "views": fake.bitable_views[blanket_id]}, sort_keys=True, ensure_ascii=False
    )
    sent = len(fake.requests)
    set_config(home, "rug.enabled", True)
    set_config(home, "rug.since", "2099-01-01T00:00:00+00:00")
    ctx = reopen(home)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    assert rug_tables.table_of(ctx, "S01") is None and not rug_tables.mirrored(ctx, blanket_id)
    after = json.dumps(
        {"table": fake.bitable_tables[blanket_id], "views": fake.bitable_views[blanket_id]}, sort_keys=True, ensure_ascii=False
    )
    assert after == before
    assert not [r for r in fake.requests[sent:] if blanket_id in r["path"]]
    item = ui.tasks_view(ctx)["items"][0]
    assert {"action": ui.ACTION_RUG_ADD, "label": "加地毯列", "style": "default", "seed": "S01"} in item["actions"]
    assert [link["label"] for link in item["links"] if "候选表" in link["label"]] == ["候选表"]
    out = rug_tables.add_table(ctx, "S01", by=BY)
    assert out["added"] is True and out["table_id"] is None and out["waiting"] is None
    candidates.sync(ctx)
    assert rug_tables.table_of(ctx, "S01")["table_id"] == blanket_id
    assert RUG_COL in _names(fake, blanket_id) and RUG_BOARD in _views(fake, blanket_id)
    for column in (COL3, COL4):
        board = _views(fake, blanket_id)[views.store_board_name(column)]
        assert board["filter_v3"]["conditions"] == [[rug_tables.KEY_FIELD, "intersects", views.store_label(column)]]
        assert fake.visible_names(blanket_id, board["view_name"]) == ["素材", column, label2d.FIELD, rug_tables.BLANKET_MIRROR_FIELD]
    assert rug_tables.add_table(ctx, "S01", by=BY)["added"] is False
    item = ui.tasks_view(ctx)["items"][0]
    assert [link["label"] for link in item["links"] if "候选表" in link["label"]] == ["候选表（毛毯）", "候选表（地毯）"]
    assert ui.ACTION_RUG_ADD not in {action["action"] for action in item["actions"]}
    assert any(line.startswith("地毯：待选 ") for line in item["lines"])
    assert not rug_tables.has_work(ctx)


# ---------------------------------------------------------------- 勾店与选款完成


def test_rug_tick_waits_out_the_grace_then_queues_rug_stores_only(home, fake, seed_image, monkeypatch) -> None:
    """T1 / T3 / T4 / T5 / W1 / W3：地毯店的勾记进 rug_tick_pending，到点交扩图；「选中」只算毛毯；两个标签写在同一行。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    kept, dropped, check_only = _pending_assets(ctx)[:3]
    rid, other, plain = _rug_record(ctx, kept), _rug_record(ctx, dropped), _rug_record(ctx, check_only)
    assert rid == _blanket_record(ctx, kept)
    out = _tick(ctx, fake, rid, RUG_COL)
    assert out["rug"]["stores"]["pending"] == [kept] and calls == []
    pending = dict(ctx.db.q1("SELECT * FROM rug_tick_pending WHERE record_id = ?", (rid,)))
    assert pending["table_id"] == _blanket_table(ctx) and json.loads(pending["keys_json"]) == ["s3rug"]
    assert not ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending")
    # 另一张勾了地毯店又在犹豫期里取消：到点不交；只勾「选中」的地毯不管
    _tick(ctx, fake, other, RUG_COL)
    _tick(ctx, fake, other, RUG_COL, on=False)
    assert "rug" not in _tick(ctx, fake, plain, candidates.CHECK_FIELD)
    _due(ctx)
    done = candidate_stores.process_pending(ctx)
    assert done["rug"]["selected"] == [kept] and done["rug"]["withdrawn"] == [dropped]
    assert calls == [("queue", kept, ["s3rug"], BY, pending["first_seen_at"])]
    assert ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending") == 0
    _blanket_untouched(ctx, [kept, dropped, check_only])
    assert stores.rows(ctx, asset_ids=[kept]) == []
    # 表格同步：「地毯结果」写已选中、地毯店的勾（rug_codes 记着），同一行的「地毯已选」写「3店」
    candidates.sync(ctx)
    blanket_id = _blanket_table(ctx)
    assert fake.bitable_records[rid][rug_tables.STATE_FIELD] == candidates.STATE_APPROVED
    assert fake.bitable_records[rid][candidates.STATE_FIELD] == candidates.STATE_PENDING
    assert json.loads(ctx.db.scalar("SELECT value FROM rug_codes WHERE asset_id = ?", (kept,))) == {
        RUG_COL: True,
        rug_tables.CODE_FIELD: "",
    }
    assert fake.bitable_records[rid][rug_tables.BLANKET_MIRROR_FIELD] == "3店"
    assert json.loads(
        ctx.db.scalar("SELECT value FROM category_mirrors WHERE table_id = ? AND record_id = ?", (blanket_id, rid))
    ) == {rug_tables.BLANKET_MIRROR_FIELD: "3店", rug_tables.MIRROR_FIELD: ""}
    # 毛毯「3店已选」带上地毯已选 3店的款，地毯「3店地毯已选」是这家地毯店勾着的
    assert fake.cell_value(blanket_id, rid, rug_tables.KEY_FIELD) == "3店"
    assert rid in fake.view_records(blanket_id, "3店已选")
    assert rid in fake.view_records(blanket_id, RUG_BOARD) and other not in fake.view_records(blanket_id, RUG_BOARD)
    assert rid in fake.view_records(blanket_id, "地毯已选中") and rid not in fake.view_records(blanket_id, "地毯待选")
    # 毛毯这边勾 3店、到点定了：那张图在「3店地毯已选」里（看毛毯店的勾），卡片上的「毛毯已选」由表格同步写上
    _tick(ctx, fake, other, COL3)
    _due(ctx)
    assert candidate_stores.process_pending(ctx)["selected"] == [dropped]
    candidates.sync(ctx)
    assert fake.bitable_records[other][rug_tables.MIRROR_FIELD] == "3店"
    assert other in fake.view_records(blanket_id, RUG_BOARD) and not fake.bitable_records[other].get(RUG_COL)
    assert not rug_tables.has_work(ctx)
    with feishu.Client(ctx) as api:
        info = feishu_table.base(ctx)
        board = _views(fake, blanket_id)[RUG_BOARD]["view_id"]
        assert views.set_filter(api, info, blanket_id, board, views.key_conditions(rug_tables.RUG_KEY_FIELD, RUG_COL)) is False


def test_one_row_keeps_blanket_and_rug_ticks_apart(home, fake, seed_image, monkeypatch) -> None:
    """T2 / T9：同一行勾毛毯 3店和地毯 3店：两张犹豫期表各一条，到点各自处理；毛毯、地毯各取消各的勾。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    both = _pending_assets(ctx)[0]
    record = _blanket_record(ctx, both)
    out = _tick(ctx, fake, record, COL3, RUG_COL)
    assert out["stores"]["pending"] == [both] and out["rug"]["stores"]["pending"] == [both]
    blanket_id = _blanket_table(ctx)
    assert [r["table_id"] for r in ctx.db.q("SELECT table_id FROM store_tick_pending")] == [blanket_id]
    assert [r["table_id"] for r in ctx.db.q("SELECT table_id FROM rug_tick_pending")] == [blanket_id]
    _due(ctx)
    done = candidate_stores.process_pending(ctx)
    assert done["selected"] == [both] and done["rug"]["selected"] == [both]
    assert calls == [("queue", both, ["s3rug"], BY, calls[0][4])]
    assert {r["store_key"] for r in stores.rows(ctx, asset_ids=[both])} == {"s3"}
    candidates.sync(ctx)
    cells = fake.bitable_records[record]
    assert cells[candidates.STATE_FIELD] == candidates.STATE_APPROVED and cells[rug_tables.STATE_FIELD] == candidates.STATE_APPROVED
    assert cells[COL3] is True and cells[RUG_COL] is True
    # 地毯没选中只取消地毯店的勾：毛毯的 3店、「选中」都不动
    rug_canvas.cancel(ctx, both, by=BY, reason="测试")
    candidates.sync(ctx)
    cells = fake.bitable_records[record]
    assert cells[rug_tables.STATE_FIELD] == candidates.STATE_REJECTED and cells[RUG_COL] is False
    assert cells[COL3] is True and cells[candidates.STATE_FIELD] == candidates.STATE_APPROVED


def test_forget_pending_only_drops_that_sides_ticks(ctx) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        for table in ("store_tick_pending", "rug_tick_pending"):
            conn.execute(
                f"INSERT INTO {table}(table_id, record_id, asset_id, keys_json, first_seen_at, due_at)"
                " VALUES('tblA', 'recA', 'IMG00001', '[]', ?, ?)",
                (now, now),
            )
    assert rug_tables.forget_pending(ctx, ["IMG00001"], table_id="tblA") == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending") == 1
    assert candidate_stores.forget_pending(ctx, ["IMG00001"], table_id="tblA") == 1
    assert ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending") == 0


def test_unticking_rug_stores_follows_the_blanket_rules(home, fake, seed_image, monkeypatch) -> None:
    """T6：地毯选中的行取消地毯店的勾，规则同毛毯；一家不剩改地毯没选中。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, grace=0)
    a, b, c = _pending_assets(ctx)[:3]
    ra, rb, rc = (_rug_record(ctx, x) for x in (a, b, c))
    for record in (ra, rb, rc):
        assert _tick(ctx, fake, record, RUG_COL)["rug"]["stores"]["selected"]
    assert [call[:3] for call in calls] == [("queue", x, ["s3rug"]) for x in (a, b, c)]
    rug_b = _make_rug(ctx, b, {"s3rug": "chosen"}, rug_id="IMG99001")
    _make_rug(ctx, c, {"s3rug": "in_box"}, rug_id="IMG99002")
    candidates.sync(ctx)
    assert fake.bitable_records[rb][rug_tables.CODE_FIELD] == "DTA0011"
    calls.clear()
    out = _tick(ctx, fake, ra, RUG_COL, on=False)["rug"]["stores"]["unticked"]
    assert out["removed"] == {a: ["s3rug"]} and out["withdrawn"] == [a]
    assert rug.picked_keys(rug.item(ctx, a)) == []
    assert calls == [("cancel", a, BY, rug_tables.WITHDRAW_NOTE)]
    out = _tick(ctx, fake, rb, RUG_COL, on=False)["rug"]["stores"]["unticked"]
    assert out["removed"] == {b: ["s3rug"]} and out["withdrawn"] == [b]
    assert stores.rows(ctx, asset_ids=[rug_b]) == []
    out = _tick(ctx, fake, rc, RUG_COL, on=False)["rug"]["stores"]["unticked"]
    assert out["reticked"] == [c] and out["withdrawn"] == []
    assert candidate_stores.RETICK_NOTE.format(label="3店地毯") in fake.bitable_records[rc][candidates.NOTE_FIELD]
    candidates.sync(ctx)
    assert fake.bitable_records[rc][RUG_COL] is True
    assert fake.bitable_records[rc][rug_tables.STATE_FIELD] == candidates.STATE_APPROVED
    for record in (ra, rb):
        assert fake.bitable_records[record][rug_tables.STATE_FIELD] == candidates.STATE_REJECTED
        assert fake.bitable_records[record][RUG_COL] is False
    # 没选中的再勾：和没选过的一样（2026-12-29；这里没有犹豫期，当场定）
    assert _tick(ctx, fake, ra, RUG_COL)["rug"]["stores"]["selected"] == [a]
    _blanket_untouched(ctx, [a, b, c])


def test_rug_accept_decides_only_the_rug_side(home, fake, seed_image, monkeypatch) -> None:
    """T7 / T8：「▶ 地毯选款完成」这一行勾任意一个勾选框（这里勾的是毛毯店的列）都算，当场定地毯；毛毯那一行不动。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a, b, c, d = _pending_assets(ctx)[:4]
    blanket_id = _blanket_table(ctx)
    _tick(ctx, fake, _rug_record(ctx, a), RUG_COL)
    fake.bitable_records[_rug_record(ctx, b)][candidates.REASON_FIELD] = ["变化太小"]
    old = iso(utcnow() - dt.timedelta(minutes=candidates.FRESH_MINUTES + 1))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_rows SET synced_at = ? WHERE asset_id = ?", (old, b))
    # d 的毛毯有犹豫期里的勾：地毯选款完成不能把它删掉
    candidate_stores._remember_pending(ctx, blanket_id, {d: {"keys": {"s3"}, "records": [_blanket_record(ctx, d)], "by": BY}})
    accept = _accept_record(ctx)
    out = _tick(ctx, fake, accept, COL3)["rug"]["accept"]
    assert out["accepted"] == "S01" and out["approved"] == [a] and out["rejected"] == [b]
    assert c in out["fresh"] and b not in out["fresh"]
    assert calls == [("queue", a, ["s3rug"], BY, None)]
    rejected = rug.item(ctx, b)
    assert (rejected["decision"], rejected["decided_by"], rejected["reason"]) == ("rejected", BY, "变化太小")
    assert not ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending")
    assert [r["asset_id"] for r in ctx.db.q("SELECT asset_id FROM store_tick_pending")] == [d]
    assert rug_tables.table_of(ctx, "S01")["accepted_at"]
    row = fake.bitable_records[accept]
    assert row[COL3] is False and row[RUG_COL] is False and row[candidates.CHECK_FIELD] is False
    assert row[candidates.NOTE_FIELD].startswith("上次地毯选款完成 ") and "地毯选中 1 · 没选 1" in row[candidates.NOTE_FIELD]
    _blanket_untouched(ctx, [a, b, c])
    # 毛毯那一行没被当成点了（毛毯没开始验收）
    assert not ctx.db.scalar(
        "SELECT triggered_at FROM candidate_actions WHERE table_id = ? AND kind = ?", (blanket_id, candidates.KIND_ACCEPT)
    )
    candidates.sync(ctx)
    assert fake.bitable_records[_rug_record(ctx, b)][rug_tables.STATE_FIELD] == candidates.STATE_REJECTED
    assert fake.bitable_records[_rug_record(ctx, b)][candidates.STATE_FIELD] == candidates.STATE_PENDING


def test_program_writes_on_rug_columns_are_ignored(home, fake, seed_image, monkeypatch) -> None:
    """T11：应用机器人自己写地毯列引起的事件整批不处理。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    record = _rug_record(ctx, _pending_assets(ctx)[0])
    bot = feishu.bot_open_id(ctx, fetch=True)
    fake.bitable_records[record][RUG_COL] = True
    out = _event(ctx, _blanket_table(ctx), record, by=f"feishu:{bot}")
    assert out.get("program_operator") == bot
    assert not ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending") and calls == []


def test_rug_work_blocks_archiving(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a = _pending_assets(ctx)[0]
    _tick(ctx, fake, _rug_record(ctx, a), RUG_COL)
    task = tasks.summaries(ctx)[0]
    assert task["counts"]["rug_ticks"] == 1
    assert any("地毯勾在犹豫期" in reason for reason in shelf.blockers(task, []))
    _due(ctx)
    candidate_stores.process_pending(ctx)
    task = tasks.summaries(ctx)[0]
    assert task["counts"]["rug_canvas_active"] == 1 and task["counts"]["rug_approved"] == 1
    assert any("在扩图" in reason for reason in shelf.blockers(task, []))
    done = {**task, "status": "done", "counts": {**task["counts"], "pending_selection": 0}}
    assert "在扩图" in shelf.auto_block(done, {"accepted_at": now_iso()}, None, scenes_on=True)
    with pytest.raises(Exception, match="在扩图"):
        shelf.archive(ctx, "S01", by=BY, force=True)


def test_rug_assets_are_not_counted_on_the_blanket_side(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, grace=0)
    a = _pending_assets(ctx)[0]
    _tick(ctx, fake, _rug_record(ctx, a), RUG_COL)
    before = tasks.summaries(ctx)[0]["counts"]
    marks = candidates.name_marks(ctx)
    rug_id = _make_rug(ctx, a, {"s3rug": "chosen"})
    after = tasks.summaries(ctx)[0]["counts"]
    assert (after["images"], after["approved"]) == (before["images"], before["approved"])
    assert after["rug_approved"] == 1 and after["rug_canvas_active"] == 0
    assert candidates.name_marks(ctx) == marks
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO scene_sets(set_id, asset_id, seed_id, status, preset, created_at, updated_at)"
            " VALUES('SS9001', ?, 'S01', 'done', 'pod_rug', ?, ?)",
            (rug_id, now, now),
        )
    real = scenes.approved_assets

    def with_rug(ctx_, **kwargs):
        return [*real(ctx_, **kwargs), {"asset_id": rug_id, "path": "x", "variant_id": "V0001", "batch_id": "B001", "seed_id": "S01"}]

    monkeypatch.setattr(scenes, "approved_assets", with_rug)
    assert rug_id not in {item["asset_id"] for items in candidates._scene_targets(ctx).values() for item in items}
    line = next(line for line in ui.tasks_view(ctx)["items"][0]["lines"] if line.startswith("地毯："))
    assert "选中 1" in line


def test_poll_picks_up_missed_rug_ticks_and_accept(home, fake, seed_image, monkeypatch) -> None:
    """T10：巡检整张读候选表，同一份记录里地毯漏掉的勾当场定、「▶ 地毯选款完成」照样做；清理只删库里的地毯记录。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a, b = _pending_assets(ctx)[:2]
    rid = _rug_record(ctx, a)
    fake.bitable_records[rid][RUG_COL] = True
    fake.bitable_modifiers[rid] = "ou_picker"
    fake.bitable_modified_at[rid] = 1793000000000
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    out = candidate_stores.poll(ctx)
    assert out["rug"]["S01"]["selected"] == [a]
    at = dt.datetime.fromtimestamp(1793000000, tz=dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert calls == [("queue", a, ["s3rug"], BY, at)]
    _tick(ctx, fake, _rug_record(ctx, b), RUG_COL)
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    candidate_stores.poll(ctx)
    assert len(calls) == 1
    accept = _accept_record(ctx)
    fake.bitable_records[accept][candidates.CHECK_FIELD] = True
    fake.bitable_modifiers[accept] = "ou_picker"
    assert candidates.kick_controls(ctx)
    polled = candidates.poll_controls(ctx)
    assert polled["rug"]["accepted"] == ["S01"] and polled["started"] == []
    assert fake.bitable_records[accept][candidates.CHECK_FIELD] is False
    # 清理旧数据：地毯的行就是候选表的行，只删库里的；整个任务删掉时地毯记录跟着删、不另删表
    gone = _pending_assets(ctx)[-1]
    record = _rug_record(ctx, gone)
    result = candidates.delete_rows(ctx, [gone])
    assert result["rug"]["deleted"] == 0 and _rug_record(ctx, gone) is None
    assert record not in fake.bitable_records
    everything = [r["asset_id"] for r in ctx.db.q("SELECT asset_id FROM candidate_rows")]
    blanket_id = _blanket_table(ctx)
    assert candidates.delete_rows(ctx, everything, seeds=["S01"])["rug"]["tables"] == 0
    assert rug_tables.table_of(ctx, "S01") is None and ctx.db.scalar("SELECT COUNT(*) FROM rug_rows") == 0
    assert blanket_id not in fake.bitable_tables


# ---------------------------------------------------------------- 毛毯勾上马上进「N店地毯已选」（2026-12-29）


def _key_field(fake, table_id: str) -> dict:
    return next(f for f in fake.bitable_tables[table_id]["fields"] if f["field_name"] == rug_tables.RUG_KEY_FIELD)


def _old_key(fake, table_id: str) -> str:
    """12-29 以前的「地毯店铺键」：地毯店的勾 + 「毛毯已选」标签。"""
    fields = [fake._field_view(i, f) for i, f in enumerate(fake.bitable_tables[table_id]["fields"])]
    return views.key_formula(
        table_id, fields, state_field=rug_tables.STATE_FIELD, columns=(RUG_COL,), mirror=rug_tables.MIRROR_FIELD
    )


def test_blanket_tick_shows_in_the_rug_board_right_away(home, fake, seed_image, monkeypatch) -> None:
    """L1 / L2 / L3：勾了毛毯 3店，不等表格同步，这一行就在「3店地毯已选」里、地毯没勾；取消马上没有；表顶行、套图行不进。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    blanket_id = _blanket_table(ctx)
    a, b, other = _pending_assets(ctx)[:3]
    ra, rb, ro = (_blanket_record(ctx, x) for x in (a, b, other))
    assert fake.view_records(blanket_id, RUG_BOARD) == []
    _tick(ctx, fake, ra, COL3)
    _tick(ctx, fake, ro, COL4)
    assert fake.view_records(blanket_id, RUG_BOARD) == [ra]
    assert not fake.bitable_records[ra].get(RUG_COL) and not fake.bitable_records[ra].get(rug_tables.MIRROR_FIELD)
    assert ra not in fake.view_records(blanket_id, "地毯已选中")
    assert not ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending") and calls == []
    # 人在那里勾上地毯：照常进地毯的犹豫期
    assert _tick(ctx, fake, ra, RUG_COL)["rug"]["stores"]["pending"] == [a]
    # 取消毛毯：地毯勾着的留着，没勾的马上没有
    _tick(ctx, fake, rb, COL3)
    assert set(fake.view_records(blanket_id, RUG_BOARD)) == {ra, rb}
    _tick(ctx, fake, ra, COL3, on=False)
    _tick(ctx, fake, rb, COL3, on=False)
    assert fake.view_records(blanket_id, RUG_BOARD) == [ra]
    # 表顶行、套图行上有毛毯店的勾（选款结果是空的）：不进
    fake.bitable_records[_accept_record(ctx, candidates.KIND_ACCEPT)][COL3] = True
    fake.bitable_records["recScene"] = {"素材": "套图 · 测试", COL3: True}
    fake.bitable_record_tables["recScene"] = blanket_id
    assert fake.view_records(blanket_id, RUG_BOARD) == [ra]


def test_existing_tables_only_get_the_new_key_formula(home, fake, seed_image, monkeypatch) -> None:
    """L4 / L5：12-29 以前加好地毯列的候选表和模板：只重写「地毯店铺键」一个公式，视图、筛选、卡片都不动，第二轮不再写。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    blanket_id = _blanket_table(ctx)
    tpl = books.template(ctx)
    template_id = tpl["tables"]["candidate"]["table_id"]
    for table_id in (blanket_id, template_id):
        _key_field(fake, table_id)["property"]["formula_expression"] = _old_key(fake, table_id)
    meta = rug_tables._meta(ctx)
    meta.pop("keyed", None)
    # 新一周的表格是整本复制的：里面那张「候选表模板」带着地毯的列，但没登记过（books.ensure_book 只 mark_mirrored）
    meta["columns"].pop(template_id)
    rug_tables._save_meta(ctx, meta)
    tpl["tables"]["candidate"]["rug_mirror"] = 2
    books._save_template(ctx, tpl)
    ra = _blanket_record(ctx, _pending_assets(ctx)[0])
    fake.bitable_records[ra][COL3] = True
    assert ra not in fake.view_records(blanket_id, RUG_BOARD)
    shape = {t: json.dumps(fake.bitable_views[t], sort_keys=True, ensure_ascii=False) for t in (blanket_id, template_id)}
    assert rug_tables.has_work(ctx) and rug_tables.status(ctx)["keys_pending"] == 1
    sent = len(fake.bitable_calls)
    feishu_table.sync(ctx)
    out = candidates.sync(ctx)
    assert out["rug"] == {"keys": 1}
    for table_id in (blanket_id, template_id):
        writes = [(method, api) for method, api in fake.bitable_calls[sent:] if method != "GET" and f"/{table_id}/" in api]
        assert [(method, "/fields/" in api) for method, api in writes] == [("PUT", True)]
        assert json.dumps(fake.bitable_views[table_id], sort_keys=True, ensure_ascii=False) == shape[table_id]
        # 地毯店、毛毯店的勾都在公式里（各看各的结果列）
        names = _names(fake, table_id)
        formula = _key_field(fake, table_id)["property"]["formula_expression"]
        for column in (RUG_COL, COL3, COL4, rug_tables.STATE_FIELD, candidates.STATE_FIELD):
            assert f"$field[fld{names.index(column)}]" in formula, column
        assert f"$field[fld{names.index(rug_tables.MIRROR_FIELD)}]" not in formula
    assert books.template(ctx)["tables"]["candidate"]["rug_mirror"] == rug_tables.MIRROR_VERSION
    assert ra in fake.view_records(blanket_id, RUG_BOARD)
    assert rug_tables.status(ctx)["keys_pending"] == 0
    sent = len(fake.bitable_calls)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    assert not [call for call in fake.bitable_calls[sent:] if call[0] != "GET"]
    assert not rug_tables.has_work(ctx)


def test_new_blanket_store_joins_the_rug_key(home, fake, seed_image, monkeypatch) -> None:
    """L6：后来加了一家毛毯店：候选表补上这一列以后，「地毯店铺键」跟着重写。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    blanket_id = _blanket_table(ctx)
    extra = {**STORES[0], "key": "s5", "label": "5店", "name": "新店", "prefix": "WMT", "shop_id": "v2_shop5"}
    set_config(
        home,
        "temu.stores",
        [*({**s, "brand": "MIANDUDU", "brand_id": BRAND_ID} for s in (*STORES, extra)), RUG_STORE],
    )
    ctx = reopen(home)
    candidates.sync(ctx)
    candidates.sync(ctx)
    index = _names(fake, blanket_id).index("5店 新店")
    assert f"$field[fld{index}]" in _key_field(fake, blanket_id)["property"]["formula_expression"]
    assert not rug_tables.has_work(ctx)


def test_row_not_linked_yet_is_linked_when_its_rug_store_is_ticked(home, fake, seed_image, monkeypatch) -> None:
    """L7：表格同步还没登记的新行勾了地毯店：事件当场登记、「地毯结果」当场写待选、照常进犹豫期；巡检、选款完成也认。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    blanket_id = _blanket_table(ctx)
    a, b, c = _pending_assets(ctx)[:3]
    records = {x: _blanket_record(ctx, x) for x in (a, b, c)}

    def unlink(*assets: str) -> None:
        for asset_id in assets:
            with ctx.db.tx() as conn:
                conn.execute("DELETE FROM rug_rows WHERE asset_id = ?", (asset_id,))
            fake.bitable_records[records[asset_id]].pop(rug_tables.STATE_FIELD, None)

    unlink(a, b, c)
    out = _tick(ctx, fake, records[a], RUG_COL)
    assert out["rug"]["stores"]["pending"] == [a]
    assert _rug_record(ctx, a) == records[a] and _rug_record(ctx, b) is None
    assert fake.bitable_records[records[a]][rug_tables.STATE_FIELD] == candidates.STATE_PENDING
    assert records[a] in fake.view_records(blanket_id, "地毯已选中")
    # 事件漏了：巡检整张读的时候认
    fake.bitable_records[records[b]][RUG_COL] = True
    fake.bitable_modifiers[records[b]] = "ou_picker"
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    assert candidate_stores.poll(ctx)["rug"]["S01"]["selected"] == [b]
    assert _rug_record(ctx, b) == records[b]
    # 点「▶ 地毯选款完成」时还没登记的：勾了的当场定，没勾的留到下次
    unlink(c)
    fake.bitable_records[records[c]][RUG_COL] = True
    out = _tick(ctx, fake, _accept_record(ctx), RUG_COL)["rug"]["accept"]
    assert sorted(out["approved"]) == sorted([a, c]) and out["rejected"] == []
    assert [call[1] for call in calls] == [b, *sorted([a, c])]
    candidates.sync(ctx)
    assert not rug_tables.has_work(ctx)


def test_rejected_rug_can_be_ticked_again(home, fake, seed_image, monkeypatch) -> None:
    """L8 / L9：地毯没选中的行再勾，和没选过的一样走犹豫期，表格同步不清这个勾；程序写的、还没清掉的勾不算人新勾的。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a, b, c = _pending_assets(ctx)[:3]
    ra, rb, rc = (_rug_record(ctx, x) for x in (a, b, c))
    old = iso(utcnow() - dt.timedelta(minutes=candidates.FRESH_MINUTES + 1))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_rows SET synced_at = ?", (old,))
    accept = _accept_record(ctx)
    assert {a, b, c} <= set(_tick(ctx, fake, accept, RUG_COL)["rug"]["accept"]["rejected"])
    # 「没选中」还没写进表，人又勾了 a：进犹豫期；表格同步写别的行，不清 a 的勾
    assert _tick(ctx, fake, ra, RUG_COL)["rug"]["stores"]["pending"] == [a]
    candidates.sync(ctx)
    assert fake.bitable_records[ra][RUG_COL] is True
    assert fake.bitable_records[rb][rug_tables.STATE_FIELD] == candidates.STATE_REJECTED
    # 写过「没选中」以后再勾 b：一样
    assert _tick(ctx, fake, rb, RUG_COL)["rug"]["stores"]["pending"] == [b]
    assert calls == []
    _due(ctx)
    assert sorted(candidate_stores.process_pending(ctx)["rug"]["selected"]) == sorted([a, b])
    assert sorted(call[:4] for call in calls) == sorted(("queue", x, ["s3rug"], BY) for x in (a, b))
    candidates.sync(ctx)
    for record in (ra, rb):
        cells = fake.bitable_records[record]
        assert cells[rug_tables.STATE_FIELD] == candidates.STATE_APPROVED and cells[RUG_COL] is True
    # 犹豫期里点「▶ 地毯选款完成」：当场定
    _tick(ctx, fake, rc, RUG_COL)
    out = _tick(ctx, fake, accept, RUG_COL)["rug"]["accept"]
    assert out["approved"] == [c] and out["rejected"] == []
    assert not ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending")
    # 撤掉以后、程序写的勾还没清：同一行别的改动和巡检都不能把它改回选中
    candidates.sync(ctx)
    calls.clear()
    rug_canvas.cancel(ctx, a, by=BY, reason="测试")
    assert "rug" not in _event(ctx, _blanket_table(ctx), ra)
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    candidate_stores.poll(ctx)
    assert [call[0] for call in calls] == ["cancel"]
    candidates.sync(ctx)
    assert fake.bitable_records[ra][rug_tables.STATE_FIELD] == candidates.STATE_REJECTED and fake.bitable_records[ra][RUG_COL] is False


# ---------------------------------------------------------------- 迁移 12-19 起单独建的地毯表


def _legacy(ctx, assets: list[str], ticked: set[str], *, pending: str | None = None) -> tuple[str, dict[str, str]]:
    """装成 12-19 那一版：同一本周表格里单独一张「… 地毯候选」，rug_tables 记着它、rug_rows 对着它的行；ticked 这几款
    在旧表上勾了地毯店，pending 那一款的勾还在犹豫期里（store_tick_pending，table_id 是旧表）。"""
    blanket = _blanket_table(ctx)
    app = table_registry.lookup(blanket)
    with feishu.Client(ctx) as api:
        tbl = api.call(
            "POST",
            f"/bitable/v1/apps/{app}/tables",
            json={
                "table": {
                    "name": "【已出完】S01 森林伙伴 地毯候选",
                    "fields": [
                        {"field_name": "素材", "type": 1},
                        {"field_name": candidates.CHECK_FIELD, "type": 7},
                        {"field_name": RUG_COL, "type": 7},
                    ],
                }
            },
        )
        legacy = tbl["table_id"]
        books.register(ctx, legacy, app, "rug", "2026-10-27")
        data = api.call(
            "POST",
            f"/bitable/v1/apps/{app}/tables/{legacy}/records/batch_create",
            json={"records": [{"fields": {"素材": a, **({RUG_COL: True} if a in ticked else {})}} for a in assets]},
        )
    records = {a: r["record_id"] for a, r in zip(assets, data["records"])}
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO rug_tables(seed_id, wanted_by, wanted_at, table_id, url, table_name, created_at, updated_at)"
            " VALUES('S01', 'system:rug', ?, ?, NULL, '【已出完】S01 森林伙伴 地毯候选', ?, ?)",
            (now, legacy, now, now),
        )
        for asset_id, record_id in records.items():
            conn.execute(
                "INSERT INTO rug_rows(asset_id, seed_id, record_id, state, synced_at, attempts, updated_at)"
                " VALUES(?, 'S01', ?, ?, ?, 0, ?)",
                (asset_id, record_id, candidates.STATE_PENDING, TUESDAY, now),
            )
        if pending:
            conn.execute(
                "INSERT INTO store_tick_pending(table_id, record_id, asset_id, keys_json, ticked_by, first_seen_at, due_at)"
                " VALUES(?, ?, ?, ?, ?, ?, ?)",
                (legacy, records[pending], pending, json.dumps(["s3rug"]), BY, TUESDAY, TUESDAY),
            )
    return legacy, records


def test_legacy_rug_table_is_merged_into_the_candidate_table(home, fake, seed_image, monkeypatch, tmp_path) -> None:
    """M1 / M2 / M4 / M5：只看不改 → --apply：候选表加地毯列，旧表上的勾按款搬过去，犹豫期的勾搬进 rug_tick_pending，旧表备份
    后删掉，rug_tables 指向候选表；之后同步照常写「地毯结果」、表名去掉后缀。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, rug_on=False)
    set_config(home, "rug.enabled", True)
    set_config(home, "rug.since", "2099-01-01T00:00:00+00:00")
    ctx = reopen(home)
    blanket_id = _blanket_table(ctx)
    a, b, c = _pending_assets(ctx)[:3]
    legacy, old = _legacy(ctx, [a, b, c], {a, b}, pending=a)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seed_names SET table_name = table_name || ' 毛毯候选'")
    # 迁之前：旧表上的事件先不处理，表格同步也不碰它；巡检不处理它的犹豫期勾
    assert "旧地毯候选表" in _event(ctx, legacy, old[a])["ignored"]
    assert not candidate_stores.pending_due(ctx)
    candidates.sync(ctx)
    assert rug_tables.table_of(ctx, "S01")["table_id"] == legacy and RUG_COL not in _names(fake, blanket_id)
    # b 在旧表上勾了、事件漏了（没有犹豫期记录）：迁过去补一条已到点的，勾的人和时刻照旧表那一行
    fake.bitable_modifiers[old[b]] = "ou_picker"
    fake.bitable_modified_at[old[b]] = 1793000000000
    # 只看不改
    sent = len(fake.bitable_calls)
    plan = rug_tables.merge_legacy(ctx)
    assert (plan["tasks"], plan["ticks"], plan["pending"], plan["missed"], plan["tables_to_delete"]) == (1, 2, 1, 1, 1)
    assert plan["merged"] == [] and legacy in fake.bitable_tables
    assert fake.bitable_calls[sent:] and all(method == "GET" for method, _ in fake.bitable_calls[sent:])
    # 做
    out = rug_tables.merge_legacy(ctx, apply=True, backup=tmp_path)
    assert out["merged"] == ["S01"] and out["deleted"] == 1 and out["failed"] == []
    assert legacy not in fake.bitable_tables and table_registry.lookup(legacy) is None
    backup = json.loads((tmp_path / f"S01-{legacy}.json").read_text(encoding="utf-8"))
    assert set(backup["records"]) == set(old.values())
    assert rug_tables.table_of(ctx, "S01")["table_id"] == blanket_id
    assert RUG_COL in _names(fake, blanket_id) and RUG_BOARD in _views(fake, blanket_id)
    for asset_id in (a, b):
        assert fake.bitable_records[_blanket_record(ctx, asset_id)][RUG_COL] is True
    assert not fake.bitable_records[_blanket_record(ctx, c)].get(RUG_COL)
    moved = {r["asset_id"]: dict(r) for r in ctx.db.q("SELECT * FROM rug_tick_pending")}
    assert set(moved) == {a, b}
    assert (moved[a]["table_id"], moved[a]["record_id"], moved[a]["first_seen_at"]) == (
        blanket_id,
        _blanket_record(ctx, a),
        TUESDAY,
    )
    at = dt.datetime.fromtimestamp(1793000000, tz=dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert (moved[b]["record_id"], moved[b]["ticked_by"], moved[b]["first_seen_at"]) == (_blanket_record(ctx, b), BY, at)
    assert not ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending")
    # 同步：行对到候选表、「地毯结果」写上，表名去掉「毛毯候选」后缀
    candidates.sync(ctx)
    assert _rug_record(ctx, a) == _blanket_record(ctx, a)
    assert fake.bitable_records[_blanket_record(ctx, c)][rug_tables.STATE_FIELD] == candidates.STATE_PENDING
    assert not fake.bitable_tables[blanket_id]["name"].endswith("毛毯候选")
    # 到点：a、b 都交扩图，确认人和勾的时刻照旧
    done = candidate_stores.process_pending(ctx)
    assert sorted(done["rug"]["selected"]) == sorted([a, b])
    assert sorted(call[:5] for call in calls) == sorted([("queue", a, ["s3rug"], BY, TUESDAY), ("queue", b, ["s3rug"], BY, at)])
    assert rug_tables.legacy_tables(ctx) == [] and rug_tables.merge_legacy(ctx)["tasks"] == 0


def test_legacy_merge_carries_decided_rugs_over(home, fake, seed_image, monkeypatch, tmp_path) -> None:
    """M4：迁之前已经地毯选中、扩好了地毯素材的款（12-22 线上 37 款都是这样）：迁过去后「地毯结果」、地毯店的勾和
    「地毯货号」照 rug_items / 地毯素材的店铺记录写进候选表，不再进犹豫期。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, rug_on=False)
    set_config(home, "rug.enabled", True)
    set_config(home, "rug.since", "2099-01-01T00:00:00+00:00")
    ctx = reopen(home)
    a, b = _pending_assets(ctx)[:2]
    _legacy(ctx, [a, b], {a})
    rug_canvas.queue(ctx, a, keys=["s3rug"], by=BY)
    _make_rug(ctx, a, {"s3rug": "chosen"}, rug_id="IMG99001")
    out = rug_tables.merge_legacy(ctx, apply=True, backup=tmp_path)
    assert out["merged"] == ["S01"] and out["missed"] == 0
    assert not ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending")
    candidates.sync(ctx)
    cells = fake.bitable_records[_blanket_record(ctx, a)]
    assert cells[rug_tables.STATE_FIELD] == candidates.STATE_APPROVED and cells[RUG_COL] is True
    assert cells[rug_tables.CODE_FIELD] == "DTA0011"
    assert cells[rug_tables.BLANKET_MIRROR_FIELD] == "3店"
    assert fake.bitable_records[_blanket_record(ctx, b)][rug_tables.STATE_FIELD] == candidates.STATE_PENDING
    assert not rug_tables.has_work(ctx)


def test_legacy_merge_that_fails_keeps_the_old_table(home, fake, seed_image, monkeypatch, tmp_path) -> None:
    """M3：删旧表失败：库里还指着旧表，旧表留着；重跑接着做完。"""
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, rug_on=False)
    set_config(home, "rug.enabled", True)
    set_config(home, "rug.since", "2099-01-01T00:00:00+00:00")
    ctx = reopen(home)
    a = _pending_assets(ctx)[0]
    legacy, _old = _legacy(ctx, [a], {a})
    fake.bitable_fail.add(("DELETE", f"/tables/{legacy}"))
    out = rug_tables.merge_legacy(ctx, apply=True, backup=tmp_path)
    assert out["merged"] == [] and out["failed"][0]["seed_id"] == "S01"
    assert legacy in fake.bitable_tables and rug_tables.table_of(ctx, "S01")["table_id"] == legacy
    fake.bitable_fail.clear()
    out = rug_tables.merge_legacy(ctx, apply=True, backup=tmp_path)
    assert out["merged"] == ["S01"] and legacy not in fake.bitable_tables
    assert rug_tables.table_of(ctx, "S01")["table_id"] == _blanket_table(ctx)
