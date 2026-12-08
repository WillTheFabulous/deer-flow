"""图案下载（2026-11-09 用户要：动销后下载图案交付生产）。

- 「选中的款」：原来的「下载原图」原地改名「下载图案」（列 id、格子不变；模板表格、每本周表格的模板、旧表格、每天的表都改），
  改完整份成批重签；链接签 scenes.pattern_path——mooya 出套图时改过拼错的字（asset_patterns）就是改好的那张，否则是这张裂变图。
  图案换了（改好的那张传上 OSS、或又换回裂变图）就重签。
- 「已上架的款」/ 精作款：新加一列「下载图案」（列版本 4，表格视图摆到货号、主图后面）。这条流水线上的款（有 asset_id）本机签
  同一个文件，下载名「货号_图案.png」；精作款问 mooya 要签好的链接，没有图案的隔一周再问，老 mooya 没有这个接口时这个客户端
  一小时内不再问。链接快到期续签，老表补列后成批重写。
"""

from __future__ import annotations

import datetime as dt
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from conftest import reopen
from podflow import books, feishu, feishu_table, listed_table, packages, scenes, store
from podflow.util import iso, now_iso, utcnow
from test_feishu_table import _approve, _setup
from test_mooya_listing import S1, S3, _ledger_source, _listed_records, _mooya_stores
from test_packages import _zip_names
from test_scenes import _setup as _scenes_setup
from test_temu import _ready, spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_weekly_books import _records, _template_with_fit, _weekly

pytestmark = pytest.mark.usefixtures("spawned")


def _selected_rows(fake, table_id: str) -> dict[str, dict]:
    return {r: fake.bitable_records[r] for r in _records(fake, table_id)}


def _as_old_link_column(fake, table_id: str) -> int:
    """把这张表装成 11-09 之前的样子：链接那一列叫「下载原图」（没有说明），格子里的字也是旧的。返回这一列的位置。"""
    fields = fake.bitable_tables[table_id]["fields"]
    index = next(i for i, f in enumerate(fields) if f["field_name"] == feishu_table.PATTERN_FIELD)
    fields[index] = {"field_name": feishu_table.OLD_PATTERN_FIELD, "type": 15}
    for record_id in _records(fake, table_id):
        row = fake.bitable_records[record_id]
        if feishu_table.PATTERN_FIELD in row:
            cell = row.pop(feishu_table.PATTERN_FIELD)
            row[feishu_table.OLD_PATTERN_FIELD] = {**cell, "text": "下载原图（旧的）"}
    return index


def _disposition(cell: dict) -> str:
    return parse_qs(urlsplit(cell["link"]).query)["response-content-disposition"][0]


