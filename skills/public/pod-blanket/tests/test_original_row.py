"""候选表的原图案行（table.original_row，2026-11-04 用户定）：按钮行下面一行「【原图】S01 名字」，缩略图是这个任务的
原图案（提取过平面图案就是图案，否则是上传的参考图），「类型」是「原图」，画册「待选」靠它筛进来、按「排序」排第一张；
勾了不处理，验收、套图都不碰它。之前建的表（字段版本 4、视图版本 7）和周表格里的「候选表模板」同步时升上来。"""

from __future__ import annotations

import pytest

from conftest import make_png, reopen, set_config
from podflow import books, candidates, cli, feishu, feishu_table
from test_candidate_control import _action_id, _ordered, _ready, _table_id, _tick
from test_candidate_views import _field, _pending_filter, _views
from test_candidates import _age_selection, _open_items, _record
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_weekly_books import _named_views, _template_with_fit, _weekly

pytestmark = pytest.mark.usefixtures("spawned")
BY = "feishu:ou_tester"
TYPE = candidates.TYPE_FIELD
ORDER = candidates.ORDER_FIELD


def _thumbs(monkeypatch) -> list[str]:
    """记下原图案行传缩略图时用的是哪张图（存储路径），照样真传。"""
    seen: list[str] = []
    real = candidates._original_thumb

    def thumb(ctx, api, info, seed_id, path):
        seen.append(path)
        return real(ctx, api, info, seed_id, path)

    monkeypatch.setattr(candidates, "_original_thumb", thumb)
    return seen


def _pending_rows(fake, table_id: str) -> list[str]:
    """照画册「待选」的筛选（选款结果是待选，或类型是原图）按「排序」排出来的行。"""
    return [
        r
        for r, f in _ordered(fake, table_id)
        if f.get(candidates.STATE_FIELD) == candidates.STATE_PENDING
        or f.get(TYPE) == candidates.TYPE_ORIGINAL
    ]


def _add_pattern(ctx, version: int = 1) -> str:
    """装成提取过平面图案：存一张图、记进 seed_patterns。"""
    path = f"assets/seeds/S01/pattern-{version}.png"
    (ctx.home / path).parent.mkdir(parents=True, exist_ok=True)
    (ctx.home / path).write_bytes(make_png(9 + version, size=(80, 100)))
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM seed_patterns WHERE seed_id = 'S01'")
        conn.execute(
            "INSERT INTO seed_patterns(seed_id, path, version, created_at, updated_at)"
            " VALUES('S01', ?, ?, '2026-11-04T00:00:00+00:00', '2026-11-04T00:00:00+00:00')",
            (path, version),
        )
    return path


def test_original_row_leads_the_pending_gallery(home, fake, seed_image, monkeypatch) -> None:
    seen = _thumbs(monkeypatch)
    ctx = _ready(home, seed_image)
    table_id = _table_id(ctx)
    original_id = _action_id(ctx, candidates.KIND_ORIGINAL)
    row = fake.bitable_records[original_id]
    # 没提取过平面图案：用上传的参考图，说明里写明
    original_path = ctx.db.scalar("SELECT original_path FROM seeds WHERE seed_id = 'S01'")
    assert seen == [original_path]
    assert row["素材"] == "【原图】S01"
    assert row[TYPE] == candidates.TYPE_ORIGINAL
    assert row["改了什么"] == candidates.ORIGINAL_NOTE_UPLOAD
    (cell,) = row[candidates.THUMB_FIELD]
    assert fake.bitable_files[cell["file_token"]]["file_name"] == "S01_原图.jpg"
    assert row[ORDER] == candidates.ORDER_ORIGINAL
    # 选款结果是空的：「全部画册」「已选中」「N店已选」都不放它；「待选」靠「类型」把它筛进来，排第一张
    assert not row.get(candidates.STATE_FIELD) and not row.get(candidates.CHECK_FIELD)
    assert _views(fake, table_id)["待选"]["property"]["filter_info"] == _pending_filter(fake, table_id)
    pending = _pending_rows(fake, table_id)
    assert pending[0] == original_id and len(pending) > 1
    status = next(t for t in candidates.status(ctx)["tables"] if t["seed_id"] == "S01")
    assert {"kind": "original", "batch_id": None, "ready": True, "note": None} in status["actions"]
    assert not candidates.has_work(ctx)

    # 任务起了名字：这一行跟着改名（缩略图重传一次），原地不动
    assert cli.main(["seed", "name", "S01", "--set", "森林三伙伴", "--by", BY]) == 0
    out = candidates.sync(ctx)
    assert out["top"]["updated"] == 1 and out["top"]["created"] == 0
    assert fake.bitable_records[original_id]["素材"] == f"【原图】{candidates.task_label(ctx, 'S01')}"
    assert "森林三伙伴" in fake.bitable_records[original_id]["素材"]
    assert len(seen) == 2
    assert not candidates.has_work(ctx)


