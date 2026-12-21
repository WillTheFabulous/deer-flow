"""地毯候选表（rug_tables，2026-12-18，feature-plans/pod-rug）：每个要地毯表的任务两张候选表（「… 毛毯候选」「… 地毯候选」），
同一批裂变图，各自勾店、各自「选款完成」；地毯结论在 rug_items，毛毯的 reviews / assets.human_decision 不动。扩图、地毯素材
（rug_canvas）是另一路做的：这里把 rug_canvas.queue / cancel 换成照契约改 rug_items 的假函数，只看地毯表这边交出去的东西。"""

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
# 地毯店和毛毯 3店同一个 label：两张表的「3店已选」互相带上另一品类已选的款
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
    """出一批图，任务上传时间拨到 10-27（周表格 W44）；模板表格先建好、人在画册里设了封面效果；同步出毛毯表和地毯表。"""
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
    return rug_tables.table_of(ctx, "S01")["table_id"]


def _blanket_table(ctx) -> str:
    return candidates.table_info(ctx, "S01")["table_id"]


def _pending_assets(ctx) -> list[str]:
    return [i["subject_id"] for i in review.list_reviews(ctx, types=["asset_selection"])]


def _rug_record(ctx, asset_id: str) -> str:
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
    """人在地毯表这一行勾了（或取消了）几列，网关转来记录变更事件。"""
    for column in columns:
        fake.bitable_records[record_id][column] = on
    fake.bitable_modifiers[record_id] = by
    return _event(ctx, _rug_table(ctx), record_id, by=f"feishu:{by}")


