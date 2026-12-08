"""5店 / 6店接入这条流水线（2026-11-13）：本机 temu.stores 配六家店（s5 / s6 排在最后，货号 WMT / LMT），
mooya 租户 ai_temu_deerflow 里同 key、同店名的店铺行。精作款（ai_temu）5店 / 6店的货号带店号开头（05MT / 06MT），
查款认得（见 test_lookup）。

- 已有的候选表补上两列，按配置顺序 1店 → 6店重摆列和画册卡片，多出「5店已选」「6店已选」，公式列「算已选」也看新店的勾。
- 勾 5店：在 ai_temu_deerflow 按 WMT 续号，交套图、上架单都用这个货号，上架单交给 mooya 的 s5。
- 仪表盘第一排 6 张店铺选中卡占满一行，「今天选中」合计换到第二行，后面的组件整体往下挪、互不重叠。
"""

from __future__ import annotations

import datetime as dt

import httpx
import pytest

from conftest import reopen, set_config
from podflow import books, candidate_stores, candidates, dashboard, feishu, feishu_table, label2d, scenes, store, stores, temu, views
from podflow.worker import Worker
from test_auto_listing import _auto_home, _pending_asset, _tick
from test_candidate_views import _field, _views
from test_dashboard import NOON, _arrange
from test_dashboard import STORES as DASHBOARD_STORES
from test_dashboard import _home as _dashboard_home
from test_dashboard import _run as _dashboard_run
from test_dashboard import _week as _dashboard_week
from test_four_stores import COL1, COL2, D1, D2, FOUR, _with_brand
from test_mooya_listing import S3, S4, _created_listings
from test_pipeline import bootstrap
from test_store_boards import _assert_store_board, _pick_formula, _table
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

COL5 = "5店 毛毯POD 5店"
COL6 = "6店 毛毯POD 6店"
SIX = [
    *FOUR,
    {"key": "s5", "label": "5店", "name": "毛毯POD 5店", "prefix": "WMT", "shop_id": "20035566", "template_detail_id": "8005"},
    {"key": "s6", "label": "6店", "name": "毛毯POD 6店", "prefix": "LMT", "shop_id": "20035620", "template_detail_id": "8006"},
]
# mooya 租户 ai_temu_deerflow 里的 5店 / 6店：交付工作台不出按钮
D5 = {"key": "s5", "label": "5店", "name": "毛毯POD 5店", "column": COL5, "prefix": "WMT", "enabled": True, "ui": False}
D6 = {"key": "s6", "label": "6店", "name": "毛毯POD 6店", "column": COL6, "prefix": "LMT", "enabled": True, "ui": False}


def test_existing_tables_get_store_five_and_six(home, fake, seed_image) -> None:
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    set_config(home, "temu.stores", FOUR)
    ctx = reopen(home)
    candidates.sync(ctx)
    # 线上是四家店：在后面加上 5店 / 6店，这张表要补两列、两个画册，重摆
    set_config(home, "temu.stores", SIX)
    ctx = reopen(home)
    assert [p["table_id"] for p in candidate_stores.pending_tables(ctx)] == [table_id]
    candidates.sync(ctx)
    assert candidate_stores.present(ctx, table_id) == [COL1, COL2, COL3, COL4, COL5, COL6]
    assert candidate_stores.pending_tables(ctx) == [] and not candidate_stores.layout_pending(ctx, table_id)
    assert fake.visible_names(table_id, "全部")[:10] == [
        "素材",
        "缩略图",
        COL1,
        COL2,
        COL3,
        COL4,
        COL5,
        COL6,
        label2d.FIELD,
        candidate_stores.CODE_FIELD,
    ]
    for board in ("全部画册", "已选中", "待选"):
        assert fake.visible_names(table_id, board)[1:8] == [COL1, COL2, COL3, COL4, COL5, COL6, label2d.FIELD]
    assert list(_views(fake, table_id))[-2:] == ["5店已选", "6店已选"]
    for column in (COL5, COL6):
        _assert_store_board(fake, table_id, column)
    formula = _pick_formula(fake, table_id)
    for column in (COL5, COL6):
        assert f"$field[{_field(fake, table_id, column)['field_id']}]" in formula


