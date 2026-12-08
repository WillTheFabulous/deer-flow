"""动销后的规格图案包（2026-11-11，feature-plans/pod-size-packs）与动销通知发给多个人。

- 一款第一次出单：进队出包（size_packs），P17 看图定拉伸还是裁切（带边框拉伸），出 3:4 / 4:5 / 5:6 三张 JPG 打成
  「货号_规格图案.zip」传 OSS，写进「已上架的款」/ 精作款的「规格图案」列（列版本 5，摆在下载图案后面）。
- 新动销卡片先等包（最多 wait_minutes）：做好了卡片写拉伸还是裁切、带「规格图案」按钮，后面跟图案原图 JPG 和压缩包；
  等不到先发卡片，包做好了补一张「规格图案｜货号」和压缩包。
- 判定失败重试，最后一次按拉伸兜底；判定记下后出包失败重试不再问大模型。人可以指定做法重出（--method），--notify 发给接收人。
- notify.sales.receivers：新动销、动销报告每人一份（按 open_id 发到单聊），图片和文件只传一次；一个人发不出去不挡别人，
  失败满次数不再给他发。
- 对账（2026-11-19）：首单在 temu.listed.sizes.since 之后、却没有可用包的款，巡检每 10 分钟补排（新动销那一下丢了的连卡片
  一起补、首单晚到的只出包、没做成的按规则重排，新鲜的做好后补发）；对话框一条消息可以要几款。
- 叠线逐档裁切（2026-11-23，temu.listed.sizes.engine: crop_line_fit）：交 mooya /crop-line-fit 判一次（三个比例、
  keep_tolerance 0），照回来的 plan 先裁再拉到精确比例；plan 记在 size_pack_fits（原图换了重判），回包不合格不用；
  判档失败照旧重试、最后按拉伸兜底；人工 --method 不问 mooya。
"""

from __future__ import annotations

import datetime as dt
import io
import zipfile

import numpy as np
import pytest
from PIL import Image

from conftest import card_text, crop_fit_reply, reopen, set_config
from podflow import (
    bg,
    cli,
    config,
    digest,
    doctor,
    feishu_table,
    listed_table,
    size_packs,
    store,
)
from podflow import db as dbmod
from podflow.stages.common import StageError
from podflow.util import dumps, iso, loads, sha256_bytes, utcnow
from test_analyze_queue import _done, _memory
from test_brief_notify import _brief, _links_of, _sale_cards, _sales_ledger, _sell, _sent_files, _titles
from test_mooya_listing import _listed_records
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")

RECEIVERS = [{"name": "韦笑", "open_id": "ou_weixiao"}, {"name": "盘帅", "open_id": "ou_panshuai"}]
NAMES = ["{code}_30x40_60x80.jpg", "{code}_40x50.jpg", "{code}_50x60.jpg"]


def _sizes_on(home, *, receivers: bool = True, **conf) -> None:
    set_config(home, "temu.listed.sizes", {"enabled": True, **conf})
    if receivers:
        set_config(home, "notify.sales.receivers", RECEIVERS)


def _sent_to(fake, who: str) -> list[tuple[str, str]]:
    return [(m["msg_type"], m["title"]) for m in fake.feishu_sent if m["to"] == who]


def _oss_bytes(ctx, fake, rel: str) -> bytes:
    return fake.oss_objects[store.object_key(ctx, rel)][0]


def _zip_images(data: bytes) -> dict[str, Image.Image]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert {i.compress_type for i in zf.infolist()} == {zipfile.ZIP_STORED}
        return {name: Image.open(io.BytesIO(zf.read(name))) for name in zf.namelist()}


def _source(ctx, asset_id: str) -> Image.Image:
    path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (asset_id,))
    return Image.open(io.BytesIO(store.ensure_local(ctx, path).read_bytes())).convert("RGB")


def _age(ctx, code: str, minutes: float) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE size_packs SET updated_at = ? WHERE code = ?",
            (iso(utcnow() - dt.timedelta(minutes=minutes)), code),
        )


def _pending(ctx) -> list[dict]:
    return loads(ctx.db.get_meta(digest.META_SALES_PENDING), []) or []


# ---------------------------------------------------------------- 几何


def test_target_boxes_stretch_keep_the_long_side_and_crop_follows_the_anchor() -> None:
    # 线上图案大多是 1856x2304（0.806）
    boxes = {
        (label, method): size_packs.target_box(1856, 2304, w, h, method, "left", "bottom")
        for label, w, h in size_packs.TARGETS
        for method in ("stretch", "crop")
    }
    assert boxes[("30x40_60x80", "stretch")] == {"size": (1728, 2304), "crop": None}
    assert boxes[("40x50", "stretch")] == {"size": (1843, 2304), "crop": None}
    assert boxes[("50x60", "stretch")] == {"size": (1920, 2304), "crop": None}
    # 3:4 比原图窄：裁左右，靠左就是从 0 开始；5:6 比原图宽：裁上下，靠下就是留下面
    assert boxes[("30x40_60x80", "crop")] == {"size": (1728, 2304), "crop": (0, 0, 1728, 2304)}
    assert boxes[("50x60", "crop")] == {"size": (1856, 2227), "crop": (0, 77, 1856, 2304)}
    # 居中
    assert size_packs.target_box(1856, 2304, 3, 4, "crop")["crop"] == (64, 0, 1792, 2304)
    # 横图把比例横过来；拉伸保留长边（宽）
    assert size_packs.target_box(2304, 1856, 3, 4, "stretch") == {"size": (2304, 1728), "crop": None}
    assert size_packs.target_box(2304, 1856, 5, 6, "crop", "right", "center")["crop"] == (77, 0, 2304, 1856)
    # 给 P17 看的改动幅度
    changes = size_packs.changes(1856, 2304)
    assert [c["ratio"] for c in changes] == ["3:4", "4:5", "5:6"]
    assert changes[0]["crop"] == "左右共裁 128 像素（宽的 6.9%）" and changes[0]["stretch"] == "宽压窄 6.9%"
    assert changes[2]["crop"] == "上下共裁 77 像素（高的 3.3%）" and changes[2]["stretch"] == "宽拉宽 3.4%"
    assert [c["ratio"] for c in size_packs.changes(2304, 1856)] == ["4:3", "5:4", "6:5"]


# ---------------------------------------------------------------- 新动销：等包、每人一份


def test_new_sale_waits_for_the_pack_then_every_receiver_gets_card_jpg_and_zip(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    _sell(fake, "ai_temu", "FLR0042")
    out = listed_table.pull(ctx)
    # 卡片先等规格图：两款进队、拉起后台，这一分钟一张都不发
    assert out["sales"]["count"] == 0 and not _sale_cards(fake)
    assert {c: size_packs.get(ctx, c)["state"] for c in ("Deer0001", "FLR0042")} == {
        "Deer0001": "queued",
        "FLR0042": "queued",
    }
    assert ["temu", "listed", "sizes", "--due"] in [argv[2:] for argv in spawned]
    assert "sales" not in digest.run_schedule(ctx)
    # 后台出包：P17 看图判定（假模型回拉伸），三张 JPG 打包传 OSS；对不上管线任务的老款没有图案
    built = size_packs.run(ctx)
    assert (built["built"], built["none"], built["failed"], built["left"]) == (1, 1, 0, 0)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["decided_by"]) == ("ok", "stretch", "llm")
    assert size_packs.get(ctx, "FLR0042")["state"] == "none"
    src = _source(ctx, asset_id)
    (seen,) = fake.p17_inputs
    assert (seen["pattern_size"]["width"], seen["pattern_size"]["height"]) == src.size
    assert seen["targets"] == size_packs.changes(*src.size)
    images = _zip_images(_oss_bytes(ctx, fake, pack["path"]))
    assert list(images) == [n.format(code="Deer0001") for n in NAMES]
    expected = [size_packs.target_box(*src.size, w, h, "stretch")["size"] for _l, w, h in size_packs.TARGETS]
    assert [(img.format, img.size) for img in images.values()] == [("JPEG", s) for s in expected]
    assert [f["size"] for f in pack["files"]] == [f"{w}x{h}" for w, h in expected]
    # 传完删本机副本；链接是下载名「货号_规格图案.zip」
    assert not (ctx.home / pack["path"]).exists() and pack["url"] and pack["expires_at"]
    assert "Deer0001_" in pack["url"] and ".zip" in pack["url"]
    # 下一分钟：两个人各收一张卡 + 图案原图 JPG + 规格图压缩包；老款只有卡片。图片、文件只传一次
    uploads = (len(fake.feishu_files), len(fake.feishu_images))
    sent = digest.run_schedule(ctx)["sales"]
    assert sent == {"sent": True, "count": 4, "files": 2, "packs": 2}
    for who in ("ou_weixiao", "ou_panshuai"):
        mine = _sent_to(fake, who)
        assert mine[:3] == [
            ("interactive", "新动销｜Deer0001"),
            ("file", "Deer0001_图案.jpg"),
            ("file", "Deer0001_规格图案.zip"),
        ]
        assert mine[3:] == [("interactive", "新动销｜FLR0042")]
    assert {m["id_type"] for m in fake.feishu_sent} == {"open_id"}
    assert (len(fake.feishu_files) - uploads[0], len(fake.feishu_images) - uploads[1]) == (2, 1)
    card = _sale_cards(fake)["Deer0001"]
    assert "规格图（3:4 / 4:5 / 5:6）：拉伸：四周一圈花边，裁切会让两侧变窄" in card_text(card)
    assert _links_of(card)["规格图案"] == pack["url"]
    old = _sale_cards(fake)["FLR0042"]
    assert "没有图案" in card_text(old) and "规格图" not in card_text(old) and "规格图案" not in _links_of(old)
    assert _pending(ctx) == []
    # 「已上架的款」：「规格图案」一格就是这个包，摆在下载图案后面；没动销的款没有
    feishu_table.sync(ctx)
    records = _listed_records(fake, ctx)
    assert records["Deer0001"][listed_table.F_SIZES] == {"link": pack["url"], "text": "Deer0001_规格图案.zip"}
    assert listed_table.F_SIZES not in records["FLR1103"] and listed_table.F_SIZES not in records["FLR0042"]
    table_id = listed_table._meta(ctx)["table_id"]
    assert fake.visible_names(table_id, "全部")[:4] == ["货号", "主图", listed_table.F_PATTERN, listed_table.F_SIZES]
    # 动销报告也是每人一份
    report = digest.send_digest(ctx, view=digest.digest_view(ctx, since=utcnow() - dt.timedelta(days=1)))
    assert report == {"sent": True, "receivers": 2}
    for who in ("ou_weixiao", "ou_panshuai"):
        assert _sent_to(fake, who)[-1][1].startswith("POD 动销｜")
    # 快到期续签，格子跟着换
    with ctx.db.tx() as conn:
        conn.execute("UPDATE size_packs SET expires_at = '2000-01-01T00:00:00Z' WHERE code = 'Deer0001'")
    assert listed_table.has_work(ctx)
    assert feishu_table.sync(ctx)["listed"]["size_links"] == 1
    assert size_packs.get(ctx, "Deer0001")["expires_at"] > iso(utcnow())