def test_old_selected_table_renames_link_column_and_resigns(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx = _setup(home, seed_image)
    store.sync(ctx)
    picked = _approve(ctx, 2)
    feishu_table.sync(ctx)
    info = feishu_table.base(ctx)
    table_id = info["table_id"]
    index = _as_old_link_column(fake, table_id)
    info.pop("pattern_field")
    feishu_table._save_base(ctx, info)
    assert feishu_table.link_field(info) == feishu_table.OLD_PATTERN_FIELD
    assert feishu_table._has_work(ctx)
    calls = len(fake.bitable_calls)
    out = feishu_table.sync(ctx)
    assert out["pattern_field"] == {"action": "renamed", "relink": 2} and out["refreshed"] == 2
    # 原地改名：还是那一列（位置、id 不变），带上说明
    field = fake.bitable_tables[table_id]["fields"][index]
    assert field["field_name"] == feishu_table.PATTERN_FIELD and feishu_table.PATTERN_HELP in field["description"]["text"]
    rows = _selected_rows(fake, table_id)
    assert len(rows) == 2
    for row in rows.values():
        assert feishu_table.OLD_PATTERN_FIELD not in row
        assert row[feishu_table.PATTERN_FIELD]["text"].startswith("下载图案（")
    # 整份重签是成批写的：一次 batch_update，没有逐行 PUT
    made = fake.bitable_calls[calls:]
    assert len([c for c in made if c[1].endswith("/records/batch_update")]) == 1
    assert not [c for c in made if c[0] == "PUT" and "/records/" in c[1]]
    # 签的是哪个文件记下来了（这里都是裂变图本身）；再同步没事做
    signed = {r["key"]: r["path"] for r in ctx.db.q("SELECT key, path FROM pattern_links WHERE kind = 'selected'")}
    paths = {r["asset_id"]: r["path"] for r in ctx.db.q("SELECT asset_id, path FROM assets")}
    assert signed == {a: paths[a] for a in picked}
    assert feishu_table.base(ctx)["pattern_field"] is True
    assert not feishu_table._has_work(ctx)
    again = feishu_table.sync(ctx)
    assert "pattern_field" not in again and again["refreshed"] == 0


def test_selected_link_follows_the_fixed_pattern(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx = _setup(home, seed_image)
    store.sync(ctx)
    (asset_id,) = _approve(ctx, 1)
    feishu_table.sync(ctx)
    table_id = feishu_table.base(ctx)["table_id"]
    (record_id,) = _records(fake, table_id)
    asset_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (asset_id,))
    label = fake.bitable_records[record_id]["素材"]
    # mooya 出套图时改过拼错的字：改好的那张拉回来记进 asset_patterns，还没传上 OSS 时先不换
    fixed = f"assets/scenes/{asset_id}/SS0001/pattern-1234abcd.png"
    now = now_iso()
    with ctx.db.tx() as conn:
        store.save(ctx, conn, ctx.home / fixed, store.ensure_local(ctx, asset_path).read_bytes())
        conn.execute(
            "INSERT INTO asset_patterns(asset_id, set_id, image_id, rev, path, created_at, updated_at)"
            " VALUES(?, 'SS0001', 'pattern', '1234abcd', ?, ?, ?)",
            (asset_id, fixed, now, now),
        )
    from podflow import scenes

    assert scenes.pattern_path(ctx, asset_id) == asset_path
    assert not feishu_table._has_work(ctx)
    store.sync(ctx)
    assert scenes.pattern_path(ctx, asset_id) == fixed
    assert feishu_table._has_work(ctx)
    assert feishu_table.sync(ctx)["refreshed"] == 1
    cell = fake.bitable_records[record_id][feishu_table.PATTERN_FIELD]
    assert "pattern-1234abcd.png" in urlsplit(cell["link"]).path
    # 下载名还是「素材名字.后缀」
    assert f"filename*=UTF-8''{quote(label, safe='')}.png" in _disposition(cell)
    assert ctx.db.scalar("SELECT path FROM pattern_links WHERE kind = 'selected' AND key = ?", (asset_id,)) == fixed
    assert not feishu_table._has_work(ctx)
    # 之后重出的套图没改字（asset_patterns 删掉了）：换回裂变图
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM asset_patterns WHERE asset_id = ?", (asset_id,))
    assert feishu_table._has_work(ctx)
    assert feishu_table.sync(ctx)["refreshed"] == 1
    cell = fake.bitable_records[record_id][feishu_table.PATTERN_FIELD]
    assert "pattern-1234abcd.png" not in urlsplit(cell["link"]).path
    assert not feishu_table._has_work(ctx)


def test_week_templates_and_days_rename_link_column(home, fake, seed_image) -> None:
    ctx, _picked = _weekly(home, seed_image, **{"listing.enabled": True})
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    tpl = books.template(ctx)
    book = books.book(ctx, "2026-W44")
    (day,) = [d for d in books.days(ctx) if d.get("table_id")]
    metas = (tpl["tables"]["selected"], book["templates"]["selected"])
    # 现在建的模板和复制出来的那一天，链接那一列本来就叫「下载图案」
    assert all(m["pattern_field"] is True for m in metas) and day["pattern_field"] is True
    # 装成 11-09 之前建的：三张表都是「下载原图」，记录里没有 pattern_field
    olds = {meta["table_id"]: _as_old_link_column(fake, meta["table_id"]) for meta in metas}
    olds[day["table_id"]] = _as_old_link_column(fake, day["table_id"])
    for meta in metas:
        meta.pop("pattern_field")
    books._save_template(ctx, tpl)
    books.save_book(ctx, book)
    day.pop("pattern_field")
    books.save_day(ctx, day)
    ctx = reopen(home)
    assert feishu_table._has_work(ctx)
    out = feishu_table.sync(ctx)
    assert out["weekly"]["selected_pattern_field"] == ["template", "2026-W44"]
    for table_id, index in olds.items():
        assert fake.bitable_tables[table_id]["fields"][index]["field_name"] == feishu_table.PATTERN_FIELD
    assert books.template(ctx)["tables"]["selected"]["pattern_field"] is True
    assert books.book(ctx, "2026-W44")["templates"]["selected"]["pattern_field"] is True
    assert books.day_info(ctx, day["day"])["pattern_field"] is True
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'selected_templates_pattern_field'") == 1
    # 新的一天从改过名的模板复制：直接是「下载图案」，不用再改
    with feishu.Client(ctx) as api:
        fresh = books.ready_day(ctx, api, "2026-10-28")
    names = [f["field_name"] for f in fake.bitable_tables[fresh["table_id"]]["fields"]]
    assert fresh["pattern_field"] is True and feishu_table.PATTERN_FIELD in names
    assert feishu_table.OLD_PATTERN_FIELD not in names
    # 改名失败满上限不再试，--retry 清零
    found = books.template(ctx)
    found["tables"]["selected"].update(pattern_field=False, pattern_attempts=feishu_table.MAX_ATTEMPTS)
    books._save_template(ctx, found)
    errors: list[dict] = []
    with feishu.Client(ctx) as api:
        assert books.rename_selected_templates(ctx, api, errors) == []
    books.reset_attempts(ctx)
    with feishu.Client(ctx) as api:
        assert books.rename_selected_templates(ctx, api, errors) == ["template"]
    assert errors == []


# ---------------------------------------------------------------- 套图：拉回 mooya 改过字的图案


def test_scenes_keep_the_fixed_pattern_out_of_packages(home, fake, seed_image) -> None:
    """mooya 改过字的那一款：拉回的图里多一张 pattern，记成这一款的图案；不算场景图、不进交付包、不改指纹。之前出完、
    当时没拉的用 `scenes patterns` 补拉（只拉那一张，交付包不重打），重出的一套没改字就换回裂变图。"""
    ctx, picked = _scenes_setup(home, seed_image, approve=2)
    scenes.start(ctx, by="t", seed_id="S01")
    fake.mooya_pattern_jobs = {301}
    scenes.sync(ctx)
    store.sync(ctx)
    sets = scenes.latest_sets(ctx)
    fixed = next(a for a, r in sets.items() if r["mooya_job_id"] == 301)
    other = next(a for a in picked if a != fixed)
    saved = ctx.db.q1("SELECT * FROM asset_patterns WHERE asset_id = ?", (fixed,))
    assert saved["image_id"] == "pattern" and saved["set_id"] == sets[fixed]["set_id"]
    assert scenes.pattern_path(ctx, fixed) == saved["path"] and scenes.pattern_paths(ctx) == {fixed: saved["path"]}
    asset_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (other,))
    assert scenes.pattern_path(ctx, other) == asset_path
    # 场景图张数不算它；交付包还是每款设计图 + 白底图 + 3 张场景图
    assert sets[fixed]["actual"] == 3
    pkg = packages.get(ctx, "S01", "B001")
    assert pkg["file_count"] == 10 and not [n for n in _zip_names(fake, pkg["export_key"]) if "pattern" in n]
    # 补拉：另一款之前出完、当时没拉；mooya 说它也改过字 → 只拉那一张，交付包不用重打
    other_job = sets[other]["mooya_job_id"]
    fake.mooya_pattern_jobs.add(other_job)
    pulled = len(fake.mooya_variants)
    out = scenes.backfill_patterns(ctx)
    assert out["saved"] == [other] and out["kept"] == 1 and out["errors"] == []
    assert [(job, image) for job, image, _v in fake.mooya_variants[pulled:]] == [(other_job, "pattern")]
    assert packages.due(ctx) == []
    store.sync(ctx)
    assert scenes.pattern_path(ctx, other) != asset_path
    # 再跑一次：同一版本不再拉、不再改
    again = scenes.backfill_patterns(ctx)
    assert again["saved"] == [] and again["kept"] == 2 and len(fake.mooya_variants) == pulled + 1
    # 第一款重出了一套、这次没改字：收的时候删掉记录，「下载图案」换回裂变图
    scenes.start(ctx, by="t", asset_ids=[fixed], force=True)
    scenes.sync(ctx)
    assert ctx.db.q1("SELECT * FROM asset_patterns WHERE asset_id = ?", (fixed,)) is None
    assert scenes.pattern_path(ctx, fixed) == ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (fixed,))
    events = [r["event"] for r in ctx.db.q("SELECT event FROM events WHERE event LIKE 'asset_pattern_%' ORDER BY event_id")]
    assert events == ["asset_pattern_saved", "asset_pattern_saved", "asset_pattern_cleared"]