def _drop_boards(fake, ids: dict, table_id: str, columns: tuple[str, ...]) -> None:
    """装成这几家店的画册没建成：飞书里没有这几个画册，记下的视图 id 里也没有。"""
    names = {views.store_board_name(c) for c in columns}
    fake.bitable_views[table_id] = [v for v in fake.bitable_views[table_id] if v["view_name"] not in names]
    for column in columns:
        ids.pop(f"{views.STORE_KEY_PREFIX}{column}", None)


def test_table_missing_store_boards_gets_them(home, fake, seed_image) -> None:
    # 从建画册超时的「候选表模板」复制出来的表（2026-11-13 W46）：六家店的列、视图版本都是新的，只缺 5店 / 6店画册，
    # 不能当成已经摆好，下一次同步补上
    set_config(home, "table.views", True)
    ctx = _candidates(home, fake, seed_image)
    table_id = _table(ctx)
    set_config(home, "temu.stores", SIX)
    ctx = reopen(home)
    candidates.sync(ctx)
    assert candidates._views_pending(ctx) == []
    meta = candidates._views_meta(ctx)
    _drop_boards(fake, meta["done"][table_id], table_id, (COL5, COL6))
    candidates._save_views_meta(ctx, meta)
    assert [p["table_id"] for p in candidates._views_pending(ctx)] == [table_id]
    candidates.sync(ctx)
    assert candidates._views_pending(ctx) == []
    for column in (COL5, COL6):
        _assert_store_board(fake, table_id, column)
    assert set(views.store_boards(candidates.view_ids(ctx, table_id))) == {COL1, COL2, COL3, COL4, COL5, COL6}


def test_week_template_retries_boards_after_a_timeout(home, fake, seed_image, monkeypatch) -> None:
    # 周表格的「候选表模板」补店铺列成功、建画册时超时：店铺列已经记上，画册还缺，要接着重试，不能当成已经跟上
    ctx, _picked = _weekly(home, seed_image, **{"temu": {"enabled": True, "stores": FOUR}})
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    assert books._candidate_templates(ctx) == []
    set_config(home, "temu.stores", SIX)
    ctx = reopen(home)
    week = books.book(ctx, "2026-W44")["templates"]["candidate"]["table_id"]
    real = candidates.ensure_views

    def timeout_on_week(api, info, table_id, layout, **kwargs):
        if table_id == week:
            raise httpx.ReadTimeout("The read operation timed out")
        return real(api, info, table_id, layout, **kwargs)

    monkeypatch.setattr(candidates, "ensure_views", timeout_on_week)
    errors: list[dict] = []
    with feishu.Client(ctx) as api:
        assert books.prepare(ctx, api, errors)["candidate_templates"] == ["template"]
    failed = books.book(ctx, "2026-W44")["templates"]["candidate"]
    assert errors and failed["views_attempts"] == 1
    assert {COL5, COL6} <= set(failed["stores"]) and not {COL5, COL6} & set(views.store_boards(failed["views"]))
    assert [label for label, _info, _meta in books._candidate_templates(ctx)] == ["2026-W44"]
    monkeypatch.setattr(candidates, "ensure_views", real)
    errors = []
    with feishu.Client(ctx) as api:
        assert books.prepare(ctx, api, errors)["candidate_templates"] == ["2026-W44"]
    assert errors == [] and books._candidate_templates(ctx) == []
    fixed = books.book(ctx, "2026-W44")["templates"]["candidate"]
    assert set(views.store_boards(fixed["views"])) == {COL1, COL2, COL3, COL4, COL5, COL6}
    names = {v["view_name"] for v in fake.bitable_views[week]}
    assert {"5店已选", "6店已选"} <= names


def test_tick_store_five_reserves_wmt_and_lists_through_mooya(home, fake, seed_image) -> None:
    _auto_home(home, fake, stores_on=("s1", "s2", "s3", "s4", "s5", "s6"))
    set_config(home, "temu.stores", _with_brand(SIX))
    set_config(home, "temu.engine", "mooya")
    fake.temu_stores["ai_temu_deerflow"] = [D1, D2, S3, S4, D5, D6]
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    candidates.sync(ctx)
    asset_id = _pending_asset(ctx)
    out = _tick(ctx, fake, _record(ctx, asset_id), COL5)
    assert out["stores"]["selected_rows"] == [asset_id]
    assert [(r["store_key"], r["code"]) for r in stores.rows(ctx, asset_ids=[asset_id])] == [("s5", "WMT0001")]
    assert set(fake.mooya_code_last) == {("ai_temu_deerflow", "WMT")}
    scenes.sync(ctx)
    jobs = [j for j in fake.mooya_jobs.values() if j["meta"].get("client_ref", "").startswith("WMT")]
    assert [j["meta"]["client_ref"] for j in jobs] == ["WMT0001"]
    feishu_table.sync(ctx)
    temu.sync(ctx)
    assert [(b["store"], b["code"]) for b in _created_listings(fake)] == [("s5", "WMT0001")]
    feishu_table.sync(ctx)
    selected = fake.bitable_records[_selected_record(ctx, asset_id)]
    assert selected["店铺"] == [COL5] and selected["货号"] == "WMT0001"