def test_card_goes_out_after_the_wait_and_the_pack_follows(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home, receivers=False)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    assert not _sale_cards(fake)
    # 等满 wait_minutes 包还没做好：先发卡片（写明还在做），原图照发
    events = _pending(ctx)
    events[0]["queued_at"] = iso(utcnow() - dt.timedelta(minutes=21))
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, digest.META_SALES_PENDING, dumps(events))
    assert digest.run_schedule(ctx)["sales"] == {"sent": True, "count": 1, "files": 1, "packs": 0}
    card = _sale_cards(fake)["Deer0001"]
    assert "规格图还在做，做好了单独发" in card_text(card) and "规格图案" not in _links_of(card)
    (event,) = _pending(ctx)
    assert event["to"]["default"]["card"] == "no_pack" and "done" not in event["to"]["default"]
    # 还没做好：每分钟看一眼，什么都不重发
    assert "sales" not in digest.run_schedule(ctx)
    # 做好了：补一张「规格图案｜货号」和压缩包，这一款发完
    size_packs.run(ctx)
    assert digest.run_schedule(ctx)["sales"] == {"sent": True, "count": 0, "files": 0, "packs": 1}
    assert _titles(fake)[-1] == "规格图案｜Deer0001"
    follow = fake.feishu_cards[-1]
    assert "Deer0001" in card_text(follow) and "做好了" in card_text(follow) and "拉伸" in card_text(follow)
    assert _links_of(follow)["规格图案"] == size_packs.get(ctx, "Deer0001")["url"]
    assert list(_sent_files(fake)) == ["Deer0001_图案.jpg", "Deer0001_规格图案.zip"]
    assert _pending(ctx) == []
    # 没配接收人时发到 notify.feishu 那个单聊
    assert {m["to"] for m in fake.feishu_sent} == {"oc_test"}


def test_decide_failures_retry_then_stretch_and_the_decision_is_kept(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home, receivers=False)
    ctx = reopen(home)
    fake.p17_result = {"method": "squash", "anchor_x": "center", "anchor_y": "center", "reason": "不认识的做法"}
    assert size_packs.enqueue(ctx, ["Deer0001"]) == ["Deer0001"]
    assert size_packs.enqueue(ctx, ["Deer0001"]) == []
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["attempts"]) == ("error", 1) and "P17 判定失败" in pack["last_error"]
    assert pack["method"] is None
    # 不到 RETRY_MINUTES 不重试
    assert size_packs.due(ctx) == []
    assert size_packs.due(ctx, utcnow() + dt.timedelta(minutes=size_packs.RETRY_MINUTES + 1)) == ["Deer0001"]
    _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
    size_packs.run(ctx)
    assert (size_packs.get(ctx, "Deer0001")["state"], size_packs.get(ctx, "Deer0001")["attempts"]) == ("error", 2)
    # 最后一次还判不出来：按拉伸兜底（不丢内容），照样出包
    _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["decided_by"], pack["attempts"]) == ("ok", "stretch", "fallback", 3)
    assert size_packs.method_text(pack) == "拉伸（大模型没判出来，按拉伸兜底）"
    # 判定记下以后出包失败（OSS 传不上）：重试沿用判定，不再问大模型；没传上的那份本机和登记都清掉
    fake.p17_result = {"method": "crop", "anchor_x": "center", "anchor_y": "top", "reason": "满版格子"}
    size_packs.enqueue(ctx, ["Deer0001"], force=True)
    asked = fake.stage_counts["P17"]
    fake.oss_fail_puts = 50
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["anchor_y"]) == ("error", "crop", "top")
    assert "传 OSS 失败" in pack["last_error"] and fake.stage_counts["P17"] == asked + 1
    assert not list((ctx.home / size_packs.EXPORT_DIR).glob("Deer0001-*.zip"))
    assert not ctx.db.scalar(
        "SELECT COUNT(*) FROM storage_objects WHERE path LIKE ? AND status <> 'uploaded'",
        (f"{size_packs.EXPORT_DIR}/%",),
    )
    fake.oss_fail_puts = 0
    _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["decided_by"]) == ("ok", "crop", "llm")
    assert fake.stage_counts["P17"] == asked + 1
    # 连续失败满 max_attempts：不再试
    size_packs.enqueue(ctx, ["Deer0001"], force=True)
    fake.oss_fail_puts = 10_000
    for _ in range(size_packs.max_attempts(ctx)):
        _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
        size_packs.run(ctx)
    assert size_packs.get(ctx, "Deer0001")["state"] == "gave_up" and size_packs.due(ctx) == []
    assert "规格图没做成" in "\n".join(digest._pack_lines(ctx, size_packs.get(ctx, "Deer0001")))


@pytest.mark.parametrize(
    ("state", "error"),
    [
        ("gave_up", "Deer0001 不在已上架的款里"),
        ("none", "没有图案（对不上图案管线任务的老款，或 mooya 那边没有）"),
    ],
)
def test_new_sale_redoes_a_pack_that_failed_before(home, fake, seed_image, spawned, state, error) -> None:  # noqa: F811
    """动销前有人手动要过、当时没做成（11-12 的 JUH0656：还没进底账，记成 gave_up）或没有图案的：新动销进队时重新做，
    卡片等这一次的结果，不当场写「没做成」。做好的、还在做的不重排。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    size_packs.enqueue(ctx, ["Deer0001"])
    attempts = size_packs.max_attempts(ctx) if state == "gave_up" else 1
    size_packs._update(ctx, "Deer0001", state=state, attempts=attempts, last_error=error)
    fake.feishu_sent.clear()
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    out = listed_table.pull(ctx)
    assert out["sales"]["count"] == 0 and not _sale_cards(fake)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["attempts"], pack["last_error"]) == ("queued", 0, None)
    assert ["temu", "listed", "sizes", "--due"] in [argv[2:] for argv in spawned]
    assert size_packs.run(ctx)["built"] == 1
    pack = size_packs.get(ctx, "Deer0001")
    assert digest.run_schedule(ctx)["sales"] == {"sent": True, "count": 2, "files": 2, "packs": 2}
    card = _sale_cards(fake)["Deer0001"]
    assert "规格图（3:4 / 4:5 / 5:6）：拉伸" in card_text(card) and "没做成" not in card_text(card)
    assert _links_of(card)["规格图案"] == pack["url"]
    for who in ("ou_weixiao", "ou_panshuai"):
        assert _sent_to(fake, who)[-1] == ("file", "Deer0001_规格图案.zip")
    # 做好的、出错等重试的不重排
    assert size_packs.enqueue(ctx, ["Deer0001"], retry_failed=True) == []
    assert size_packs.get(ctx, "Deer0001")["state"] == "ok"
    size_packs._update(ctx, "Deer0001", state="error", attempts=1)
    assert size_packs.enqueue(ctx, ["Deer0001"], retry_failed=True) == []
    assert (size_packs.get(ctx, "Deer0001")["state"], size_packs.get(ctx, "Deer0001")["attempts"]) == ("error", 1)


def test_asking_for_a_code_not_in_the_ledger_leaves_no_record(home, fake, seed_image, spawned, capsys) -> None:  # noqa: F811
    """`temu listed sizes <货号>` 先查底账：不在已上架的款里直接报错，不建 size_packs 行、不记 size_pack_requested
    （建了的话后台会记成 gave_up，进底账后新动销读到的就是这次的失败）。货号不分大小写。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    for extra in ([], ["--force"], ["--method", "stretch"], ["--notify"], ["--dry-run"]):
        assert cli.main(["temu", "listed", "sizes", "XYZ0001", *extra]) != 0
        assert "XYZ0001 不在已上架的款里：还没上架、写错了，或是在妙手里人工上的" in capsys.readouterr().out
    assert size_packs.get(ctx, "XYZ0001") is None and size_packs.due(ctx) == []
    assert not ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'size_pack_requested'")
    built = run(capsys, "temu", "listed", "sizes", "deer0001")
    assert (built["code"], built["state"]) == ("Deer0001", "ok")


