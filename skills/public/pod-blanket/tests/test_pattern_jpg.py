"""「下载图案」改 JPG（2026-11-11，feature-plans/pod-size-packs）：用户要程序给的图都是 JPG，PNG 太大。

- 每个原文件转一份 JPG（质量 95、4:4:4、透明垫白），原图从 OSS 读进内存（本机没有也不拉回），JPG 传上 OSS 后删本机副本，
  记在 pattern_jpgs。
- 「选中的款」「已上架的款」、精作款的「下载图案」：JPG 做好了签 JPG（下载名改 .jpg），没做好的行留原链接；精作款换成我们
  自己签的 JPG（pattern_links.source = jpg），以后不再问 mooya 要链接，规格图要原图时才再问一次。
- 后台 `podctl patterns jpg`（kind patterns-jpg）补转，巡检 kick；新动销推的原图也是这份 JPG。
"""

from __future__ import annotations

import io
from urllib.parse import quote, urlsplit

import pytest
from PIL import Image, JpegImagePlugin

from conftest import make_png, reopen, set_config
from podflow import cli, feishu_table, listed_table, pattern_jpg, store
from test_feishu_table import _approve, _setup
from test_mooya_listing import _listed_records
from test_pattern_links import _disposition, _ledger, _links, _pattern_calls, _selected_rows
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")


def _jpg_on(home) -> None:
    set_config(home, "pattern_jpg.enabled", True)


def _decode(data: bytes) -> tuple[str, tuple[int, int]]:
    img = Image.open(io.BytesIO(data))
    return img.format, img.size


def _oss_bytes(ctx, fake, rel: str) -> bytes:
    return fake.oss_objects[store.object_key(ctx, rel)][0]


def _jpgs(ctx) -> dict[str, str]:
    return {r["source"]: r["path"] for r in ctx.db.q("SELECT source, path FROM pattern_jpgs")}


def test_to_jpeg_keeps_size_flattens_alpha_without_subsampling() -> None:
    clear = Image.new("RGBA", (40, 30), (255, 0, 0, 0))
    buf = io.BytesIO()
    clear.save(buf, format="PNG")
    data, width, height = pattern_jpg.to_jpeg(buf.getvalue(), 95)
    img = Image.open(io.BytesIO(data))
    assert img.format == "JPEG" and img.mode == "RGB" and img.size == (width, height) == (40, 30)
    # 透明的地方垫白（不是黑、不是原来的红）
    assert min(img.getpixel((20, 15))) > 240
    # 4:4:4：色度不抽样，细线条和小字不糊
    assert JpegImagePlugin.get_sampling(img) == 0
    # 质量按配置走，超出范围的夹到 50–100
    small, _w, _h = pattern_jpg.to_jpeg(make_png(1, size=(200, 200)), 50)
    big, _w, _h = pattern_jpg.to_jpeg(make_png(1, size=(200, 200)), 95)
    assert len(small) < len(big)


def test_selected_rows_switch_to_jpg_reading_originals_from_oss(home, fake, seed_image) -> None:
    ctx = _setup(home, seed_image)
    store.sync(ctx)
    picked = _approve(ctx, 2)
    feishu_table.sync(ctx)
    table_id = feishu_table.base(ctx)["table_id"]
    paths = {r["asset_id"]: r["path"] for r in ctx.db.q("SELECT asset_id, path FROM assets")}
    sources = {paths[a] for a in picked}
    # 没开：不转、不拉后台，链接还是原图
    assert pattern_jpg.due(ctx) == [] and pattern_jpg.kick(ctx) is None
    assert all(
        urlsplit(row[feishu_table.PATTERN_FIELD]["link"]).path.endswith(".png")
        for row in _selected_rows(fake, table_id).values()
    )
    _jpg_on(home)
    ctx = reopen(home)
    assert {d["source"] for d in pattern_jpg.due(ctx)} == sources
    # 原图本机已经清掉了也行：直接从 OSS 读进内存，不拉回本机
    for source in sources:
        store.resolve(ctx.home, source).unlink()
    out = pattern_jpg.run(ctx)
    assert out["converted"] == 2 and out["left"] == 0 and "failed" not in out
    assert not any(store.resolve(ctx.home, s).exists() for s in sources)
    jpgs = _jpgs(ctx)
    assert set(jpgs) == sources
    for source, jpg in jpgs.items():
        assert jpg.startswith("exports/pattern-jpg/") and jpg.endswith(".jpg")
        # 传完删本机副本，OSS 上是同样尺寸的 JPG
        assert not (ctx.home / jpg).exists()
        assert _decode(_oss_bytes(ctx, fake, jpg)) == ("JPEG", _decode(_oss_bytes(ctx, fake, source))[1])
        assert ctx.db.scalar("SELECT status FROM storage_objects WHERE path = ?", (jpg,)) == "uploaded"
    # 表格同步：两行都换签 JPG，下载名改 .jpg；签的是哪个文件记下来，再同步没事做
    assert feishu_table._has_work(ctx)
    assert feishu_table.sync(ctx)["refreshed"] == 2
    for row in _selected_rows(fake, table_id).values():
        cell = row[feishu_table.PATTERN_FIELD]
        assert urlsplit(cell["link"]).path.endswith(".jpg") and ".jpg" in _disposition(cell)
    signed = {r["key"]: r["path"] for r in ctx.db.q("SELECT key, path FROM pattern_links WHERE kind = 'selected'")}
    assert signed == {a: jpgs[paths[a]] for a in picked}
    assert not feishu_table._has_work(ctx)
    assert pattern_jpg.due(ctx) == [] and pattern_jpg.kick(ctx) is None
    # 关掉：签回原图
    set_config(home, "pattern_jpg.enabled", False)
    ctx = reopen(home)
    assert feishu_table.sync(ctx)["refreshed"] == 2
    assert all(
        urlsplit(row[feishu_table.PATTERN_FIELD]["link"]).path.endswith(".png")
        for row in _selected_rows(fake, table_id).values()
    )