def test_original_row_follows_the_pattern_and_the_switch(
    home, fake, seed_image, monkeypatch
) -> None:
    seen = _thumbs(monkeypatch)
    ctx = _ready(home, seed_image)
    original_id = _action_id(ctx, candidates.KIND_ORIGINAL)
    # 提取出平面图案：这一行换成图案（缩略图重传）、说明改成原图案
    set_config(home, "pattern_extract.enabled", True)
    ctx = reopen(home)
    pattern = _add_pattern(ctx)
    assert candidates.has_work(ctx)
    out = candidates.sync(ctx)
    assert out["top"]["updated"] == 1
    assert seen[-1] == pattern
    row = fake.bitable_records[original_id]
    assert row["改了什么"] == candidates.ORIGINAL_NOTE_PATTERN
    assert row[candidates.THUMB_FIELD][0]["file_token"] in fake.bitable_files
    assert not candidates.has_work(ctx)
    # 重新提取（版本 2）：再换一次
    pattern = _add_pattern(ctx, version=2)
    assert candidates.sync(ctx)["top"]["updated"] == 1
    assert seen[-1] == pattern
    # 关掉 table.original_row：这一行删掉，按钮行照旧
    set_config(home, "table.original_row", False)
    ctx = reopen(home)
    out = candidates.sync(ctx)
    assert out["top"]["deleted"] == 1
    assert original_id not in fake.bitable_records
    assert _action_id(ctx, candidates.KIND_ORIGINAL) is None
    assert _action_id(ctx, candidates.KIND_ACCEPT)
    assert not candidates.has_work(ctx)


def test_ticking_the_original_row_does_nothing(
    home,
    fake,
    seed_image,
    spawned,  # noqa: F811
) -> None:
    ctx = _ready(home, seed_image)
    table_id = _table_id(ctx)
    original_id = _tick(ctx, fake, candidates.KIND_ORIGINAL)
    before = len(spawned)
    # 事件：不当按钮，不拉后台、不取消勾
    out = candidates.control_event(
        ctx,
        file_token=feishu_table.base(ctx)["app_token"],
        table_id=table_id,
        record_ids=[original_id],
        by="feishu:ou_evt",
    )
    assert out == {"ignored": "改的不是按钮行"}
    # 巡检：只回读按钮行，原图案行不在里面
    out = candidates.poll_controls(ctx)
    assert out["started"] == [] and out["errors"] == []
    assert out["checked"] == ctx.db.scalar(
        "SELECT COUNT(*) FROM candidate_actions WHERE record_id IS NOT NULL AND kind <> 'original'"
    )
    assert len(spawned) == before
    assert candidates.trigger_action(
        ctx,
        None,
        {},
        dict(ctx.db.q1("SELECT * FROM candidate_actions WHERE kind = 'original'")),
        by=BY,
        source="test",
    ) == {"ignored": "原图案行不是按钮", "seed_id": "S01"}
    # 点选款完成：勾着的原图案行不算选中，选中 / 没选中只看候选行
    _age_selection(ctx)
    picked = _open_items(ctx)[0]["subject_id"]
    fake.bitable_records[_record(ctx, picked)]["选中"] = True
    result = candidates.accept(ctx, "S01", by=BY)
    assert result["approved"] == [picked]
    images = ctx.db.scalar("SELECT COUNT(*) FROM candidate_rows WHERE record_id IS NOT NULL")
    assert len(result["approved"]) + len(result["rejected"]) <= images
    assert fake.bitable_records[original_id]["选中"] is True


def _as_v7(ctx, fake, table_id: str) -> str:
    """装成 2026-11-04 前的表（字段版本 4、视图版本 7）：「类型」没有「原图」，「待选」只筛待选，没有原图案行。返回
    原图案行原来的记录号。"""
    table = fake.bitable_tables[table_id]
    kind = next(f for f in table["fields"] if f["field_name"] == TYPE)
    kind["property"] = {"options": [{"name": "小变化", "id": "optOldS"}, {"name": "大变化", "id": "optOldB"}]}
    fields_meta = candidates._fields_meta(ctx)
    fields_meta["versions"][table_id] = 4
    candidates._save_fields_meta(ctx, fields_meta)
    views_meta = candidates._views_meta(ctx)
    views_meta["versions"][table_id] = 7
    candidates._save_views_meta(ctx, views_meta)
    state = _field(fake, table_id, candidates.STATE_FIELD)
    pending = _views(fake, table_id)["待选"]
    pending["property"]["filter_info"] = {
        "conjunction": "and",
        "conditions": [
            {
                "field_id": state["field_id"],
                "operator": "is",
                "value": f'["{next(o["id"] for o in state["property"]["options"] if o["name"] == "待选")}"]',
            }
        ],
    }
    old = _action_id(ctx, candidates.KIND_ORIGINAL)
    fake.bitable_records.pop(old)
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM candidate_actions WHERE kind = 'original'")
        conn.execute("DELETE FROM candidate_orders WHERE record_id = ?", (old,))
    return old


