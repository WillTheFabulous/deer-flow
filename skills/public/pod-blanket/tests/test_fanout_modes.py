"""fanout 条目按出图方式分模型（2026-11-20）：图生图走 gpt-image-2.5-sunburst-c，文生图留在 sunburst。

fanout 条目写了 modes 就只出那几种；用到的每种出图方式都要有模型；没发过请求的旧槽位开工时换成新模型。
"""

from __future__ import annotations

import pytest

from conftest import reopen, set_config
from podflow import doctor, ui
from podflow.config import ConfigError
from podflow.stages.common import fanout_models, fanout_slots
from podflow.worker import Worker
from test_pattern_extract import EXTRACT_PREFIX
from test_pipeline import bootstrap

SUNBURST = "gpt-image-2.5-sunburst"
SUNBURST_C = "gpt-image-2.5-sunburst-c"
SPLIT = [
    {"model": SUNBURST, "n": 1, "enabled": True, "modes": ["t2i"]},
    {"model": SUNBURST_C, "n": 1, "enabled": True, "modes": ["i2i"]},
]


def _split(home, *, edit: bool = False):
    set_config(home, "image_generation.fanout", SPLIT)
    set_config(home, "image_generation.modes", ["t2i", "i2i"])
    set_config(home, "image_generation.i2i_edit", edit)
    # 测试配置开着预算，新模型要有单价才放行（线上 budget.enforce 关着，单价写 null）
    set_config(home, f"prices/image/{SUNBURST_C}", {"per_image": 0.5})
    return reopen(home)


def _check(ctx, prefix: str) -> dict:
    return next(c for c in doctor.run(ctx)["checks"] if c["check"].startswith(prefix))


def test_item_modes_pick_a_model_per_mode(home) -> None:
    ctx = _split(home)
    assert fanout_slots(ctx) == [
        (f"{SUNBURST}#1", SUNBURST, "t2i"),
        (f"{SUNBURST_C}#1@i2i", SUNBURST_C, "i2i"),
    ]
    assert fanout_slots(ctx, ["t2i"]) == [(f"{SUNBURST}#1", SUNBURST, "t2i")]
    assert fanout_slots(ctx, ["i2i"]) == [(f"{SUNBURST_C}#1@i2i", SUNBURST_C, "i2i")]
    # 只出图生图的模型也算启用的模型（选底图排序、拆解时告诉模型谁在出图都要看到它）
    assert fanout_models(ctx) == [SUNBURST, SUNBURST_C]
    # 线上每个方向只出抽中的一种（plan.mode_ratio 2:1）；小变化只做图生图，只有 sunburst-c 出
    set_config(home, "plan.mode_ratio", {"i2i": 2, "t2i": 1})
    ctx = reopen(home)
    assert ui._slots_text(ctx) == "1 张图（2 个模型 · 文生图或图生图）"
    assert ui._slots_text(ctx, "small") == "1 张图（1 个模型 × 图生图）"
    # i2i_edit 只给出图生图的那个模型加 -edit
    ctx = _split(home, edit=True)
    assert [s for s, _, _ in fanout_slots(ctx, ["i2i"])] == [
        f"{SUNBURST_C}#1@i2i",
        f"{SUNBURST_C}-edit#1@i2i",
    ]


def test_items_without_modes_keep_both(home) -> None:
    set_config(
        home,
        "image_generation.fanout",
        [{"model": SUNBURST, "n": 1, "enabled": True}],
    )
    set_config(home, "image_generation.modes", ["t2i", "i2i"])
    set_config(home, "image_generation.i2i_edit", False)
    ctx = reopen(home)
    assert fanout_slots(ctx) == [
        (f"{SUNBURST}#1", SUNBURST, "t2i"),
        (f"{SUNBURST}#1@i2i", SUNBURST, "i2i"),
    ]
    assert fanout_models(ctx) == [SUNBURST]


