"""定制订单出图（2026-11-30，feature-plans/pod-custom-orders）。

飞书单聊里发「定制 货号 尺寸 内容」（网关快捷命令）；照片定制把照片和「定制 货号 尺寸」放在同一条消息里，由人设带着照片路径调。
- 找图：图案原图——已上架的款同规格图（listed_table.pattern_file(original=True)），没上架的流水线款 scenes.pattern_path；
  效果图底图——已上架的款用商品主图原图（listed_table.main_image），没上架的用最近一套套图交付清单里的第一张场景图。
- 改图：交 mooya 直接编辑（`POST /api/service/v1/direct-edit`，焕新版「直接编辑」：自由策划一个方案 + 出一张，尺寸同底图），
  图案、效果图各一次、同时调。写进图里的字 mooya 出完读回核对，对不上带着读到的字重出一次（check 记 expected / read / ok /
  attempts）；效果图不核对。
- 裁尺寸：订单尺寸对应一个比例（30x40、60x80 = 3:4，40x50 = 4:5，50x60 = 5:6；原图是横的就横过来），交 mooya 叠线逐档裁切
  （同规格图，只送这一个比例、keep_tolerance 0），照 plan 裁、拉到精确比例，不放大；判档失败、连不上按拉伸兜底。
  开着 temu.listed.sizes.bleed_cm 时再按订单尺寸四边加出血（bleed.py，边框沿法线拉开），同规格图。
  成图、效果图都出 JPG（pattern_jpg.quality，4:4:4）。
- 存发：「货号_定制_50x60.jpg」「货号_定制_效果图.jpg」存进 exports/custom-orders/、传 OSS、签链接；一张「定制成图｜货号」
  （尺寸、内容、怎么裁的、文字核对、两张缩略图、下载按钮）+ 两个文件，只发给要图的人；没做成的发一张说明卡。
  效果图没做成不挡成图（卡片上写原因）。
- 每单一行 custom_orders（CO…）：queued → running → done / failed。后台 kind custom 一单一个（`podctl custom run CO…`），
  按拉起先后排队：前面在做的不到 MAX_RUNNING 单、内存够（memguard chat_ratio）才开始，等的时候放下库连接。
"""

from __future__ import annotations

import base64
import binascii
import concurrent.futures
import io
import re
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from . import (
    bg,
    bleed,
    feishu,
    feishu_table,
    images,
    listed_table,
    memguard,
    mooya,
    notify,
    oss,
    pattern_jpg,
    scenes,
    size_packs,
    store,
)
from . import config as cfgmod
from .context import Ctx
from .db import log_event, next_id
from .stages.common import StageError
from .util import dumps, iso, loads, now_iso, utcnow

KIND = "custom"
EXPORT_DIR = "exports/custom-orders"
# 订单尺寸（英寸，宽 x 高）→ 比例（竖版）：30x40 和 60x80 同为 3:4
SIZES: dict[str, tuple[int, int]] = {
    "30x40": (3, 4),
    "40x50": (4, 5),
    "50x60": (5, 6),
    "60x80": (3, 4),
}
TEXT = "text"
PHOTO = "photo"
MOCKUP = "mockup"
# 写进图里的字最多几个字（mooya expect_text 同一个上限）
MAX_TEXT = 200
# 客户照片：读进来转成 JPG 存一份（长边不超过 PHOTO_MAX_SIDE，模型用不着更大的）
PHOTO_MAX_BYTES = 30 * 1024 * 1024
PHOTO_MAX_SIDE = 2048
PHOTO_QUALITY = 92
PHOTO_NOTE = "客户照片：把照片里的主体（人或宠物）换进图案里的照片位置"
# 送 mooya 的底图超过这么大先转成同尺寸 JPEG（mooya 服务接口单文件上限 40MB）
UPLOAD_MAX_BYTES = 30 * 1024 * 1024
UPLOAD_QUALITY = 95
# 同时最多几单在调 mooya（按后台拉起先后排队）；排队、等内存最多各等这么久（到了照做），隔这么久看一次
MAX_RUNNING = 2
TURN_WAIT_SECONDS = 3600
MEMORY_WAIT_SECONDS = 600
POLL_SECONDS = 5
# 一次直接编辑最多等多久（策划 + 出图，核对没过再出一次；mooya 那边网关 22 分钟超时）；连不上 / 5xx 再试一次
EDIT_TIMEOUT = 1200
EDIT_TRIES = 2
# 叠线裁切连不上 / 5xx 再试一次，还不行按拉伸兜底
FIT_TRIES = 2
STATES = ("queued", "running", "done", "failed")
FINAL_STATES = ("done", "failed")
SHOW_LIMIT = 10
_FAILURES = (
    StageError,
    store.StorageError,
    oss.OSSError,
    httpx.HTTPError,
    OSError,
    ValueError,
    KeyError,
    mooya.MooyaError,
    feishu.FeishuError,
    notify.NotifyError,
    cfgmod.ConfigError,
)
_SIZE_RE = re.compile(
    r"^\s*(\d{2})\s*[xX×*＊]\s*(\d{2})\s*(?:英寸|寸|inch(?:es)?|in|\"|″)?\s*$"
)
_QUOTES = "\"'“”‘’「」『』"
_MAP_RE = re.compile(r"\s*(?:=|＝|->|→)\s*")