def test_crop_keeps_the_anchored_side_and_people_can_override(home, fake, seed_image, spawned, capsys) -> None:  # noqa: F811
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    fake.p17_result = {
        "method": "crop",
        "anchor_x": "left",
        "anchor_y": "top",
        "has_border": False,
        "edge_content": False,
        "reason": "满版格子，主体偏左上",
    }
    size_packs.enqueue(ctx, ["Deer0001"])
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["method"], pack["anchor_x"], pack["anchor_y"]) == ("crop", "left", "top")
    assert size_packs.method_text(pack) == "裁切（靠左、靠上）：满版格子，主体偏左上"
    # 三张都是从原图左上角裁出来的那一块（JPG 有损，按平均像素差比）
    src = _source(ctx, asset_id)
    images = _zip_images(_oss_bytes(ctx, fake, pack["path"]))
    for (label, w, h), img in zip(size_packs.TARGETS, images.values(), strict=True):
        box = size_packs.target_box(*src.size, w, h, "crop", "left", "top")
        assert box["crop"][:2] == (0, 0) and img.size == box["size"], label
        diff = np.abs(np.asarray(img.convert("RGB"), dtype=int) - np.asarray(src.crop(box["crop"]), dtype=int))
        assert diff.mean() < 8, label
    # 人说要拉伸：指定做法重出，发给接收人（一张卡 + 压缩包）
    fake.feishu_sent.clear()
    out = run(capsys, "temu", "listed", "sizes", "Deer0001", "--method", "stretch", "--notify", "--by", "韦笑")
    assert (out["state"], out["method"], out["decided_by"]) == ("ok", "stretch", "manual")
    assert out["notified"] == {"sent": True, "receivers": 2}
    for who in ("ou_weixiao", "ou_panshuai"):
        assert _sent_to(fake, who) == [("interactive", "规格图案｜Deer0001"), ("file", "Deer0001_规格图案.zip")]
    assert size_packs.method_text(size_packs.get(ctx, "Deer0001")) == "拉伸（人工指定）"
    # 看一款：做好了的只看不重出
    shown = run(capsys, "temu", "listed", "sizes", "Deer0001")
    assert shown["state"] == "ok" and [f["name"] for f in shown["files"]] == [n.format(code="Deer0001") for n in NAMES]
    status = run(capsys, "temu", "listed", "sizes")
    assert status["states"] == {"ok": 1} and status["methods"] == {"stretch/manual": 1}
    # 只看判定不出包：问一次大模型，不写库、不上传（精作款用 mooya 给的原图）
    objects = len(fake.oss_objects)
    dry = run(capsys, "temu", "listed", "sizes", "FLR1103", "--dry-run")
    assert dry["dry_run"] and dry["method"] == "crop" and len(dry["files"]) == 3
    assert size_packs.get(ctx, "FLR1103") is None and len(fake.oss_objects) == objects
    # 裁切方向只配裁切
    assert cli.main(["temu", "listed", "sizes", "Deer0001", "--method", "stretch", "--anchor-y", "top"]) != 0
    assert "--anchor-x / --anchor-y" in capsys.readouterr().out


def test_old_listed_table_gets_the_sizes_column(home, fake, seed_image, monkeypatch) -> None:
    """11-11 之前建的表（列版本 4）：补上「规格图案」、重摆一次（货号、主图、下载图案、规格图案），做好包的行跟着写。"""
    full_specs = listed_table.field_specs
    patches = {"FIELDS_VERSION": 4, "SIZES_VERSION": 4, "LAYOUT_VERSION": 1, "FRONT": listed_table.FRONT[:3]}
    originals = {name: getattr(listed_table, name) for name in patches}
    for name, value in patches.items():
        monkeypatch.setattr(listed_table, name, value)
    monkeypatch.setattr(
        listed_table,
        "field_specs",
        lambda ctx: [s for s in full_specs(ctx) if s["field_name"] != listed_table.F_SIZES],
    )
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    table_id = listed_table._meta(ctx)["table_id"]
    names = [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    assert listed_table.F_SIZES not in names and listed_table._meta(ctx)["layout"] == 1
    # 新代码上线
    for name, value in originals.items():
        monkeypatch.setattr(listed_table, name, value)
    monkeypatch.setattr(listed_table, "field_specs", full_specs)
    _sizes_on(home, receivers=False)
    ctx = reopen(home)
    size_packs.enqueue(ctx, ["Deer0001"])
    size_packs.run(ctx)
    assert {r["code"] for r in listed_table._pending(ctx)} == {"Deer0001"}
    out = feishu_table.sync(ctx)
    assert "error" not in out
    names = [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]
    meta = listed_table._meta(ctx)
    assert names[-1] == listed_table.F_SIZES and meta["fields_version"] == listed_table.FIELDS_VERSION == 5
    assert meta["layout"] == listed_table.LAYOUT_VERSION == 2
    assert fake.visible_names(table_id, "全部")[:4] == ["货号", "主图", listed_table.F_PATTERN, listed_table.F_SIZES]
    records = _listed_records(fake, ctx)
    assert records["Deer0001"][listed_table.F_SIZES]["text"] == "Deer0001_规格图案.zip"
    assert listed_table._pending(ctx) == []


# ---------------------------------------------------------------- 接收人


def test_receivers_config_and_doctor(home, fake) -> None:
    _brief(home)
    ctx = reopen(home)
    assert digest.receivers(ctx) == [{"key": "default", "to": None, "name": ""}]
    set_config(
        home,
        "notify.sales.receivers",
        ["ou_aaaa", {"name": "盘帅", "open_id": "ou_bbbb"}, {"name": "群", "chat_id": "oc_cccc"}, {"name": "重复", "open_id": "ou_aaaa"}],
    )
    ctx = reopen(home)
    assert [(t["to"], t["name"]) for t in digest.receivers(ctx)] == [
        (("open_id", "ou_aaaa"), ""),
        (("open_id", "ou_bbbb"), "盘帅"),
        (("chat_id", "oc_cccc"), "群"),
    ]
    check = next(c for c in doctor.run(ctx)["checks"] if c["check"] == "通知方式（notify.style）")
    assert check["ok"] and check["detail"].endswith("发给 ou_aaaa、盘帅、群（3 人，各收一份）")
    for bad in ([{"name": "没写 id"}], "ou_aaaa", [3]):
        set_config(home, "notify.sales.receivers", bad)
        with pytest.raises(digest.ConfigError):
            digest.receivers(reopen(home))
    # 规格图和 JPG 开着时 doctor 各一行
    set_config(home, "notify.sales.receivers", [])
    set_config(home, "temu.listed.sizes.enabled", True)
    set_config(home, "pattern_jpg.enabled", True)
    checks = {c["check"]: c for c in doctor.run(reopen(home))["checks"]}
    assert not checks["规格图案（temu.listed.sizes）"]["ok"] and checks["规格图案（temu.listed.sizes）"]["level"] == "warn"
    assert not checks["下载图案转 JPG（pattern_jpg）"]["ok"]
    assert "图案原图、规格图案" in checks["通知方式（notify.style）"]["detail"]


def test_one_receiver_failing_does_not_hold_the_others(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    set_config(home, "notify.sales.receivers", RECEIVERS)
    ctx = reopen(home)
    # 卡片被拒会回落成纯文本再发一次：两条都失败才算这一分钟发不到他
    fake.feishu_fail_receivers["ou_panshuai"] = 2
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    out = listed_table.pull(ctx)["sales"]
    assert (out["count"], out["files"], out["packs"]) == (1, 1, 0)
    assert out["errors"][0]["to"] == "盘帅" and "230013" in out["errors"][0]["error"]
    expected = [("interactive", "新动销｜Deer0001"), ("file", "Deer0001_图案.jpg")]
    assert _sent_to(fake, "ou_weixiao") == expected and _sent_to(fake, "ou_panshuai") == []
    (event,) = _pending(ctx)
    assert event["to"]["ou_weixiao"]["done"] is True and event["to"]["ou_panshuai"]["fails"] == 1
    # 下一分钟只补盘帅：图片、文件不重新上传
    uploads = (len(fake.feishu_files), len(fake.feishu_images))
    assert digest.run_schedule(ctx)["sales"] == {"sent": True, "count": 1, "files": 1, "packs": 0}
    assert _sent_to(fake, "ou_panshuai") == expected and _sent_to(fake, "ou_weixiao") == expected
    assert (len(fake.feishu_files), len(fake.feishu_images)) == uploads
    assert _pending(ctx) == []
    # 一直发不出去的人：失败满 _FILE_TRIES 次不再给他发，别人照常
    fake.feishu_fail_receivers["ou_panshuai"] = 10_000
    _sell(fake, "ai_temu", "FLR1103")
    listed_table.pull(ctx)
    assert _sent_to(fake, "ou_weixiao")[-2:] == [("interactive", "新动销｜FLR1103"), ("file", "FLR1103_图案.jpg")]
    for _ in range(digest._FILE_TRIES):
        digest.run_schedule(ctx)
    assert _pending(ctx) == []
    assert [t for _k, t in _sent_to(fake, "ou_panshuai")] == ["新动销｜Deer0001", "Deer0001_图案.jpg"]


PACK_SENT = [("interactive", "规格图案｜Deer0001"), ("file", "Deer0001_规格图案.zip")]


def test_chat_request_builds_for_the_requester_only(home, fake, seed_image, spawned, capsys, monkeypatch) -> None:  # noqa: F811
    """对话框里要规格图（2026-11-12，pod-chat-lookup）：单独一类后台（sizes-chat）做这一款，做好只发给要的人；
    做好了的直接发不重做；指定做法照样重出、只发他。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    out = run(capsys, "temu", "listed", "sizes", "deer0001", "--deliver", "ou_asker", "--by", "feishu:ou_asker", "--detach")
    assert (out["code"], out["detached"], out["ready"]) == ("Deer0001", True, False)
    assert out["message"] == "Deer0001 的规格图在做，一两分钟后发给你"
    task = ctx.db.q1("SELECT kind, subject FROM bg_tasks WHERE task_id = ?", (out["task_id"],))
    assert (task["kind"], task["subject"]) == (size_packs.CHAT_KIND, "Deer0001")
    argv = spawned[-1][spawned[-1].index("temu") :]
    assert argv == ["temu", "listed", "sizes", "Deer0001", "--deliver", "ou_asker"]
    # 后台那一下：现做，只发给他（卡片 + 压缩包），动销接收人收不到
    done = run(capsys, *argv)
    assert (done["state"], done["rebuilt"], done["sent"]) == ("ok", True, {"sent": True, "receivers": 1})
    assert _sent_to(fake, "ou_asker") == PACK_SENT
    assert [m for m in fake.feishu_sent if m["to"] != "ou_asker"] == []
    # 已经做好了：马上发，不再问大模型
    calls = len(fake.p17_inputs)
    again = run(capsys, "temu", "listed", "sizes", "Deer0001", "--deliver", "ou_other", "--detach")
    assert again["ready"] and again["message"] == "Deer0001 的规格图已经有了，马上发给你"
    sent = run(capsys, "temu", "listed", "sizes", "Deer0001", "--deliver", "ou_other")
    assert not sent["rebuilt"] and len(fake.p17_inputs) == calls and _sent_to(fake, "ou_other") == PACK_SENT
    # 「重新判一下」：清掉上次的判定再问一次大模型
    forced = run(capsys, "temu", "listed", "sizes", "Deer0001", "--force", "--deliver", "ou_other")
    assert forced["rebuilt"] and len(fake.p17_inputs) == calls + 1 and _sent_to(fake, "ou_other") == PACK_SENT * 2
    # 指定做法（人设：--to-me，沙箱里发消息的人）：重出、只发他
    monkeypatch.setenv("DEERFLOW_CHANNEL_USER_ID", "ou_envuser")
    redo = run(capsys, "temu", "listed", "sizes", "Deer0001", "--method", "crop", "--anchor-y", "top", "--to-me", "--detach")
    argv = spawned[-1][spawned[-1].index("temu") :]
    assert not redo["ready"] and argv[3:] == ["Deer0001", "--deliver", "ou_envuser", "--method", "crop", "--anchor-y", "top"]
    done = run(capsys, *argv)
    pack = size_packs.get(ctx, "Deer0001")
    assert done["rebuilt"] and (pack["method"], pack["anchor_y"], pack["decided_by"]) == ("crop", "top", "manual")
    assert _sent_to(fake, "ou_envuser") == PACK_SENT and [m for m in fake.feishu_sent if m["to"] in ("ou_weixiao", "ou_panshuai")] == []
    # 不在已上架的款里、open_id 不对、--dry-run、不在飞书对话里用 --to-me、没开规格图案：都报错
    monkeypatch.delenv("DEERFLOW_CHANNEL_USER_ID")
    for args, message in (
        (["XYZ0001", "--deliver", "ou_asker", "--detach"], "不在已上架的款里：还没上架、写错了，或是在妙手里人工上的"),
        (["Deer0001", "--deliver", "not-an-id"], "--deliver 要写飞书 open_id"),
        (["Deer0001", "--deliver", "ou_asker", "--dry-run"], "--dry-run 不发东西"),
        (["Deer0001", "--to-me"], "认不出你是谁"),
    ):
        assert cli.main(["temu", "listed", "sizes", *args]) != 0
        assert message in capsys.readouterr().out
    set_config(home, "temu.listed.sizes", {"enabled": False})
    assert cli.main(["temu", "listed", "sizes", "Deer0001", "--deliver", "ou_asker"]) != 0
    assert "没开 temu.listed.sizes" in capsys.readouterr().out


def test_chat_request_waits_for_a_running_build_and_explains_none(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    """别的进程正在做这一款（租约）：自动队列跳过、留在队里；对话框这一路等它做完发它做的，不重做。
    没有图案的老款做一次是 none，发一张说明（没有压缩包）。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    key = f"{size_packs.BUILD_LEASE}Deer0001"
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, key, dumps({"owner": "other", "until": iso(utcnow() + dt.timedelta(minutes=5))}))
    size_packs.enqueue(ctx, ["Deer0001"])
    assert size_packs.build(ctx, "Deer0001") == {"code": "Deer0001", "busy": True}
    out = size_packs.run(ctx)
    assert (out["busy"], out["built"]) == (1, 0) and size_packs.get(ctx, "Deer0001")["state"] == "queued"
    naps: list[float] = []

    def other_finishes(seconds: float) -> None:
        # 睡这一下就当别人做完了：包写好、租约放掉
        naps.append(seconds)
        size_packs._build(ctx, "Deer0001", method=None, anchor_x=None, anchor_y=None, dry_run=False)
        with ctx.db.tx() as conn:
            ctx.db.del_meta(conn, key)

    monkeypatch.setattr(size_packs.time, "sleep", other_finishes)
    monkeypatch.setattr(size_packs, "DELIVER_WAIT_SECONDS", 5)
    calls = len(fake.p17_inputs)
    fake.feishu_sent.clear()
    result = size_packs.deliver(ctx, "Deer0001", "ou_asker")
    assert naps == [size_packs.DELIVER_POLL_SECONDS] and len(fake.p17_inputs) == calls + 1
    assert (result["state"], result["rebuilt"]) == ("ok", False) and _sent_to(fake, "ou_asker") == PACK_SENT
    # 要换做法时碰上别人正在做：等它做完，再按他说的重出（不是发别人做的那份）
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, key, dumps({"owner": "other", "until": iso(utcnow() + dt.timedelta(minutes=5))}))
    fake.feishu_sent.clear()
    crop = size_packs.deliver(ctx, "Deer0001", "ou_asker", method="crop")
    pack = size_packs.get(ctx, "Deer0001")
    assert len(naps) == 2 and crop["rebuilt"] and (pack["method"], pack["decided_by"]) == ("crop", "manual")
    assert _sent_to(fake, "ou_asker") == PACK_SENT
    fake.feishu_sent.clear()
    none = size_packs.deliver(ctx, "FLR0042", "ou_asker")
    assert none["state"] == "none" and _sent_to(fake, "ou_asker") == [("interactive", "规格图案｜FLR0042")]
    text = card_text(fake.feishu_cards[-1])
    assert "规格图没做成" in text and "没有图案（对不上图案管线任务的老款" in text


