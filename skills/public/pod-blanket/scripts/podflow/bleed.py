"""设计出血（2026-12-04，feature-plans/pod-size-packs）。

规格图、定制成图改好比例以后、交付以前，四边各向外加 `temu.listed.sizes.bleed_cm` 厘米（0 = 不加），给工厂的
裁切公差和毛毯厚度留余量。做法是「边框沿法线拉开」：
- 只拉宽最外一圈和边缘同色的边框带（上下两条沿竖向拉、左右两条沿横向拉），四角块两向同比放大；带以内的像素原样不动。
- 边框带从边往里逐行（列）和最外一行（列）比，中位色差超过 BAND_DIFF 就算出了带；最多量到出血宽度的 BAND_MAX_RATIO 倍。
  不到 BAND_MIN_PX（边缘是满版纹样、没有纯色带）时按出血宽度那一圈拉。
- 厘米换像素按工厂尺寸表：1 英寸 = 2.5 cm（30x40 英寸成品 75x100 cm，加出血 83x108 cm）。原图是横的就把尺寸横过来。不放大。
"""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageChops

from .context import Ctx
from .stages.common import StageError

CM_PER_INCH = 2.5
MAX_CM = 10.0
BAND_DIFF = 28
BAND_MAX_RATIO = 2.0
BAND_MIN_PX = 3
SIDES = ("top", "bottom", "left", "right")


def cm(ctx: Ctx) -> float:
    """四边各加多少厘米（`temu.listed.sizes.bleed_cm`，缺省 0 = 不加）；写错的报错。"""
    raw = ctx.setting("temu.listed.sizes.bleed_cm", 0) or 0
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise StageError(f"temu.listed.sizes.bleed_cm 要写厘米数：{raw!r}") from exc
    if not 0 <= value <= MAX_CM:
        raise StageError(
            f"temu.listed.sizes.bleed_cm 要在 0–{MAX_CM:g} 之间：{value:g}"
        )
    return value


def pixels(
    width: int, height: int, inches: tuple[int, int], bleed_cm: float
) -> tuple[int, int]:
    """这张图按这个成品尺寸印时，出血折成（横向, 竖向）各多少像素。inches 是竖版（宽, 高）。"""
    short, long = sorted(inches)
    fin_w, fin_h = (long, short) if width > height else (short, long)
    return (
        max(1, round(width * bleed_cm / (fin_w * CM_PER_INCH))),
        max(1, round(height * bleed_cm / (fin_h * CM_PER_INCH))),
    )


def finished_cm(inches: tuple[int, int], bleed_cm: float) -> tuple[float, float]:
    """成品加出血以后的尺寸（厘米，竖版）：30x40 英寸 + 4 cm → (83, 108)。"""
    return (
        inches[0] * CM_PER_INCH + 2 * bleed_cm,
        inches[1] * CM_PER_INCH + 2 * bleed_cm,
    )


def _strip(img: Image.Image, side: str, depth: int) -> Image.Image:
    """离这条边 depth 行（列）以内、去掉两头各 10% 的一条，转成「第 d 行 = 离边第 d 行（列）」。"""
    w, h = img.size
    if side in ("top", "bottom"):
        x0, x1 = w // 10, w - w // 10
        if side == "top":
            return img.crop((x0, 0, x1, depth))
        return img.crop((x0, h - depth, x1, h)).transpose(
            Image.Transpose.FLIP_TOP_BOTTOM
        )
    y0, y1 = h // 10, h - h // 10
    if side == "left":
        return img.crop((0, y0, depth, y1)).transpose(Image.Transpose.TRANSPOSE)
    return (
        img.crop((w - depth, y0, w, y1))
        .transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        .transpose(Image.Transpose.TRANSPOSE)
    )


def _median(gray: Image.Image) -> int:
    hist = gray.histogram()
    half = (sum(hist) + 1) // 2
    seen = 0
    for value, count in enumerate(hist):
        seen += count
        if seen >= half:
            return value
    return 0