# ---------------------------------------------------------------- 解析


def parse_size(text: str | None) -> str:
    """「50x60」「50*60」「50×60 英寸」都认，宽高写反（60x50）也认成 50x60；不是毛毯的四个尺寸报错。"""
    match = _SIZE_RE.match(str(text or ""))
    if match:
        short, long = sorted((int(match.group(1)), int(match.group(2))))
        if f"{short}x{long}" in SIZES:
            return f"{short}x{long}"
    raise StageError(f"尺寸「{text}」不对：只做 {' / '.join(SIZES)}（英寸）")


def parse_text(text: str | None) -> dict[str, str]:
    """要写进图里的字：{to, source}。「BUDDY=EMMA」「BUDDY→EMMA」指明把原文 BUDDY 换成 EMMA；大小写照客户写的。"""
    value = " ".join(str(text or "").split()).strip(_QUOTES + " ")
    if not value:
        return {"to": "", "source": ""}
    parts = _MAP_RE.split(value, maxsplit=1)
    source, to = (parts[0], parts[1]) if len(parts) == 2 else ("", value)
    source, to = source.strip(_QUOTES + " "), to.strip(_QUOTES + " ")
    if not to or (len(parts) == 2 and not source):
        raise StageError(
            f"定制内容「{value}」看不懂：直接写要印的字，或写成「原文=新字」（如 BUDDY=EMMA）"
        )
    if len(to) > MAX_TEXT:
        raise StageError(f"定制内容超过 {MAX_TEXT} 个字")
    return {"to": to, "source": source}


def ratio_of(size: str) -> str:
    ratio_w, ratio_h = SIZES[size]
    return f"{ratio_w}:{ratio_h}"


def print_filename(code: str, size: str) -> str:
    return f"{code}_定制_{size}.jpg"


def mockup_filename(code: str) -> str:
    return f"{code}_定制_效果图.jpg"


# ---------------------------------------------------------------- 找图


def find(ctx: Ctx, text: str) -> dict[str, Any]:
    """认货号（各店都认，不分大小写，没上架的也认）：{code, asset_id, item}；item 是「已上架的款」那一行，没上架为 None。"""
    from . import lookup  # 查询要读很多表，用时再导入

    raw = str(text or "").strip()
    code = lookup.resolve_code(ctx, raw)
    if not code:
        raise StageError(f"{raw} 不是认得的货号（已上架的款、各店领了号的款里都没有）")
    rows = listed_table.rows(ctx, code=code)
    item = rows[0] if rows else None
    asset_id = (item or {}).get("asset_id") or ctx.db.scalar(
        "SELECT asset_id FROM store_listings WHERE code = ? AND asset_id IS NOT NULL ORDER BY updated_at DESC",
        (code,),
    )
    if item is None and not asset_id:
        raise StageError(f"{code} 不在已上架的款里，也不是这条流水线上的款，找不到图案")
    return {"code": code, "asset_id": asset_id, "item": item}


def pattern(ctx: Ctx, found: dict[str, Any]) -> bytes:
    """图案原图（规格图同源）。没有图案、文件太大抛 StageError；读不到、下不来抛 _FAILURES 里的错。"""
    code = found["code"]
    if found["item"] is not None:
        got = listed_table.pattern_file(ctx, found["item"], original=True)
        if got is None:
            raise StageError(
                f"{code} 没有图案（对不上图案管线任务的老款，或 mooya 还没签到图案链接）"
            )
        if got["data"] is None:
            raise StageError(
                f"{code} 的图案原文件太大（{got['bytes'] // 1024 // 1024} MB），做不了"
            )
        return got["data"]
    path = scenes.pattern_path(ctx, found["asset_id"])
    if not path:
        raise StageError(f"{code} 找不到图案文件")
    return pattern_jpg.read_stored(ctx, path)


def mockup_base(ctx: Ctx, found: dict[str, Any]) -> tuple[bytes | None, str]:
    """效果图底图：(字节, 哪一张)；已上架的款用商品主图，没上架的（或主图没了）用最近一套套图的第一张场景图。
    都找不到返回 (None, 原因)。"""
    if found["item"] is not None:
        data = listed_table.main_image(ctx, found["item"])
        if data is not None:
            return data, "商品主图"
    asset_id = found["asset_id"]
    latest = scenes.latest_sets(ctx, [asset_id]).get(asset_id) if asset_id else None
    if latest:
        files = [
            f for f in scenes.delivery_files(ctx, latest["set_id"]) if f.get("path")
        ]
        first = next((f for f in files if f.get("role") == "scene"), None)
        if first is not None:
            return pattern_jpg.read_stored(
                ctx, first["path"]
            ), f"套图 {latest['set_id']} 第 {first['seq']} 张"
        row = ctx.db.q1(
            "SELECT image_id, path FROM scene_images WHERE set_id = ? AND role = 'scene' ORDER BY idx LIMIT 1",
            (latest["set_id"],),
        )
        if row is not None:
            return pattern_jpg.read_stored(
                ctx, row["path"]
            ), f"套图 {latest['set_id']} 的 {row['image_id']}"
    return None, "找不到商品主图和套图场景图"