def _due(ctx) -> None:
    """犹豫期到点。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE store_tick_pending SET due_at = ?", (iso(utcnow() - dt.timedelta(seconds=1)),))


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


def test_new_task_gets_a_rug_table_from_its_template(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    row = rug_tables.table_of(ctx, "S01")
    # 开关打开以后上传的任务：表格同步里自动要地毯表、建在毛毯表那个家（同一天、同一个文件夹）
    assert row["wanted_by"] == "system:rug" and row["table_id"]
    rug_id, blanket_id = row["table_id"], _blanket_table(ctx)
    book = books.book(ctx, "2026-W44")
    tpl = book["templates"]["rug"]
    assert fake.bitable_tables[rug_id]["copied_from"] == tpl["table_id"]
    # 地毯候选表模板从同一本的「候选表模板」复制（画册的封面效果跟着走），放在「模板」文件夹，编辑者只读
    assert fake.bitable_tables[tpl["table_id"]]["copied_from"] == book["templates"]["candidate"]["table_id"]
    assert fake.bitable_parents[tpl["table_id"]] == book["template_folder_id"]
    rules = next(r["table_rule_map"] for r in fake.bitable_roles[book["app_token"]] if r["role_type"] == "editor")
    assert rules[books.RUG_TEMPLATE] == books.READ_ONLY_RULE
    assert fake.bitable_parents[rug_id] == fake.bitable_parents[blanket_id]
    assert fake.bitable_table_apps[rug_id] == book["app_token"]
    # 根目录模板表格也补了一张（之后的周表格整本复制就带着）
    assert books.template(ctx)["tables"]["rug"]["ready"]
    # 列：没有 2D、毛毯店、套图 / 交付包、下载链接；有地毯店、货号、毛毯已选、店铺键
    names = _names(fake, rug_id)
    assert {RUG_COL, "货号", rug_tables.MIRROR_FIELD, rug_tables.KEY_FIELD, candidates.PICK_FIELD} <= set(names)
    assert not {label2d.FIELD, COL3, COL4, "套图状态", "下载套图", candidates.PACKAGE_FIELD, "下载原图"} & set(names)
    # 视图照毛毯：全部 / 全部画册 / 已选中 / 待选 / 3店已选（不是地毯店的 4店已选删了）；3店已选按店铺键筛，封面效果还在
    named = _views(fake, rug_id)
    assert list(named) == ["全部", "全部画册", "已选中", "待选", "3店已选"]
    board = named["3店已选"]
    assert board["filter_v3"] == {"logic": "and", "conditions": [[rug_tables.KEY_FIELD, "intersects", "3店"]]}
    assert board["cover_fit"] == "fit"
    assert fake.visible_names(rug_id, "3店已选") == ["素材", RUG_COL, rug_tables.MIRROR_FIELD]
    assert rug_tables.view_ids(ctx, rug_id)["store:" + RUG_COL] == board["view_id"]
    # 公式写的是这张表自己（模板复制来的改过了）；店铺键只看本表的地毯店和「毛毯已选」
    for name in (candidates.PICK_FIELD, rug_tables.KEY_FIELD):
        formula = next(f for f in fake.bitable_tables[rug_id]["fields"] if f["field_name"] == name)
        assert f"$table[{rug_id}]" in formula["property"]["formula_expression"]
    # 表名：后缀「地毯候选」（前缀按地毯结论算），毛毯表改成「毛毯候选」
    name = candidates.seed_name(ctx, "S01")
    assert fake.bitable_tables[rug_id]["name"] == f"【已出完】S01 {name} 地毯候选" == row["table_name"]
    assert fake.bitable_tables[blanket_id]["name"] == f"【已出完】S01 {name} 毛毯候选"
    # 毛毯表从地毯开着时升级过的模板复制：带着「地毯已选」「店铺键」，「N店已选」按店铺键筛
    assert rug_tables.mirrored(ctx, blanket_id)
    assert {rug_tables.BLANKET_MIRROR_FIELD, rug_tables.KEY_FIELD} <= set(_names(fake, blanket_id))
    assert _views(fake, blanket_id)["3店已选"]["filter_v3"]["conditions"] == [[rug_tables.KEY_FIELD, "intersects", "3店"]]
    key = next(f for f in fake.bitable_tables[blanket_id]["fields"] if f["field_name"] == rug_tables.KEY_FIELD)
    assert f"$table[{blanket_id}]" in key["property"]["formula_expression"]
    # 行：毛毯表里有图的候选行各一行（同一批图）+ 表顶「▶ 选款完成」+「【原图】」行，没有预留行 / 套图行
    blanket_assets = {
        r["asset_id"] for r in ctx.db.q("SELECT asset_id FROM candidate_rows WHERE record_id IS NOT NULL")
    }
    rug_rows = {r["asset_id"]: r["record_id"] for r in ctx.db.q("SELECT asset_id, record_id FROM rug_rows")}
    assert set(rug_rows) == blanket_assets and len(blanket_assets) >= 2
    tops = {
        r["kind"]: r["record_id"]
        for r in ctx.db.q("SELECT kind, record_id FROM candidate_actions WHERE table_id = ?", (rug_id,))
    }
    assert set(tops) == {rug_tables.KIND_ACCEPT, rug_tables.KIND_ORIGINAL}
    assert set(_records(fake, rug_id)) == {*rug_rows.values(), *tops.values()}
    accept_row = fake.bitable_records[tops[rug_tables.KIND_ACCEPT]]
    assert accept_row["素材"].startswith("▶ 选款完成") and "任意一个勾选框" in accept_row["素材"]
    assert fake.bitable_records[tops[rug_tables.KIND_ORIGINAL]][candidates.TYPE_FIELD] == candidates.TYPE_ORIGINAL
    for asset_id, record_id in rug_rows.items():
        cells = fake.bitable_records[record_id]
        assert cells[candidates.STATE_FIELD] == candidates.STATE_PENDING
        assert cells[candidates.ORDER_FIELD] > candidates.ORDER_ORIGINAL
        # 缩略图传到地毯表那本
        assert fake.bitable_files[cells["缩略图"][0]["file_token"]]["parent_node"] == book["app_token"]
    # 毛毯表这边一切照旧：选款待审开着，表顶没有地毯的行
    _blanket_untouched(ctx, list(blanket_assets))
    assert not {r["kind"] for r in ctx.db.q("SELECT kind FROM candidate_actions WHERE table_id = ?", (blanket_id,))} & set(
        rug_tables.KINDS
    )
    assert calls == []
    # 第二次同步没有要做的
    assert not rug_tables.has_work(ctx)
    # 工作台的「选款表」：上传人这周的候选表，那个任务有地毯表时另给一条地毯的
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_uploaders(seed_id, open_id, source, created_at, updated_at) VALUES('S01', ?, 'chat', ?, ?)",
            ("ou_uploader", TUESDAY, TUESDAY),
        )
    monkeypatch.setattr(table_links, "now_iso", lambda: "2026-10-27T05:00:00+00:00")
    link = table_links.selection(ctx, "feishu:ou_uploader")
    assert link["kind"] == table_links.KIND_CANDIDATE
    assert link["url"] == candidates.table_link(ctx, "S01") and link["rug_url"] == rug_tables.table_link(ctx, "S01")
    assert f"view={rug_tables.view_ids(ctx, rug_id)['pending']}" in link["rug_url"]
    assert ui.dashboard(ctx, viewer="feishu:ou_uploader")["rug_table_url"] == link["rug_url"]


def test_task_with_only_reserved_rows_gets_its_rug_table_in_the_same_sync(home, fake, seed_image, monkeypatch) -> None:
    """方向确认了、还没出图的新任务：毛毯表在预留行那一步才建（_sync_slot_rows 排在地毯那一步后面），地毯表要在同一次
    同步里跟着建，不等下一轮（2026-12-21 线上一轮要跑 50–80 分钟，地毯表晚了一整轮）。"""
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
    # 还没有图：候选行一张没有，毛毯表是预留行那一步建的
    assert not ctx.db.scalar("SELECT COUNT(*) FROM candidate_rows WHERE record_id IS NOT NULL")
    assert ctx.db.scalar("SELECT COUNT(*) FROM candidate_slots WHERE record_id IS NOT NULL")
    blanket_id = _blanket_table(ctx)
    row = rug_tables.table_of(ctx, "S01")
    assert row["wanted_by"] == "system:rug" and row["table_id"]
    assert out["rug"]["tables_created"] == 1
    assert fake.bitable_parents[row["table_id"]] == fake.bitable_parents[blanket_id]
    # 两张表的名字也是同一次改好的：毛毯表后缀「毛毯候选」，地毯表「地毯候选」
    name = candidates.seed_name(ctx, "S01")
    assert fake.bitable_tables[blanket_id]["name"].endswith(f"S01 {name} 毛毯候选")
    assert fake.bitable_tables[row["table_id"]]["name"].endswith(f"S01 {name} 地毯候选")
    assert not rug_tables.has_work(ctx)


def test_rug_table_goes_to_the_overflow_book_when_the_day_book_is_full(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, rug_on=False)
    main = books.book(ctx, "2026-W44")
    set_config(home, "rug.enabled", True)
    set_config(home, "rug.since", "2099-01-01T00:00:00+00:00")
    ctx = reopen(home)
    # 毛毯表那一本写满了：地毯候选表模板和地毯表都进续本里那一天的「（续）」文件夹
    fake.bitable_block_limit[main["app_token"]] = fake.block_count(main["app_token"])
    rug_tables.add_table(ctx, "S01", by=BY)
    candidates.sync(ctx)
    row = rug_tables.table_of(ctx, "S01")
    part = books.book(ctx, "2026-W44-2")
    assert row["table_id"] and books.is_full(books.book(ctx, "2026-W44"))
    assert fake.bitable_table_apps[row["table_id"]] == part["app_token"]
    assert part["templates"]["rug"]["ready"] and "rug" not in books.book(ctx, "2026-W44")["templates"]
    home_ = books.table_day(ctx, row["table_id"])
    assert home_["overflow"] and fake.bitable_parents[row["table_id"]] == home_["folder_id"]
    record = _rug_record(ctx, _pending_assets(ctx)[0])
    token = fake.bitable_records[record]["缩略图"][0]["file_token"]
    assert fake.bitable_files[token]["parent_node"] == part["app_token"]
    # 毛毯表在原来那本，照样升级镜像列
    assert rug_tables.mirrored(ctx, _blanket_table(ctx))


def test_rug_tick_waits_out_the_grace_then_queues_rug_stores_only(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    kept, dropped = _pending_assets(ctx)[:2]
    rid, other = _rug_record(ctx, kept), _rug_record(ctx, dropped)
    # 勾地毯店：记进犹豫期（按地毯表记），还没交扩图；毛毯那边的 3店 勾不算（地毯表里没有毛毯店的列）
    fake.bitable_records[rid][COL3] = True
    out = _tick(ctx, fake, rid, RUG_COL)
    assert out["stores"]["pending"] == [kept] and calls == []
    pending = dict(ctx.db.q1("SELECT * FROM store_tick_pending WHERE record_id = ?", (rid,)))
    assert pending["table_id"] == _rug_table(ctx) and json.loads(pending["keys_json"]) == ["s3rug"]
    # 另一张勾了「选中」又在犹豫期里取消：到点不交
    _tick(ctx, fake, other, candidates.CHECK_FIELD)
    _tick(ctx, fake, other, candidates.CHECK_FIELD, on=False)
    _due(ctx)
    done = candidate_stores.process_pending(ctx)
    assert done["selected"] == [kept] and done["withdrawn"] == [dropped]
    # 只交地毯店，at 是第一次看到勾的时刻，确认人是勾的人
    assert calls == [("queue", kept, ["s3rug"], BY, pending["first_seen_at"])]
    assert ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending") == 0
    # 毛毯结论一点没动
    _blanket_untouched(ctx, [kept, dropped])
    assert stores.rows(ctx, asset_ids=[kept]) == []
    # 表格同步：地毯表写「已选中」、地毯店的勾（rug_codes 记着），毛毯表这一行的「地毯已选」写「3店」
    candidates.sync(ctx)
    assert fake.bitable_records[rid][candidates.STATE_FIELD] == candidates.STATE_APPROVED
    assert json.loads(ctx.db.scalar("SELECT value FROM rug_codes WHERE asset_id = ?", (kept,))) == {
        RUG_COL: True,
        "货号": "",
    }
    blanket_id, rug_id = _blanket_table(ctx), _rug_table(ctx)
    brid = _blanket_record(ctx, kept)
    assert fake.bitable_records[brid][rug_tables.BLANKET_MIRROR_FIELD] == "3店"
    assert ctx.db.scalar(
        "SELECT value FROM category_mirrors WHERE table_id = ? AND record_id = ?", (blanket_id, brid)
    ) == "3店"
    # 毛毯表的「3店已选」带上地毯已选 3店的款（本表 3店没勾），地毯表的「3店已选」是本表勾着的
    assert fake.cell_value(blanket_id, brid, rug_tables.KEY_FIELD) == "3店"
    assert brid in fake.view_records(blanket_id, "3店已选")
    assert rid in fake.view_records(rug_id, "3店已选") and other not in fake.view_records(rug_id, "3店已选")
    assert rid in fake.view_records(rug_id, "已选中")
    # 毛毯这边定了 3店（store_listings）：地毯表的「毛毯已选」写上，那张图也进地毯表的「3店已选」
    stores.choose(ctx, dropped, ["s3"], by=BY)
    candidates.sync(ctx)
    assert fake.bitable_records[other][rug_tables.MIRROR_FIELD] == "3店"
    assert other in fake.view_records(rug_id, "3店已选")
    # 没有要再写的
    assert not rug_tables.has_work(ctx)
    # 「店铺键」的筛选写的是 contains、读回来是 intersects：当成同一个，不再重写
    with feishu.Client(ctx) as api:
        info = feishu_table.base(ctx)
        board = _views(fake, rug_id)["3店已选"]["view_id"]
        assert views.set_filter(api, info, rug_id, board, views.key_conditions(rug_tables.KEY_FIELD, RUG_COL)) is False


def test_forget_pending_only_drops_that_tables_ticks(ctx) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        for table_id, record_id in (("tblBlanket", "recA"), ("tblRug", "recB")):
            conn.execute(
                "INSERT INTO store_tick_pending(table_id, record_id, asset_id, keys_json, first_seen_at, due_at)"
                " VALUES(?, ?, 'IMG00001', '[]', ?, ?)",
                (table_id, record_id, now, now),
            )
    assert candidate_stores.forget_pending(ctx, ["IMG00001"], table_id="tblBlanket") == 1
    assert [r["table_id"] for r in ctx.db.q("SELECT table_id FROM store_tick_pending")] == ["tblRug"]


def test_unticking_rug_stores_follows_the_blanket_rules(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, grace=0)
    a, b, c = _pending_assets(ctx)[:3]
    ra, rb, rc = (_rug_record(ctx, x) for x in (a, b, c))
    # 不设犹豫期：勾上当场交扩图
    for record in (ra, rb, rc):
        assert _tick(ctx, fake, record, RUG_COL)["stores"]["selected"]
    assert [call[:3] for call in calls] == [("queue", x, ["s3rug"]) for x in (a, b, c)]
    # b、c 已经扩出地毯素材：b 还没开始建箱，c 已经建进妙手
    rug_b = _make_rug(ctx, b, {"s3rug": "chosen"}, rug_id="IMG99001")
    _make_rug(ctx, c, {"s3rug": "in_box"}, rug_id="IMG99002")
    candidates.sync(ctx)
    assert fake.bitable_records[rb]["货号"] == "DTA0011"
    calls.clear()
    # a：还没有地毯素材，从勾着的店里去掉；地毯店一家不剩、「选中」也没勾 → 地毯没选中
    out = _tick(ctx, fake, ra, RUG_COL, on=False)["stores"]["unticked"]
    assert out["removed"] == {a: ["s3rug"]} and out["withdrawn"] == [a]
    assert rug.picked_keys(rug.item(ctx, a)) == []
    assert calls == [("cancel", a, BY, rug_tables.WITHDRAW_NOTE)]
    # b：地毯素材还没开始建箱，照毛毯规则去掉这家店（货号不回收），一家不剩 → 地毯没选中
    out = _tick(ctx, fake, rb, RUG_COL, on=False)["stores"]["unticked"]
    assert out["removed"] == {b: ["s3rug"]} and out["withdrawn"] == [b]
    assert stores.rows(ctx, asset_ids=[rug_b]) == []
    assert calls[-1] == ("cancel", b, BY, rug_tables.WITHDRAW_NOTE)
    # c：已经建进妙手，勾写回去、备注写原因，不撤
    out = _tick(ctx, fake, rc, RUG_COL, on=False)["stores"]["unticked"]
    assert out["reticked"] == [c] and out["withdrawn"] == []
    assert candidate_stores.RETICK_NOTE.format(label="3店") in fake.bitable_records[rc][candidates.NOTE_FIELD]
    assert len(calls) == 2
    candidates.sync(ctx)
    assert fake.bitable_records[rc][RUG_COL] is True
    assert fake.bitable_records[rc][candidates.STATE_FIELD] == candidates.STATE_APPROVED
    for record in (ra, rb):
        assert fake.bitable_records[record][candidates.STATE_FIELD] == candidates.STATE_REJECTED
        assert fake.bitable_records[record][RUG_COL] is False
    # 没选中的之后再勾不算
    assert "ignored" in _tick(ctx, fake, ra, RUG_COL)
    _blanket_untouched(ctx, [a, b, c])


def test_rug_accept_decides_only_the_rug_side(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a, b, c, d = _pending_assets(ctx)[:4]
    rug_id, blanket_id = _rug_table(ctx), _blanket_table(ctx)
    # a 只勾了「选中」，d 勾了地毯店（都还在犹豫期里）；b 进表很久、没勾、填了没选原因；其余刚进表
    _tick(ctx, fake, _rug_record(ctx, a), candidates.CHECK_FIELD)
    _tick(ctx, fake, _rug_record(ctx, d), RUG_COL)
    fake.bitable_records[_rug_record(ctx, b)][candidates.REASON_FIELD] = ["变化太小"]
    old = iso(utcnow() - dt.timedelta(minutes=candidates.FRESH_MINUTES + 1))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_rows SET synced_at = ? WHERE asset_id = ?", (old, b))
    # 毛毯表上 d 也有犹豫期里的勾：地毯表选款完成不能把它删掉
    candidate_stores._remember_pending(
        ctx, blanket_id, {d: {"keys": {"s3"}, "records": [_blanket_record(ctx, d)], "by": BY}}
    )
    # 人在地毯表表顶「▶ 选款完成」勾任意一个勾选框（事件按 table_id 交给地毯表，当场做完）
    accept = ctx.db.scalar(
        "SELECT record_id FROM candidate_actions WHERE table_id = ? AND kind = ?", (rug_id, rug_tables.KIND_ACCEPT)
    )
    out = _tick(ctx, fake, accept, RUG_COL)["accept"]
    assert out["accepted"] == "S01" and sorted(out["approved"]) == sorted([a, d]) and out["rejected"] == [b]
    assert c in out["fresh"] and b not in out["fresh"]
    assert sorted(calls) == sorted([("queue", a, [], BY, None), ("queue", d, ["s3rug"], BY, None)])
    rejected = rug.item(ctx, b)
    assert (rejected["decision"], rejected["decided_by"], rejected["reason"]) == ("rejected", BY, "变化太小")
    # 地毯表的犹豫期勾这次定了、删掉；毛毯表那一条还在
    assert [r["table_id"] for r in ctx.db.q("SELECT table_id FROM store_tick_pending")] == [blanket_id]
    assert rug_tables.table_of(ctx, "S01")["accepted_at"]
    # 按钮行：勾取消、备注写结果
    row = fake.bitable_records[accept]
    assert row[RUG_COL] is False and row[candidates.CHECK_FIELD] is False
    assert row[candidates.NOTE_FIELD].startswith("上次选款完成 ") and "选中 2 · 没选 1" in row[candidates.NOTE_FIELD]
    # 毛毯结论一点没动
    _blanket_untouched(ctx, [a, b, c, d])
    candidates.sync(ctx)
    assert fake.bitable_records[_rug_record(ctx, b)][candidates.STATE_FIELD] == candidates.STATE_REJECTED
    # 点过选款完成、还有刚进表的待选：表名是【已出完·有新图】，已选张数按地毯结论算
    assert fake.bitable_tables[rug_id]["name"].startswith(candidates.MARK_FINISHED_NEW)
    assert fake.bitable_tables[blanket_id]["name"].startswith(candidates.MARK_FINISHED)


def test_rug_work_blocks_archiving_and_the_rug_table_moves_with_the_task(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a = _pending_assets(ctx)[0]
    _tick(ctx, fake, _rug_record(ctx, a), RUG_COL)
    task = tasks.summaries(ctx)[0]
    assert task["counts"]["rug_ticks"] == 1
    assert any("犹豫期" in reason for reason in shelf.blockers(task, []))
    _due(ctx)
    candidate_stores.process_pending(ctx)
    task = tasks.summaries(ctx)[0]
    assert task["counts"]["rug_canvas_active"] == 1 and task["counts"]["rug_approved"] == 1
    assert any("在扩图" in reason for reason in shelf.blockers(task, []))
    # 自动归档：只选了地毯也算选中过，扩图在途挡住
    done = {**task, "status": "done", "counts": {**task["counts"], "pending_selection": 0}}
    assert "在扩图" in shelf.auto_block(done, {"accepted_at": now_iso()}, None, scenes_on=True)
    with pytest.raises(Exception, match="在扩图"):
        shelf.archive(ctx, "S01", by=BY, force=True)
    # 扩完了：能归档，地毯表跟着毛毯表挪进同一个归档文件夹，调出来一起挪回去
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_items SET canvas_state = 'done'")
        conn.execute("UPDATE bg_tasks SET status = 'done' WHERE status IN ('starting', 'running')")
    shelf.archive(ctx, "S01", by=BY, force=True)
    rug_id, blanket_id = _rug_table(ctx), _blanket_table(ctx)
    home_folder = fake.bitable_parents[rug_id]
    assert rug_tables.pending_moves(ctx) == [{"seed_id": "S01", "table_id": rug_id, "want": shelf.FOLDER_IN}]
    candidates.sync(ctx)
    assert rug_tables.table_of(ctx, "S01")["folder_state"] == shelf.FOLDER_IN
    assert fake.bitable_parents[rug_id] == fake.bitable_parents[blanket_id] != home_folder
    shelf.restore(ctx, "S01", by=BY)
    candidates.sync(ctx)
    assert rug_tables.table_of(ctx, "S01")["folder_state"] == shelf.FOLDER_ROOT
    assert fake.bitable_parents[rug_id] == fake.bitable_parents[blanket_id] == home_folder


def _snapshot(fake, table_id: str) -> str:
    return json.dumps(
        {
            "table": fake.bitable_tables[table_id],
            "views": fake.bitable_views[table_id],
            "records": {r: fake.bitable_records[r] for r in _records(fake, table_id)},
        },
        sort_keys=True,
        ensure_ascii=False,
    )


def test_old_task_blanket_table_is_untouched_until_a_rug_table_is_added(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, rug_on=False)
    blanket_id = _blanket_table(ctx)
    before, sent = _snapshot(fake, blanket_id), len(fake.requests)
    # 开关打开（只给之后上传的任务自动建）：老任务没有地毯表，它的毛毯表一格都不改
    set_config(home, "rug.enabled", True)
    set_config(home, "rug.since", "2099-01-01T00:00:00+00:00")
    ctx = reopen(home)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    assert rug_tables.table_of(ctx, "S01") is None and not rug_tables.mirrored(ctx, blanket_id)
    assert _snapshot(fake, blanket_id) == before
    assert not [r for r in fake.requests[sent:] if blanket_id in r["path"]]
    # 任务列表给「加地毯表」，链接只有「候选表」
    item = ui.tasks_view(ctx)["items"][0]
    assert {"action": ui.ACTION_RUG_ADD, "label": "加地毯表", "style": "default", "seed": "S01"} in item["actions"]
    assert [link["label"] for link in item["links"] if "候选表" in link["label"]] == ["候选表"]
    out = rug_tables.add_table(ctx, "S01", by=BY)
    assert out["added"] is True and out["table_id"] is None and out["waiting"] is None
    assert rug_tables.table_of(ctx, "S01")["wanted_by"] == BY
    candidates.sync(ctx)
    rug_id = _rug_table(ctx)
    # 毛毯表顺带升级：「地毯已选」「店铺键」，「N店已选」按店铺键筛、卡片放上「地毯已选」，后缀改「毛毯候选」
    assert rug_tables.mirrored(ctx, blanket_id)
    assert {rug_tables.BLANKET_MIRROR_FIELD, rug_tables.KEY_FIELD} <= set(_names(fake, blanket_id))
    named = _views(fake, blanket_id)
    for column in (COL3, COL4):
        board = named[views.store_board_name(column)]
        assert board["filter_v3"]["conditions"] == [[rug_tables.KEY_FIELD, "intersects", views.store_label(column)]]
        assert fake.visible_names(blanket_id, board["view_name"]) == [
            "素材",
            column,
            label2d.FIELD,
            rug_tables.BLANKET_MIRROR_FIELD,
        ]
    assert rug_tables.KEY_FIELD not in fake.visible_names(blanket_id, "全部")
    assert fake.bitable_tables[blanket_id]["name"].endswith(" 毛毯候选")
    assert fake.bitable_tables[rug_id]["name"].endswith(" 地毯候选")
    # 已经要过了：再加一次不重复
    assert rug_tables.add_table(ctx, "S01", by=BY)["added"] is False
    item = ui.tasks_view(ctx)["items"][0]
    assert [link["label"] for link in item["links"] if "候选表" in link["label"]] == ["毛毯候选表", "地毯候选表"]
    assert ui.ACTION_RUG_ADD not in {action["action"] for action in item["actions"]}
    assert any(line.startswith("地毯：待选 ") for line in item["lines"])
    assert not rug_tables.has_work(ctx)


def test_rug_assets_are_not_counted_on_the_blanket_side(home, fake, seed_image, monkeypatch) -> None:
    ctx, calls = _setup(home, fake, seed_image, monkeypatch, grace=0)
    a = _pending_assets(ctx)[0]
    _tick(ctx, fake, _rug_record(ctx, a), RUG_COL)
    before = tasks.summaries(ctx)[0]["counts"]
    marks = candidates.name_marks(ctx)
    rug_id = _make_rug(ctx, a, {"s3rug": "chosen"})
    # 地毯素材不是裂变图：毛毯的出图张数、选中张数、表名前缀都不算它；地毯另有 rug_* 计数
    after = tasks.summaries(ctx)[0]["counts"]
    assert (after["images"], after["approved"]) == (before["images"], before["approved"])
    assert after["rug_approved"] == 1 and after["rug_canvas_active"] == 0
    assert candidates.name_marks(ctx) == marks
    # 毛毯表顶的套图行也不列地毯素材的套图（就算以后「选中的款」的查询带上了它）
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
    ctx, calls = _setup(home, fake, seed_image, monkeypatch)
    a, b = _pending_assets(ctx)[:2]
    rid = _rug_record(ctx, a)
    # 事件漏掉了：巡检整张读地毯表，漏掉的勾当场交扩图（at 是记录最后修改的时刻）
    fake.bitable_records[rid][RUG_COL] = True
    fake.bitable_modifiers[rid] = "ou_picker"
    fake.bitable_modified_at[rid] = 1793000000000
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    out = candidate_stores.poll(ctx)
    assert out["rug"]["S01"]["selected"] == [a]
    at = dt.datetime.fromtimestamp(1793000000, tz=dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert calls == [("queue", a, ["s3rug"], BY, at)]
    # 犹豫期里的勾巡检不提前定
    _tick(ctx, fake, _rug_record(ctx, b), RUG_COL)
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, candidate_stores.TICKS_META)
    candidate_stores.poll(ctx)
    assert len(calls) == 1
    # 按钮行的事件也漏了：巡检回读到勾着，照样做
    rug_id = _rug_table(ctx)
    accept = ctx.db.scalar(
        "SELECT record_id FROM candidate_actions WHERE table_id = ? AND kind = ?", (rug_id, rug_tables.KIND_ACCEPT)
    )
    fake.bitable_records[accept][candidates.CHECK_FIELD] = True
    fake.bitable_modifiers[accept] = "ou_picker"
    assert candidates.kick_controls(ctx)
    polled = candidates.poll_controls(ctx)
    assert polled["rug"]["accepted"] == ["S01"] and polled["started"] == []
    assert fake.bitable_records[accept][candidates.CHECK_FIELD] is False
    # 清理旧数据：图在地毯表里的行跟着删；整个任务删掉时连地毯表
    gone = _pending_assets(ctx)[-1]
    record = _rug_record(ctx, gone)
    assert candidates.delete_rows(ctx, [gone])["rug"]["deleted"] == 1
    assert record not in fake.bitable_records and _rug_record(ctx, gone) is None
    everything = [r["asset_id"] for r in ctx.db.q("SELECT asset_id FROM candidate_rows")]
    assert candidates.delete_rows(ctx, everything, seeds=["S01"])["rug"]["tables"] == 1
    assert rug_id not in fake.bitable_tables and rug_tables.table_of(ctx, "S01") is None
    assert ctx.db.scalar("SELECT COUNT(*) FROM rug_rows") == 0