def test_v7_tables_catch_up(home, fake, seed_image) -> None:
    ctx = _ready(home, seed_image)
    table_id = _table_id(ctx)
    old = _as_v7(ctx, fake, table_id)
    assert candidates.has_work(ctx)
    calls = len(fake.bitable_calls)
    out = candidates.sync(ctx)
    # 先升列：「类型」原有选项连 id 带回，补上「原图」
    assert out["fields"] == 1
    kind = next(f for f in fake.bitable_tables[table_id]["fields"] if f["field_name"] == TYPE)
    assert kind["property"]["options"] == [
        {"name": "小变化", "id": "optOldS"},
        {"name": "大变化", "id": "optOldB"},
        {"name": candidates.TYPE_ORIGINAL},
    ]
    # 再改「待选」的筛选（前四个视图已经是这一套：不建不删视图），最后建原图案行、排在按钮行下面
    assert out["views"] == 1
    assert _views(fake, table_id)["待选"]["property"]["filter_info"] == _pending_filter(fake, table_id)
    made = fake.bitable_calls[calls:]
    assert not [c for c in made if c[0] in ("POST", "DELETE") and "/views" in c[1]]
    assert out["top"]["created"] == 1
    original_id = _action_id(ctx, candidates.KIND_ORIGINAL)
    assert original_id and original_id != old
    assert _pending_rows(fake, table_id)[0] == original_id
    assert candidates._views_current(candidates._views_meta(ctx), table_id)
    assert candidates._fields_current(candidates._fields_meta(ctx), table_id)
    assert not candidates.has_work(ctx)
    # 「待选」的筛选要等列跟上（「原图」选项还没有时视图不改）
    _as_v7(ctx, fake, table_id)
    fake.bitable_fail.add(("PUT", "/fields/"))
    candidates.sync(ctx)
    assert not candidates._views_current(candidates._views_meta(ctx), table_id)
    assert len(_views(fake, table_id)["待选"]["property"]["filter_info"]["conditions"]) == 1


def test_weekly_candidate_templates_get_the_option_before_the_filter(
    home, fake, seed_image
) -> None:
    ctx, _picked = _weekly(home, seed_image)
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    book = books.book(ctx, "2026-W44")
    # 装成 11-04 前的：模板表格和这本周表格里的「候选表模板」字段版本 4、视图版本 7（「类型」没有「原图」）
    tpl = books.template(ctx)
    holders = [tpl["tables"]["candidate"], book["templates"]["candidate"]]
    for meta in holders:
        kind = next(
            f for f in fake.bitable_tables[meta["table_id"]]["fields"] if f["field_name"] == TYPE
        )
        kind["property"] = {"options": [{"name": "小变化"}, {"name": "大变化"}]}
        meta.update(fields_version=4, views_version=7)
    books._save_template(ctx, tpl)
    books.save_book(ctx, book)
    ctx = reopen(home)
    assert books.has_work(ctx)
    errors: list[dict] = []
    with feishu.Client(ctx) as api:
        out = books.prepare(ctx, api, errors)
    assert errors == [] and out["candidate_templates"] == ["template", "2026-W44"]
    for found in (books.template(ctx)["tables"]["candidate"], books.book(ctx, "2026-W44")["templates"]["candidate"]):
        table_id = found["table_id"]
        names = [o["name"] for o in _field(fake, table_id, TYPE)["property"]["options"]]
        assert names == ["小变化", "大变化", candidates.TYPE_ORIGINAL]
        named = _named_views(fake, table_id)
        assert list(named) == ["全部", "全部画册", "已选中", "待选"]
        assert named["待选"]["property"]["filter_info"] == _pending_filter(fake, table_id)
        assert named["待选"]["cover_fit"] == "fit"
        assert found["fields_version"] == candidates.FIELDS_VERSION
        assert found["views_version"] == candidates.VIEWS_VERSION
    assert not books.has_work(ctx)
    # 只有列没跟上（视图已经是这一版）：也要升，之后从它复制的候选表才有「原图」
    book = books.book(ctx, "2026-W44")
    meta = book["templates"]["candidate"]
    kind = next(f for f in fake.bitable_tables[meta["table_id"]]["fields"] if f["field_name"] == TYPE)
    kind["property"] = {"options": [{"name": "小变化"}, {"name": "大变化"}]}
    meta["fields_version"] = 4
    books.save_book(ctx, book)
    ctx = reopen(home)
    assert books.has_work(ctx)
    with feishu.Client(ctx) as api:
        out = books.prepare(ctx, api, errors)
    assert errors == [] and out["candidate_templates"] == ["2026-W44"]
    names = [o["name"] for o in _field(fake, meta["table_id"], TYPE)["property"]["options"]]
    assert names[-1] == candidates.TYPE_ORIGINAL
    assert books.book(ctx, "2026-W44")["templates"]["candidate"]["fields_version"] == candidates.FIELDS_VERSION
