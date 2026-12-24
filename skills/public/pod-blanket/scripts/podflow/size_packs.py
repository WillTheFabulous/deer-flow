"""动销后的规格图案包（2026-11-11，feature-plans/pod-size-packs）。

毛毯 30x40 / 40x50 / 50x60 / 60x80 英寸，30x40 和 60x80 同为 3:4，所以每款出三张：3:4、4:5、5:6（竖版；原图是横的就横过来）。
- 怎么变比例看 temu.listed.sizes.engine（2026-11-23）：
  - crop_line_fit：交 mooya 叠线逐档裁切适配（`POST /api/service/v1/crop-line-fit`，令牌用 mooya.submit_client）。每个比例
    各算：差额 ≤5% 只拉伸；更大的在原图上画 25/50/75/100 四档居中裁切线，视觉模型逐档看会不会切到内容，取最深的安全档
    两端对称裁、剩下的沿同一轴拉伸。送 keep_tolerance=0，三张都是精确比例、都不放大。mooya 只回每个比例的 plan（沿哪对边
    裁多少、拉到多大），这里照着裁、编码（apply_plan）；method 记 lines，plan 存 size_pack_fits。
  - p17（缺省，旧做法）：大模型看图定（P17，模型走 llm.default_model）：带边框 / 沿四边有完整装饰、主体贴边的只能拉伸，
    满版纹样、主体居中四周是底纹的适合裁切（给对齐方向 anchor_x / anchor_y）。三种比例用同一种做法。
  两种都在判定失败到最后一次重试时按拉伸兜底（拉伸不丢内容），decided_by 记 fallback；人用 --method 指定的记 manual。
- 拉伸 / 裁切的几何（target_box，p17、兜底、人工指定用）：拉伸保留长边、短边按比例缩放；裁切从原图里按 anchor 取最大的
  那块目标比例；都不放大整张图。
- 三张 JPG（pattern_jpg.quality，4:4:4）打进「货号_规格图案.zip」（只打包不压缩），传 OSS，签 table.link_days 的链接，
  传完删本机副本。「已上架的款」/ 精作款的「规格图案」列、新动销卡片的按钮和压缩包都读这一行。
- 每款一行 size_packs：queued（新动销进队）→ building → ok / none（没有图案）/ error（RETRY_MINUTES 后重试）/
  gave_up（失败满 max_attempts 次）。新动销进队时 gave_up / none 的重新排（之前手动要过、没做成的不能挡住动销后这一次）。
  后台 `podctl temu listed sizes --due`（kind sizes）由进队和网关定时器每分钟 kick。
- 原图：这条流水线上的款读 scenes.pattern_path（mooya 改过字的那张优先），精作款问 mooya 要原文件（不是「下载图案」的 JPG）。
- 对账（2026-11-19，reconcile）：新动销靠拉底账时「首单从无到有」那一下进队。那一下丢了（拉到一半出错、进队出错）、首单
  进底账时已经过了新鲜窗口、出包失败停在 gave_up 的，以前只能人在对话框里要。巡检每 10 分钟按状态补一遍，只看首单在
  temu.listed.sizes.since 之后的款（不配不对账，守住「只做以后新动销的」）。
- 5:6 扩图出血（2026-12-15，temu.listed.sizes.engine: spec_pack）：把原图交 mooya `POST /api/service/v1/spec-pack`，
  mooya 放进 5:6 画板保守扩图、×2 超分，按四个成品尺寸（四边 bleed_cm、1 英寸 = 2.5 cm）居中只裁，回四张 JPG 的 ZIP；
  这里逐张核对（文件名、尺寸、比例、出血像素和 bleed.pixels 一致）后原样存。不再拉伸、不再镜像出血。失败照旧隔 3 分钟
  重试，最后一次按拉伸 + 镜像出血兜底；重试同一张图 mooya 走缓存不再付费。人工 --method 照旧走拉伸 / 裁切几何。
- 地毯货号（2026-12-18，feature-plans/pod-rug；地毯店的、或挂在地毯素材上的，listed_table.is_rug_code）：上面这几档都是毛毯
  的规格，不出。进队、手动要、对账碰到时记一次 skipped（原因 RUG_REASON），不进队、不判定、不出图，新动销卡片写这句话。
- 按定制卖的款（2026-12-24，feature-plans/pod-custom-listing，custom_follow.code_is_custom）：图上是示例名字，自动出的规格图
  拿去印就错了，同样记 skipped（原因 custom_follow.PRINT_REASON）；人用 --method 指定做法时照出。
"""

from __future__ import annotations

import datetime as dt
import io
import time
import zipfile
from typing import Any

import httpx
from PIL import Image

from . import (
    bg,
    bleed,
    budget,
    feishu,
    feishu_table,
    images,
    lease,
    llm,
    memguard,
    mooya,
    oss,
    pattern_jpg,
    store,
    stores,
)
from .context import Ctx
from .stages.common import StageError, vision_image
from .util import dumps, iso, loads, now_iso, sha256_bytes, utcnow

KIND = "sizes"
# 对话框里有人要的（`temu listed sizes <货号> --deliver`）：单独一类后台，不挡新动销的自动队列
CHAT_KIND = "sizes-chat"
# 对话框一条消息最多要几款（2026-11-30 起一条消息一个 sizes-chat 后台按顺序做；网关只认格式，多了由这里回一句说明）
CHAT_MAX_CODES = 20
# 对话框规格图同时最多几个后台在做（每个约 0.2G）：多出来的按拉起先后在后台开头等，最多等 CHAT_TURN_WAIT_SECONDS 照做
CHAT_MAX_RUNNING = 3
CHAT_TURN_WAIT_SECONDS = 20 * 60
# 每款出包前内存不够（memguard chat_ratio）最多等多久，到了照做
CHAT_MEMORY_WAIT_SECONDS = 5 * 60
CHAT_POLL_SECONDS = 10
STAGE = "P17"
EXPORT_DIR = "exports/size-packs"
# (文件名里的规格, 宽比, 高比)：30x40 和 60x80 同为 3:4，一张图两个规格共用
TARGETS: tuple[tuple[str, int, int], ...] = (("30x40_60x80", 3, 4), ("40x50", 4, 5), ("50x60", 5, 6))
TARGET_SIZES = {"30x40_60x80": "30x40、60x80 英寸", "40x50": "40x50 英寸", "50x60": "50x60 英寸"}
# 加出血时每个比例按成品尺寸各出一张（英寸，竖版）：同为 3:4 的 30x40 和 60x80 出血折成的像素不一样，要分开
TARGET_INCHES: dict[str, tuple[tuple[int, int], ...]] = {
    "30x40_60x80": ((30, 40), (60, 80)),
    "40x50": ((40, 50),),
    "50x60": ((50, 60),),
}
METHODS = {"stretch": "拉伸", "crop": "裁切"}
ANCHORS_X = ("left", "center", "right")
ANCHORS_Y = ("top", "center", "bottom")
DECIDED_BY = ("llm", "fallback", "manual")
# size_packs 里记下的判定（重试时沿用）
DECISION_FIELDS = ("method", "anchor_x", "anchor_y", "reason", "decided_by", "call_id")
# 改比例的做法（temu.listed.sizes.engine）：crop_line_fit = mooya 叠线逐档裁切适配，p17 = 旧做法
ENGINE_LINES = "crop_line_fit"
ENGINE_P17 = "p17"
ENGINE_SPEC = "spec_pack"
ENGINES = (ENGINE_LINES, ENGINE_P17, ENGINE_SPEC)
DEFAULT_ENGINE = ENGINE_P17
# 叠线裁切的做法记成 method = lines（每个比例的 plan 在 size_pack_fits）
LINES = "lines"
# mooya 扩图出血的做法记成 method = spec（四张图由 mooya 出好）
SPEC = "spec"
METHOD_LABELS = {**METHODS, LINES: "叠线逐档裁切", SPEC: "5:6 扩图后带出血裁切"}
# spec_pack 等 mooya 出包最多多少秒（扩图 + 超分第一次三五分钟，超分换路或重试时更久）
DEFAULT_SPEC_TIMEOUT = 1800
# spec_pack 包里四张图的成品尺寸（英寸，竖版），按从小到大
SPEC_INCHES: tuple[tuple[int, int], ...] = ((30, 40), (40, 50), (50, 60), (60, 80))
# 送给 mooya 的目标比例（和 TARGETS 一一对应，横竖由原图定）；keep_tolerance = 0：三张都要精确比例（用户 2026-11-23 定）
FIT_TARGETS = tuple(f"{ratio_w}:{ratio_h}" for _label, ratio_w, ratio_h in TARGETS)
FIT_KEEP_TOLERANCE = 0
DEFAULT_FIT_TIMEOUT = 180
# 送判的同尺寸 JPEG 质量（判档只看叠线图，像素位置不变）
FIT_UPLOAD_QUALITY = 92
# plan 成图比例和目标的最大偏差（取整误差远小于它；mooya 少送了 keep_tolerance 时近似比例会被这里拦下）
FIT_RATIO_TOLERANCE = 0.005
FIT_MODES = ("keep", "stretch", "judge")
FIT_PAIRS = ("top_bottom", "left_right")
# 地毯货号不出毛毯规格图：记成 skipped（终态，不重排）
SKIPPED = "skipped"
RUG_REASON = "地毯规格图暂不支持"
# 还在做的（新动销卡片等它）/ 做完了的
PENDING_STATES = ("queued", "building", "error")
FINAL_STATES = ("ok", "none", "gave_up", SKIPPED)
# 新动销进队时要重做的：之前手动要过、当时没做成（比如还没进底账）或没有图案（图案可能后来有了）
RETRY_STATES = ("gave_up", "none")
DEFAULT_WAIT_MINUTES = 20
DEFAULT_MAX_ATTEMPTS = 3
# 出错后隔这么久重试（新动销卡片最多等 wait_minutes，重试要赶在它之前）
RETRY_MINUTES = 3
# building 超过这么久没动静（后台进程被杀）当作没做，重新排
STALE_MINUTES = 30
# 后台一次最多做几款（再多的下一次 kick 接着做）
RUN_LIMIT = 20
# 同一款同一时刻只让一个进程做（自动队列和对话框要的可能撞上）：租约，一款最多做这么久
BUILD_LEASE = "size_packs.build:"
BUILD_LEASE_SECONDS = 900
# 对话框要的那款别的进程正在做时，最多等这么久、隔这么久看一次
DELIVER_WAIT_SECONDS = 900
DELIVER_POLL_SECONDS = 5
# 对账：进底账之后没做成（gave_up）的隔这么久再排一次；首单超过 RECONCILE_DAYS 天的不再自动排（对话框里要照样能做）
RECONCILE_RETRY_HOURS = 6
RECONCILE_DAYS = 7
# 对账重排、首单还在新鲜窗口内的款，做好后给动销接收人补发：meta 一款一个键（和 BUILD_LEASE 一样按货号分开，
# 对账进程只加、出包进程只删，不会互相盖掉）
NOTIFY_KEY = "size_packs.notify:"
_FAILURES = (
    store.StorageError,
    oss.OSSError,
    httpx.HTTPError,
    OSError,
    ValueError,
    KeyError,
    mooya.MooyaError,
    feishu.FeishuError,
)


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("temu.listed.sizes.enabled", False))