# ---------------------------------------------------------------- 已上架的款 / 精作款


def _ledger(home, fake, seed_image):
    """本机上架的一款进了 mooya 底账（有 asset_id），再加一款 mooya 上做的精作款、一款对不上管线任务的回填老款。"""
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    _mooya_stores(fake)
    _ledger_source(home)
    ctx = reopen(home)
    store.sync(ctx)
    fake.temu_add_listed(
        "ai_temu_deerflow",
        "Deer0001",
        {**S3},
        listedAt="2026-11-01T03:00:00Z",
        snapshot={
            "label": "花园",
            "task": "S01",
            "store": S3["column"],
            "images": [{"n": 1}],
            "main_kind": "其他",
            "origin": {"kind": "deerflow", "asset_id": asset_id, "seed_id": "S01"},
        },
    )
    fake.temu_add_listed("ai_temu", "FLR1103", {**S1}, listedAt="2026-10-30T10:57:00Z")
    fake.temu_add_listed("ai_temu", "FLR0042", {**S1}, listedAt="2026-06-01T03:00:00Z", source="backfill", noPattern=True)
    listed_table.pull(ctx)
    return ctx, asset_id


def _pattern_calls(fake) -> list:
    return [c for c in fake.temu_calls if c[1].endswith("/pattern")]