def _no_overlap(board: dict) -> None:
    cells: set[tuple[int, int]] = set()
    for block in board["blocks"]:
        pos = block["position"]
        for cell in ((x, y) for x in range(pos["x"], pos["x"] + pos["w"]) for y in range(pos["y"], pos["y"] + pos["h"])):
            assert cell not in cells, block["name"]
            cells.add(cell)


def test_dashboard_built_before_a_new_store_is_rebuilt(home, fake, seed_image) -> None:
    # 加店前就建好的那天的仪表盘（2026-11-12 / 11-13）：组件和现在该有的不一样了，删掉照新的重建；只在末尾补店铺卡会压在
    # 原来的「今天选中」合计卡上
    ctx, _ = _dashboard_home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)
    _dashboard_run(ctx)
    app = _dashboard_week(ctx)[0]["app_token"]
    (old,) = fake.bitable_dashboards[app]
    old_id, old_count = old["dashboard_id"], len(old["blocks"])
    set_config(home, "temu.stores", [*DASHBOARD_STORES, SIX[4]])
    ctx = reopen(home)
    # 已经定稿的那天不重建（加店前没有这家店），也不在末尾补店铺卡
    dashboard._save_day(ctx, "2026-11-03", finalized_at="2026-11-04T01:00:00+00:00")
    assert dashboard.migrate(ctx, dry_run=True)["upgrade_days"] == []
    _dashboard_run(ctx, NOON + dt.timedelta(minutes=31))
    (same,) = fake.bitable_dashboards[app]
    assert same["dashboard_id"] == old_id and len(same["blocks"]) == old_count
    # 还没定稿的那天：删掉照新的重建
    dashboard._save_day(ctx, "2026-11-03", finalized_at=None)
    assert dashboard.migrate(ctx, dry_run=True)["upgrade_days"] == ["2026-11-03"]
    out = _dashboard_run(ctx, NOON + dt.timedelta(minutes=33))
    assert "error" not in out["days"][0]
    (board,) = fake.bitable_dashboards[app]
    assert board["dashboard_id"] != old_id and len(board["blocks"]) == len(dashboard.blocks(ctx))
    assert "5店选中" in {b["name"] for b in board["blocks"]}
    _no_overlap(board)
    # 重跑不再动
    _dashboard_run(ctx, NOON + dt.timedelta(minutes=62))
    assert [b["dashboard_id"] for b in fake.bitable_dashboards[app]] == [board["dashboard_id"]]
    # 店铺配置写错了（doctor 报）：不因为组件对不上去删仪表盘
    set_config(home, "temu.stores", [{"key": "bad key"}])
    ctx = reopen(home)
    assert dashboard.migrate(ctx, dry_run=True)["upgrade_days"] == []


def test_dashboard_puts_six_store_cards_in_one_row(home, fake, seed_image) -> None:
    _dashboard_home(home, seed_image)
    set_config(home, "temu.stores", SIX)
    ctx = reopen(home)
    blocks = dashboard.blocks(ctx)
    assert len(blocks) == 39
    picks = blocks[1:8]
    assert [b.name for b in picks] == [
        "1店选中",
        "2店选中",
        "3店选中",
        "4店选中",
        "5店选中",
        "6店选中",
        "今天选中（款，交去做套图）",
    ]
    assert [b.position for b in picks[:6]] == [(2 * i, 1, 2, 2) for i in range(6)]
    assert picks[6].position == (0, 3, 12, 2)
    assert blocks[8].position[1] == 5
    cells: set[tuple[int, int]] = set()
    for block in blocks:
        x, y, w, h = block.position
        for cell in ((cx, cy) for cx in range(x, x + w) for cy in range(y, y + h)):
            assert cell not in cells, block.name
            cells.add(cell)