def test_chat_request_for_several_codes_starts_one_task(home, fake, seed_image, spawned, capsys, monkeypatch) -> None:  # noqa: F811
    """对话框一条消息要几款（2026-11-19；11-30 起一条消息一个后台）：每款各查底账，在底账的交给同一个 sizes-chat 后台
    按顺序做、做好一款发一款，回话一款一行；不在底账的那款写清楚、不挡别的款；同一款写两遍（不分大小写）只做一次。
    以前每款各起一个后台，一条消息 20 款就是 20 个进程（约 3.4G）。"""
    monkeypatch.setattr(dbmod, "_background", False)
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    size_packs.enqueue(ctx, ["FLR1103"])
    size_packs.run(ctx)
    assert size_packs.get(ctx, "FLR1103")["state"] == "ok"
    spawned.clear()
    out = run(
        capsys, "temu", "listed", "sizes", "deer0001", "FLR1103", "XYZ0001", "Deer0001",
        "--deliver", "ou_asker", "--by", "feishu:ou_asker", "--detach",
    )
    assert (out["detached"], out["count"]) == (True, 2)
    assert [i["code"] for i in out["items"]] == ["Deer0001", "FLR1103", "XYZ0001"]
    lines = out["message"].split("\n")
    assert lines[:3] == [
        "规格图 2 款，按顺序做、做好一款发一款，只发给你：",
        "- Deer0001 的规格图在做，一两分钟后发给你",
        "- FLR1103 的规格图已经有了，马上发给你",
    ]
    assert lines[3].startswith("- XYZ0001 不在已上架的款里：") and len(lines) == 4
    argv = spawned[0][spawned[0].index("temu") :]
    assert len(spawned) == 1 and argv == [
        "temu",
        "listed",
        "sizes",
        "Deer0001",
        "FLR1103",
        "--deliver",
        "ou_asker",
    ]
    tasks = ctx.db.q(
        "SELECT task_id, subject FROM bg_tasks WHERE kind = ? ORDER BY task_id",
        (size_packs.CHAT_KIND,),
    )
    assert [t["subject"] for t in tasks] == ["Deer0001+1"] and out["task_id"] == tasks[
        0
    ]["task_id"]
    requested = [
        loads(r["payload_json"])
        for r in ctx.db.q(
            "SELECT payload_json FROM events WHERE event = 'size_pack_requested' ORDER BY event_id"
        )
    ]
    assert [r["task_id"] for r in requested] == [out["task_id"]] * 2
    # 后台那一下（带着登记号跑同样的命令）：一款一款做，做好一款发一款，只发给他
    fake.feishu_sent.clear()
    monkeypatch.setenv(bg.ENV_KEY, out["task_id"])
    done = run(capsys, *argv)
    monkeypatch.setattr(bg, "_current", None)
    assert (done["codes"], done["sent"], done["skipped"]) == (2, 2, [])
    assert [r["code"] for r in done["results"]] == ["Deer0001", "FLR1103"]
    assert [t for _k, t in _sent_to(fake, "ou_asker")] == [
        "规格图案｜Deer0001",
        "Deer0001_规格图案.zip",
        "规格图案｜FLR1103",
        "FLR1103_规格图案.zip",
    ]
    assert (
        ctx.db.scalar(
            "SELECT status FROM bg_tasks WHERE task_id = ?", (out["task_id"],)
        )
        == "done"
    )
    # 命令行不转后台一次给几款：也是一款一款做完发，不等空位
    fake.feishu_sent.clear()
    direct = run(
        capsys,
        "temu",
        "listed",
        "sizes",
        "Deer0001",
        "FLR1103",
        "--deliver",
        "ou_other",
    )
    assert direct["codes"] == 2 and len(_sent_to(fake, "ou_other")) == 4
    # 一款都不在底账：不起后台，回话照样一款一行
    spawned.clear()
    none = run(capsys, "temu", "listed", "sizes", "XYZ0001", "ABC0002", "--deliver", "ou_asker", "--detach")
    assert none["count"] == 0 and none["message"].startswith("这几款都做不了规格图：\n- XYZ0001 不在已上架的款里")
    assert spawned == [] and "task_id" not in none
    # 几款一起只能配 --deliver / --to-me、一次最多 CHAT_MAX_CODES 款
    many = [f"AB{n:04d}" for n in range(size_packs.CHAT_MAX_CODES + 1)]
    for args, message in (
        (["Deer0001", "FLR1103"], "一次给几个货号只能和 --deliver / --to-me 一起用"),
        ([*many, "--deliver", "ou_asker", "--detach"], f"一次最多要 {size_packs.CHAT_MAX_CODES} 款规格图"),
    ):
        assert cli.main(["temu", "listed", "sizes", *args]) != 0
        assert message in capsys.readouterr().out
    assert spawned == []


