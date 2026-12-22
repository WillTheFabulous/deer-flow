"""表格同步里「循环外读一次」的几处（2026-12-22，feature-plans/pod-table-sync-perf 的 A0 / A / B / D2）。

线上一轮表格同步 50–174 分钟，查下来是循环里反复读同一份东西：补「可编辑」时每轮逐个重试早就不存在的表名（A0）；
比对选中行的店铺列 / 货号时，三万多行每行把 583 KB 的店铺列元数据整份读三遍、逐行查货号（A）；回读候选表、地毯表时
也是逐表、逐行读元数据（B）；写「选中的款」时每天一份、每份逐行查一次素材归哪天（D2，到点的勾因此卡了 5 个多小时）。
这里数读了几次、写了几次，结果要和逐行算的一样。
"""

from __future__ import annotations

import pytest

from conftest import make_png, set_config
from podflow import books, candidate_stores, candidates, feishu, feishu_table, rug_tables, stores, temu, views
from podflow.stages import seed as seedmod
from podflow.util import now_iso
from test_rug_tables import RUG_COL, _blanket_record, _blanket_table, _event, _make_rug, _pending_assets, _rug_record
from test_rug_tables import _setup as _rug_setup
from test_rug_tables import _tick as _rug_tick
from test_store_boards import _picked_two, _table
from test_temu import COL3, COL4, _record, spawned  # noqa: F401 - spawned 是夹具
from test_weekly_books import _editor_rules, _template_with_fit, _weekly

pytestmark = pytest.mark.usefixtures("spawned")


def _count(monkeypatch, module, name: str) -> list[tuple]:
    """把 module.name 换成照样调原函数、记下每次参数的包装：返回调用记录。"""
    real = getattr(module, name)
    calls: list[tuple] = []

    def counted(*args, **kwargs):
        calls.append(args[1:])
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, counted)
    return calls


# ---------------------------------------------------------------- A0：补「可编辑」


def _book(home, fake, seed_image):
    """周表格 W44：开着高级权限，当天的「选中的款」和这个任务的候选表都在里面、编辑者可编辑。"""
    ctx, _ = _weekly(home, seed_image)
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    book = books.book(ctx, "2026-W44")
    assert fake.bitable_advanced[book["app_token"]] is True
    return ctx, book


def _role_puts(fake, app: str) -> int:
    return sum(1 for method, api in fake.bitable_calls if method == "PUT" and api.startswith(f"/base/v3/bases/{app}/roles/"))


def test_editor_grant_retry_drops_gone_tables_and_writes_once(home, fake, seed_image) -> None:
    """表已经没有的（改名、删了：规则键是表名）和已经可编辑的直接划掉，剩下的合成一次写，读回来核对后清掉记录。"""
    ctx, book = _book(home, fake, seed_image)
    app = book["app_token"]
    locked = books.day_info(ctx, "2026-10-27")["table_name"]
    _editor_rules(fake, app)[locked] = {"perm": "read_only"}
    editable = fake.bitable_tables[candidates.table_info(ctx, "S01")["table_id"]]["name"]
    assert _editor_rules(fake, app)[editable] == books.EDIT_RULE
    gone = [f"【已出完】S9{n} 改名之前 候选" for n in range(3)]
    book["editor_grants"] = [*gone, editable, locked]
    book["editor_grant_error"] = "KeyError: 上一次没补上"
    books.save_book(ctx, book)
    assert books.has_work(ctx)

    before = _role_puts(fake, app)
    with feishu.Client(ctx) as api:
        out = books.prepare(ctx, api, [])
    assert _role_puts(fake, app) - before == 1
    rules = _editor_rules(fake, app)
    assert rules[locked] == books.EDIT_RULE and rules[editable] == books.EDIT_RULE
    assert not set(gone) & set(rules)
    after = books.book(ctx, "2026-W44")
    assert not {"editor_grants", "editor_grant_error", "editor_grant_failed_at"} & set(after)
    assert out["editor_grants"] == {"2026-W44": {"granted": [locked], "dropped": gone}}
    assert not books.has_work(ctx)