def wait_minutes(ctx: Ctx) -> int:
    """新动销卡片最多等规格图案包这么多分钟（0 = 不等，做好了单独补发）。"""
    return max(0, int(ctx.setting("temu.listed.sizes.wait_minutes", DEFAULT_WAIT_MINUTES) or 0))


def max_attempts(ctx: Ctx) -> int:
    return max(1, int(ctx.setting("temu.listed.sizes.max_attempts", DEFAULT_MAX_ATTEMPTS) or DEFAULT_MAX_ATTEMPTS))


def engine(ctx: Ctx) -> str:
    """改比例的做法（temu.listed.sizes.engine）：crop_line_fit（mooya 叠线逐档裁切）、spec_pack（mooya 5:6 扩图出血）
    或 p17（缺省）；写错的报错。"""
    value = str(ctx.setting("temu.listed.sizes.engine") or DEFAULT_ENGINE).strip()
    if value not in ENGINES:
        raise StageError(
            f"temu.listed.sizes.engine 只能是 {' / '.join(ENGINES)}：{value!r}"
        )
    return value


def fit_timeout(ctx: Ctx) -> float:
    """等 mooya 叠线裁切判档最多多少秒（一次视觉调用一般 15–30 秒）。"""
    return max(
        30.0,
        float(
            ctx.setting("temu.listed.sizes.fit_timeout_seconds", DEFAULT_FIT_TIMEOUT)
            or DEFAULT_FIT_TIMEOUT
        ),
    )


def spec_timeout(ctx: Ctx) -> float:
    """等 mooya 扩图出血包最多多少秒（temu.listed.sizes.spec_timeout_seconds）。"""
    return max(
        300.0,
        float(
            ctx.setting("temu.listed.sizes.spec_timeout_seconds", DEFAULT_SPEC_TIMEOUT)
            or DEFAULT_SPEC_TIMEOUT
        ),
    )


def zip_filename(code: str) -> str:
    return f"{code}_规格图案.zip"


def method_text(pack: dict[str, Any] | None) -> str:
    """卡片、命令输出里的一句：「拉伸：四周一圈花边，裁切会让两侧变窄」「叠线逐档裁切：3:4 左右裁到 50 档（共 64 像素）
    再压窄 3.6%；4:5 压窄 0.7%；5:6 压短 3.3%」；判定失败兜底的、人指定的另外注明。"""
    if not pack or not pack.get("method"):
        return ""
    label = METHOD_LABELS.get(pack["method"], pack["method"])
    if pack["method"] == "crop" and (pack.get("anchor_x"), pack.get("anchor_y")) != ("center", "center"):
        label += f"（{_anchor_text(pack.get('anchor_x'), pack.get('anchor_y'))}）"
    bleed_cm = bleed_of(pack)
    if not bleed_cm:
        suffix = ""
    elif pack["method"] == SPEC:
        suffix = f"；四边各 {bleed_cm:g} cm 出血（扩图画面）"
    else:
        suffix = f"；{bleed.text(bleed_cm)}"
    if pack.get("decided_by") == "fallback":
        return f"{label}（大模型没判出来，按拉伸兜底）{suffix}"
    if pack.get("decided_by") == "manual":
        return f"{label}（人工指定）{suffix}"
    reason = str(pack.get("reason") or "").strip()
    text = f"{label}：{reason}" if reason else label
    return f"{text}{suffix}"


def _anchor_text(anchor_x: str | None, anchor_y: str | None) -> str:
    names = {"left": "靠左", "right": "靠右", "top": "靠上", "bottom": "靠下"}
    return "、".join(names[a] for a in (anchor_x, anchor_y) if a in names) or "居中"


# ---------------------------------------------------------------- 几何与出图