@pytest.mark.parametrize("modes", [["x2i"], []])
def test_bad_item_modes_are_rejected(home, modes) -> None:
    set_config(
        home,
        "image_generation.fanout",
        [{"model": SUNBURST_C, "n": 1, "enabled": True, "modes": modes}],
    )
    ctx = reopen(home)
    with pytest.raises(ConfigError, match="modes"):
        fanout_slots(ctx)
    with pytest.raises(ConfigError, match="modes"):
        fanout_models(ctx)
    check = _check(ctx, "生图 fanout")
    assert check["ok"] is False and SUNBURST_C in check["detail"]


def test_doctor_flags_a_mode_without_a_model(home) -> None:
    ctx = _split(home)
    check = _check(ctx, "每种出图方式都有生图模型")
    assert check["ok"] is True
    assert (
        f"文生图：{SUNBURST}" in check["detail"]
        and f"图生图：{SUNBURST_C}" in check["detail"]
    )
    set_config(home, "image_generation.fanout", SPLIT[:1])
    check = _check(reopen(home), "每种出图方式都有生图模型")
    assert check["ok"] is False and check["detail"] == "缺 图生图"


def test_i2i_and_pattern_extract_go_to_sunburst_c(home, fake, seed_image) -> None:
    ctx = _split(home)
    set_config(home, "pattern_extract.enabled", True)
    set_config(home, "pattern_extract.models", [SUNBURST_C])
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    payloads = fake.image_payloads()
    extract = [p for p in payloads if p["prompt"].startswith(EXTRACT_PREFIX)]
    i2i = [
        p
        for p in payloads
        if p["vendor_params"].get("images")
        and not p["prompt"].startswith(EXTRACT_PREFIX)
    ]
    t2i = [p for p in payloads if not p["vendor_params"].get("images")]
    assert [p["model"] for p in extract] == [SUNBURST_C]
    assert i2i and {p["model"] for p in i2i} == {SUNBURST_C}
    assert t2i and {p["model"] for p in t2i} == {SUNBURST}
    # 文生图照旧带 format，图生图不带（编辑接口不认）
    assert all(p["vendor_params"].get("format") == "png" for p in t2i)
    assert all("format" not in p["vendor_params"] for p in i2i)
    assets = {
        (r["slot_id"], r["model"])
        for r in ctx.db.q("SELECT slot_id, model FROM assets")
    }
    assert assets <= {(f"{SUNBURST}#1", SUNBURST), (f"{SUNBURST_C}#1@i2i", SUNBURST_C)}
    assert {m for _, m in assets} == {SUNBURST, SUNBURST_C}
    pattern = ctx.db.q1("SELECT model FROM seed_patterns WHERE seed_id = 'S01'")
    assert pattern["model"] == SUNBURST_C


def test_planned_i2i_slots_switch_to_the_new_model_at_s06(
    home, fake, seed_image
) -> None:
    # 改配置之前策划好的任务：一个模型两种都出
    set_config(
        home,
        "image_generation.fanout",
        [{"model": SUNBURST, "n": 1, "enabled": True}],
    )
    set_config(home, "image_generation.modes", ["t2i", "i2i"])
    set_config(home, "image_generation.i2i_edit", False)
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    before = {r["slot_id"] for r in ctx.db.q("SELECT slot_id FROM job_slots")}
    assert f"{SUNBURST}#1@i2i" in before

    # 改成图生图走 c 线路再开工：没发过请求的图生图槽位换成 sunburst-c，文生图槽位不动
    ctx = _split(home)
    Worker(ctx, max_minutes=5).run()
    after = {r["slot_id"] for r in ctx.db.q("SELECT slot_id FROM job_slots")}
    assert f"{SUNBURST}#1@i2i" not in after
    assert f"{SUNBURST_C}#1@i2i" in after
    assert f"{SUNBURST}#1" in after
    i2i_models = {
        p["model"] for p in fake.image_payloads() if p["vendor_params"].get("images")
    }
    assert i2i_models == {SUNBURST_C}