def test_chat_tasks_take_turns_and_wait_for_memory(home, fake, seed_image, spawned, capsys, monkeypatch, tmp_path) -> None:  # noqa: F811
    """对话框规格图同时最多 CHAT_MAX_RUNNING 个后台在做（2026-11-30）：多出来的按拉起先后在后台开头等空位，回话里说一句；
    每款出包前内存不够（memguard chat_ratio）先等，最多 CHAT_MEMORY_WAIT_SECONDS 到了照做。"""
    monkeypatch.setattr(dbmod, "_background", False)
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    spawned.clear()
    # 四条消息（两个人各要两款）：第四条时已经有 3 个在做，回话里说排在后面
    outs = [
        run(capsys, "temu", "listed", "sizes", code, "--deliver", who, "--detach")
        for code, who in (
            ("Deer0001", "ou_asker"),
            ("FLR1103", "ou_asker"),
            ("Deer0001", "ou_other"),
            ("FLR1103", "ou_other"),
        )
    ]
    assert [
        o["message"].endswith("（现在有 3 个规格图在做，排在它们后面，轮到就开始）")
        for o in outs
    ] == [False, False, False, True]
    assert len(spawned) == 4
    # 第四个后台起来时前面 3 个都还在做：等，第一个做完它才开始
    naps: list[float] = []

    def first_finishes(seconds: float) -> None:
        naps.append(seconds)
        _done(ctx, outs[0]["task_id"])

    monkeypatch.setattr(size_packs, "_sleep", first_finishes)
    fake.feishu_sent.clear()
    monkeypatch.setenv(bg.ENV_KEY, outs[3]["task_id"])
    done = run(capsys, "temu", "listed", "sizes", "FLR1103", "--deliver", "ou_other")
    assert (
        naps == [size_packs.CHAT_POLL_SECONDS]
        and done["waited_turn_seconds"] == size_packs.CHAT_POLL_SECONDS
    )
    assert done["sent"] == 1 and _sent_to(fake, "ou_other") == [
        ("interactive", "规格图案｜FLR1103"),
        ("file", "FLR1103_规格图案.zip"),
    ]
    # 内存实占 6.5G / 7G 超过 80%：出包前等，等满上限照做；第三个后台前面只剩 1 个在做，不用等空位
    _memory(monkeypatch, tmp_path, 6.5)
    monkeypatch.setattr(size_packs, "CHAT_MEMORY_WAIT_SECONDS", 30)
    naps.clear()
    monkeypatch.setattr(size_packs, "_sleep", naps.append)
    monkeypatch.setenv(bg.ENV_KEY, outs[2]["task_id"])
    done = run(capsys, "temu", "listed", "sizes", "Deer0001", "--deliver", "ou_other")
    assert (
        naps == [size_packs.CHAT_POLL_SECONDS] * 3 and "waited_turn_seconds" not in done
    )
    assert done["results"][0]["waited_memory_seconds"] == 30 and done["sent"] == 1
    # 5.2G：过了拆解的 70%，没过规格图的 80%，不等
    _memory(monkeypatch, tmp_path, 5.2)
    naps.clear()
    monkeypatch.setenv(bg.ENV_KEY, outs[1]["task_id"])
    done = run(capsys, "temu", "listed", "sizes", "FLR1103", "--deliver", "ou_asker")
    monkeypatch.setattr(bg, "_current", None)
    assert (
        naps == []
        and "waited_memory_seconds" not in done["results"][0]
        and done["sent"] == 1
    )


# ---------------------------------------------------------------- 对账（2026-11-19）


def _reconcile_on(home, *, days: float = 30) -> None:
    """开规格图、配接收人，对账从 days 天前的首单起（线上是规格图上线的时刻）。"""
    _sizes_on(home, since=iso(utcnow() - dt.timedelta(days=days)))


def _lose_new_sales(monkeypatch, ctx) -> dict:
    """拉底账发现了新动销、却没进队（拉到一半出错、进队时连不上库那样）：镜像里有了首单，size_packs、待推送都没有。"""
    real = digest.queue_first_sales

    def lost(ctx, events):
        raise RuntimeError("进队时连不上库")

    monkeypatch.setattr(digest, "queue_first_sales", lost)
    try:
        return listed_table.pull(ctx)
    finally:
        monkeypatch.setattr(digest, "queue_first_sales", real)


def _pack_at(ctx, code: str, when: dt.datetime) -> None:
    with ctx.db.tx() as conn:
        conn.execute("UPDATE size_packs SET updated_at = ? WHERE code = ?", (iso(when), code))