def _links(ctx) -> dict[str, dict]:
    return {r["key"]: dict(r) for r in ctx.db.q("SELECT * FROM pattern_links WHERE kind = 'listed'")}


def test_listed_rows_get_pattern_links(home, fake, seed_image) -> None:
    ctx, asset_id = _ledger(home, fake, seed_image)
    assert {i["code"] for i in listed_table._patterns_due(ctx)} == {"Deer0001", "FLR1103", "FLR0042"}
    assert listed_table.has_work(ctx)
    feishu_table.sync(ctx)
    records = _listed_records(fake, ctx)
    # 这条流水线上的款：本机签裂变图本身，下载成「货号_图案.png」
    deer = records["Deer0001"][listed_table.F_PATTERN]
    asset_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (asset_id,))
    assert deer["text"] == "Deer0001_图案.png" and urlsplit(deer["link"]).path.endswith(asset_path)
    assert quote("Deer0001_图案.png", safe="") in _disposition(deer)
    # 精作款：mooya 签好的链接；对不上管线任务的老款没有这一格
    assert records["FLR1103"][listed_table.F_PATTERN]["link"].startswith("https://oss.mooya.test/pattern/FLR1103.png")
    assert listed_table.F_PATTERN not in records["FLR0042"]
    links = _links(ctx)
    assert (links["Deer0001"]["source"], links["FLR1103"]["source"]) == ("local", "mooya")
    assert links["FLR0042"]["state"] == "none"
    # 表格视图：货号、主图、下载图案在最前
    table_id = listed_table._meta(ctx)["table_id"]
    assert fake.visible_names(table_id, "全部")[:3] == ["货号", "主图", listed_table.F_PATTERN]
    # 再同步：不再问 mooya（没有图案的一周内不问），也没有要写的
    asked = len(_pattern_calls(fake))
    assert listed_table._patterns_due(ctx) == [] and listed_table._pending(ctx) == []
    feishu_table.sync(ctx)
    assert len(_pattern_calls(fake)) == asked
    week_ago = iso(utcnow() - dt.timedelta(days=8))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE pattern_links SET checked_at = ? WHERE key = 'FLR0042'", (week_ago,))
    assert [i["code"] for i in listed_table._patterns_due(ctx)] == ["FLR0042"]
    # 快到期：本机签的重签，mooya 的再问一次，格子跟着换
    soon = iso(utcnow() + dt.timedelta(days=3))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE pattern_links SET expires_at = ? WHERE key IN ('Deer0001', 'FLR1103')", (soon,))
    feishu_table.sync(ctx)
    again = _listed_records(fake, ctx)
    assert again["FLR1103"][listed_table.F_PATTERN]["link"] != records["FLR1103"][listed_table.F_PATTERN]["link"]
    # 本机重签（同一秒内签的链接一模一样，只看到期时间往后挪了）
    assert all(link["expires_at"] > soon for key, link in _links(ctx).items() if key != "FLR0042")
    # mooya 出套图时改过这一款的字：改好的那张传上 OSS 后，「已上架的款」也换签它
    fixed = f"assets/scenes/{asset_id}/SS0001/pattern-feed0001.png"
    now = now_iso()
    with ctx.db.tx() as conn:
        store.save(ctx, conn, ctx.home / fixed, store.ensure_local(ctx, asset_path).read_bytes())
        conn.execute(
            "INSERT INTO asset_patterns(asset_id, set_id, image_id, rev, path, created_at, updated_at)"
            " VALUES(?, 'SS0001', 'pattern', 'feed0001', ?, ?, ?)",
            (asset_id, fixed, now, now),
        )
    assert "Deer0001" not in {i["code"] for i in listed_table._patterns_due(ctx)}
    store.sync(ctx)
    assert "Deer0001" in {i["code"] for i in listed_table._patterns_due(ctx)}
    feishu_table.sync(ctx)
    cell = _listed_records(fake, ctx)["Deer0001"][listed_table.F_PATTERN]
    assert urlsplit(cell["link"]).path.endswith("pattern-feed0001.png") and cell["text"] == "Deer0001_图案.png"


