"""定制订单出图（2026-11-30，feature-plans/pod-custom-orders）。

- 「定制 货号 尺寸 内容」：认货号（各店、不分大小写、没上架的也认），尺寸对应比例（30x40 / 60x80 = 3:4，40x50 = 4:5，
  50x60 = 5:6，宽高写反也认），内容原样（「BUDDY=EMMA」指明换哪段）。
- 找图：已上架的款图案同规格图、效果图用商品主图；没上架的流水线款图案用 scenes.pattern_path、效果图用最近一套套图交付清单的
  第一张场景图。图案、效果图各交 mooya 直接编辑一次（文字核对只看成图），成图交叠线裁切只送订单那一个比例，判档失败按拉伸兜底。
- 存 OSS、签链接；一张「定制成图｜货号 尺寸」+ 成图 + 效果图只发给要图的人；没做成发说明卡；效果图没做成不挡成图。
- `podctl custom make … --detach` 一单一个后台（kind custom），按拉起先后排队，同时最多 2 单。
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from conftest import (
    card_buttons,
    card_images,
    card_text,
    crop_fit_reply,
    make_png,
    reopen,
    set_config,
)
from podflow import (
    bg,
    cli,
    custom_orders,
    feishu_table,
    listed_table,
    memguard,
    scenes,
    store,
)
from podflow.stages.common import StageError
from podflow.util import dumps, loads
from test_pattern_links import _ledger
from test_temu import _ready, spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")

ME = "ou_weixiao"


def _code(ctx, asset_id: str) -> str:
    return ctx.db.scalar(
        "SELECT code FROM store_listings WHERE asset_id = ?", (asset_id,)
    )


def _sent(fake, who: str) -> list[tuple[str, str]]:
    return [(m["msg_type"], m["title"]) for m in fake.feishu_sent if m["to"] == who]


def _file(fake, name: str) -> bytes:
    found = [
        fake.feishu_files[k]["data"]
        for k in fake.feishu_file_messages
        if fake.feishu_files[k]["name"] == name
    ]
    assert found, name
    return found[-1]


def _image(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def _edits(fake, kind: str) -> list[dict]:
    return [
        r for r in fake.mooya_edit_requests if (r["meta"].get("kind") or "text") == kind
    ]


def _stored(ctx, path: str) -> Image.Image:
    return _image(store.ensure_local(ctx, path).read_bytes())


# ---------------------------------------------------------------- 解析与意图


def test_sizes_text_and_intents() -> None:
    assert custom_orders.parse_size("50x60") == "50x60"
    assert custom_orders.parse_size(" 60*50 英寸") == "50x60"
    assert custom_orders.parse_size("30×40") == "30x40"
    assert custom_orders.parse_size("80X60") == "60x80"
    assert {s: custom_orders.ratio_of(s) for s in custom_orders.SIZES} == {
        "30x40": "3:4",
        "40x50": "4:5",
        "50x60": "5:6",
        "60x80": "3:4",
    }
    for bad in ("50x70", "5x6", "", None, "50x60x70"):
        with pytest.raises(StageError, match="只做 30x40 / 40x50 / 50x60 / 60x80"):
            custom_orders.parse_size(bad)
    assert custom_orders.parse_text("「Emma」") == {"to": "Emma", "source": ""}
    assert custom_orders.parse_text("  Emma   Rose ") == {
        "to": "Emma Rose",
        "source": "",
    }
    assert custom_orders.parse_text("BUDDY=EMMA") == {"to": "EMMA", "source": "BUDDY"}
    assert custom_orders.parse_text("BUDDY → Milo") == {"to": "Milo", "source": "BUDDY"}
    assert custom_orders.parse_text(None) == {"to": "", "source": ""}
    for bad in ("=EMMA", "BUDDY="):
        with pytest.raises(StageError, match="看不懂"):
            custom_orders.parse_text(bad)
    with pytest.raises(StageError, match="超过 200 个字"):
        custom_orders.parse_text("A" * 201)
    # 文字：只换内容、字体颜色位置照旧、大小写照写；写了原文的指明换哪段
    plain = custom_orders.intent("text", {"to": "Emma", "source": ""})
    assert (
        "可定制的文字" in plain
        and "换成「Emma」" in plain
        and "字体" in plain
        and "大小写和空格严格照「Emma」" in plain
    )
    assert "不增不删任何元素" in plain
    assert "把这张图案里「BUDDY」换成「Milo」" in custom_orders.intent(
        "text", {"to": "Milo", "source": "BUDDY"}
    )
    # 照片：换主体、相框照旧；带名字时一起换
    photo = custom_orders.intent("photo", {"to": "Max", "source": ""})
    assert (
        "参考照片里的主体" in photo
        and "照片的位置、大小、形状、边缘处理" in photo
        and "可定制的名字换成「Max」" in photo
    )
    assert "名字" not in custom_orders.intent("photo", {"to": "", "source": ""})
    # 效果图：同一句意图，前面说明是商品图、后面只动印花
    mockup = custom_orders.intent("text", {"to": "Emma", "source": ""}, mockup=True)
    assert (
        mockup.startswith("这是一张毛毯的商品图")
        and "把印花里可定制的文字" in mockup
        and "其他东西" in mockup
    )
    assert (
        custom_orders.print_filename("FLRP2384", "50x60") == "FLRP2384_定制_50x60.jpg"
    )
    assert custom_orders.mockup_filename("FLRP2384") == "FLRP2384_定制_效果图.jpg"


# ---------------------------------------------------------------- 没上架的流水线款


def test_unlisted_order_edits_pattern_and_first_scene_and_sends_only_to_requester(
    home, fake, seed_image
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    assert code and not listed_table.rows(ctx, code=code)
    fake.feishu_sent.clear()
    # 货号不分大小写、宽高写反也认；内容去掉引号原样记
    order = custom_orders.make(
        ctx, code.lower(), "60x50", text="「Emma」", deliver_to=ME, by=f"feishu:{ME}"
    )
    assert (
        order["order_id"],
        order["code"],
        order["size"],
        order["kind"],
        order["content"],
        order["state"],
    ) == (
        "CO0001",
        code,
        "50x60",
        "text",
        "Emma",
        "queued",
    )
    assert order["asset_id"] == asset_id and order["deliver_to"] == ME
    out = custom_orders.run(ctx, "co0001")
    assert out["state"] == "done", out
    # 图案：scenes.pattern_path 那张；效果图：最近一套套图交付清单的第一张场景图
    pattern_size = _image(
        store.ensure_local(ctx, scenes.pattern_path(ctx, asset_id)).read_bytes()
    ).size
    latest = scenes.latest_sets(ctx, [asset_id])[asset_id]
    first = next(
        f for f in scenes.delivery_files(ctx, latest["set_id"]) if f["role"] == "scene"
    )
    scene_size = _image(store.ensure_local(ctx, first["path"]).read_bytes()).size
    (printed,) = _edits(fake, "text")
    (mocked,) = _edits(fake, "mockup")
    assert (printed["size"], printed["client"], printed["photo"]) == (
        pattern_size,
        "pod-blanket-deerflow",
        None,
    )
    assert (
        printed["meta"]["expect_text"] == "Emma"
        and printed["meta"]["client_ref"] == "CO0001:print"
    )
    assert printed["meta"]["intent"] == custom_orders.intent(
        "text", {"to": "Emma", "source": ""}
    )
    assert mocked["size"] == scene_size and "expect_text" not in mocked["meta"]
    assert mocked["meta"]["intent"].startswith("这是一张毛毯的商品图")
    # 成图交叠线裁切：只送 5:6、keep_tolerance 0；照 plan 裁成精确比例
    (fit,) = fake.mooya_fit_requests
    assert fit["meta"]["targets"] == ["5:6"] and fit["meta"]["keep_tolerance"] == 0
    assert (
        fit["meta"]["client_ref"] == "CO0001"
        and fit["size"] == pattern_size
        and fit["format"] == "JPEG"
    )
    (plan,) = crop_fit_reply(
        *pattern_size, ["5:6"], keep=0, levels=fake.mooya_fit_levels
    )["plans"]
    done = custom_orders.get(ctx, "CO0001")
    result = custom_orders.public(done)
    assert result["print"]["size"] == f"{plan['final'][0]}x{plan['final'][1]}"
    assert result["print"]["method_text"].startswith("叠线逐档裁切：")
    assert result["check"] == {
        "attempts": 1,
        "expected": "Emma",
        "read": "Emma",
        "ok": True,
    }
    assert result["mockup"]["base"] == f"套图 {latest['set_id']} 第 {first['seq']} 张"
    # 存进 OSS、签下载链接（下载名「货号_定制_50x60.jpg」），传完删本机
    for part, name in (
        ("print", f"{code}_定制_50x60.jpg"),
        ("mockup", f"{code}_定制_效果图.jpg"),
    ):
        path = done[f"{part}_path"]
        assert (
            path.startswith("exports/custom-orders/CO0001-")
            and not (ctx.home / path).exists()
        )
        assert name.split("_")[0] in result[part]["url"] and result[part]["expires_at"]
    # 只发给要图的人：一张卡 + 成图 + 效果图
    assert {m["to"] for m in fake.feishu_sent} == {ME}
    assert _sent(fake, ME) == [
        ("interactive", f"定制成图｜{code} 50x60"),
        ("file", f"{code}_定制_50x60.jpg"),
        ("file", f"{code}_定制_效果图.jpg"),
    ]
    jpg = _image(_file(fake, f"{code}_定制_50x60.jpg"))
    assert (jpg.format, jpg.size) == ("JPEG", tuple(plan["final"]))
    assert abs(jpg.size[0] / jpg.size[1] - 5 / 6) < 0.005
    assert _image(_file(fake, f"{code}_定制_效果图.jpg")).format == "JPEG"
    card = fake.feishu_cards[-1]
    text = card_text(card)
    assert (
        f"{code} 50x60 「Emma」（5:6）" in text
        and "读回来是「Emma」，和要求一致" in text
    )
    assert (
        "叠线逐档裁切" in text
        and "只看效果、不用于生产" in text
        and "定制 CO0001" in text
    )
    assert card["header"]["template"] == "blue" and len(card_images(card)) == 2
    links = {b["text"]["content"]: b.get("url") for b in card_buttons(card)}
    assert (
        links["下载成图"] == result["print"]["url"]
        and links["下载效果图"] == result["mockup"]["url"]
    )
    # 做过的不重做
    calls = len(fake.mooya_edit_requests)
    assert (
        "已经做好" in custom_orders.run(ctx, "CO0001")["skipped"]
        and len(fake.mooya_edit_requests) == calls
    )
    # 查看：一单、一款、最近的
    assert custom_orders.show(ctx, "co0001")["print"]["url"] == result["print"]["url"]
    listing = custom_orders.show(ctx, code.lower())
    assert [o["order_id"] for o in listing["orders"]] == ["CO0001"] and listing[
        "counts"
    ] == {"done": 1}
    assert (
        custom_orders.show(ctx)["orders"][0]["check_text"]
        == "读回来是「Emma」，和要求一致"
    )
    with pytest.raises(StageError, match="没有定制订单 CO0099"):
        custom_orders.show(ctx, "CO0099")


def test_make_rejects_unknown_code_bad_size_and_missing_text(
    home, fake, seed_image
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    with pytest.raises(StageError, match="NOPE0001 不是认得的货号"):
        custom_orders.make(ctx, "NOPE0001", "50x60", text="Emma", deliver_to=ME)
    with pytest.raises(StageError, match="尺寸「45x55」不对"):
        custom_orders.make(ctx, code, "45x55", text="Emma", deliver_to=ME)
    with pytest.raises(
        StageError, match=f"文字定制要写定制内容，比如：定制 {code} 50x60 Emma"
    ):
        custom_orders.make(ctx, code, "50x60", text="  ", deliver_to=ME)
    with pytest.raises(StageError, match="照片 /nope.jpg 不存在"):
        custom_orders.make(ctx, code, "50x60", photo="/nope.jpg", deliver_to=ME)
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_orders") == 0


# ---------------------------------------------------------------- 已上架的款


def test_listed_orders_use_the_size_pack_pattern_and_main_image(
    home, fake, seed_image
) -> None:
    ctx, asset_id = _ledger(home, fake, seed_image)
    fake.mooya_pattern_files["/pattern/FLR1103.png"] = make_png(7, size=(120, 160))
    # 精作款的图案链接由表格同步签（线上早签好了）
    feishu_table.sync(ctx)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    # 这条流水线上的款进了底账：图案同规格图（裂变图本身），效果图是商品主图（img.test 上的 64x64）
    deer = custom_orders.make(
        ctx, "deer0001", "40x50", text="BUDDY=Milo", deliver_to=ME
    )
    assert (deer["code"], deer["asset_id"], deer["content"]) == (
        "Deer0001",
        asset_id,
        "BUDDY=Milo",
    )
    assert custom_orders.run(ctx, deer["order_id"])["state"] == "done"
    asset_size = _image(
        store.ensure_local(ctx, scenes.pattern_path(ctx, asset_id)).read_bytes()
    ).size
    (printed,) = _edits(fake, "text")
    (mocked,) = _edits(fake, "mockup")
    assert printed["size"] == asset_size and mocked["size"] == (64, 64)
    assert (
        printed["meta"]["expect_text"] == "Milo"
        and "「BUDDY」换成「Milo」" in printed["meta"]["intent"]
    )
    assert (
        custom_orders.public(custom_orders.get(ctx, deer["order_id"]))["mockup"]["base"]
        == "商品主图"
    )
    # 精作款：图案问 mooya 要原文件
    fake.mooya_edit_requests.clear()
    flr = custom_orders.make(ctx, "FLR1103", "30x40", text="Oliver", deliver_to=ME)
    assert flr["asset_id"] is None
    flr_out = custom_orders.run(ctx, flr["order_id"])
    assert flr_out["state"] == "done", flr_out
    assert [r["size"] for r in _edits(fake, "text")] == [(120, 160)]
    assert fake.mooya_fit_requests[-1]["meta"]["targets"] == ["3:4"]
    # 对不上图案管线任务的老款：记得下单，做的时候说没有图案，只发说明卡给他
    old = custom_orders.make(ctx, "FLR0042", "60x80", text="Leo", deliver_to=ME)
    failed = custom_orders.run(ctx, old["order_id"])
    assert failed["state"] == "failed" and "FLR0042 没有图案" in failed["error"]
    assert _sent(fake, ME)[-1] == ("interactive", "定制成图｜FLR0042（没做成）")
    card = fake.feishu_cards[-1]
    assert card["header"][
        "template"
    ] == "red" and "原因：FLR0042 没有图案" in card_text(card)
    assert {m["to"] for m in fake.feishu_sent} == {ME}


def test_mockup_base_falls_back_to_scenes_and_order_still_sends_the_print(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id = _ledger(home, fake, seed_image)
    latest = scenes.latest_sets(ctx, [asset_id])[asset_id]
    set_id = latest["set_id"]
    # 已上架的款主图没了（妙手清了图）：退回最近一套套图交付清单的第一张场景图
    ledger = loads(
        ctx.db.scalar("SELECT ledger_json FROM listed_rows WHERE code = 'Deer0001'"), {}
    )
    ledger["mainImage"] = {
        "url": ledger["mainImage"]["url"].replace(".jpg", "-gone.jpg")
    }
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE listed_rows SET ledger_json = ? WHERE code = 'Deer0001'",
            (dumps(ledger),),
        )
    found = custom_orders.find(ctx, "Deer0001")
    first = next(f for f in scenes.delivery_files(ctx, set_id) if f["role"] == "scene")
    data, label = custom_orders.mockup_base(ctx, found)
    assert (
        label == f"套图 {set_id} 第 {first['seq']} 张"
        and data == store.ensure_local(ctx, first["path"]).read_bytes()
    )
    # 老套图没有交付清单：用 scene_images 里排第一的场景图
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM scene_files WHERE set_id = ?", (set_id,))
    row = ctx.db.q1(
        "SELECT image_id, path FROM scene_images WHERE set_id = ? AND role = 'scene' ORDER BY idx LIMIT 1",
        (set_id,),
    )
    data, label = custom_orders.mockup_base(ctx, found)
    assert (
        label == f"套图 {set_id} 的 {row['image_id']}"
        and data == store.ensure_local(ctx, row["path"]).read_bytes()
    )
    # 都没有：这一单照样出成图，卡片写效果图没做成
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM scene_images WHERE set_id = ?", (set_id,))
    assert custom_orders.mockup_base(ctx, found) == (None, "找不到商品主图和套图场景图")
    fake.feishu_sent.clear()
    out = custom_orders.run(
        ctx,
        custom_orders.make(ctx, "Deer0001", "50x60", text="Emma", deliver_to=ME)[
            "order_id"
        ],
    )
    assert (
        out["state"] == "done" and out["mockup_error"] == "找不到商品主图和套图场景图"
    )
    assert not _edits(fake, "mockup") and len(_edits(fake, "text")) == 1
    assert _sent(fake, ME) == [
        ("interactive", "定制成图｜Deer0001 50x60"),
        ("file", "Deer0001_定制_50x60.jpg"),
    ]
    assert "效果图没做成：找不到商品主图和套图场景图" in card_text(
        fake.feishu_cards[-1]
    )
    # 底图读不到（存储出错）也只是效果图没做成
    monkeypatch.setattr(
        custom_orders,
        "mockup_base",
        lambda *_a: (_ for _ in ()).throw(store.StorageError("OSS 读不到")),
    )
    out = custom_orders.run(
        ctx,
        custom_orders.make(ctx, "Deer0001", "40x50", text="Emma", deliver_to=ME)[
            "order_id"
        ],
    )
    assert (
        out["state"] == "done"
        and out["mockup_error"] == "效果图底图读不到：StorageError: OSS 读不到"
    )


def test_main_image_reads_local_ledger_and_large_bases_go_as_jpeg(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    path = scenes.pattern_path(ctx, asset_id)
    # 本机底账：商品主图读本机的上架图原图（不是缩略图）
    monkeypatch.setattr(listed_table, "source_mooya", lambda _ctx: False)
    item = {"snapshot": {"images": [{"path": path}]}}
    assert (
        listed_table.main_image(ctx, item) == store.ensure_local(ctx, path).read_bytes()
    )
    assert listed_table.main_image(ctx, {"snapshot": {"images": []}}) is None
    # 送 mooya 的底图超过上限转成同尺寸 JPEG，没超的原样送
    png = make_png(5, size=(300, 360))
    assert custom_orders._upload_bytes(png) == png
    monkeypatch.setattr(custom_orders, "UPLOAD_MAX_BYTES", 100)
    small = _image(custom_orders._upload_bytes(png))
    assert (small.format, small.size) == ("JPEG", (300, 360))


# ---------------------------------------------------------------- 照片定制


def test_photo_order_sends_the_photo_with_both_edits(
    home, fake, seed_image, tmp_path
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    photo = tmp_path / "dog.png"
    photo.write_bytes(make_png(3, size=(3000, 2400)))
    order = custom_orders.make(
        ctx, code, "40x50", text="Max", photo=str(photo), deliver_to=ME
    )
    assert order["kind"] == "photo" and order["photo_path"].startswith(
        "exports/custom-orders/CO0001-"
    )
    # 照片存成长边 2048 的 JPG
    kept = _image(store.ensure_local(ctx, order["photo_path"]).read_bytes())
    assert (kept.format, kept.size) == ("JPEG", (2048, 1638))
    assert custom_orders.run(ctx, order["order_id"])["state"] == "done"
    (printed,) = _edits(fake, "photo")
    (mocked,) = _edits(fake, "mockup")
    assert printed["photo"] == mocked["photo"] == (2048, 1638)
    assert (
        printed["meta"]["photo_note"]
        == mocked["meta"]["photo_note"]
        == custom_orders.PHOTO_NOTE
    )
    assert (
        printed["meta"]["expect_text"] == "Max"
        and "参考照片里的主体" in printed["meta"]["intent"]
    )
    assert fake.mooya_fit_requests[-1]["meta"]["targets"] == ["4:5"]
    assert f"{code} 40x50 照片 +「Max」（4:5）" in card_text(fake.feishu_cards[-1])
    # 只给照片、不写名字：不核对
    fake.mooya_edit_requests.clear()
    bare = custom_orders.make(ctx, code, "30x40", photo=str(photo), deliver_to=ME)
    assert custom_orders.run(ctx, bare["order_id"])["state"] == "done"
    assert "expect_text" not in _edits(fake, "photo")[0]["meta"]
    assert "这一单没写字，不用核对" in card_text(fake.feishu_cards[-1])
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image")
    with pytest.raises(StageError, match="照片打不开"):
        custom_orders.make(ctx, code, "30x40", photo=str(broken), deliver_to=ME)


# ---------------------------------------------------------------- 核对、效果图、裁切、出错


def test_check_mismatch_and_mockup_failure_still_deliver_the_print(
    home, fake, seed_image
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    fake.feishu_sent.clear()
    fake.mooya_edit_read = "Enma"
    fake.mooya_edit_fail = {"mockup": 400}
    order = custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)
    out = custom_orders.run(ctx, order["order_id"])
    assert out["state"] == "done" and out["check"]["ok"] is False
    assert "mooya 返回 HTTP 400" in out["mockup_error"] and "mockup" not in out
    # 400 不重试；效果图没做成只发成图
    assert len(_edits(fake, "mockup")) == 1
    assert _sent(fake, ME) == [
        ("interactive", f"定制成图｜{code} 50x60"),
        ("file", f"{code}_定制_50x60.jpg"),
    ]
    card = fake.feishu_cards[-1]
    text = card_text(card)
    assert (
        "注意：读回来是「Enma」，和「Emma」对不上（重出了 1 次），请人工看一下再用"
        in text
    )
    assert (
        "效果图没做成" in text
        and card["header"]["template"] == "orange"
        and len(card_images(card)) == 1
    )
    assert custom_orders.get(ctx, order["order_id"])["mockup_path"] is None


def test_fit_failure_falls_back_to_stretch(home, fake, seed_image) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    pattern_size = _image(
        store.ensure_local(ctx, scenes.pattern_path(ctx, asset_id)).read_bytes()
    ).size
    # 判档失败：不重试，按拉伸兜底
    fake.mooya_fit_error = "视觉模型没答"
    order = custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)
    out = custom_orders.run(ctx, order["order_id"])
    from podflow import size_packs

    stretch = size_packs.target_box(*pattern_size, 5, 6, "stretch")["size"]
    assert out["print"]["size"] == f"{stretch[0]}x{stretch[1]}"
    assert out["print"]["method_text"].startswith(
        "拉伸（叠线裁切没判出来：mooya 判档失败：视觉模型没答"
    )
    assert len(fake.mooya_fit_requests) == 1
    # 连不上（5xx）再试一次，还不行拉伸
    fake.mooya_fit_error = ""
    fake.mooya_fail["fit"] = 503
    calls = sum(1 for c in fake.mooya_calls if c == ("POST", "/crop-line-fit"))
    again = custom_orders.run(
        ctx,
        custom_orders.make(ctx, code, "40x50", text="Emma", deliver_to=ME)["order_id"],
    )
    assert (
        sum(1 for c in fake.mooya_calls if c == ("POST", "/crop-line-fit")) == calls + 2
    )
    assert again["print"]["method_text"].startswith(
        "拉伸（叠线裁切没判出来：mooya 返回 HTTP 503"
    )
    # 回包比例不对的 plan 不用
    fake.mooya_fail.pop("fit")

    def bad(reply):
        reply["plans"][0]["final"] = [reply["size"][0], reply["size"][1] - 1]

    fake.mooya_fit_reply = bad
    third = custom_orders.run(
        ctx,
        custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)["order_id"],
    )
    assert third["print"]["method_text"].startswith(
        "拉伸（叠线裁切没判出来：mooya 回的 5:6 成图"
    )

    # mooya 看到的尺寸和成图对不上也不用
    def resized(reply):
        reply["size"] = [1, 1]

    fake.mooya_fit_reply = resized
    fourth = custom_orders.run(
        ctx,
        custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)["order_id"],
    )
    assert fourth["print"]["method_text"].startswith(
        "拉伸（叠线裁切没判出来：mooya 看到的尺寸 [1, 1] 和成图"
    )


def test_print_edit_failure_retries_once_then_tells_the_requester(
    home, fake, seed_image
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    fake.feishu_sent.clear()
    fake.mooya_edit_fail = {"text": 502}
    order = custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)
    out = custom_orders.run(ctx, order["order_id"])
    assert out["state"] == "failed" and "mooya 返回 HTTP 502" in out["error"]
    assert len(_edits(fake, "text")) == 2 and not fake.mooya_fit_requests
    assert _sent(fake, ME) == [("interactive", f"定制成图｜{code}（没做成）")]
    assert "改好再发一次「定制 货号 尺寸 内容」就行" in card_text(fake.feishu_cards[-1])
    assert custom_orders.public(custom_orders.get(ctx, order["order_id"]))[
        "error"
    ].startswith("MooyaError: mooya 返回 HTTP 502")
    assert "已经失败" in custom_orders.run(ctx, order["order_id"])["skipped"]


def test_unexpected_errors_still_end_with_a_card(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    fake.feishu_sent.clear()

    def boom(*_a, **_k):
        raise RuntimeError("意外")

    monkeypatch.setattr(custom_orders, "fit_size", boom)
    order = custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)
    out = custom_orders.run(ctx, order["order_id"])
    assert out["state"] == "failed" and out["error"] == "RuntimeError: 意外"
    assert _sent(fake, ME) == [("interactive", f"定制成图｜{code}（没做成）")]


# ---------------------------------------------------------------- 命令行、后台排队


def test_cli_make_detaches_one_task_per_order(
    home,
    fake,
    seed_image,
    capsys,
    spawned,  # noqa: F811
    monkeypatch,
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    spawned.clear()
    out = run(
        capsys,
        "custom",
        "make",
        code,
        "--size",
        "50x60",
        "--text",
        "Emma",
        "--deliver",
        f"feishu:{ME}",
        "--detach",
    )
    assert out["order_id"] == "CO0001" and out["detached"] is True
    assert (
        out["message"]
        == f"定制 CO0001：{code} 50x60 「Emma」 在做，两三分钟后把成图和效果图发给你"
    )
    assert [argv[2:] for argv in spawned] == [["custom", "run", "CO0001"]]
    order = custom_orders.get(ctx, "CO0001")
    assert (order["state"], order["deliver_to"], order["requested_by"]) == (
        "queued",
        ME,
        f"feishu:{ME}",
    )
    task = ctx.db.q1("SELECT kind, subject FROM bg_tasks ORDER BY task_id DESC LIMIT 1")
    assert (task["kind"], task["subject"]) == ("custom", "CO0001") and bg.KIND_LABELS[
        "custom"
    ] == "定制订单出图"
    # 已经有两单在跑：回话说前面还有几单
    real_running = bg.running
    monkeypatch.setattr(
        bg,
        "running",
        lambda _ctx: [
            {"kind": "custom", "task_id": t, "started_at": "2026-11-30T00:00:00Z"}
            for t in ("BG0001", "BG0002")
        ],
    )
    queued = run(
        capsys,
        "custom",
        "make",
        code,
        "--size",
        "30x40",
        "--text",
        "Milo",
        "--deliver",
        ME,
        "--detach",
    )
    assert queued["message"] == (
        f"定制 CO0002：{code} 30x40 「Milo」 排队中（前面还有 1 单），轮到后两三分钟把成图和效果图发给你"
    )
    monkeypatch.setattr(bg, "running", real_running)
    # --to-me 认沙箱里发消息的人；不写发给谁、尺寸不对、货号不认得都报错，不记单
    monkeypatch.setenv("DEERFLOW_CHANNEL_USER_ID", "ou_panshuai")
    mine = run(
        capsys,
        "custom",
        "make",
        code,
        "--size",
        "40x50",
        "--text",
        "Leo",
        "--to-me",
        "--detach",
    )
    assert custom_orders.get(ctx, mine["order_id"])["deliver_to"] == "ou_panshuai"
    for argv, message in (
        (["custom", "make", code, "--size", "50x60", "--text", "Emma"], "要写发给谁"),
        (
            [
                "custom",
                "make",
                code,
                "--size",
                "45x55",
                "--text",
                "Emma",
                "--deliver",
                ME,
            ],
            "尺寸「45x55」不对",
        ),
        (
            [
                "custom",
                "make",
                "NOPE0001",
                "--size",
                "50x60",
                "--text",
                "Emma",
                "--deliver",
                ME,
            ],
            "不是认得的货号",
        ),
        (
            [
                "custom",
                "make",
                code,
                "--size",
                "50x60",
                "--text",
                "Emma",
                "--deliver",
                "weixiao",
            ],
            "--deliver 要写飞书 open_id",
        ),
    ):
        assert cli.main(argv) != 0
        assert message in capsys.readouterr().out
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_orders") == 3
    # show
    shown = run(capsys, "custom", "show")
    assert [o["order_id"] for o in shown["orders"]] == [
        "CO0003",
        "CO0002",
        "CO0001",
    ] and shown["counts"] == {"queued": 3}
    assert run(capsys, "custom", "show", "CO0002")["content"] == "Milo"


def test_background_waits_its_turn_and_for_memory(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    code = _code(ctx, asset_id)
    order = custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)
    alive = [
        {"kind": "custom", "task_id": "BG0101", "started_at": "2026-11-30T00:00:00Z"},
        {
            "kind": "sizes-chat",
            "task_id": "BG0102",
            "started_at": "2026-11-30T00:00:01Z",
        },
        {"kind": "custom", "task_id": "BG0103", "started_at": "2026-11-30T00:00:02Z"},
        {"kind": "custom", "task_id": "BG0104", "started_at": "2026-11-30T00:00:03Z"},
    ]
    monkeypatch.setattr(bg, "current", lambda: "BG0104")
    monkeypatch.setattr(bg, "running", lambda _ctx: list(alive))
    steps: list[str] = []
    monkeypatch.setattr(bg, "step", lambda _ctx, label: steps.append(label))
    room = SimpleNamespace(ok=False, asked=0)

    def fake_room(_ctx, need_mb, key="start_ratio"):
        room.asked += 1
        assert (need_mb, key) == (memguard.CHAT_MB, "chat_ratio")
        return room.ok

    def fake_sleep(_seconds):
        # 第一次睡醒：前面那单做完了；第二次睡醒：内存够了
        if alive[0]["kind"] == "custom":
            alive.pop(0)
        else:
            room.ok = True

    monkeypatch.setattr(memguard, "room", fake_room)
    monkeypatch.setattr(custom_orders, "_sleep", fake_sleep)
    out = custom_orders.run(ctx, order["order_id"])
    assert (
        out["state"] == "done"
        and out["turn_seconds"] == 5
        and out["memory_seconds"] == 5
    )
    assert steps[0] == f"定制 {order['order_id']} 排队：前面还有 1 单"
    assert steps[1].startswith(f"定制 {order['order_id']}：等内存")
    # 排了太久也照做（不让一单卡死）
    monkeypatch.setattr(custom_orders, "TURN_WAIT_SECONDS", 10)
    monkeypatch.setattr(custom_orders, "_sleep", lambda _s: None)
    alive[:] = [
        {
            "kind": "custom",
            "task_id": f"BG02{i}",
            "started_at": f"2026-11-30T00:00:0{i}Z",
        }
        for i in range(3)
    ]
    monkeypatch.setattr(bg, "current", lambda: "BG022")
    room.ok = True
    late = custom_orders.run(
        ctx,
        custom_orders.make(ctx, code, "40x50", text="Emma", deliver_to=ME)["order_id"],
    )
    assert late["state"] == "done" and late["turn_seconds"] == 10
    # 不在后台里（命令行直接做）不排队
    monkeypatch.setattr(bg, "current", lambda: None)
    direct = custom_orders.run(
        ctx,
        custom_orders.make(ctx, code, "30x40", text="Emma", deliver_to=ME)["order_id"],
    )
    assert direct["state"] == "done" and "turn_seconds" not in direct


def test_print_gets_bleed_when_configured(home, fake, seed_image) -> None:
    from podflow import bleed, size_packs

    ctx, asset_id, *_ = _ready(home, fake, seed_image)
    set_config(home, "temu.listed.sizes", {"bleed_cm": 4})
    ctx = reopen(home)
    code = _code(ctx, asset_id)
    pattern_size = _image(
        store.ensure_local(ctx, scenes.pattern_path(ctx, asset_id)).read_bytes()
    ).size
    fake.mooya_fit_error = "视觉模型没答"
    out = custom_orders.run(
        ctx, custom_orders.make(ctx, code, "50x60", text="Emma", deliver_to=ME)["order_id"]
    )
    fitted = size_packs.target_box(*pattern_size, 5, 6, "stretch")["size"]
    bx, by = bleed.pixels(*fitted, (50, 60), 4)
    assert out["print"]["size"] == f"{fitted[0] + 2 * bx}x{fitted[1] + 2 * by}"
    assert out["print"]["method_text"].endswith("；四边各加 4 cm 出血（边框沿法线拉开）")