def test_reconcile_backfills_lost_new_sales_and_late_first_orders(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    """新动销那一下丢了：对账把卡片连包一起补上（卡片照常等包）；首单进底账时已经过了新鲜窗口的只出包、不推；
    首单在 since 之前的（上线前就动销的老款）不补。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _reconcile_on(home)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    _sell(fake, "ai_temu", "FLR1103", hours_ago=60)
    _sell(fake, "ai_temu", "FLR0042", hours_ago=24 * 40)
    out = _lose_new_sales(monkeypatch, ctx)
    assert "进队时连不上库" in out["sales_error"]
    assert [size_packs.get(ctx, c) for c in ("Deer0001", "FLR1103", "FLR0042")] == [None, None, None]
    assert _pending(ctx) == [] and not _sale_cards(fake)
    assert size_packs.missing(ctx) == ["Deer0001", "FLR1103"]
    # 先只看会补哪些：什么都不动
    assert size_packs.reconcile(ctx, dry_run=True) == {"pushed": ["Deer0001"], "queued": ["FLR1103"], "dry_run": True}
    assert size_packs.get(ctx, "Deer0001") is None and _pending(ctx) == []
    # 补：新鲜的那款进待推送，两款都进队、拉起后台；老款不动
    spawned.clear()
    assert size_packs.reconcile(ctx) == {"pushed": ["Deer0001"], "queued": ["FLR1103"]}
    assert [e["code"] for e in _pending(ctx)] == ["Deer0001"]
    assert {c: size_packs.get(ctx, c)["state"] for c in ("Deer0001", "FLR1103")} == {"Deer0001": "queued", "FLR1103": "queued"}
    assert size_packs.get(ctx, "FLR0042") is None
    assert ["temu", "listed", "sizes", "--due"] in [argv[2:] for argv in spawned]
    # 都在做了：再对一次没有要补的，待推送的不会再进一次
    assert size_packs.reconcile(ctx) == {} and size_packs.missing(ctx) == []
    # 做好以后：新鲜的那款照常推新动销（每人一张卡 + 原图 + 压缩包）；晚到的那款只在表里，不推
    assert size_packs.run(ctx)["built"] == 2
    assert digest.run_schedule(ctx)["sales"] == {"sent": True, "count": 2, "files": 2, "packs": 2}
    assert set(_sale_cards(fake)) == {"Deer0001"}
    for who in ("ou_weixiao", "ou_panshuai"):
        assert _sent_to(fake, who) == [
            ("interactive", "新动销｜Deer0001"),
            ("file", "Deer0001_图案.jpg"),
            ("file", "Deer0001_规格图案.zip"),
        ]
    assert size_packs.get(ctx, "FLR1103")["state"] == "ok" and size_packs.reconcile(ctx) == {}


def test_reconcile_only_queues_the_pack_when_the_sale_is_already_pending(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    """新动销记进了待推送、只是包没排进队（queue_first_sales 里排包出错被吞掉）：对账只补包，不再进一次待推送。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _reconcile_on(home)
    ctx = reopen(home)
    real = size_packs.enqueue

    def broken(*args, **kwargs):
        raise RuntimeError("排包时连不上库")

    monkeypatch.setattr(size_packs, "enqueue", broken)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    monkeypatch.setattr(size_packs, "enqueue", real)
    (event,) = _pending(ctx)
    assert event["code"] == "Deer0001" and size_packs.get(ctx, "Deer0001") is None
    assert size_packs.reconcile(ctx) == {"queued": ["Deer0001"]}
    assert _pending(ctx) == [event] and size_packs.get(ctx, "Deer0001")["state"] == "queued"


def test_reconcile_retries_failed_packs_and_sends_the_fresh_ones(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    """没做成的包：记在进底账之前的（11-12 的 JUH0656）马上重排一次；进底账之后的 gave_up 隔 RECONCILE_RETRY_HOURS 再排、
    首单 RECONCILE_DAYS 天内、留着判定不再问大模型。首单还在新鲜窗口内的做好后给每个接收人补发「规格图案｜货号」和压缩包；
    真没有图案的（进底账之后判的 none）不动。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _reconcile_on(home)
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    _sell(fake, "ai_temu", "FLR1103", hours_ago=60)
    _sell(fake, "ai_temu", "FLR0042", hours_ago=10)
    _lose_new_sales(monkeypatch, ctx)
    ledger_at = utcnow() - dt.timedelta(days=2)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE listed_rows SET created_at = ?", (iso(ledger_at),))
    size_packs.enqueue(ctx, ["Deer0001", "FLR1103", "FLR0042"])
    size_packs._update(ctx, "Deer0001", state="gave_up", attempts=3, last_error="Deer0001 不在已上架的款里")
    size_packs._update(
        ctx, "FLR1103", state="gave_up", attempts=3, last_error="传 OSS 失败：超时",
        method="crop", anchor_x="center", anchor_y="top", reason="满版格子", decided_by="llm",
    )
    size_packs._update(ctx, "FLR0042", state="none", attempts=1, last_error="没有图案")
    _pack_at(ctx, "Deer0001", ledger_at - dt.timedelta(days=1))
    _pack_at(ctx, "FLR1103", utcnow() - dt.timedelta(hours=1))
    # 进底账之前记的失败马上重排（新鲜的要补发）；进底账之后的 gave_up 还不到 6 小时、真没有图案的都不动
    assert size_packs.missing(ctx) == ["Deer0001", "FLR1103"]
    assert size_packs.reconcile(ctx, dry_run=True) == {"retried": ["Deer0001"], "notify": ["Deer0001"], "dry_run": True}
    _pack_at(ctx, "FLR1103", utcnow() - dt.timedelta(hours=size_packs.RECONCILE_RETRY_HOURS, minutes=1))
    # 首单超过 RECONCILE_DAYS 天：gave_up 不再自动排，记在进底账之前的照样重排、但不补发
    later = utcnow() + dt.timedelta(days=size_packs.RECONCILE_DAYS + 1)
    assert size_packs.reconcile(ctx, later, dry_run=True) == {"retried": ["Deer0001"], "dry_run": True}
    fake.feishu_sent.clear()
    spawned.clear()
    asked = fake.stage_counts["P17"]
    assert size_packs.reconcile(ctx) == {"retried": ["Deer0001", "FLR1103"], "notify": ["Deer0001"]}
    deer, flr = size_packs.get(ctx, "Deer0001"), size_packs.get(ctx, "FLR1103")
    assert (deer["state"], deer["attempts"], deer["last_error"]) == ("queued", 0, None)
    assert (flr["state"], flr["attempts"], flr["method"], flr["anchor_y"], flr["decided_by"]) == ("queued", 0, "crop", "top", "llm")
    assert size_packs.get(ctx, "FLR0042")["state"] == "none"
    assert ctx.db.get_meta(f"{size_packs.NOTIFY_KEY}Deer0001") and not ctx.db.get_meta(f"{size_packs.NOTIFY_KEY}FLR1103")
    assert ["temu", "listed", "sizes", "--due"] in [argv[2:] for argv in spawned]
    # 做好：留着判定的那款不再问大模型；新鲜的那款补发给每个接收人，晚到的不发
    built = size_packs.run(ctx)
    assert built["built"] == 2 and fake.stage_counts["P17"] == asked + 1
    assert size_packs.get(ctx, "FLR1103")["method"] == "crop"
    assert next(r for r in built["results"] if r["code"] == "Deer0001")["notified"] == {"sent": True, "receivers": 2}
    for who in ("ou_weixiao", "ou_panshuai"):
        assert _sent_to(fake, who) == PACK_SENT
    assert not ctx.db.get_meta(f"{size_packs.NOTIFY_KEY}Deer0001")
    assert size_packs.reconcile(ctx) == {} and size_packs.missing(ctx) == []


def test_reconcile_notice_is_dropped_when_the_retry_fails_again(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    """补发只在做好时发：重排后又没做成（满 max_attempts 次），标记清掉、什么都不发；之后按进底账之后的 gave_up 隔 6 小时再排。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _reconcile_on(home)
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    _lose_new_sales(monkeypatch, ctx)
    size_packs.enqueue(ctx, ["Deer0001"])
    size_packs._update(ctx, "Deer0001", state="gave_up", attempts=3, last_error="Deer0001 不在已上架的款里")
    _pack_at(ctx, "Deer0001", utcnow() - dt.timedelta(days=2))
    with ctx.db.tx() as conn:
        conn.execute("UPDATE listed_rows SET created_at = ?", (iso(utcnow() - dt.timedelta(days=1)),))
    assert size_packs.reconcile(ctx) == {"retried": ["Deer0001"], "notify": ["Deer0001"]}
    fake.feishu_sent.clear()
    fake.oss_fail_puts = 10_000
    for _ in range(size_packs.max_attempts(ctx)):
        _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
        size_packs.run(ctx)
    assert size_packs.get(ctx, "Deer0001")["state"] == "gave_up"
    assert not ctx.db.get_meta(f"{size_packs.NOTIFY_KEY}Deer0001") and fake.feishu_sent == []
    # 刚失败的不马上再排；隔 RECONCILE_RETRY_HOURS 再排一次，首单还新鲜就再记补发
    assert size_packs.reconcile(ctx, dry_run=True) == {"dry_run": True}
    _pack_at(ctx, "Deer0001", utcnow() - dt.timedelta(hours=size_packs.RECONCILE_RETRY_HOURS, minutes=1))
    assert size_packs.reconcile(ctx, dry_run=True) == {"retried": ["Deer0001"], "notify": ["Deer0001"], "dry_run": True}


def test_reconcile_needs_since_and_shows_in_doctor_status_and_cli(home, fake, seed_image, spawned, capsys, monkeypatch) -> None:  # noqa: F811
    """temu.listed.sizes.since 不配不对账（doctor 没有这一行）；带 Z 的字符串、YAML 读成的 datetime / date 都认，写错报错；
    配了以后 doctor 列出缺规格图的款，`temu listed sizes --reconcile [--dry-run]` 手动补 / 看。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    _lose_new_sales(monkeypatch, ctx)
    check = "规格图对账（temu.listed.sizes.since）"
    assert size_packs.reconcile_since(ctx) is None
    assert size_packs.reconcile(ctx) == {} and size_packs.missing(ctx) == []
    assert check not in {c["check"] for c in doctor.run(ctx)["checks"]}
    assert cli.main(["temu", "listed", "sizes", "--reconcile"]) != 0
    assert "没配 temu.listed.sizes.since" in capsys.readouterr().out
    for raw, expected in (
        ("2026-11-11T08:49:00Z", dt.datetime(2026, 11, 11, 8, 49, tzinfo=dt.UTC)),
        ("2026-11-11T16:49:00+08:00", dt.datetime(2026, 11, 11, 8, 49, tzinfo=dt.UTC)),
        (dt.datetime(2026, 11, 11, 8, 49), dt.datetime(2026, 11, 11, 8, 49, tzinfo=dt.UTC)),
        (dt.date(2026, 11, 11), dt.datetime(2026, 11, 11, tzinfo=dt.UTC)),
    ):
        set_config(home, "temu.listed.sizes.since", raw)
        assert size_packs.reconcile_since(reopen(home)) == expected, raw
    set_config(home, "temu.listed.sizes.since", "上线那天")
    ctx = reopen(home)
    with pytest.raises(StageError, match="temu.listed.sizes.since 要写 ISO 时间"):
        size_packs.reconcile(ctx)
    bad = next(c for c in doctor.run(ctx)["checks"] if c["check"] == check)
    assert (bad["ok"], bad["level"]) == (False, "error")
    # 配好：doctor 列出缺的款；--reconcile 不带货号，--dry-run 只看
    set_config(home, "temu.listed.sizes.since", iso(utcnow() - dt.timedelta(days=30)))
    ctx = reopen(home)
    warn = next(c for c in doctor.run(ctx)["checks"] if c["check"] == check)
    assert (warn["ok"], warn["level"]) == (False, "warn") and warn["detail"].startswith("1 款有首单却没有可用规格图：Deer0001")
    status = run(capsys, "temu", "listed", "sizes")
    assert (status["missing"], status["missing_codes"]) == (1, ["Deer0001"]) and status["reconcile_since"]
    assert cli.main(["temu", "listed", "sizes", "Deer0001", "--reconcile"]) != 0
    assert "--reconcile 不带货号" in capsys.readouterr().out
    assert run(capsys, "temu", "listed", "sizes", "--reconcile", "--dry-run") == {"pushed": ["Deer0001"], "dry_run": True}
    assert size_packs.get(ctx, "Deer0001") is None
    assert run(capsys, "temu", "listed", "sizes", "--reconcile") == {"pushed": ["Deer0001"]}
    assert "没有要补的" in run(capsys, "temu", "listed", "sizes", "--reconcile")["message"]
    assert next(c for c in doctor.run(ctx)["checks"] if c["check"] == check)["ok"]
    set_config(home, "temu.listed.sizes.enabled", False)
    assert cli.main(["temu", "listed", "sizes", "--reconcile"]) != 0
    assert "没开 temu.listed.sizes" in capsys.readouterr().out


def test_auto_tick_reconciles_with_the_ten_minute_round(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    """网关定时器每分钟一跳：对账跟 10 分钟的巡检段走，没到巡检点不对账。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _reconcile_on(home)
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    _lose_new_sales(monkeypatch, ctx)
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, "last_auto_tick_at", iso(utcnow()))
    assert "sizes_reconcile" not in cli._auto_tick(ctx) and size_packs.get(ctx, "Deer0001") is None
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, "last_auto_tick_at")
    out = cli._auto_tick(ctx)
    assert out["sizes_reconcile"] == {"pushed": ["Deer0001"]} and "sizes_reconcile_error" not in out
    assert size_packs.get(ctx, "Deer0001")["state"] == "queued" and [e["code"] for e in _pending(ctx)] == ["Deer0001"]


# ---------------------------------------------------------------- 叠线逐档裁切（engine: crop_line_fit，2026-11-23）

FIT_LABELS = [label for label, _w, _h in size_packs.TARGETS]


def _fit(width: int, height: int, **kwargs) -> dict:
    """假 mooya 按规格图口径（三个比例、keep_tolerance 0）回的结果。"""
    return crop_fit_reply(width, height, list(size_packs.FIT_TARGETS), keep=0, **kwargs)


def _lines_on(home, *, receivers: bool = False) -> None:
    _sizes_on(home, receivers=receivers, engine="crop_line_fit")