# ---------------------------------------------------------------- 意图


def _core(kind: str, text: dict[str, str], where: str) -> str:
    """要改什么（不带「其余保持原样」）：where 是「图案」或「印花」。"""
    to, source = text["to"], text["source"]
    if kind == PHOTO:
        out = (
            f"把{where}里的照片（相框或照片位置里的人物或宠物）换成参考照片里的主体：主体的长相、毛色、花纹和神态照参考照片，"
            "照片的位置、大小、形状、边缘处理和整体画风跟原来一样。"
        )
        if to:
            target = f"「{source}」" if source else "可定制的名字"
            out += f"同时把{where}里{target}换成「{to}」，沿用原来的字体、颜色、大小和位置，拼写和大小写严格照「{to}」。"
        return out
    target = f"「{source}」" if source else "可定制的文字（名字、字母或短语）"
    return (
        f"把{where}里{target}换成「{to}」：新字沿用原来那段字的字体、字重、颜色、描边、阴影、大小、弧度和位置，"
        f"拼写、大小写和空格严格照「{to}」；字数变了就在原来的位置和宽度里排开，不要超出原来的范围。"
    )


def intent(kind: str, text: dict[str, str], *, mockup: bool = False) -> str:
    """交给 mooya 直接编辑的意图（自由策划据此写英文出图提示词）。"""
    if mockup:
        return (
            "这是一张毛毯的商品图，毯子上印着这款图案。只改毯子印花里的定制内容："
            + _core(kind, text, "印花")
            + "毯子的褶皱、透视和光影跟着原来走；画面里其他东西（人物、家具、背景、构图、光线）都保持原样。"
        )
    return (
        _core(kind, text, "这张图案")
        + "图案里其余的文字、图形、颜色、构图和边框都保持原样，不增不删任何元素。"
    )


# ---------------------------------------------------------------- 记一单


def get(ctx: Ctx, order_id: str) -> dict[str, Any] | None:
    row = ctx.db.q1(
        "SELECT * FROM custom_orders WHERE order_id = ?", (str(order_id or "").upper(),)
    )
    return dict(row) if row else None


def _update(ctx: Ctx, order_id: str, **fields: Any) -> None:
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with ctx.db.tx() as conn:
        conn.execute(
            f"UPDATE custom_orders SET {sets} WHERE order_id = ?",
            (*fields.values(), order_id),
        )


def _read_photo(path_text: str) -> bytes:
    """客户照片（人设给的上传路径）：转正方向、白底、长边不超过 PHOTO_MAX_SIDE 的 JPG。"""
    path = Path(path_text).expanduser()
    if not path.is_file():
        raise StageError(f"照片 {path_text} 不存在（要用这条消息里上传的照片路径）")
    data = path.read_bytes()
    if len(data) > PHOTO_MAX_BYTES:
        raise StageError(f"照片超过 {PHOTO_MAX_BYTES // 1024 // 1024}MB")
    try:
        img = images.to_rgb(images.open_image(data))
    except (OSError, ValueError) as exc:
        raise StageError(f"照片打不开：{exc}") from exc
    img.thumbnail((PHOTO_MAX_SIDE, PHOTO_MAX_SIDE), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=PHOTO_QUALITY)
    return buf.getvalue()


def make(
    ctx: Ctx,
    code_text: str,
    size_text: str,
    *,
    text: str | None = None,
    photo: str | None = None,
    deliver_to: str,
    by: str | None = None,
) -> dict[str, Any]:
    """记一单（queued）：认货号、尺寸、内容，照片读进来存一份。不做图（run 做）；格式不对、认不出抛 StageError。"""
    found = find(ctx, code_text)
    size = parse_size(size_text)
    parsed = parse_text(text)
    kind = PHOTO if photo else TEXT
    if kind == TEXT and not parsed["to"]:
        raise StageError(
            f"文字定制要写定制内容，比如：定制 {found['code']} {size} Emma"
        )
    photo_bytes = _read_photo(photo) if photo else None
    now = now_iso()
    content = " ".join(str(text or "").split()).strip(_QUOTES + " ") or None
    with ctx.db.tx() as conn:
        order_id = next_id(conn, "custom")
        photo_path = None
        if photo_bytes is not None:
            photo_path = f"{EXPORT_DIR}/{order_id}-{utcnow():%Y%m%d%H%M%S%f}-photo.jpg"
            store.save(ctx, conn, ctx.home / photo_path, photo_bytes)
        conn.execute(
            "INSERT INTO custom_orders(order_id, code, asset_id, size, kind, content, photo_path, requested_by, deliver_to,"
            " state, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)",
            (
                order_id,
                found["code"],
                found["asset_id"],
                size,
                kind,
                content,
                photo_path,
                by,
                deliver_to,
                now,
                now,
            ),
        )
        log_event(
            conn,
            order_id,
            "custom_order_requested",
            {
                "code": found["code"],
                "size": size,
                "kind": kind,
                "content": content,
                "by": by,
                "to": deliver_to,
            },
        )
    return get(ctx, order_id) or {}