def band_depth(img: Image.Image, side: str, limit: int) -> int:
    """这条边和最外一行（列）颜色一致的那一圈有多深（像素，最多 limit）。"""
    limit = max(
        1, min(limit, (img.height if side in ("top", "bottom") else img.width) // 3)
    )
    strip = _strip(img, side, limit + 1)
    edge = strip.crop((0, 0, strip.width, 1))
    for d in range(1, min(limit, strip.height)):
        row = strip.crop((0, d, strip.width, d + 1))
        r, g, b = ImageChops.difference(row, edge).split()
        if _median(ImageChops.lighter(ImageChops.lighter(r, g), b)) > BAND_DIFF:
            return d
    return limit


def bands(img: Image.Image, bleed_x: int, bleed_y: int) -> dict[str, dict[str, int]]:
    """{measured: 量到的边框带, used: 实际拉的那一圈}，按 top / bottom / left / right。"""
    measured, used = {}, {}
    for side in SIDES:
        bleed = bleed_y if side in ("top", "bottom") else bleed_x
        depth = band_depth(img, side, int(bleed * BAND_MAX_RATIO))
        measured[side] = depth
        used[side] = depth if depth >= BAND_MIN_PX else bleed
    return {"measured": measured, "used": used}


def extend(
    img: Image.Image, bleed_x: int, bleed_y: int
) -> tuple[Image.Image, dict[str, Any]]:
    """四边外扩：返回（加了出血的图, {bleed_px, bands}）。带以内的像素和原图逐个相同。"""
    rgb = img.convert("RGB") if img.mode != "RGB" else img
    w, h = rgb.size
    measured = bands(rgb, bleed_x, bleed_y)
    used = measured["used"]
    bt, bb, bl, br = used["top"], used["bottom"], used["left"], used["right"]
    nt, nb, nl, nr = bt + bleed_y, bb + bleed_y, bl + bleed_x, br + bleed_x
    out_w, out_h = w + 2 * bleed_x, h + 2 * bleed_y
    mid_w, mid_h = w - bl - br, h - bt - bb
    out = Image.new("RGB", (out_w, out_h))

    def put(
        box: tuple[int, int, int, int], size: tuple[int, int], at: tuple[int, int]
    ) -> None:
        block = rgb.crop(box)
        if block.size != size:
            block = block.resize(size, Image.Resampling.LANCZOS)
        out.paste(block, at)

    out.paste(rgb.crop((bl, bt, w - br, h - bb)), (nl, nt))
    put((bl, 0, w - br, bt), (mid_w, nt), (nl, 0))
    put((bl, h - bb, w - br, h), (mid_w, nb), (nl, out_h - nb))
    put((0, bt, bl, h - bb), (nl, mid_h), (0, nt))
    put((w - br, bt, w, h - bb), (nr, mid_h), (out_w - nr, nt))
    put((0, 0, bl, bt), (nl, nt), (0, 0))
    put((w - br, 0, w, bt), (nr, nt), (out_w - nr, 0))
    put((0, h - bb, bl, h), (nl, nb), (0, out_h - nb))
    put((w - br, h - bb, w, h), (nr, nb), (out_w - nr, out_h - nb))
    return out, {"bleed_px": [bleed_x, bleed_y], "bands": measured}


def apply(
    img: Image.Image, inches: tuple[int, int], bleed_cm: float
) -> tuple[Image.Image, dict[str, Any]]:
    """按成品尺寸加出血；bleed_cm 为 0 时原样返回（info 为空）。"""
    if not bleed_cm:
        return img, {}
    bleed_x, bleed_y = pixels(img.width, img.height, inches, bleed_cm)
    out, info = extend(img, bleed_x, bleed_y)
    return out, {**info, "bleed_cm": bleed_cm}


def text(bleed_cm: float) -> str:
    return f"四边各加 {bleed_cm:g} cm 出血（边框沿法线拉开）"