def test_lines_plans_match_mooya_and_read_as_one_line() -> None:
    # 2026-11-23 线上真调 mooya（FLR0381，1856x2304，keep_tolerance 0，左右取到 50 档）回的三条 plan：假 mooya 要和它一样
    reply = _fit(1856, 2304, levels={"left_right": "50"})
    assert [
        (p["target"], p["mode"], p["pair"], p["need"], p["cut"], p["final"])
        for p in reply["plans"]
    ] == [
        ("3:4", "judge", "left_right", 128, 64, [1728, 2304]),
        ("4:5", "stretch", "left_right", 13, 0, [1843, 2304]),
        ("5:6", "stretch", "top_bottom", 77, 0, [1856, 2227]),
    ]
    fit = size_packs.check_fit(reply, 1856, 2304)
    assert list(fit["plans"]) == FIT_LABELS and fit["levels"] == {"left_right": "50"}
    assert fit["plans"]["30x40_60x80"] == {
        "target": "3:4",
        "mode": "judge",
        "pair": "left_right",
        "need": 128,
        "cut": 64,
        "final": [1728, 2304],
    }
    assert (
        size_packs.fit_reason(fit)
        == "3:4 左右裁到 50 档（共 64 像素）再压窄 3.6%；4:5 压窄 0.7%；5:6 压短 3.3%"
    )
    stuck = size_packs.check_fit(
        _fit(1856, 2304, levels={"left_right": "none"}), 1856, 2304
    )
    assert (
        size_packs.fit_reason(stuck)
        == "3:4 左右裁不了，压窄 6.9%；4:5 压窄 0.7%；5:6 压短 3.3%"
    )
    full = size_packs.check_fit(
        _fit(1856, 2304, levels={"left_right": "100"}), 1856, 2304
    )
    assert size_packs.fit_reason(full).startswith(
        "3:4 左右裁到 100 档（共 128 像素）；"
    )
    # 横图：比例横过来，3:4 裁上下
    land = size_packs.check_fit(
        _fit(2304, 1856, levels={"top_bottom": "25"}), 2304, 1856
    )
    assert land["plans"]["30x40_60x80"] == {
        "target": "3:4",
        "mode": "judge",
        "pair": "top_bottom",
        "need": 128,
        "cut": 32,
        "final": [2304, 1728],
    }
    # 正好 4:5 的原图：4:5 不用改
    exact = size_packs.check_fit(_fit(1600, 2000), 1600, 2000)
    assert exact["plans"]["40x50"][
        "mode"
    ] == "keep" and "；4:5 不用改；" in size_packs.fit_reason(exact)


def test_apply_plan_crops_both_ends_then_squeezes_like_mooya() -> None:
    # R 按列、G 按行变化：看得出裁掉的是哪几列、哪几行
    cols = np.tile((np.arange(1856) % 256).astype(np.uint8), (2304, 1))
    rows = np.tile((np.arange(2304) % 256).astype(np.uint8)[:, None], (1, 1856))
    img = Image.fromarray(np.stack([cols, rows, cols], axis=-1))
    full = size_packs.check_fit(
        _fit(1856, 2304, levels={"left_right": "100"}), 1856, 2304
    )["plans"]["30x40_60x80"]
    out = size_packs.apply_plan(img, full)
    assert out.size == (1728, 2304) and np.array_equal(
        np.asarray(out), np.asarray(img.crop((64, 0, 1792, 2304)))
    )
    half = size_packs.check_fit(
        _fit(1856, 2304, levels={"left_right": "50"}), 1856, 2304
    )["plans"]["30x40_60x80"]
    expected = img.crop((32, 0, 1824, 2304)).resize(
        (1728, 2304), Image.Resampling.LANCZOS
    )
    assert np.array_equal(
        np.asarray(size_packs.apply_plan(img, half)), np.asarray(expected)
    )
    # 奇数像素：前一端少裁一个（同 mooya crop_line_fit._split）
    odd = {"mode": "judge", "pair": "top_bottom", "cut": 5, "final": [1856, 2299]}
    assert np.array_equal(
        np.asarray(size_packs.apply_plan(img, odd)),
        np.asarray(img.crop((0, 2, 1856, 2301))),
    )
    assert (
        size_packs.apply_plan(
            img, {"mode": "keep", "pair": "left_right", "cut": 0, "final": [1856, 2304]}
        )
        is img
    )


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda r: r["decision"].update(error="RuntimeError: boom"), "mooya 判档失败"),
        (lambda r: r.update(decision=None), "不是叠线裁切结果"),
        (lambda r: r.update(size=[1000, 1000]), "对不上"),
        (lambda r: r["plans"].pop(1), "没回 4:5"),
        (lambda r: r["plans"][0].update(final="1728x2304"), "写坏了"),
        (lambda r: r["plans"][0].update(pair="diagonal"), "不认识"),
        (lambda r: r["plans"][0].update(cut=200), "裁切量不对"),
        (lambda r: r["plans"][1].update(cut=4), "裁切量不对"),
        (lambda r: r["plans"][0].update(final=[1900, 2304]), "放大了或动了另一轴"),
        (lambda r: r["plans"][0].update(final=[1728, 2300]), "放大了或动了另一轴"),
        (lambda r: r["plans"][2].update(final=[1856, 2100]), "不是 5:6"),
        (
            lambda r: r["plans"][2].update(pair="left_right", final=[1547, 2304]),
            "不是 5:6",
        ),
    ],
)
def test_check_fit_refuses_anything_off(change, error) -> None:
    reply = _fit(1856, 2304, levels={"left_right": "50"})
    change(reply)
    with pytest.raises(size_packs.FitError, match=error):
        size_packs.check_fit(reply, 1856, 2304)


def test_lines_engine_new_sale_builds_from_the_mooya_plan(
    home, fake, seed_image, capsys
) -> None:
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    _lines_on(home)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    built = size_packs.run(ctx)
    assert (built["built"], built["failed"]) == (1, 0)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["decided_by"], pack["anchor_x"]) == (
        "ok",
        "lines",
        "llm",
        "center",
    )
    # 交 mooya 判一次：三个比例、keep_tolerance 0，送同尺寸 JPEG；不问 P17
    src = _source(ctx, asset_id)
    (asked,) = fake.mooya_fit_requests
    assert asked["meta"] == {
        "targets": ["3:4", "4:5", "5:6"],
        "client_ref": "Deer0001",
        "keep_tolerance": 0,
    }
    assert (asked["format"], asked["size"]) == (
        "JPEG",
        src.size,
    ) and not fake.p17_inputs
    # 判定记在 size_pack_fits，带送判那张原图的 sha256
    row = listed_table.rows(ctx, code="Deer0001")[0]
    original = listed_table.pattern_file(ctx, row, original=True)["data"]
    fit = size_packs.stored_fit(ctx, "Deer0001", sha256_bytes(original))
    assert fit and list(fit["plans"]) == FIT_LABELS
    # 三张照 plan 出：至少一张先裁，都是精确比例、不放大
    assert any(p["cut"] for p in fit["plans"].values())
    images = _zip_images(_oss_bytes(ctx, fake, pack["path"]))
    assert list(images) == [n.format(code="Deer0001") for n in NAMES]
    for (label, w, h), img in zip(size_packs.TARGETS, images.values(), strict=True):
        plan = fit["plans"][label]
        assert (
            img.size == tuple(plan["final"])
            and img.width <= src.width
            and img.height <= src.height
        ), label
        assert (
            abs(max(img.size) / min(img.size) / (max(w, h) / min(w, h)) - 1)
            < size_packs.FIT_RATIO_TOLERANCE
        ), label
        diff = np.abs(
            np.asarray(img.convert("RGB"), dtype=int)
            - np.asarray(size_packs.apply_plan(src, plan), dtype=int)
        )
        assert diff.mean() < 8, label
    reason = size_packs.fit_reason(fit)
    assert (
        pack["reason"] == reason
        and size_packs.method_text(pack) == f"叠线逐档裁切：{reason}"
    )
    # 新动销卡片写每个比例怎么出的
    assert digest.run_schedule(ctx)["sales"]["packs"] == 1
    assert f"规格图（3:4 / 4:5 / 5:6）：叠线逐档裁切：{reason}" in card_text(
        _sale_cards(fake)["Deer0001"]
    )
    # 看一款带上每个规格的 plan；整体状态写做法
    shown = run(capsys, "temu", "listed", "sizes", "Deer0001")
    assert (
        shown["plans"] == size_packs._plan_summary(fit)
        and shown["levels"] == fit["levels"]
    )
    status = run(capsys, "temu", "listed", "sizes")
    assert status["engine"] == "crop_line_fit" and status["methods"] == {"lines/llm": 1}
    # 人指定做法：照旧走拉伸 / 裁切几何，不问 mooya；--force 按当前做法重判
    out = run(
        capsys,
        "temu",
        "listed",
        "sizes",
        "Deer0001",
        "--method",
        "crop",
        "--anchor-y",
        "top",
    )
    assert (out["method"], out["anchor_y"], out["decided_by"]) == (
        "crop",
        "top",
        "manual",
    ) and "plans" not in out
    assert len(fake.mooya_fit_requests) == 1
    out = run(capsys, "temu", "listed", "sizes", "Deer0001", "--force")
    assert (out["method"], out["decided_by"]) == ("lines", "llm") and len(
        fake.mooya_fit_requests
    ) == 2
    # 只判不出包（精作款用 mooya 给的原图）：问一次 mooya，不写库、不上传
    objects = len(fake.oss_objects)
    dry = run(capsys, "temu", "listed", "sizes", "FLR1103", "--dry-run")
    assert (
        dry["dry_run"] and dry["method"] == "lines" and list(dry["plans"]) == FIT_LABELS
    )
    assert (
        len(fake.mooya_fit_requests) == 3
        and fake.mooya_fit_requests[-1]["meta"]["client_ref"] == "FLR1103"
    )
    assert (
        size_packs.get(ctx, "FLR1103") is None
        and size_packs.stored_fit(ctx, "FLR1103") is None
    )
    assert len(fake.oss_objects) == objects
    # doctor 写明做法
    checks = {c["check"]: c for c in doctor.run(reopen(home))["checks"]}
    engine_check = checks["规格图做法（temu.listed.sizes.engine）"]
    assert engine_check["ok"] and "叠线逐档裁切" in engine_check["detail"]