def describe(order: dict[str, Any]) -> str:
    """「FLRP2384 50x60「Emma」」「LMT0084 40x50 照片 +「Max」」。"""
    content = order.get("content") or ""
    what = (
        ("照片" + (f" +「{content}」" if content else ""))
        if order.get("kind") == PHOTO
        else f"「{content}」"
    )
    return f"{order['code']} {order['size']} {what}"


def start(ctx: Ctx, order: dict[str, Any]) -> dict[str, Any]:
    """拉起这一单的后台（kind custom），回一句给网关 / 人设转告。"""
    alive = sum(1 for t in bg.running(ctx) if t["kind"] == KIND)
    task = bg.spawn(
        ctx, ["custom", "run", order["order_id"]], kind=KIND, subject=order["order_id"]
    )
    head = f"定制 {order['order_id']}：{describe(order)}"
    message = (
        f"{head} 排队中（前面还有 {alive - MAX_RUNNING + 1} 单），轮到后两三分钟把成图和效果图发给你"
        if alive >= MAX_RUNNING
        else f"{head} 在做，两三分钟后把成图和效果图发给你"
    )
    return {
        "order_id": order["order_id"],
        "code": order["code"],
        "size": order["size"],
        "detached": True,
        "task_id": task["task_id"],
        "message": message,
    }


# ---------------------------------------------------------------- 做图