def test_editor_grant_retry_stops_after_one_failed_write(home, fake, seed_image) -> None:
    """合起来的那一次写失败：还在的表名留着、记下原因，一小时内不再试；已经没有的表名照样划掉。"""
    ctx, book = _book(home, fake, seed_image)
    app = book["app_token"]
    locked = books.day_info(ctx, "2026-10-27")["table_name"]
    _editor_rules(fake, app)[locked] = {"perm": "read_only"}
    book["editor_grants"] = ["【已出完】S90 改名之前 候选", locked]
    books.save_book(ctx, book)
    fake.bitable_fail.add(("PUT", "/roles/"))

    before = _role_puts(fake, app)
    with feishu.Client(ctx) as api:
        books.prepare(ctx, api, [])
        assert _role_puts(fake, app) - before == 1
        after = books.book(ctx, "2026-W44")
        assert after["editor_grants"] == [locked]
        assert after["editor_grant_error"] and after["editor_grant_failed_at"]
        assert not books.has_work(ctx)
        books.prepare(ctx, api, [])
    assert _role_puts(fake, app) - before == 1
    fake.bitable_fail.clear()


# ---------------------------------------------------------------- A：选中行的店铺列与货号


def test_store_cells_read_the_column_meta_once(home, fake, seed_image, monkeypatch) -> None:
    """比对选中行的店铺列 / 货号：店铺列元数据一轮只读一次，店铺记录一张表一次查完，格子和逐行算的一样。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    table_id = _table(ctx)
    # 装成程序还没写过：这一款的原图行（和套图行）都要写
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM candidate_codes")
        conn.execute("DELETE FROM candidate_scene_codes")
    by_column = candidate_stores.column_map(ctx)
    keys = {r["store_key"] for r in stores.rows(ctx, asset_ids=[asset_id])}
    expected = {c: by_column[c].key in keys for c in candidate_stores.present(ctx, table_id)}
    assert candidate_stores.has_code_column(ctx, table_id)
    expected[candidate_stores.CODE_FIELD] = stores.codes_text(ctx, asset_id)
    assert expected[COL3] and expected[COL4] and expected[candidate_stores.CODE_FIELD]

    reads = _count(monkeypatch, candidate_stores, "_meta")
    listings = _count(monkeypatch, stores, "rows")
    changes = candidate_stores._changes(ctx)
    assert len(reads) == 1 and len(listings) <= len(candidate_stores._MIRRORS)
    items = changes[table_id]
    assert items and {item["asset_id"] for item in items} == {asset_id}
    assert all(item["cells"] == expected for item in items)


# ---------------------------------------------------------------- B：回读候选表、逐表判断


def test_reading_a_table_reads_the_column_meta_once(home, fake, seed_image, monkeypatch) -> None:
    """回读一张候选表的勾（_read_picks）、几行的勾（_read_records）：店铺列只取一次，不是每行读一遍元数据。"""
    ctx, asset_id = _picked_two(home, fake, seed_image)
    table_id = _table(ctx)
    record = _record(ctx, asset_id)
    info = feishu_table.base(ctx)
    reads = _count(monkeypatch, candidate_stores, "_meta")
    with feishu.Client(ctx) as api:
        checks, _reasons, picks, _labels = candidates._read_picks(ctx, api, info, table_id)
        assert len(checks) > 1 and checks[record] and picks[record] == ["s3", "s4"]
        assert len(reads) == 1
        reads.clear()
        got = candidates._read_records(ctx, api, info, table_id, sorted(checks))
    assert got[record]["checked"] and len(got) == len(checks)
    assert len(reads) == 1


def _second_table(ctx, tmp_path, like: str) -> str:
    """再登记一张参考图，装作它的候选表也建好了：店铺列、列版本、默认视图都和 like 那张一样，只差按店铺列摆视图。"""
    path = tmp_path / "second.png"
    path.write_bytes(make_png(7))
    seed = seedmod.add_seed(ctx, path, source_ref="测试参考图 2")
    table_id = "tblSecond"
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO candidate_tables(seed_id, table_id, created_at, updated_at) VALUES(?, ?, ?, ?)",
            (seed["seed_id"], table_id, now, now),
        )
    candidate_stores.mark_done(ctx, table_id, [s["field_name"] for s in candidate_stores.specs(ctx)])
    candidates._fields_done(ctx, table_id)
    candidates._views_done(ctx, table_id, dict(candidates._views_meta(ctx)["done"][like]))
    return table_id


def test_per_table_checks_read_the_column_meta_once(home, fake, seed_image, monkeypatch, tmp_path) -> None:
    """开着的候选表（_open_tables）、要重摆视图的表（_views_pending）：几张表都只读一两次元数据，结果照旧。"""
    set_config(home, "table.views", True)
    ctx, _asset_id = _picked_two(home, fake, seed_image)
    first = _table(ctx)
    second = _second_table(ctx, tmp_path, first)
    assert views.enabled(ctx)
    reads = _count(monkeypatch, candidate_stores, "_meta")
    assert {t["table_id"] for t in candidate_stores._open_tables(ctx)} == {first, second}
    assert len(reads) == 1
    reads.clear()
    assert {p["table_id"] for p in candidates._views_pending(ctx)} == {second}
    assert len(reads) <= 2


# ---------------------------------------------------------------- D2：写「选中的款」


def test_writing_selected_rows_resolves_days_once(home, fake, seed_image, monkeypatch) -> None:
    """勾了店铺当场写「选中的款」（write_now）：素材归哪天整表读一次、各份共用；已经有归属的任务不再逐份、逐行回库查。"""
    ctx, _calls = _rug_setup(home, fake, seed_image, monkeypatch, grace=0, rug_on=False)
    asset_id = _pending_assets(ctx)[0]
    record = _blanket_record(ctx, asset_id)
    fake.bitable_records[record][COL3] = True
    fake.bitable_modifiers[record] = "ou_picker"
    assert _event(ctx, _blanket_table(ctx), record)["stores"]["selected_rows"] == [asset_id]
    feishu_table.sync(ctx)
    assert ctx.db.scalar("SELECT record_id FROM table_rows WHERE asset_id = ?", (asset_id,))
    assert len(books.scopes(ctx)) >= 2

    scans = _count(monkeypatch, books, "asset_seeds")
    places = _count(monkeypatch, books, "place")
    out = temu.write_now(ctx, [asset_id])
    assert "write_error" not in out
    assert len([c for c in scans if not c]) == 1 and places == []


# ---------------------------------------------------------------- B：地毯表


def test_rug_cell_changes_read_the_meta_once(home, fake, seed_image, monkeypatch) -> None:
    """地毯选中的行：地毯表的列元数据一轮只读一次，地毯素材的店铺记录一次查完，货号照旧。"""
    ctx, _calls = _rug_setup(home, fake, seed_image, monkeypatch, grace=0)
    a, b, c = _pending_assets(ctx)[:3]
    for asset in (a, b, c):
        assert _rug_tick(ctx, fake, _rug_record(ctx, asset), RUG_COL)["rug"]["stores"]["selected"]
    rug_b = _make_rug(ctx, b, {"s3rug": "chosen"}, rug_id="IMG99001")
    rug_c = _make_rug(ctx, c, {"s3rug": "in_box"}, rug_id="IMG99002")
    texts = {b: stores.codes_text(ctx, rug_b), c: stores.codes_text(ctx, rug_c)}
    assert texts == {b: "DTA0011", c: "DTA0021"}

    reads = _count(monkeypatch, rug_tables, "_meta")
    listings = _count(monkeypatch, stores, "rows")
    changes = rug_tables._cell_changes(ctx)
    assert len(reads) == 1 and len(listings) == 1
    items = {item["asset_id"]: item["cells"] for group in changes.values() for item in group}
    assert {asset: items[asset][rug_tables.CODE_FIELD] for asset in (b, c)} == texts
    assert items[b][RUG_COL] is True and items[c][RUG_COL] is True