def target_box(
    width: int,
    height: int,
    ratio_w: int,
    ratio_h: int,
    method: str,
    anchor_x: str = "center",
    anchor_y: str = "center",
) -> dict[str, Any]:
    """一种比例怎么出：{size: (宽, 高), crop: (左, 上, 右, 下) | None}。原图是横的就把比例横过来；拉伸保留长边。"""
    if width > height:
        ratio_w, ratio_h = ratio_h, ratio_w
    if method == "stretch":
        if height >= width:
            return {"size": (max(1, round(height * ratio_w / ratio_h)), height), "crop": None}
        return {"size": (width, max(1, round(width * ratio_h / ratio_w))), "crop": None}
    if width * ratio_h > height * ratio_w:
        crop_w, crop_h = max(1, round(height * ratio_w / ratio_h)), height
    else:
        crop_w, crop_h = width, max(1, round(width * ratio_h / ratio_w))
    left = {"left": 0, "center": (width - crop_w) // 2, "right": width - crop_w}[anchor_x]
    top = {"top": 0, "center": (height - crop_h) // 2, "bottom": height - crop_h}[anchor_y]
    return {"size": (crop_w, crop_h), "crop": (left, top, left + crop_w, top + crop_h)}


def changes(width: int, height: int) -> list[dict[str, Any]]:
    """给 P17 看的：三种比例各要怎么改这张图（裁掉多少、拉伸多少）。"""
    out = []
    for label, ratio_w, ratio_h in TARGETS:
        crop = target_box(width, height, ratio_w, ratio_h, "crop")
        stretch = target_box(width, height, ratio_w, ratio_h, "stretch")
        cut_w, cut_h = width - crop["size"][0], height - crop["size"][1]
        if cut_w:
            crop_text = f"左右共裁 {cut_w} 像素（宽的 {cut_w / width:.1%}）"
        elif cut_h:
            crop_text = f"上下共裁 {cut_h} 像素（高的 {cut_h / height:.1%}）"
        else:
            crop_text = "比例相同，不用裁"
        new_w, new_h = stretch["size"]
        if new_w != width:
            stretch_text = f"宽{'拉宽' if new_w > width else '压窄'} {abs(new_w - width) / width:.1%}"
        elif new_h != height:
            stretch_text = f"高{'拉长' if new_h > height else '压短'} {abs(new_h - height) / height:.1%}"
        else:
            stretch_text = "比例相同，不用拉伸"
        portrait = width <= height
        ratio = f"{ratio_w}:{ratio_h}" if portrait else f"{ratio_h}:{ratio_w}"
        out.append({"sizes": TARGET_SIZES[label], "ratio": ratio, "crop": crop_text, "stretch": stretch_text})
    return out


def apply_plan(img: Image.Image, plan: dict[str, Any]) -> Image.Image:
    """按 mooya 叠线裁切的 plan 出一张（同 mooya crop_line_fit.apply）：沿 pair 两端裁 cut（前一端 cut // 2、后一端余下的），
    再拉伸到 final；keep 档 final 就是原图尺寸，原样返回。"""
    width, height = img.size
    cut = int(plan["cut"])
    if cut:
        head, tail = cut // 2, cut - cut // 2
        box = (
            (0, head, width, height - tail)
            if plan["pair"] == "top_bottom"
            else (head, 0, width - tail, height)
        )
        img = img.crop(box)
    final = (int(plan["final"][0]), int(plan["final"][1]))
    return img if img.size == final else img.resize(final, Image.Resampling.LANCZOS)


def _encode(img: Image.Image, quality: int, icc: bytes | None) -> bytes:
    buf = io.BytesIO()
    options: dict[str, Any] = {"format": "JPEG", "quality": quality, "subsampling": 0, "optimize": True}
    if icc:
        options["icc_profile"] = icc
    img.save(buf, **options)
    return buf.getvalue()


def make_pack(ctx: Ctx, code: str, data: bytes, decision: dict[str, Any]) -> dict[str, Any]:
    """按判定出 JPG 打成 zip（只打包不压缩，JPG 本来就压过）：{zip, files: [{name, size, bytes, bleed_cm?, finished_cm?}]}。
    没开出血是三张（「货号_30x40_60x80.jpg」…）；开着 temu.listed.sizes.bleed_cm 时改好比例再按成品尺寸各加出血，四张
    （「货号_30x40.jpg」「货号_40x50.jpg」「货号_50x60.jpg」「货号_60x80.jpg」）。"""
    src = images.open_image(data)
    icc = src.info.get("icc_profile")
    rgb = images.to_rgb(src)
    quality = pattern_jpg.quality(ctx)
    bleed_cm = bleed.cm(ctx)
    made: list[tuple[dict[str, Any], bytes]] = []
    for label, ratio_w, ratio_h in TARGETS:
        if decision["method"] == LINES:
            out = apply_plan(rgb, decision["fit"]["plans"][label])
        else:
            box = target_box(
                rgb.width,
                rgb.height,
                ratio_w,
                ratio_h,
                decision["method"],
                decision.get("anchor_x") or "center",
                decision.get("anchor_y") or "center",
            )
            if box["crop"]:
                out = rgb.crop(box["crop"])
            elif rgb.size == box["size"]:
                out = rgb
            else:
                out = rgb.resize(box["size"], Image.Resampling.LANCZOS)
        if not bleed_cm:
            jpg = _encode(out, quality, icc)
            made.append(({"name": f"{code}_{label}.jpg", "size": f"{out.width}x{out.height}", "bytes": len(jpg)}, jpg))
            continue
        for inches in TARGET_INCHES[label]:
            bled, info = bleed.apply(out, inches, bleed_cm)
            jpg = _encode(bled, quality, icc)
            item = {
                "name": f"{code}_{inches[0]}x{inches[1]}.jpg",
                "size": f"{bled.width}x{bled.height}",
                "bytes": len(jpg),
                "bleed_cm": bleed_cm,
                "finished_cm": list(bleed.finished_cm(inches, bleed_cm)),
                "bleed_px": info["bleed_px"],
            }
            made.append((item, jpg))
    made.sort(key=lambda entry: _file_order(entry[0]))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for item, jpg in made:
            zf.writestr(item["name"], jpg)
    return {"zip": buf.getvalue(), "files": [item for item, _jpg in made]}


def _file_order(item: dict[str, Any]) -> float:
    """包里按成品从小到大：30x40、40x50、50x60、60x80；没加出血的三张原样按比例顺序（排序是稳定的）。"""
    return float(item["finished_cm"][0]) if item.get("bleed_cm") else 0.0


def bleed_of(pack: dict[str, Any] | None) -> float:
    """这个包加了几厘米出血（老包、没开出血的是 0）。"""
    for item in (pack or {}).get("files") or []:
        if item.get("bleed_cm"):
            return float(item["bleed_cm"])
    return 0.0


def pack_label(pack: dict[str, Any] | None) -> str:
    """卡片上的「规格图（…）」：没加出血写比例，加了写四个成品尺寸。"""
    if bleed_of(pack):
        return "30x40 / 40x50 / 50x60 / 60x80 英寸，含出血"
    return "3:4 / 4:5 / 5:6"


# ---------------------------------------------------------------- 判定（P17）


def _validate(result: dict[str, Any]) -> list[str]:
    problems = []
    if result.get("method") not in METHODS:
        problems.append(f"method 只能是 {list(METHODS)}")
    if result.get("anchor_x") not in ANCHORS_X:
        problems.append(f"anchor_x 只能是 {list(ANCHORS_X)}")
    if result.get("anchor_y") not in ANCHORS_Y:
        problems.append(f"anchor_y 只能是 {list(ANCHORS_Y)}")
    return problems


def decide(ctx: Ctx, code: str, data: bytes) -> dict[str, Any]:
    """P17 看图案原图定拉伸还是裁切：{method, anchor_x, anchor_y, reason, has_border, edge_content, decided_by, call_id, model}。
    调不通、多次答不合格抛 llm.LLMError（预算拦下抛 budget.BudgetBlocked）。"""
    width, height = images.open_image(data).size
    out = llm.run_stage(
        ctx,
        STAGE,
        scope_id=f"sizes:{code}",
        job_id=f"sizes:{code}",
        variables={
            "pattern_size": {"width": width, "height": height, "ratio": round(width / height, 3)},
            "targets": changes(width, height),
        },
        images={"source_image": [vision_image(ctx, data, f"{code} 图案原图")]},
        extra_validate=_validate,
    )
    result = out.result
    method = result["method"]
    return {
        "method": method,
        "anchor_x": result.get("anchor_x") if method == "crop" else "center",
        "anchor_y": result.get("anchor_y") if method == "crop" else "center",
        "reason": str(result.get("reason") or "").strip()[:120],
        "has_border": result.get("has_border"),
        "edge_content": result.get("edge_content"),
        "decided_by": "llm",
        "call_id": out.call_ids[-1] if out.call_ids else None,
        "model": out.model,
    }


# ---------------------------------------------------------------- 判定（mooya 叠线逐档裁切）


class FitError(ValueError):
    """mooya 叠线裁切没给出能用的结果：判档失败（decision.error）、尺寸对不上、plan 缺档 / 放大 / 比例不准。"""


def decide_lines(ctx: Ctx, code: str, data: bytes) -> dict[str, Any]:
    """mooya 叠线逐档裁切适配看图案原图定每个比例裁多少、拉到多大：
    {method: lines, anchor_x / anchor_y: center, reason, decided_by: llm, call_id: None, model, fit}，fit 见 check_fit。
    调不通抛 mooya.MooyaError，没给出能用的结果抛 FitError。"""
    src = images.open_image(data)
    width, height = src.size
    upload = _encode(images.to_rgb(src), FIT_UPLOAD_QUALITY, None)
    # 判档要十几秒到一分钟：等的时候不占数据库连接
    ctx.db.release()
    with mooya.Client(ctx, client=mooya.submit_client(ctx)) as api:
        reply = api.crop_line_fit(
            data=upload,
            filename=f"{code}.jpg",
            targets=list(FIT_TARGETS),
            keep_tolerance=FIT_KEEP_TOLERANCE,
            client_ref=code,
            timeout=fit_timeout(ctx),
        )
    fit = check_fit(reply, width, height)
    return {
        "method": LINES,
        "anchor_x": "center",
        "anchor_y": "center",
        "reason": fit_reason(fit)[:120],
        "decided_by": "llm",
        "call_id": None,
        "model": fit.get("model"),
        "fit": fit,
    }


def check_fit(reply: Any, width: int, height: int) -> dict[str, Any]:
    """mooya 回的叠线裁切结果校验后收成 {size, model, levels: {边对: 档}, decision, plans: {规格: plan}}。判档失败、
    尺寸对不上、缺比例、plan 放大 / 动了另一轴 / 比例不准一律 FitError：宁可重试、兜底拉伸，也不出歪图。"""
    if not isinstance(reply, dict) or not isinstance(reply.get("decision"), dict):
        raise FitError(f"mooya 回的不是叠线裁切结果：{str(reply)[:120]}")
    decision = reply["decision"]
    if decision.get("error"):
        raise FitError(f"mooya 判档失败：{str(decision['error'])[:160]}")
    if list(reply.get("size") or []) != [width, height]:
        raise FitError(
            f"mooya 看到的尺寸 {reply.get('size')} 和原图 {width}x{height} 对不上"
        )
    by_target = {
        str(p.get("target")): p for p in reply.get("plans") or [] if isinstance(p, dict)
    }
    plans = {}
    for label, ratio_w, ratio_h in TARGETS:
        target = f"{ratio_w}:{ratio_h}"
        if target not in by_target:
            raise FitError(f"mooya 没回 {target} 的 plan")
        plans[label] = _check_plan(
            by_target[target], target, ratio_w, ratio_h, width, height
        )
    levels = {
        pair: str(entry.get("level") or "none")
        for pair, entry in (decision.get("pairs") or {}).items()
        if isinstance(entry, dict)
    }
    return {
        "size": [width, height],
        "model": reply.get("model"),
        "levels": levels,
        "decision": decision,
        "plans": plans,
    }


def _check_plan(
    plan: dict[str, Any],
    target: str,
    ratio_w: int,
    ratio_h: int,
    width: int,
    height: int,
) -> dict[str, Any]:
    """一个比例的 plan：沿 pair 裁 cut、另一轴不动，成图不放大、横竖不变、比例准。"""
    try:
        cut, need = int(plan["cut"]), int(plan["need"])
        final_w, final_h = (int(v) for v in plan["final"])
    except (KeyError, TypeError, ValueError) as exc:
        raise FitError(f"mooya 回的 {target} plan 写坏了：{str(plan)[:120]}") from exc
    mode, pair = plan.get("mode"), plan.get("pair")
    if mode not in FIT_MODES or pair not in FIT_PAIRS:
        raise FitError(f"mooya 回的 {target} plan 不认识：mode={mode!r} pair={pair!r}")
    along, across = (height, width) if pair == "top_bottom" else (width, height)
    final_along, final_across = (
        (final_h, final_w) if pair == "top_bottom" else (final_w, final_h)
    )
    if not 0 <= cut <= need or cut >= along or (mode != "judge" and cut):
        raise FitError(f"mooya 回的 {target} 裁切量不对：cut={cut} need={need}")
    if final_across != across or not 0 < final_along <= along - cut:
        raise FitError(
            f"mooya 回的 {target} 成图 {final_w}x{final_h} 放大了或动了另一轴（原图 {width}x{height}，裁 {cut}）"
        )
    want = max(ratio_w, ratio_h) / min(ratio_w, ratio_h)
    got = max(final_w, final_h) / min(final_w, final_h)
    if (final_h >= final_w) != (height >= width) or abs(
        got / want - 1
    ) > FIT_RATIO_TOLERANCE:
        raise FitError(
            f"mooya 回的 {target} 成图 {final_w}x{final_h} 不是 {target}（原图 {width}x{height}）"
        )
    return {
        "target": target,
        "mode": mode,
        "pair": pair,
        "need": need,
        "cut": cut,
        "final": [final_w, final_h],
    }


def _plan_text(
    plan: dict[str, Any], width: int, height: int, levels: dict[str, str]
) -> str:
    """「左右裁到 50 档（共 64 像素）再压窄 3.6%」「左右裁不了，压窄 6.9%」「压短 3.3%」「不用改」。"""
    vertical = plan["pair"] == "top_bottom"
    side, squeeze = ("上下", "压短") if vertical else ("左右", "压窄")
    along = (height if vertical else width) - plan["cut"]
    final_along = plan["final"][1] if vertical else plan["final"][0]
    shrink = (
        f"{squeeze} {(along - final_along) / along:.1%}" if final_along < along else ""
    )
    if plan["cut"]:
        text = f"{side}裁到 {levels.get(plan['pair'], '?')} 档（共 {plan['cut']} 像素）"
        return f"{text}再{shrink}" if shrink else text
    if plan["mode"] == "judge":
        return f"{side}裁不了，{shrink}" if shrink else f"{side}裁不了"
    return shrink or "不用改"


def fit_reason(fit: dict[str, Any]) -> str:
    """一句话：每个比例怎么出的，「3:4 左右裁到 50 档（共 64 像素）再压窄 3.6%；4:5 压窄 0.7%；5:6 压短 3.3%」。"""
    width, height = fit["size"]
    levels = fit.get("levels") or {}
    return "；".join(
        f"{fit['plans'][label]['target']} {_plan_text(fit['plans'][label], width, height, levels)}"
        for label, _w, _h in TARGETS
    )


def stored_fit(
    ctx: Ctx, code: str, source_sha: str | None = None
) -> dict[str, Any] | None:
    """记下的叠线裁切结果（size_pack_fits）；给了 source_sha 时原图换了就当没有（要重判）。"""
    row = ctx.db.q1(
        "SELECT source_sha, fit_json FROM size_pack_fits WHERE code = ?", (code,)
    )
    if not row or (source_sha and row["source_sha"] != source_sha):
        return None
    fit = loads(row["fit_json"], None)
    return fit if isinstance(fit, dict) and isinstance(fit.get("plans"), dict) else None


def _save_fit(ctx: Ctx, code: str, source_sha: str, fit: dict[str, Any]) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO size_pack_fits(code, source_sha, fit_json, created_at, updated_at) VALUES(?, ?, ?, ?, ?)"
            " ON CONFLICT(code) DO UPDATE SET source_sha = excluded.source_sha, fit_json = excluded.fit_json,"
            " updated_at = excluded.updated_at",
            (code, source_sha, dumps(fit), now, now),
        )


def _plan_summary(fit: dict[str, Any]) -> dict[str, Any]:
    """命令输出里每个规格的 plan：{规格: {mode, pair, cut, final}}。"""
    return {
        label: {k: plan.get(k) for k in ("mode", "pair", "cut", "final")}
        for label, plan in (fit.get("plans") or {}).items()
    }


def _kept_decision(
    ctx: Ctx, code: str, pack: dict[str, Any], source_sha: str
) -> dict[str, Any] | None:
    """上次记下的判定（出包失败重试、对账 keep_decision 重排时沿用，不再问一次）；叠线裁切的还要那份 plan 在、原图没换。"""
    if not pack.get("method") or pack.get("decided_by") not in DECIDED_BY:
        return None
    decision = {k: pack.get(k) for k in DECISION_FIELDS}
    if decision["method"] != LINES:
        return decision
    fit = stored_fit(ctx, code, source_sha)
    return {**decision, "fit": fit} if fit else None


def _fallback(error: str) -> dict[str, Any]:
    return {
        "method": "stretch",
        "anchor_x": "center",
        "anchor_y": "center",
        "reason": f"判定失败按拉伸兜底：{error}"[:120],
        "decided_by": "fallback",
        "call_id": None,
    }


# ---------------------------------------------------------------- mooya 5:6 扩图出血（spec_pack）


class SpecError(ValueError):
    """mooya 扩图出血包对不上：缺图、尺寸 / 比例 / 出血和读数不符、出血没配。"""


def make_spec_pack(ctx: Ctx, code: str, data: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    """交 mooya 出四张带出血的规格图，核对后返回（判定, {zip, files}）。调不通抛 mooya.MooyaError，包对不上抛 SpecError。"""
    bleed_cm = bleed.cm(ctx)
    if not bleed_cm:
        raise SpecError("spec_pack 要配 temu.listed.sizes.bleed_cm（四边出血厘米），现在是 0")
    fmt = (images.open_image(data).format or "png").lower()
    # 扩图 + 超分要三五分钟：等的时候不占数据库连接
    ctx.db.release()
    with mooya.Client(ctx, client=mooya.submit_client(ctx)) as api:
        reply = api.spec_pack(
            data=data,
            filename=f"{code}.{fmt}",
            code=code,
            bleed_cm=bleed_cm,
            jpeg_quality=pattern_jpg.quality(ctx),
            client_ref=code,
            timeout=spec_timeout(ctx),
        )
    files = check_spec(reply, code, bleed_cm)
    meta = reply["meta"]
    decision = {
        "method": SPEC,
        "anchor_x": "center",
        "anchor_y": "center",
        "reason": spec_reason(meta, files)[:120],
        "decided_by": "llm",
        "call_id": None,
        "model": (meta.get("outpaint") or {}).get("model"),
    }
    return decision, {"zip": reply["zip"], "files": files}


def check_spec(reply: Any, code: str, bleed_cm: float) -> list[dict[str, Any]]:
    """mooya 扩图出血包逐张核对：四张、文件名按成品从小到大、只存不压、尺寸与读数一致、比例是含出血的成品比例、
    出血像素和 bleed.pixels 差 ≤1。对不上一律 SpecError：宁可重试、兜底，也不交歪图。"""
    if not isinstance(reply, dict) or not isinstance(reply.get("meta"), dict) or not reply.get("zip"):
        raise SpecError(f"mooya 回的不是规格图案包：{str(reply)[:120]}")
    by_name = {str(f.get("name")): f for f in reply["meta"].get("files") or [] if isinstance(f, dict)}
    want = [f"{code}_{w}x{h}.jpg" for w, h in SPEC_INCHES]
    try:
        zf = zipfile.ZipFile(io.BytesIO(reply["zip"]))
    except zipfile.BadZipFile as exc:
        raise SpecError(f"mooya 回的 ZIP 打不开：{exc}") from exc
    with zf:
        names = [i.filename for i in zf.infolist()]
        if names != want:
            raise SpecError(f"mooya 包里的文件 {names} 不是 {want}")
        if any(i.compress_type != zipfile.ZIP_STORED for i in zf.infolist()):
            raise SpecError("mooya 包不是只存不压")
        files = []
        for name, inches in zip(want, SPEC_INCHES, strict=True):
            item = by_name.get(name)
            if not item:
                raise SpecError(f"mooya 读数里没有 {name}")
            jpg = zf.read(name)
            img = images.open_image(jpg)
            if img.format != "JPEG":
                raise SpecError(f"{name} 不是 JPEG")
            width, height = img.size
            try:
                bx, by = (int(v) for v in item["bleedPx"])
                px = [int(v) for v in item["px"]]
            except (KeyError, TypeError, ValueError) as exc:
                raise SpecError(f"mooya 读数里 {name} 写坏了：{str(item)[:120]}") from exc
            if px != [width, height]:
                raise SpecError(f"{name} 实际 {width}x{height}，读数写 {px}")
            if float(item.get("bleedCm") or 0) != float(bleed_cm):
                raise SpecError(f"{name} 出血 {item.get('bleedCm')} cm，要的是 {bleed_cm:g} cm")
            total_w, total_h = bleed.finished_cm(inches, bleed_cm)
            if height < width or abs((width / height) / (total_w / total_h) - 1) > FIT_RATIO_TOLERANCE:
                raise SpecError(f"{name} {width}x{height} 不是 {total_w:g}x{total_h:g} cm 的比例")
            fx, fy = bleed.pixels(width - 2 * bx, height - 2 * by, inches, bleed_cm)
            if abs(fx - bx) > 1 or abs(fy - by) > 1:
                raise SpecError(f"{name} 出血 {bx}x{by} px，按 {bleed_cm:g} cm 应是 {fx}x{fy} px")
            files.append(
                {
                    "name": name,
                    "size": f"{width}x{height}",
                    "bytes": len(jpg),
                    "bleed_cm": bleed_cm,
                    "finished_cm": [total_w, total_h],
                    "bleed_px": [bx, by],
                    "dpi": item.get("dpi"),
                }
            )
    return files


def spec_reason(meta: dict[str, Any], files: list[dict[str, Any]]) -> str:
    """一句话：「扩图 gpt-image-2.5-sunburst · 超分 topaz；145 / 117 / 98 / 75 DPI」。"""
    model = (meta.get("outpaint") or {}).get("model") or "?"
    engine_name = (meta.get("upscale") or {}).get("engine") or "?"
    dpis = " / ".join(f"{float(f['dpi']):.0f}" for f in files if f.get("dpi") is not None)
    return f"扩图 {model} · 超分 {engine_name}" + (f"；{dpis} DPI" if dpis else "")


# ---------------------------------------------------------------- 库


def get(ctx: Ctx, code: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT * FROM size_packs WHERE code = ?", (code,))
    if not row:
        return None
    out = dict(row)
    out["files"] = loads(out.pop("files_json"), []) or []
    return out


def links(ctx: Ctx) -> dict[str, dict[str, Any]]:
    """{货号: 这款的包（state / url / method …）}，「已上架的款」各行挂在 item["sizes"] 上。"""
    return {
        r["code"]: dict(r)
        for r in ctx.db.q(
            "SELECT code, state, method, anchor_x, anchor_y, decided_by, reason, last_error, url, expires_at, path FROM size_packs"
        )
    }


def _update(ctx: Ctx, code: str, **fields: Any) -> None:
    fields["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with ctx.db.tx() as conn:
        conn.execute(f"UPDATE size_packs SET {sets} WHERE code = ?", (*fields.values(), code))


def enqueue(
    ctx: Ctx, codes: list[str], *, force: bool = False, retry_failed: bool = False, keep_decision: bool = False
) -> list[str]:
    """进队（新动销、人手动重出、对账）：没有这一行的建成 queued；已有的不动，force 时重置成 queued（重新判定、重新出），
    retry_failed 时只重置 RETRY_STATES 里的（做好的、还在做的不动）。keep_decision：重置时留着上次的判定（出包失败的
    重排，不再问大模型）。地毯货号、按定制卖的款不进队，记成 skipped（_skip；人指定了做法的定制款由 build 直接出）。
    返回这一次进队的货号。没开 temu.listed.sizes 时什么也不做。"""
    if not enabled(ctx):
        return []
    now = now_iso()
    added = []
    for code in dict.fromkeys(c for c in codes if c):
        reason = skip_reason(ctx, code)
        if reason:
            _skip(ctx, code, reason)
            continue
        row = ctx.db.q1("SELECT state FROM size_packs WHERE code = ?", (code,))
        with ctx.db.tx() as conn:
            if row is None:
                conn.execute(
                    "INSERT INTO size_packs(code, state, attempts, queued_at, created_at, updated_at)"
                    " VALUES(?, 'queued', 0, ?, ?, ?) ON CONFLICT(code) DO NOTHING",
                    (code, now, now, now),
                )
            elif force or (retry_failed and row["state"] in RETRY_STATES):
                decision = (
                    ""
                    if keep_decision
                    else " method = NULL, anchor_x = NULL, anchor_y = NULL, reason = NULL, decided_by = NULL, call_id = NULL,"
                )
                conn.execute(
                    f"UPDATE size_packs SET state = 'queued', attempts = 0, last_error = NULL,{decision}"
                    " queued_at = ?, updated_at = ? WHERE code = ?",
                    (now, now, code),
                )
            else:
                continue
        added.append(code)
    return added


def skip_reason(ctx: Ctx, code: str) -> str | None:
    """这个货号为什么不自动出规格图：地毯货号、按定制卖的款；能出为 None。"""
    from . import custom_follow, listed_table  # 都依赖本模块，用时再导入

    if listed_table.is_rug_code(ctx, code):
        return RUG_REASON
    return custom_follow.PRINT_REASON if custom_follow.code_is_custom(ctx, code) else None


def refusal(ctx: Ctx, code: str, *, method: str | None = None) -> str | None:
    """对话框里要规格图时先问一句：地毯货号回「DTA0001 是地毯款：地毯规格图暂不支持」，定制款说按订单出图（人用 --method
    指定做法时照出）；别的为 None。"""
    from . import custom_follow  # 同上

    reason = skip_reason(ctx, code)
    if reason == RUG_REASON:
        return f"{code} 是地毯款：{RUG_REASON}"
    return f"{code} 是{custom_follow.PRINT_NOTE}" if reason and not method else None


def _skip(ctx: Ctx, code: str, reason: str = RUG_REASON) -> dict[str, Any]:
    """不出规格图的货号：这一行记成 skipped、写上原因（已经是 skipped 的不再改，只记一次）。返回这一款的结果。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        row = conn.execute("SELECT state FROM size_packs WHERE code = ?", (code,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO size_packs(code, state, attempts, last_error, created_at, updated_at)"
                " VALUES(?, ?, 0, ?, ?, ?) ON CONFLICT(code) DO NOTHING",
                (code, SKIPPED, reason, now, now),
            )
        elif row[0] != SKIPPED:
            conn.execute(
                "UPDATE size_packs SET state = ?, last_error = ?, updated_at = ? WHERE code = ?",
                (SKIPPED, reason, now, code),
            )
    return {"code": code, "state": SKIPPED, "reason": reason}


def due(ctx: Ctx, now: dt.datetime | None = None) -> list[str]:
    """该做的：排着的、出错过了 RETRY_MINUTES 的、building 卡了 STALE_MINUTES 的（后台被杀）。"""
    if not enabled(ctx):
        return []
    now = now or utcnow()
    retry = iso(now - dt.timedelta(minutes=RETRY_MINUTES))
    stale = iso(now - dt.timedelta(minutes=STALE_MINUTES))
    return [
        r["code"]
        for r in ctx.db.q(
            "SELECT code FROM size_packs WHERE state = 'queued' OR (state = 'error' AND updated_at <= ?)"
            " OR (state = 'building' AND updated_at <= ?) ORDER BY queued_at, code",
            (retry, stale),
        )
    ]


# ---------------------------------------------------------------- 出包


def _fail(ctx: Ctx, code: str, attempts: int, error: str) -> dict[str, Any]:
    state = "gave_up" if attempts >= max_attempts(ctx) else "error"
    _update(ctx, code, state=state, attempts=attempts, last_error=error[:300])
    return {"code": code, "state": state, "attempts": attempts, "error": error[:300]}


def build(
    ctx: Ctx,
    code: str,
    *,
    method: str | None = None,
    anchor_x: str | None = None,
    anchor_y: str | None = None,
    dry_run: bool = False,
    requeue: bool = False,
) -> dict[str, Any]:
    """出一款的规格图案包：读原图 → 判定（人指定了 method 就不问大模型；重试时沿用上次的判定）→ 出三张 JPG 打包 → 传 OSS、
    签链接 → 记 ok。dry_run 只判定、算尺寸，不写库不上传。失败记 error / gave_up，返回这一款的结果。
    同一款同一时刻只有一个进程在做（租约 BUILD_LEASE + 货号）：别的进程正在做时返回 {busy: True}。
    requeue：拿到租约以后先把这一行重置成 queued（重新判定、重新出），免得清掉别的进程正在做的那份判定。
    对账要求做好后补发的（NOTIFY_KEY + 货号）：做完（ok / none / gave_up）在租约里处理，结果记在 notified。"""
    if dry_run:
        return _build(ctx, code, method=method, anchor_x=anchor_x, anchor_y=anchor_y, dry_run=True)
    key = f"{BUILD_LEASE}{code}"
    if not lease.take(ctx, key, BUILD_LEASE_SECONDS):
        return {"code": code, "busy": True}
    try:
        if requeue:
            enqueue(ctx, [code], force=True)
        result = _build(ctx, code, method=method, anchor_x=anchor_x, anchor_y=anchor_y, dry_run=False)
        if result.get("state") in FINAL_STATES:
            notified = _notify_asked(ctx, code, result["state"])
            if notified is not None:
                result["notified"] = notified
        return result
    finally:
        lease.drop(ctx, key)


def _build(
    ctx: Ctx,
    code: str,
    *,
    method: str | None,
    anchor_x: str | None,
    anchor_y: str | None,
    dry_run: bool,
) -> dict[str, Any]:
    from . import custom_follow, listed_table  # 都依赖本模块，用时再导入

    found = listed_table.rows(ctx, code=code)
    if not found:
        raise StageError(f"{code} 不在已上架的款里")
    row = found[0]
    reason = RUG_REASON if listed_table.category_of(ctx, row) == stores.CATEGORY_RUG else None
    if reason is None and method is None and custom_follow.is_custom(row):
        reason = custom_follow.PRINT_REASON
    if reason:
        if dry_run:
            return {"code": code, "dry_run": True, "state": SKIPPED, "reason": reason}
        return _skip(ctx, code, reason)
    pack = get(ctx, code)
    if pack is None and not dry_run:
        with ctx.db.tx() as conn:
            now = now_iso()
            conn.execute(
                "INSERT INTO size_packs(code, state, attempts, queued_at, created_at, updated_at)"
                " VALUES(?, 'queued', 0, ?, ?, ?) ON CONFLICT(code) DO NOTHING",
                (code, now, now, now),
            )
        pack = get(ctx, code)
    pack = pack or {"attempts": 0}
    attempts = int(pack.get("attempts") or 0) + 1
    if not dry_run:
        _update(ctx, code, state="building")
    try:
        original = listed_table.pattern_file(ctx, row, original=True)
    except _FAILURES as exc:
        error = f"读图案原图失败：{type(exc).__name__}: {exc}"
        return {"code": code, "dry_run": True, "error": error} if dry_run else _fail(ctx, code, attempts, error)
    if original is None or original["data"] is None:
        reason = "没有图案（对不上图案管线任务的老款，或 mooya 那边没有）" if original is None else "图案原图超过 64MB"
        if dry_run:
            return {"code": code, "dry_run": True, "state": "none", "reason": reason}
        _update(ctx, code, state="none", attempts=attempts, last_error=reason)
        return {"code": code, "state": "none", "reason": reason}
    data = original["data"]
    try:
        width, height = images.open_image(data).size
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        error = f"图案原图打不开：{type(exc).__name__}: {exc}"
        return {"code": code, "dry_run": True, "error": error} if dry_run else _fail(ctx, code, attempts, error)
    source_sha = sha256_bytes(data)
    if method:
        decision: dict[str, Any] | None = {
            "method": method,
            "anchor_x": anchor_x or "center",
            "anchor_y": anchor_y or "center",
            "reason": "",
            "decided_by": "manual",
            "call_id": None,
        }
    else:
        decision = _kept_decision(ctx, code, pack, source_sha)
        if decision and decision["method"] == SPEC:
            # 扩图出血的包每次都向 mooya 要（同一张图 mooya 走缓存、不再付费）；引擎换了就按新引擎判
            decision = None
    made: dict[str, Any] | None = None
    if decision is None and engine(ctx) == ENGINE_SPEC:
        try:
            decision, made = make_spec_pack(ctx, code, data)
        except (mooya.MooyaError, ValueError, OSError, zipfile.BadZipFile) as exc:
            error = f"{type(exc).__name__}: {exc}"[:200]
            if dry_run:
                return {"code": code, "dry_run": True, "error": f"扩图出血失败：{error}"}
            if attempts < max_attempts(ctx):
                return _fail(ctx, code, attempts, f"扩图出血失败：{error}")
            decision = _fallback(error)
        if not dry_run:
            _update(ctx, code, **{k: decision.get(k) for k in DECISION_FIELDS})
    if decision is None:
        lines = engine(ctx) == ENGINE_LINES
        stage = "叠线裁切判定" if lines else "P17 判定"
        failures: tuple[type[Exception], ...] = (
            (mooya.MooyaError, ValueError)
            if lines
            else (llm.LLMError, budget.BudgetBlocked)
        )
        try:
            decision = (
                decide_lines(ctx, code, data) if lines else decide(ctx, code, data)
            )
        except failures as exc:
            error = f"{type(exc).__name__}: {exc}"[:200]
            if dry_run:
                return {"code": code, "dry_run": True, "error": f"{stage}失败：{error}"}
            if attempts < max_attempts(ctx):
                return _fail(ctx, code, attempts, f"{stage}失败：{error}")
            decision = _fallback(error)
        if not dry_run:
            # 判定先记下：后面出包失败重试时沿用，不再问一次大模型
            _update(ctx, code, **{k: decision.get(k) for k in DECISION_FIELDS})
            if decision.get("fit"):
                _save_fit(ctx, code, source_sha, decision["fit"])
    if made is None:
        try:
            made = make_pack(ctx, code, data, decision)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            error = f"出图失败：{type(exc).__name__}: {exc}"
            return {"code": code, "dry_run": True, "error": error} if dry_run else _fail(ctx, code, attempts, error)
    summary = {
        "code": code,
        "method": decision["method"],
        "anchor_x": decision.get("anchor_x"),
        "anchor_y": decision.get("anchor_y"),
        "reason": decision.get("reason"),
        "decided_by": decision["decided_by"],
        "source": f"{width}x{height}",
        "files": made["files"],
        "bytes": len(made["zip"]),
    }
    if decision.get("fit"):
        summary["levels"] = decision["fit"].get("levels") or {}
        summary["plans"] = _plan_summary(decision["fit"])
    if dry_run:
        return {**summary, "dry_run": True}
    try:
        stored = _store_zip(ctx, code, made["zip"])
    except _FAILURES as exc:
        return _fail(ctx, code, attempts, f"传 OSS 失败：{type(exc).__name__}: {exc}")
    _update(
        ctx,
        code,
        state="ok",
        attempts=attempts,
        last_error=None,
        method=decision["method"],
        anchor_x=decision.get("anchor_x"),
        anchor_y=decision.get("anchor_y"),
        reason=decision.get("reason"),
        decided_by=decision["decided_by"],
        call_id=decision.get("call_id"),
        path=stored["path"],
        url=stored["url"],
        expires_at=stored["expires_at"],
        files_json=dumps(made["files"]),
        bytes=len(made["zip"]),
        built_at=now_iso(),
    )
    feishu_table.kick(ctx)
    return {**summary, "state": "ok", "path": stored["path"], "url": stored["url"]}


def _store_zip(ctx: Ctx, code: str, data: bytes) -> dict[str, Any]:
    """zip 存进 exports/size-packs/（每次新文件名，不覆盖旧的），开着 OSS 时传上去、签链接、删本机副本。"""
    rel = f"{EXPORT_DIR}/{code}-{utcnow():%Y%m%d%H%M%S%f}.zip"
    path = ctx.home / rel
    with ctx.db.tx() as conn:
        store.save(ctx, conn, path, data)
    url = expires = None
    if store.oss_enabled(ctx):
        try:
            store.upload_now(ctx, path)
        except _FAILURES:
            # 传不上：本机这份和登记都清掉（重试时换新文件名），免得后台同步再把它传上去
            path.unlink(missing_ok=True)
            with ctx.db.tx() as conn:
                conn.execute("DELETE FROM storage_objects WHERE path = ? AND status <> 'uploaded'", (rel,))
            raise
        signed = feishu_table.sign_link(ctx, rel, zip_filename(code))
        if signed:
            url, expires_at = signed
            expires = iso(expires_at)
        path.unlink(missing_ok=True)
    return {"path": rel, "url": url, "expires_at": expires}


def read_zip(ctx: Ctx, pack: dict[str, Any]) -> bytes:
    """推送用：读回这一款的 zip（本机没有就从 OSS 读进内存）。"""
    return pattern_jpg.read_stored(ctx, pack["path"])


def run(ctx: Ctx, *, limit: int = RUN_LIMIT) -> dict[str, Any]:
    """后台：把该做的一款一款做掉（一次最多 limit 款）。"""
    todo = due(ctx)[:limit]
    out: dict[str, Any] = {"built": 0, "none": 0, "failed": 0, "results": []}
    for i, code in enumerate(todo, 1):
        bg.step(ctx, f"规格图案 {i}/{len(todo)}：{code}")
        try:
            result = build(ctx, code)
        except StageError as exc:
            result = _fail(ctx, code, max_attempts(ctx), str(exc))
        if result.get("busy"):
            # 对话框要的那一路正在做这一款：它做完就是 ok，这里不管
            out["busy"] = out.get("busy", 0) + 1
            continue
        state = result.get("state")
        if state == SKIPPED:
            out["skipped"] = out.get("skipped", 0) + 1
        else:
            out["built" if state == "ok" else "none" if state == "none" else "failed"] += 1
        out["results"].append(
            {k: result.get(k) for k in ("code", "state", "method", "decided_by", "error", "notified") if result.get(k)}
        )
    out["left"] = len(due(ctx))
    return out


def _wait_while_building(ctx: Ctx, code: str, seconds: float) -> None:
    """别的进程正拿着这一款的租约在做：等它做完（最多 seconds 秒）。"""
    deadline = time.monotonic() + seconds
    while lease.active(ctx, f"{BUILD_LEASE}{code}") and time.monotonic() < deadline:
        time.sleep(DELIVER_POLL_SECONDS)


def deliver(
    ctx: Ctx,
    code: str,
    open_id: str,
    *,
    method: str | None = None,
    anchor_x: str | None = None,
    anchor_y: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """对话框里有人要这一款的规格图：做好了直接发给他；没做、没做成、没有图案（图案可能后来有了）、要重做的现在做
    （别的进程正在做就等它做完再看：做好了、又不用重做的发它做的，要换做法的接着重做），做完只发给他
    （一张「规格图案｜货号」+ 压缩包，没做成的写原因），不发给动销接收人。"""
    from . import digest  # 推送依赖本模块，用时再导入

    redo = bool(force or method)
    deadline = time.monotonic() + DELIVER_WAIT_SECONDS
    result: dict[str, Any] = {}
    while True:
        _wait_while_building(ctx, code, max(0.0, deadline - time.monotonic()))
        pack = get(ctx, code)
        if not redo and pack is not None and pack.get("state") == "ok":
            break
        result = build(ctx, code, method=method, anchor_x=anchor_x, anchor_y=anchor_y, requeue=True)
        if not result.get("busy") or time.monotonic() >= deadline:
            break
    pack = get(ctx, code) or {}
    target = {"key": open_id, "to": ("open_id", open_id), "name": ""}
    sent = digest.send_pack(ctx, code, targets=[target])
    return {
        "code": code,
        "state": pack.get("state"),
        "method": pack.get("method"),
        "rebuilt": bool(result) and not result.get("busy"),
        "sent": sent,
    }


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _chat_ahead(ctx: Ctx) -> int:
    """按拉起先后，排在本后台前面、还在跑的对话框规格图有几个；不在后台里时当排在所有人后面。"""
    me = bg.current()
    alive = sorted(
        (t for t in bg.running(ctx) if t["kind"] == CHAT_KIND),
        key=lambda t: (t["started_at"], len(t["task_id"]), t["task_id"]),
    )
    order = [t["task_id"] for t in alive]
    return order.index(me) if me in order else len(order)


def _wait(ctx: Ctx, ready, seconds: float, label) -> float:
    """每 CHAT_POLL_SECONDS 看一次 ready()，最多等 seconds 秒（到了照做）；等的时候放下库连接。返回等了几秒。"""
    waited = 0.0
    while not ready() and waited < seconds:
        bg.step(ctx, label())
        ctx.db.release()
        _sleep(CHAT_POLL_SECONDS)
        waited += CHAT_POLL_SECONDS
    return waited


def deliver_many(
    ctx: Ctx,
    codes: list[str],
    open_id: str,
    *,
    method: str | None = None,
    anchor_x: str | None = None,
    anchor_y: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """对话框一条消息要的几款（后台里）：前面在做的对话框规格图不到 CHAT_MAX_RUNNING 个才开始，一款一款做，
    每款出包前等内存（memguard chat_ratio），做好一款发一款、只发给他。"""
    turn = 0.0
    if bg.current():
        turn = _wait(
            ctx,
            lambda: _chat_ahead(ctx) < CHAT_MAX_RUNNING,
            CHAT_TURN_WAIT_SECONDS,
            lambda: (
                f"规格图排队：前面还有 {_chat_ahead(ctx) - CHAT_MAX_RUNNING + 1} 个"
            ),
        )
    results: list[dict[str, Any]] = []
    for i, code in enumerate(codes, 1):
        memory = _wait(
            ctx,
            lambda: memguard.room(ctx, memguard.CHAT_MB, "chat_ratio"),
            CHAT_MEMORY_WAIT_SECONDS,
            lambda: f"规格图 {code}：等内存（{memguard.describe()}）",
        )
        bg.step(ctx, f"规格图 {i}/{len(codes)}：{code}")
        try:
            result = deliver(
                ctx,
                code,
                open_id,
                method=method,
                anchor_x=anchor_x,
                anchor_y=anchor_y,
                force=force,
            )
        except StageError as exc:
            result = {"code": code, "error": str(exc)}
        if memory:
            result["waited_memory_seconds"] = memory
        results.append(result)
    return {
        "codes": len(codes),
        "sent": sum(1 for r in results if (r.get("sent") or {}).get("sent")),
        "results": results,
        **({"waited_turn_seconds": turn} if turn else {}),
    }


def kick(ctx: Ctx) -> dict[str, Any] | None:
    """有该做的、又没有规格图案后台在跑时，拉起 `podctl temu listed sizes --due`。"""
    if not enabled(ctx) or any(t["kind"] == KIND for t in bg.running(ctx)):
        return None
    if not due(ctx):
        return None
    return bg.spawn(ctx, ["temu", "listed", "sizes", "--due"], kind=KIND)


def refresh_links(ctx: Ctx) -> int:
    """做好的包链接快到期（table.link_refresh_days 内）就续签；返回续了几条（表格同步开头调，续了的行程序列跟着变）。"""
    if not store.oss_enabled(ctx):
        return 0
    refresh = iso(utcnow() + dt.timedelta(days=int(ctx.setting("table.link_refresh_days", 15))))
    renewed = 0
    for row in ctx.db.q(
        "SELECT code, path FROM size_packs WHERE state = 'ok' AND path IS NOT NULL"
        " AND (expires_at IS NULL OR expires_at < ?)",
        (refresh,),
    ):
        signed = feishu_table.sign_link(ctx, row["path"], zip_filename(row["code"]))
        if not signed:
            continue
        url, expires = signed
        _update(ctx, row["code"], url=url, expires_at=iso(expires))
        renewed += 1
    return renewed


def links_due(ctx: Ctx) -> bool:
    if not store.oss_enabled(ctx):
        return False
    refresh = iso(utcnow() + dt.timedelta(days=int(ctx.setting("table.link_refresh_days", 15))))
    return bool(
        ctx.db.q1(
            "SELECT 1 FROM size_packs WHERE state = 'ok' AND path IS NOT NULL"
            " AND (expires_at IS NULL OR expires_at < ?) LIMIT 1",
            (refresh,),
        )
    )


# ---------------------------------------------------------------- 对账


def _utc(value: Any) -> dt.datetime | None:
    """底账、库里的 ISO 时间（末尾可能是 Z）→ 带时区的时刻；空的、写错的为 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        when = dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=dt.UTC)


def reconcile_since(ctx: Ctx) -> dt.datetime | None:
    """temu.listed.sizes.since：首单在这之后的款才对账（线上是规格图上线的时刻）；不配为 None（不对账）。
    YAML 里不加引号的时间会被读成 datetime，也认。"""
    raw = ctx.setting("temu.listed.sizes.since")
    if raw is None or raw == "":
        return None
    if isinstance(raw, dt.datetime):
        when: dt.datetime | None = raw if raw.tzinfo else raw.replace(tzinfo=dt.UTC)
    elif isinstance(raw, dt.date):
        when = dt.datetime(raw.year, raw.month, raw.day, tzinfo=dt.UTC)
    else:
        when = _utc(str(raw))
    if when is None:
        raise StageError(f"temu.listed.sizes.since 要写 ISO 时间（如 \"2026-11-11T08:49:00Z\"）：{raw!r}")
    return when


def _unpacked(ctx: Ctx, since: dt.datetime) -> list[dict[str, Any]]:
    """首单在 since 之后、还没有可用包的款：[{code, ledger, first, ledger_at, state, pack_at}]，state 为 None 是没有这一行，
    否则是 gave_up / none。在做、等重试、做好了的不在里面。"""
    first_order = ctx.db.json_text("r.ledger_json", "monitor.firstOrderAt")
    out = []
    for row in ctx.db.q(
        "SELECT r.code, r.ledger_json, r.created_at AS ledger_at, p.state, p.updated_at AS pack_at"
        " FROM listed_rows r LEFT JOIN size_packs p ON p.code = r.code"
        f" WHERE {first_order} IS NOT NULL AND (p.code IS NULL OR p.state IN ('gave_up', 'none'))"
        " ORDER BY r.code"
    ):
        ledger = loads(row["ledger_json"], {}) or {}
        monitor = ledger.get("monitor") if isinstance(ledger, dict) else None
        first = _utc(monitor.get("firstOrderAt")) if isinstance(monitor, dict) else None
        if first is None or first < since:
            continue
        out.append(
            {
                "code": row["code"],
                "ledger": ledger,
                "first": first,
                "ledger_at": _utc(row["ledger_at"]),
                "state": row["state"],
                "pack_at": _utc(row["pack_at"]),
            }
        )
    return out


def missing(ctx: Ctx) -> list[str]:
    """有首单（since 之后）却没有可用包、对账还能补的款：没有这一行的、没做成的。真没有图案的（进底账之后判的 none）不算。"""
    from . import listed_table  # 已上架的款依赖本模块，用时再导入

    since = reconcile_since(ctx)
    if not enabled(ctx) or since is None or not listed_table.source_mooya(ctx):
        return []
    return [
        r["code"]
        for r in _unpacked(ctx, since)
        if r["state"] != "none" or (r["pack_at"] and r["ledger_at"] and r["pack_at"] < r["ledger_at"])
    ]


def reconcile(ctx: Ctx, now: dt.datetime | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    """对账（巡检每 10 分钟、`temu listed sizes --reconcile`）：首单在 temu.listed.sizes.since 之后、却没有可用包的款补排进队。
    - 没有这一行（新动销那一下丢了）：首单还在 notify.sales.fresh_hours 内的连新动销卡片一起补（queue_first_sales，卡片
      照常等包），已经在待推送里的、过了窗口的只出包；
    - gave_up / none 记在这一款进底账之前（手动要过、当时还不在底账，如 11-12 的 JUH0656）：重排一次；
    - 进底账之后的 gave_up：隔 RECONCILE_RETRY_HOURS 再排一次，首单 RECONCILE_DAYS 天内，留着上次的判定。
    后两种首单还在新鲜窗口内的，做好后给动销接收人补发一张「规格图案｜货号」和压缩包（NOTIFY_KEY）。
    返回 {pushed, queued, retried, notify}（货号，没有的键不写），dry_run 只算不动；没开规格图、没配 since、底账不在 mooya
    时返回 {}。"""
    from . import digest, listed_table  # 推送、已上架的款依赖本模块，用时再导入

    since = reconcile_since(ctx)
    if not enabled(ctx) or since is None or not listed_table.source_mooya(ctx):
        return {}
    now = now or utcnow()
    fresh_hours = digest.sales_settings(ctx)["fresh_hours"]
    pending = {str(e.get("code")) for e in loads(ctx.db.get_meta(digest.META_SALES_PENDING), []) or []}
    pushes: list[dict[str, Any]] = []
    queued: list[str] = []
    stale: list[str] = []
    failed: list[str] = []
    notify: list[str] = []
    for row in _unpacked(ctx, since):
        code, first = row["code"], row["first"]
        if row["state"] is None:
            event = None if code in pending else digest.fresh_first_sale(ctx, None, {"code": code, **row["ledger"]}, now)
            if event:
                pushes.append(event)
            else:
                queued.append(code)
            continue
        if row["pack_at"] and row["ledger_at"] and row["pack_at"] < row["ledger_at"]:
            stale.append(code)
        elif (
            row["state"] == "gave_up"
            and row["pack_at"]
            and now - row["pack_at"] >= dt.timedelta(hours=RECONCILE_RETRY_HOURS)
            and now - first <= dt.timedelta(days=RECONCILE_DAYS)
        ):
            failed.append(code)
        else:
            continue
        if digest.enabled(ctx) and fresh_hours > 0 and now - first <= dt.timedelta(hours=fresh_hours):
            notify.append(code)
    out = {
        k: v
        for k, v in (
            ("pushed", [e["code"] for e in pushes]),
            ("queued", queued),
            ("retried", stale + failed),
            ("notify", notify),
        )
        if v
    }
    if dry_run:
        return {**out, "dry_run": True}
    if not out:
        return out
    if notify:
        with ctx.db.tx() as conn:
            for code in notify:
                ctx.db.set_meta(conn, f"{NOTIFY_KEY}{code}", iso(now))
    if pushes:
        # 新动销卡片、包进队、拉起后台都由它做（和拉底账发现新动销时一样）
        digest.queue_first_sales(ctx, pushes)
    added = enqueue(ctx, queued)
    added += enqueue(ctx, stale, retry_failed=True)
    added += enqueue(ctx, failed, retry_failed=True, keep_decision=True)
    if added:
        kick(ctx)
    return out


def _notify_asked(ctx: Ctx, code: str, state: str) -> dict[str, Any] | None:
    """对账重排时首单还在新鲜窗口内的款：做好了给动销接收人补发一张「规格图案｜货号」和压缩包；又没做成、没有图案的不发。
    先清掉标记再发（宁可少发一次，不重复发）。没有标记返回 None。"""
    from . import digest  # 推送依赖本模块，用时再导入

    key = f"{NOTIFY_KEY}{code}"
    if not ctx.db.get_meta(key):
        return None
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, key)
    if state != "ok":
        return {"sent": False, "reason": state}
    try:
        return digest.send_pack(ctx, code)
    except Exception as exc:  # noqa: BLE001 - 补发不成不影响包已经做好（表里、对话框里都拿得到）
        return {"sent": False, "error": f"{type(exc).__name__}: {exc}"[:200]}


def status(ctx: Ctx) -> dict[str, Any]:
    counts = {r["state"]: int(r["n"]) for r in ctx.db.q("SELECT state, COUNT(*) AS n FROM size_packs GROUP BY state")}
    methods = {
        f"{r['method']}/{r['decided_by']}": int(r["n"])
        for r in ctx.db.q(
            "SELECT method, decided_by, COUNT(*) AS n FROM size_packs WHERE state = 'ok' GROUP BY method, decided_by"
        )
    }
    failed = [
        {"code": r["code"], "state": r["state"], "attempts": r["attempts"], "error": r["last_error"]}
        for r in ctx.db.q(
            "SELECT code, state, attempts, last_error FROM size_packs WHERE state IN ('error', 'gave_up')"
            " ORDER BY updated_at DESC LIMIT 10"
        )
    ]
    since = reconcile_since(ctx)
    lacking = missing(ctx)
    try:
        used = engine(ctx)
    except StageError as exc:
        used = str(exc)
    return {
        "enabled": enabled(ctx),
        "engine": used,
        "wait_minutes": wait_minutes(ctx),
        "max_attempts": max_attempts(ctx),
        "states": counts,
        "methods": methods,
        "failed": failed,
        "due": len(due(ctx)),
        "running": [t["task_id"] for t in bg.running(ctx) if t["kind"] == KIND],
        "reconcile_since": iso(since) if since else None,
        "missing": len(lacking),
        "missing_codes": lacking[:10],
    }


def show(ctx: Ctx, code: str) -> dict[str, Any]:
    pack = get(ctx, code)
    if pack is None:
        raise StageError(f"{code} 还没有规格图案包（动销后才做；要现在做用 podctl temu listed sizes {code}）")
    out = {k: pack.get(k) for k in ("code", "state", "method", "anchor_x", "anchor_y", "decided_by", "reason", "url",
                                    "expires_at", "bytes", "attempts", "last_error", "built_at")}
    out["method_text"] = method_text(pack)
    out["files"] = pack["files"]
    fit = stored_fit(ctx, code) if pack.get("method") == LINES else None
    if fit:
        out["levels"] = fit.get("levels") or {}
        out["plans"] = _plan_summary(fit)
    return {k: v for k, v in out.items() if v not in (None, "", [])}