def test_lines_engine_retries_then_falls_back_and_keeps_the_plan(
    home, fake, seed_image
) -> None:
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _lines_on(home)
    ctx = reopen(home)
    # 判档失败（mooya 回 decision.error）：记 error，隔 RETRY_MINUTES 重试，不记 plan
    fake.mooya_fit_error = "RuntimeError: boom"
    size_packs.enqueue(ctx, ["Deer0001"])
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["attempts"], pack["method"]) == ("error", 1, None)
    assert (
        "叠线裁切判定失败" in pack["last_error"]
        and "mooya 判档失败" in pack["last_error"]
    )
    assert size_packs.stored_fit(ctx, "Deer0001") is None
    # mooya 连不上（503）也一样
    fake.mooya_fit_error = ""
    fake.mooya_fail["fit"] = 503
    _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["attempts"]) == ("error", 2) and "HTTP 503" in pack[
        "last_error"
    ]
    # 最后一次还不行：按拉伸兜底，照样出包
    _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["decided_by"], pack["attempts"]) == (
        "ok",
        "stretch",
        "fallback",
        3,
    )
    assert size_packs.method_text(pack) == "拉伸（大模型没判出来，按拉伸兜底）"
    # 重判出来了但传 OSS 失败：重试沿用记下的 plan，不再问 mooya
    del fake.mooya_fail["fit"]
    size_packs.enqueue(ctx, ["Deer0001"], force=True)
    asked = len(fake.mooya_fit_requests)
    fake.oss_fail_puts = 50
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"]) == (
        "error",
        "lines",
    ) and "传 OSS 失败" in pack["last_error"]
    assert len(fake.mooya_fit_requests) == asked + 1 and size_packs.stored_fit(
        ctx, "Deer0001"
    )
    fake.oss_fail_puts = 0
    _age(ctx, "Deer0001", size_packs.RETRY_MINUTES + 1)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["state"], pack["method"], pack["decided_by"]) == ("ok", "lines", "llm")
    assert len(fake.mooya_fit_requests) == asked + 1
    # 对账留着判定重排：原图没换就沿用；原图换了（sha256 对不上）重判
    size_packs.enqueue(ctx, ["Deer0001"], force=True, keep_decision=True)
    size_packs.run(ctx)
    assert (
        size_packs.get(ctx, "Deer0001")["state"] == "ok"
        and len(fake.mooya_fit_requests) == asked + 1
    )
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE size_pack_fits SET source_sha = 'old' WHERE code = 'Deer0001'"
        )
    size_packs.enqueue(ctx, ["Deer0001"], force=True, keep_decision=True)
    size_packs.run(ctx)
    assert (
        size_packs.get(ctx, "Deer0001")["state"] == "ok"
        and len(fake.mooya_fit_requests) == asked + 2
    )
    # 改回 p17：做好的包不动；--force 才按 P17 重判
    set_config(home, "temu.listed.sizes.engine", "p17")
    ctx = reopen(home)
    assert size_packs.get(ctx, "Deer0001")["method"] == "lines"
    size_packs.enqueue(ctx, ["Deer0001"], force=True)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (pack["method"], pack["decided_by"]) == (
        "stretch",
        "llm",
    ) and fake.p17_inputs
    assert len(fake.mooya_fit_requests) == asked + 2


def test_lines_engine_refuses_a_bad_plan(home, fake, seed_image) -> None:
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _lines_on(home)
    ctx = reopen(home)
    held: list = []

    def enlarge(reply: dict) -> None:
        held.append(getattr(ctx.db._local, "conn", None))
        reply["plans"][0].update(final=[reply["size"][0] + 8, reply["size"][1]])

    fake.mooya_fit_reply = enlarge
    size_packs.enqueue(ctx, ["Deer0001"])
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert (
        pack["state"] == "error"
        and "放大了或动了另一轴" in pack["last_error"]
        and not pack["path"]
    )
    assert pack["method"] is None and size_packs.stored_fit(ctx, "Deer0001") is None
    # 等 mooya 判档时不占数据库连接
    assert held == [None]


def test_engine_setting_is_checked(home, fake) -> None:
    # 线上配置叠在样例上：只上代码不改配置时仍是 P17（先上 mooya 接口、再切 crop_line_fit）
    assert (
        config.load_example()["temu"]["listed"]["sizes"]["engine"]
        == size_packs.DEFAULT_ENGINE
        == "p17"
    )
    _sizes_on(home, receivers=False)
    ctx = reopen(home)
    assert size_packs.engine(ctx) == "p17"
    checks = {c["check"]: c for c in doctor.run(ctx)["checks"]}
    assert checks["规格图做法（temu.listed.sizes.engine）"]["ok"]
    assert "P17" in checks["规格图做法（temu.listed.sizes.engine）"]["detail"]
    set_config(home, "temu.listed.sizes.engine", "lines")
    ctx = reopen(home)
    with pytest.raises(StageError, match="temu.listed.sizes.engine 只能是"):
        size_packs.engine(ctx)
    check = {c["check"]: c for c in doctor.run(ctx)["checks"]}[
        "规格图做法（temu.listed.sizes.engine）"
    ]
    assert not check["ok"] and check["level"] == "error"
    assert "只能是" in size_packs.status(ctx)["engine"]
    # crop_line_fit 要连得上 mooya（交套图那个客户端的令牌）
    set_config(home, "temu.listed.sizes.engine", "crop_line_fit")
    set_config(home, "mooya.base_url", "")
    check = {c["check"]: c for c in doctor.run(reopen(home))["checks"]}[
        "规格图做法（temu.listed.sizes.engine）"
    ]
    assert not check["ok"] and "叠线逐档裁切要连 mooya" in check["detail"]


# ---------------------------------------------------------------- 设计出血（temu.listed.sizes.bleed_cm，2026-12-04）

BLEED_NAMES = ["{code}_30x40.jpg", "{code}_40x50.jpg", "{code}_50x60.jpg", "{code}_60x80.jpg"]
BLEED_INCHES = {"30x40": (30, 40, "30x40_60x80"), "40x50": (40, 50, "40x50"), "50x60": (50, 60, "50x60"),
                "60x80": (60, 80, "30x40_60x80")}


def test_bleed_on_builds_four_sizes_with_bleed(home, fake, seed_image) -> None:
    from podflow import bleed

    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home, receivers=False, engine="crop_line_fit", bleed_cm=4)
    ctx = reopen(home)
    fake.feishu_sent.clear()
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    assert size_packs.run(ctx)["built"] == 1
    pack = size_packs.get(ctx, "Deer0001")
    fit = size_packs.stored_fit(ctx, "Deer0001")
    src = _source(ctx, asset_id)
    images = _zip_images(_oss_bytes(ctx, fake, pack["path"]))
    assert list(images) == [n.format(code="Deer0001") for n in BLEED_NAMES]
    assert [f["name"] for f in pack["files"]] == list(images)
    for (name, img), item in zip(images.items(), pack["files"], strict=True):
        size = name.rsplit("_", 1)[1].removesuffix(".jpg")
        in_w, in_h, label = BLEED_INCHES[size]
        fitted = size_packs.apply_plan(src, fit["plans"][label])
        bx, by = bleed.pixels(*fitted.size, (in_w, in_h), 4)
        # 先照 plan 改好比例，再四边各加出血：比例图外面多一圈，里面那块和比例图一样
        assert img.size == (fitted.width + 2 * bx, fitted.height + 2 * by), name
        assert item["bleed_cm"] == 4 and item["finished_cm"] == [in_w * 2.5 + 8, in_h * 2.5 + 8]
        inner = np.asarray(img.convert("RGB"), dtype=int)[by + 60 : -by - 60, bx + 60 : -bx - 60]
        ref = np.asarray(fitted, dtype=int)[60:-60, 60:-60]
        assert np.abs(inner - ref).mean() < 8, name
    # 同为 3:4 的两张出血像素不一样
    assert pack["files"][0]["bleed_px"] != pack["files"][3]["bleed_px"]
    text = size_packs.method_text(pack)
    assert text.endswith("；四边各加 4 cm 出血（边框沿法线拉开）") and text.startswith("叠线逐档裁切：")
    assert digest.run_schedule(ctx)["sales"]["packs"] == 1
    card = card_text(_sale_cards(fake)["Deer0001"])
    assert f"规格图（30x40 / 40x50 / 50x60 / 60x80 英寸，含出血）：{text}" in card


def test_bleed_off_keeps_three_files_and_old_packs_untouched(home, fake, seed_image) -> None:
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home, receivers=False, engine="crop_line_fit")
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    size_packs.run(ctx)
    old = size_packs.get(ctx, "Deer0001")
    assert [f["name"] for f in old["files"]] == [n.format(code="Deer0001") for n in NAMES]
    assert size_packs.pack_label(old) == "3:4 / 4:5 / 5:6" and "出血" not in size_packs.method_text(old)
    # 打开出血以后做好的包不回头重做；--force 才按新口径出四张
    _sizes_on(home, receivers=False, engine="crop_line_fit", bleed_cm=4)
    ctx = reopen(home)
    size_packs.run(ctx)
    assert size_packs.get(ctx, "Deer0001")["path"] == old["path"]
    size_packs.enqueue(ctx, ["Deer0001"], force=True, keep_decision=True)
    size_packs.run(ctx)
    again = size_packs.get(ctx, "Deer0001")
    assert [f["name"] for f in again["files"]] == [n.format(code="Deer0001") for n in BLEED_NAMES]


def test_bleed_bad_config_does_not_build(home, fake, seed_image) -> None:
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home, receivers=False, engine="crop_line_fit", bleed_cm="四厘米")
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    assert pack["state"] != "ok" and "bleed_cm" in (pack.get("last_error") or "")