def test_old_listed_table_gets_pattern_column_in_one_batch(home, fake, seed_image, monkeypatch) -> None:
    """11-09 之前建的表（列版本 3）：补上「下载图案」、摆到货号和主图后面，已有的行一次 batch_update 写完。mooya 还没上图案
    接口时只问一次，这个客户端一小时内不再问。"""
    full_specs = listed_table.field_specs
    version = listed_table.FIELDS_VERSION
    monkeypatch.setattr(listed_table, "FIELDS_VERSION", 3)
    monkeypatch.setattr(
        listed_table,
        "field_specs",
        lambda ctx: [s for s in full_specs(ctx) if s["field_name"] != listed_table.F_PATTERN],
    )
    ctx, _asset_id = _ledger(home, fake, seed_image)
    fake.temu_pattern_missing = True
    feishu_table.sync(ctx)
    table_id = listed_table._meta(ctx)["table_id"]
    names = [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    assert listed_table.F_PATTERN not in names and listed_table._meta(ctx)["fields_version"] == 3
    records = _listed_records(fake, ctx)
    assert not any(listed_table.F_PATTERN in r for r in records.values())
    # 老 mooya：问了一次（404 没有 reason），这个客户端先不问了；本机签的照样签好了，等表补上列再写
    assert len(_pattern_calls(fake)) == 1 and _links(ctx)["Deer0001"]["state"] == "ok"
    assert listed_table._patterns_due(ctx) == []
    # 新代码上线：老表补列，摆好位置，有链接的行一次成批写完
    monkeypatch.setattr(listed_table, "FIELDS_VERSION", version)
    monkeypatch.setattr(listed_table, "field_specs", full_specs)
    fake.temu_pattern_missing = False
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, listed_table.PATTERN_UNSUPPORTED_META_KEY)
    assert {r["code"] for r in listed_table._pending(ctx)} == {"Deer0001"}
    calls = len(fake.bitable_calls)
    out = feishu_table.sync(ctx)
    assert "error" not in out
    made = fake.bitable_calls[calls:]
    assert len([c for c in made if c[1].endswith("/records/batch_update") and table_id in c[1]]) == 1
    assert not [c for c in made if c[0] == "PUT" and f"/tables/{table_id}/records/" in c[1]]
    names = [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    assert names[-1] == listed_table.F_PATTERN and listed_table._meta(ctx)["fields_version"] == listed_table.FIELDS_VERSION
    for view in ("全部", "3店", "1店"):
        visible = fake.visible_names(table_id, next(v["view_name"] for v in fake.bitable_views[table_id] if v["view_name"].startswith(view)))
        assert visible[:3] == ["货号", "主图", listed_table.F_PATTERN]
    records = _listed_records(fake, ctx)
    assert listed_table.F_PATTERN in records["Deer0001"] and listed_table.F_PATTERN in records["FLR1103"]
    assert listed_table.F_PATTERN not in records["FLR0042"]
    assert listed_table._pending(ctx) == [] and listed_table._meta(ctx)["layout"] == listed_table.LAYOUT_VERSION
