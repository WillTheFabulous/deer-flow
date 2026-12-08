"""设计出血（2026-12-04，feature-plans/pod-size-packs）：规格图 / 定制成图改好比例后四边各加 bleed_cm 厘米。

- 厘米按工厂尺寸表 1 英寸 = 2.5 cm 折像素：768x1024 的 3:4 图印 30x40 英寸加 4 cm 是四边各 41 px，印 60x80 是 20 px。
- 边框沿法线拉开：只拉最外一圈和边缘同色的带，带以内逐像素不动；边缘没有纯色带按出血宽度那一圈拉。
- 配置写错报错，0 = 不加。
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from conftest import reopen, set_config
from podflow import bleed, doctor
from podflow.stages.common import StageError

NAVY = (8, 20, 50)
GOLD = (220, 190, 110)


def _framed(
    width: int = 768, height: int = 1024, band: int = 12, seed: int = 3
) -> Image.Image:
    """深蓝外框 band 像素 + 一道 4 px 金线 + 里面随机花纹。"""
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    arr[:band], arr[-band:], arr[:, :band], arr[:, -band:] = NAVY, NAVY, NAVY, NAVY
    line = slice(band, band + 4)
    tail = slice(-band - 4, -band)
    arr[line, band:-band] = GOLD
    arr[tail, band:-band] = GOLD
    arr[band:-band, line] = GOLD
    arr[band:-band, tail] = GOLD
    return Image.fromarray(arr)


def test_pixels_follow_the_factory_size_table() -> None:
    assert bleed.pixels(768, 1024, (30, 40), 4) == (41, 41)
    assert bleed.pixels(768, 1024, (60, 80), 4) == (20, 20)
    assert bleed.pixels(819, 1024, (40, 50), 4) == (33, 33)
    assert bleed.pixels(819, 983, (50, 60), 4) == (26, 26)
    # 横图把尺寸横过来
    assert bleed.pixels(1024, 768, (30, 40), 4) == (41, 41)
    assert bleed.pixels(2048, 768, (30, 40), 4) == (82, 41)
    assert bleed.finished_cm((30, 40), 4) == (83, 108)
    assert bleed.finished_cm((60, 80), 4) == (158, 208)


def test_extend_stretches_only_the_outer_band() -> None:
    src = _framed(band=12)
    out, info = bleed.extend(src, 41, 41)
    assert out.size == (768 + 82, 1024 + 82)
    used = info["bands"]["used"]
    assert (
        used
        == info["bands"]["measured"]
        == {"top": 12, "bottom": 12, "left": 12, "right": 12}
    )
    a, b = np.asarray(out, dtype=int), np.asarray(src, dtype=int)
    # 带以内（金线、花纹）逐像素相同，只整体往里挪了出血宽度
    assert np.array_equal(a[41 + 12 : -41 - 12, 41 + 12 : -41 - 12], b[12:-12, 12:-12])
    # 拉开的那一圈还是深蓝，四角也是
    for block in (
        a[: 41 + 12, 200:600],
        a[-41 - 12 :, 200:600],
        a[200:800, : 41 + 12],
        a[:53, :53],
        a[-53:, -53:],
    ):
        assert np.abs(block - NAVY).max() <= 2
    # 金线在出血后的图里还在原来那条线上
    assert np.abs(a[41 + 12 : 41 + 16, 300] - GOLD).max() <= 2


def test_busy_edge_stretches_the_bleed_width() -> None:
    rng = np.random.default_rng(9)
    src = Image.fromarray(rng.integers(0, 256, (1024, 768, 3), dtype=np.uint8))
    out, info = bleed.extend(src, 41, 41)
    assert info["bands"]["used"] == {"top": 41, "bottom": 41, "left": 41, "right": 41}
    a, b = np.asarray(out), np.asarray(src)
    assert np.array_equal(a[82:-82, 82:-82], b[41:-41, 41:-41])


def test_band_measure_is_capped_at_twice_the_bleed() -> None:
    plain = Image.new("RGB", (768, 1024), NAVY)
    _out, info = bleed.extend(plain, 20, 20)
    assert info["bands"]["measured"] == {
        "top": 40,
        "bottom": 40,
        "left": 40,
        "right": 40,
    }


def test_apply_zero_cm_returns_the_same_image() -> None:
    src = _framed()
    out, info = bleed.apply(src, (30, 40), 0)
    assert out is src and info == {}
    out, info = bleed.apply(src, (30, 40), 4)
    assert (
        out.size == (850, 1106)
        and info["bleed_cm"] == 4
        and info["bleed_px"] == [41, 41]
    )


def test_config_and_doctor(home) -> None:
    assert bleed.cm(reopen(home)) == 0
    assert "不加出血" in doctor._size_bleed_check(reopen(home))["detail"]
    set_config(home, "temu.listed.sizes", {"enabled": True, "bleed_cm": 4})
    assert bleed.cm(reopen(home)) == 4
    line = doctor._size_bleed_check(reopen(home))
    assert line["ok"] and "四边各加 4 cm" in line["detail"]
    names = {c["check"] for c in doctor.run(reopen(home))["checks"]}
    assert "设计出血（temu.listed.sizes.bleed_cm）" in names
    for bad in ("四厘米", -1, 12):
        set_config(home, "temu.listed.sizes", {"enabled": True, "bleed_cm": bad})
        with pytest.raises(StageError, match="bleed_cm"):
            bleed.cm(reopen(home))
        assert not doctor._size_bleed_check(reopen(home))["ok"]