def _ext(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "png"


def _upload_bytes(data: bytes) -> bytes:
    """送 mooya 的底图：超过 UPLOAD_MAX_BYTES 的转成同尺寸 JPEG（像素不变）。"""
    if len(data) <= UPLOAD_MAX_BYTES:
        return data
    return size_packs._encode(
        images.to_rgb(images.open_image(data)), UPLOAD_QUALITY, None
    )


def _decode(reply: Any, part: str) -> dict[str, Any]:
    """mooya 直接编辑的回包：图解开、打得开才算数，{image, width, height, check, attempts, history_id, model, plan_title}。"""
    if not isinstance(reply, dict) or not reply.get("image"):
        raise StageError(f"mooya 直接编辑（{part}）没回图：{str(reply)[:120]}")
    try:
        data = base64.b64decode(reply["image"], validate=True)
        width, height = images.open_image(data).size
    except (binascii.Error, OSError, ValueError) as exc:
        raise StageError(f"mooya 直接编辑（{part}）回的图打不开：{exc}") from exc
    return {
        "image": data,
        "width": width,
        "height": height,
        "check": reply.get("check") if isinstance(reply.get("check"), dict) else None,
        "attempts": reply.get("attempts"),
        "history_id": reply.get("historyId"),
        "model": reply.get("model"),
        "plan_title": reply.get("planTitle"),
    }


def _edit(
    ctx: Ctx,
    client_name: str,
    order: dict[str, Any],
    *,
    part: str,
    data: bytes,
    kind: str,
    text: dict[str, str],
    photo: bytes | None,
) -> dict[str, Any]:
    """调一次 mooya 直接编辑（在线程里跑，不碰数据库）；连不上 / 5xx 再试一次。part 是 print / mockup。"""
    upload = _upload_bytes(data)
    mockup = part == MOCKUP
    last: mooya.MooyaError | None = None
    for _ in range(EDIT_TRIES):
        try:
            with mooya.Client(ctx, client=client_name) as api:
                reply = api.direct_edit(
                    data=upload,
                    filename=f"{order['code']}-{part}.{_ext(upload)}",
                    intent=intent(kind, text, mockup=mockup),
                    kind=MOCKUP if mockup else kind,
                    expect_text="" if mockup else text["to"],
                    photo=photo,
                    photo_name=f"{order['order_id']}-photo.jpg",
                    photo_note=PHOTO_NOTE if photo is not None else "",
                    client_ref=f"{order['order_id']}:{part}",
                    timeout=EDIT_TIMEOUT,
                )
            return _decode(reply, "效果图" if mockup else "成图")
        except mooya.MooyaError as exc:
            if not exc.transient:
                raise
            last = exc
    assert last is not None
    raise last


def _single_plan(reply: Any, size: str, width: int, height: int) -> dict[str, Any]:
    """叠线裁切回包里订单那一个比例的 plan（校验同规格图 check_fit：判档失败、尺寸对不上、放大、比例不准一律 FitError）。"""
    ratio_w, ratio_h = SIZES[size]
    target = ratio_of(size)
    if not isinstance(reply, dict) or not isinstance(reply.get("decision"), dict):
        raise size_packs.FitError(f"mooya 回的不是叠线裁切结果：{str(reply)[:120]}")
    decision = reply["decision"]
    if decision.get("error"):
        raise size_packs.FitError(f"mooya 判档失败：{str(decision['error'])[:160]}")
    if list(reply.get("size") or []) != [width, height]:
        raise size_packs.FitError(
            f"mooya 看到的尺寸 {reply.get('size')} 和成图 {width}x{height} 对不上"
        )
    plan = next(
        (
            p
            for p in reply.get("plans") or []
            if isinstance(p, dict) and str(p.get("target")) == target
        ),
        None,
    )
    if plan is None:
        raise size_packs.FitError(f"mooya 没回 {target} 的 plan")
    checked = size_packs._check_plan(plan, target, ratio_w, ratio_h, width, height)
    levels = {
        pair: str(entry.get("level") or "none")
        for pair, entry in (decision.get("pairs") or {}).items()
        if isinstance(entry, dict)
    }
    return {**checked, "text": size_packs._plan_text(checked, width, height, levels)}


def fit_size(
    ctx: Ctx, client_name: str, order: dict[str, Any], data: bytes
) -> dict[str, Any]:
    """成图按订单尺寸改成精确比例（在线程里跑，不碰数据库）：{jpg, width, height, method: lines | stretch, text, plan?}。
    叠线裁切连不上 / 5xx 再试一次；判档失败、回包不合格、还连不上按拉伸兜底（拉伸不丢内容）。"""
    size = order["size"]
    ratio_w, ratio_h = SIZES[size]
    src = images.open_image(data)
    icc = src.info.get("icc_profile")
    rgb = images.to_rgb(src)
    width, height = rgb.size
    upload = size_packs._encode(rgb, size_packs.FIT_UPLOAD_QUALITY, None)
    plan: dict[str, Any] | None = None
    error = ""
    for attempt in range(FIT_TRIES):
        try:
            with mooya.Client(ctx, client=client_name) as api:
                reply = api.crop_line_fit(
                    data=upload,
                    filename=f"{order['code']}.jpg",
                    targets=[ratio_of(size)],
                    keep_tolerance=size_packs.FIT_KEEP_TOLERANCE,
                    client_ref=order["order_id"],
                    timeout=size_packs.fit_timeout(ctx),
                )
            plan = _single_plan(reply, size, width, height)
            break
        except size_packs.FitError as exc:
            error = str(exc)
            break
        except mooya.MooyaError as exc:
            error = str(exc)
            if not exc.transient or attempt + 1 >= FIT_TRIES:
                break
    if plan is not None:
        out = size_packs.apply_plan(rgb, plan)
        method = {
            "method": size_packs.LINES,
            "text": f"叠线逐档裁切：{plan['text']}",
            "plan": plan,
        }
    else:
        box = size_packs.target_box(width, height, ratio_w, ratio_h, "stretch")
        out = (
            rgb
            if rgb.size == box["size"]
            else rgb.resize(box["size"], Image.Resampling.LANCZOS)
        )
        method = {
            "method": "stretch",
            "text": f"拉伸（叠线裁切没判出来：{error[:80]}）",
            "error": error[:300],
        }
    bleed_cm = bleed.cm(ctx)
    if bleed_cm:
        inches = tuple(int(v) for v in size.split("x"))
        out, info = bleed.apply(out, inches, bleed_cm)
        method["text"] = f"{method['text']}；{bleed.text(bleed_cm)}"
        method["bleed"] = info
    jpg = size_packs._encode(out, pattern_jpg.quality(ctx), icc)
    return {"jpg": jpg, "width": out.width, "height": out.height, **method}


def _print_job(
    ctx: Ctx,
    client_name: str,
    order: dict[str, Any],
    source: bytes,
    text: dict[str, str],
    photo: bytes | None,
) -> dict[str, Any]:
    edited = _edit(
        ctx,
        client_name,
        order,
        part="print",
        data=source,
        kind=order["kind"],
        text=text,
        photo=photo,
    )
    return {**edited, "fit": fit_size(ctx, client_name, order, edited["image"])}


def _mockup_job(
    ctx: Ctx,
    client_name: str,
    order: dict[str, Any],
    base: bytes,
    text: dict[str, str],
    photo: bytes | None,
) -> dict[str, Any]:
    edited = _edit(
        ctx,
        client_name,
        order,
        part=MOCKUP,
        data=base,
        kind=order["kind"],
        text=text,
        photo=photo,
    )
    rgb = images.to_rgb(images.open_image(edited["image"]))
    jpg = size_packs._encode(rgb, pattern_jpg.quality(ctx), None)
    return {**edited, "jpg": jpg}


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _ahead(ctx: Ctx) -> int:
    """按拉起先后，排在本后台前面、还在跑的定制单后台有几个；不在后台里时当排在所有人后面。"""
    me = bg.current()
    alive = sorted(
        (t for t in bg.running(ctx) if t["kind"] == KIND),
        key=lambda t: (t["started_at"], len(t["task_id"]), t["task_id"]),
    )
    order = [t["task_id"] for t in alive]
    return order.index(me) if me in order else len(order)


def _wait(ctx: Ctx, ready, seconds: float, label) -> float:
    """每 POLL_SECONDS 看一次 ready()，最多等 seconds 秒（到了照做）；等的时候放下库连接。返回等了几秒。"""
    waited = 0.0
    while not ready() and waited < seconds:
        bg.step(ctx, label())
        ctx.db.release()
        _sleep(POLL_SECONDS)
        waited += POLL_SECONDS
    return waited


def _wait_turn(ctx: Ctx, order_id: str) -> dict[str, float]:
    """后台里先排队（前面在做的不到 MAX_RUNNING 单），再等内存（memguard chat_ratio）；不在后台里（命令行直接做）不排队。"""
    waited: dict[str, float] = {}
    if bg.current():
        turn = _wait(
            ctx,
            lambda: _ahead(ctx) < MAX_RUNNING,
            TURN_WAIT_SECONDS,
            lambda: (
                f"定制 {order_id} 排队：前面还有 {_ahead(ctx) - MAX_RUNNING + 1} 单"
            ),
        )
        if turn:
            waited["turn_seconds"] = turn
    memory = _wait(
        ctx,
        lambda: memguard.room(ctx, memguard.CHAT_MB, "chat_ratio"),
        MEMORY_WAIT_SECONDS,
        lambda: f"定制 {order_id}：等内存（{memguard.describe()}）",
    )
    if memory:
        waited["memory_seconds"] = memory
    return waited


def _store(
    ctx: Ctx, order_id: str, suffix: str, data: bytes, filename: str
) -> dict[str, Any]:
    """一张图存进 exports/custom-orders/（每次新文件名），开着 OSS 时传上去、签下载链接、删本机副本；
    传不上就留着本机这份（登记着，后台同步会再传），这一次不给链接。"""
    rel = f"{EXPORT_DIR}/{order_id}-{utcnow():%Y%m%d%H%M%S%f}-{suffix}.jpg"
    path = ctx.home / rel
    with ctx.db.tx() as conn:
        store.save(ctx, conn, path, data)
    out: dict[str, Any] = {
        "path": rel,
        "bytes": len(data),
        "url": None,
        "expires_at": None,
    }
    if not store.oss_enabled(ctx):
        return out
    try:
        store.upload_now(ctx, path)
    except (store.StorageError, oss.OSSError, httpx.HTTPError, OSError) as exc:
        out["upload_error"] = f"{type(exc).__name__}: {exc}"[:200]
        return out
    signed = feishu_table.sign_link(ctx, rel, filename)
    if signed:
        out["url"], out["expires_at"] = signed[0], iso(signed[1])
    path.unlink(missing_ok=True)
    return out


def _reason(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text if isinstance(exc, StageError) else f"{type(exc).__name__}: {text}"


def run(ctx: Ctx, order_id: str) -> dict[str, Any]:
    """后台做一单（`podctl custom run CO…`）：等空位 → 找图 → 两次直接编辑（同时）→ 成图裁尺寸 → 存 → 只发给要图的人。
    做过的（done / failed）不重做。任何一步出错都记 failed、发一张说明卡。"""
    order = get(ctx, order_id)
    if order is None:
        raise StageError(f"没有定制订单 {order_id}")
    order_id = order["order_id"]
    if order["state"] in FINAL_STATES:
        return {
            **public(order),
            "skipped": f"这一单已经{'做好' if order['state'] == 'done' else '失败'}了",
        }
    waited = _wait_turn(ctx, order_id)
    _update(ctx, order_id, state="running", started_at=now_iso())
    try:
        made = _make(ctx, order)
    except Exception as exc:  # noqa: BLE001 - 这一单不论哪一步出错都要回要图的人一张说明卡
        return {**_fail(ctx, order, _reason(exc)), **waited}
    return {**_finish(ctx, order, made), **waited}


def _make(ctx: Ctx, order: dict[str, Any]) -> dict[str, Any]:
    bg.step(ctx, f"定制 {order['order_id']}：找图")
    found = find(ctx, order["code"])
    source = pattern(ctx, found)
    try:
        base, base_label = mockup_base(ctx, found)
    except _FAILURES as exc:
        base, base_label = None, f"效果图底图读不到：{_reason(exc)}"
    photo = (
        pattern_jpg.read_stored(ctx, order["photo_path"])
        if order.get("photo_path")
        else None
    )
    text = parse_text(order.get("content"))
    client_name = mooya.submit_client(ctx)
    bg.step(
        ctx,
        f"定制 {order['order_id']}：mooya 改图（成图{' + 效果图' if base is not None else ''}）",
    )
    # 改图一两分钟：等的时候不占数据库连接（线程里只调 mooya，不碰数据库）
    ctx.db.release()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        printed = pool.submit(_print_job, ctx, client_name, order, source, text, photo)
        mocked = (
            pool.submit(_mockup_job, ctx, client_name, order, base, text, photo)
            if base is not None
            else None
        )
        concurrent.futures.wait([f for f in (printed, mocked) if f is not None])
    made: dict[str, Any] = {
        "print": printed.result(),
        "mockup": None,
        "mockup_error": None,
        "base": base_label,
    }
    if mocked is None:
        made["mockup_error"] = base_label
    else:
        try:
            made["mockup"] = mocked.result()
        except _FAILURES as exc:
            made["mockup_error"] = _reason(exc)
    return made


def _finish(ctx: Ctx, order: dict[str, Any], made: dict[str, Any]) -> dict[str, Any]:
    """存两张图、记 done、发给要图的人。"""
    order_id, code, size = order["order_id"], order["code"], order["size"]
    bg.step(ctx, f"定制 {order_id}：存图、发给要图的人")
    printed, mocked = made["print"], made["mockup"]
    fit = printed["fit"]
    result: dict[str, Any] = {
        "print": {
            **_store(ctx, order_id, "print", fit["jpg"], print_filename(code, size)),
            "name": print_filename(code, size),
            "size": f"{fit['width']}x{fit['height']}",
            "method": fit["method"],
            "method_text": fit["text"],
            "edited_size": f"{printed['width']}x{printed['height']}",
            "history_id": printed.get("history_id"),
            "model": printed.get("model"),
            "plan_title": printed.get("plan_title"),
        }
    }
    if fit.get("bleed"):
        result["print"]["bleed"] = fit["bleed"]
    if fit.get("plan"):
        result["print"]["plan"] = {
            k: fit["plan"].get(k) for k in ("mode", "pair", "cut", "final")
        }
    if mocked is not None:
        result["mockup"] = {
            **_store(ctx, order_id, "mockup", mocked["jpg"], mockup_filename(code)),
            "name": mockup_filename(code),
            "size": f"{mocked['width']}x{mocked['height']}",
            "base": made["base"],
            "history_id": mocked.get("history_id"),
        }
    else:
        result["mockup_error"] = made["mockup_error"]
    check = printed.get("check")
    _update(
        ctx,
        order_id,
        state="done",
        print_path=result["print"]["path"],
        mockup_path=(result.get("mockup") or {}).get("path"),
        check_json=dumps(check) if check else None,
        result_json=dumps(result),
        last_error=None,
        finished_at=now_iso(),
    )
    done = get(ctx, order_id) or order
    sent = deliver(
        ctx,
        done,
        print_jpg=fit["jpg"],
        mockup_jpg=mocked["jpg"] if mocked is not None else None,
    )
    with ctx.db.tx() as conn:
        log_event(
            conn,
            order_id,
            "custom_order_done",
            {"code": code, "check": check, "sent": sent},
        )
    return {**public(done), "sent": sent}


def _fail(ctx: Ctx, order: dict[str, Any], reason: str) -> dict[str, Any]:
    _update(
        ctx,
        order["order_id"],
        state="failed",
        last_error=reason[:500],
        finished_at=now_iso(),
    )
    failed = get(ctx, order["order_id"]) or order
    sent = deliver(ctx, failed)
    with ctx.db.tx() as conn:
        log_event(
            conn,
            order["order_id"],
            "custom_order_failed",
            {"code": order["code"], "error": reason[:300], "sent": sent},
        )
    return {**public(failed), "sent": sent}


# ---------------------------------------------------------------- 发图


def check_text(order: dict[str, Any]) -> str:
    """卡片、命令输出里的一句文字核对。"""
    check = loads(order.get("check_json"), None)
    if not check:
        return "这一单没写字，不用核对" if not order.get("content") else "没核对"
    read, expected = check.get("read") or "", check.get("expected") or ""
    retried = int(check.get("attempts") or 1) - 1
    again = f"（重出了 {retried} 次）" if retried > 0 else ""
    if check.get("ok") is True:
        return f"读回来是「{read}」，和要求一致{again}"
    if check.get("ok") is False:
        return f"注意：读回来是「{read or '（没读到）'}」，和「{expected}」对不上{again}，请人工看一下再用"
    return f"没核对上（{str(check.get('error') or '读图失败')[:60]}），请人工看一下"


def _card(order: dict[str, Any], keys: list[tuple[str, str]]) -> dict[str, Any]:
    result = loads(order.get("result_json"), {}) or {}
    printed, mocked = result.get("print") or {}, result.get("mockup") or {}
    head = f"- {describe(order)}（{ratio_of(order['size'])}）"
    if order["state"] != "done":
        return notify.pod_card(
            f"定制成图｜{order['code']}（没做成）",
            [
                head,
                f"- 原因：{str(order.get('last_error') or '没记原因')[:300]}",
                "- 改好再发一次「定制 货号 尺寸 内容」就行",
            ],
            notes=[f"定制 {order['order_id']}"],
            level="alert",
            buttons=[
                ("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")
            ],
        )
    lines = [
        head,
        f"- 成图：{printed.get('size')} JPG，{printed.get('method_text')}",
        f"- 文字核对：{check_text(order)}",
    ]
    if mocked:
        lines.append(f"- 效果图：用{mocked.get('base')}改的，只看效果、不用于生产")
    else:
        lines.append(f"- 效果图没做成：{str(result.get('mockup_error') or '')[:120]}")
    links = [
        (label, item["url"], kind)
        for label, item, kind in (
            ("下载成图", printed, "primary"),
            ("下载效果图", mocked, "default"),
        )
        if item.get("url")
    ]
    notes = [f"定制 {order['order_id']}"]
    if printed.get("history_id"):
        notes.append(f"mooya 生成记录 {printed['history_id']}")
    return notify.pod_card(
        f"定制成图｜{order['code']} {order['size']}",
        lines,
        notes=notes,
        level="normal"
        if loads(order.get("check_json"), {}).get("ok") is not False
        else "attention",
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
        links=links or None,
        images=keys or None,
    )


def deliver(
    ctx: Ctx,
    order: dict[str, Any],
    *,
    print_jpg: bytes | None = None,
    mockup_jpg: bytes | None = None,
) -> dict[str, Any]:
    """只发给要图的人：一张卡（做好的带两张缩略图）+ 成图、效果图两个文件；没做成的只发说明卡。"""
    open_id = order.get("deliver_to")
    if not open_id:
        return {"sent": False, "reason": "没记发给谁"}
    to = ("open_id", open_id)
    keys = []
    for data, label in ((print_jpg, "成图"), (mockup_jpg, "效果图")):
        if data is not None:
            key = notify.upload_image(
                ctx,
                images.thumbnail_jpeg(data, 1024),
                f"{order['order_id']}-{label}.jpg",
            )
            if key:
                keys.append((key, label))
    card = _card(order, keys)
    fallback = "\n".join(
        [card["header"]["title"]["content"], card["elements"][0]["content"]]
    )
    try:
        sent = notify.send_pod_card(ctx, card, fallback, to=to)
    except notify.NotifyError as exc:
        return {"sent": False, "error": str(exc)[:200]}
    if not sent.get("sent"):
        return {"sent": False, "reason": sent.get("reason")}
    files, errors = 0, []
    result = loads(order.get("result_json"), {}) or {}
    for data, item in (
        (print_jpg, result.get("print")),
        (mockup_jpg, result.get("mockup")),
    ):
        if data is None or not item:
            continue
        if len(data) > notify.FILE_MAX_BYTES:
            errors.append(f"{item['name']} 超过飞书文件上限，点卡片上的按钮下载")
            continue
        try:
            if notify.send_file_key(
                ctx, notify.upload_file(ctx, data, item["name"]), to=to
            ).get("sent"):
                files += 1
        except notify.NotifyError as exc:
            errors.append(f"{item['name']}：{str(exc)[:160]}")
    out: dict[str, Any] = {"sent": True, "files": files}
    if errors:
        out["errors"] = errors
    return out


# ---------------------------------------------------------------- 查看


def public(order: dict[str, Any]) -> dict[str, Any]:
    """命令输出里的一单。"""
    result = loads(order.get("result_json"), {}) or {}
    out: dict[str, Any] = {
        k: order.get(k)
        for k in (
            "order_id",
            "code",
            "size",
            "kind",
            "content",
            "state",
            "requested_by",
            "created_at",
            "finished_at",
        )
    }
    out["ratio"] = ratio_of(order["size"]) if order.get("size") in SIZES else None
    if order.get("state") == "done":
        out["check"] = loads(order.get("check_json"), None)
        out["check_text"] = check_text(order)
        for part in ("print", "mockup"):
            item = result.get(part)
            if item:
                out[part] = {
                    k: item.get(k)
                    for k in (
                        "name",
                        "size",
                        "url",
                        "expires_at",
                        "method_text",
                        "base",
                        "history_id",
                    )
                    if item.get(k)
                }
        if result.get("mockup_error"):
            out["mockup_error"] = result["mockup_error"]
    if order.get("last_error"):
        out["error"] = order["last_error"]
    return {k: v for k, v in out.items() if v not in (None, "")}


def show(ctx: Ctx, ref: str | None = None) -> dict[str, Any]:
    """看一单（CO…）、一款最近的几单（货号）或全部最近的几单。"""
    value = str(ref or "").strip()
    if value.upper().startswith("CO") and value[2:].isdigit():
        order = get(ctx, value)
        if order is None:
            raise StageError(f"没有定制订单 {value}")
        return public(order)
    if value:
        from . import lookup  # 认货号的写法在查询模块

        code = lookup.resolve_code(ctx, value) or value
        rows = ctx.db.q(
            "SELECT * FROM custom_orders WHERE code = ? ORDER BY created_at DESC, order_id DESC LIMIT ?",
            (code, SHOW_LIMIT),
        )
    else:
        rows = ctx.db.q(
            "SELECT * FROM custom_orders ORDER BY created_at DESC, order_id DESC LIMIT ?",
            (SHOW_LIMIT,),
        )
    orders = [public(dict(r)) for r in rows]
    counts = {
        r["state"]: int(r["n"])
        for r in ctx.db.q(
            "SELECT state, COUNT(*) AS n FROM custom_orders GROUP BY state"
        )
    }
    return {"orders": orders, "counts": counts}