def test_listed_and_crafted_rows_switch_to_jpg(home, fake, seed_image) -> None:
    ctx, asset_id = _ledger(home, fake, seed_image)
    pattern = make_png(3, size=(90, 120))
    fake.mooya_pattern_files["/pattern/FLR1103.png"] = pattern
    feishu_table.sync(ctx)
    before = _listed_records(fake, ctx)
    assert before["Deer0001"][listed_table.F_PATTERN]["text"] == "Deer0001_图案.png"
    asset_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (asset_id,))
    _jpg_on(home)
    ctx = reopen(home)
    # 这条流水线上的款按原图转，精作款按 mooya 签好的链接下载转；没有图案的老款不转
    due = {d["source"]: d for d in pattern_jpg.due(ctx)}
    assert set(due) == {asset_path, "mooya:FLR1103"}
    assert due["mooya:FLR1103"]["origin"] == "/pattern/FLR1103.png"
    assert pattern_jpg.run(ctx)["converted"] == 2
    jpgs = _jpgs(ctx)
    assert _decode(_oss_bytes(ctx, fake, jpgs["mooya:FLR1103"])) == ("JPEG", (90, 120))
    assert jpgs["mooya:FLR1103"].startswith("exports/pattern-jpg/mooya/FLR1103-")
    assert listed_table.has_work(ctx)
    feishu_table.sync(ctx)
    records = _listed_records(fake, ctx)
    deer = records["Deer0001"][listed_table.F_PATTERN]
    assert deer["text"] == "Deer0001_图案.jpg" and urlsplit(deer["link"]).path.endswith(jpgs[asset_path])
    crafted = records["FLR1103"][listed_table.F_PATTERN]
    assert crafted["text"] == "FLR1103_图案.jpg" and urlsplit(crafted["link"]).path.endswith(jpgs["mooya:FLR1103"])
    assert quote("FLR1103_图案.jpg", safe="") in _disposition(crafted)
    assert listed_table.F_PATTERN not in records["FLR0042"]
    links = _links(ctx)
    assert (links["Deer0001"]["source"], links["FLR1103"]["source"]) == ("local", "jpg")
    assert links["FLR1103"]["path"] == jpgs["mooya:FLR1103"]
    # 换成自己签的以后不再问 mooya 要链接；规格图要原图时才再问一次，拿到的是 PNG 原图
    asked = len(_pattern_calls(fake))
    assert listed_table._patterns_due(ctx) == [] and listed_table._pending(ctx) == []
    row = listed_table.rows(ctx, code="FLR1103")[0]
    original = listed_table.pattern_file(ctx, row, original=True)
    assert original["data"] == pattern and original["origin"] == "/pattern/FLR1103.png"
    assert len(_pattern_calls(fake)) == asked + 1
    # 推送用的就是做好的那份 JPG，不再转一次
    pushed = pattern_jpg.file_for_row(ctx, row)
    assert pushed["filename"] == "FLR1103_图案.jpg"
    assert pushed["data"] == _oss_bytes(ctx, fake, jpgs["mooya:FLR1103"])
    # 快到期：本机重签 JPG，不问 mooya
    with ctx.db.tx() as conn:
        conn.execute("UPDATE pattern_links SET expires_at = '2000-01-01T00:00:00Z' WHERE key = 'FLR1103'")
    assert [i["code"] for i in listed_table._patterns_due(ctx)] == ["FLR1103"]
    feishu_table.sync(ctx)
    assert len(_pattern_calls(fake)) == asked + 1 and _links(ctx)["FLR1103"]["source"] == "jpg"


def test_push_file_converts_on_the_spot_and_kick_cli(home, fake, seed_image, spawned, capsys) -> None:  # noqa: F811
    ctx, asset_id = _ledger(home, fake, seed_image)
    feishu_table.sync(ctx)
    row = listed_table.rows(ctx, code="Deer0001")[0]
    # 没开也给 JPG（只在内存里转，不记库）
    made = pattern_jpg.file_for_row(ctx, row)
    assert made["filename"] == "Deer0001_图案.jpg" and _decode(made["data"])[0] == "JPEG"
    assert _jpgs(ctx) == {}
    assert pattern_jpg.file_for_row(ctx, listed_table.rows(ctx, code="FLR0042")[0]) is None
    assert cli.main(["patterns", "jpg"]) != 0
    assert "pattern_jpg.enabled" in capsys.readouterr().out
    _jpg_on(home)
    ctx = reopen(home)
    # 开着时当场转一份并记下（表里随后也换签）
    made = pattern_jpg.file_for_row(ctx, row)
    asset_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (asset_id,))
    assert set(_jpgs(ctx)) == {asset_path}
    assert made["data"] == _oss_bytes(ctx, fake, _jpgs(ctx)[asset_path])
    # 巡检 kick：还有精作款没转，拉起 `patterns jpg`；在跑时不重复拉
    task = pattern_jpg.kick(ctx)
    assert task and spawned[-1][2:] == ["patterns", "jpg"]
    assert pattern_jpg.kick(ctx) is None
    status = run(capsys, "patterns", "status")
    assert status["enabled"] and status["converted"] == 1 and status["left"] == 1 and status["running"]
    out = run(capsys, "patterns", "jpg", "--limit", "5")
    assert out["converted"] == 1 and out["left"] == 0
