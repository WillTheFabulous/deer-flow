"""元素增删与画面丰富度（2026-11-05，字段字典 0.6）：D61 加元素 / D62 加背景（挂整幅）、D63 删元素（把装饰群或
道具整个去掉）要 plan.elements 开着才进字段池，并按画面丰富度开（加：主体少与适中；删：丰富）；丰富度按画面描述里
中 / 大档、非文字的可变单元个数分档（plan.richness）；删元素一个槽位最多一处、不和重叠的单元同槽，只出现在它的配额组里；
数量与配额按档位覆盖（plan.by_richness）；主体少的图二次大变化另收加了元素的小变化当底图。"""

from __future__ import annotations

import random

import pytest
from conftest import confirm_all, domains, reopen, set_config
from podflow import doctor, fields, subjects
from podflow.stages import plan as planmod
from podflow.util import loads
from podflow.worker import Worker
from test_derived_big import SUNBURST, spawned  # noqa: F401
from test_known_characters import COW_KING, HERD
from test_small_swap import _swap_tasks
from test_subject_pairs import UNIT_VARIABLE, _family, _home, _info, _unit

ELEMENTS = ("D61", "D62", "D63")
COW = _unit("U01", "高地牛", "character", ["E01"], "large")
STARS = _unit("U02", "星星", "decoration", ["E02", "E03"], "medium")


def _elements_home(home, fake, *, extra=ELEMENTS, objects=None):
    """单只高地牛 + 一组星星（可见单元 2 个，缺省阈值下是主体少）；拆解判定增删元素三个字段都能变。"""
    _home(home, fake, **({"objects": objects} if objects else {}))
    variable = (*UNIT_VARIABLE, *extra)
    fake.p02_variable = set(variable)
    fake.p04_domains = domains(variable)
    set_config(home, "plan.elements.enabled", True)
    set_config(home, "plan.richness.enabled", True)
    return reopen(home)


def _rich(home) -> None:
    """把阈值压低：两个可见单元就算画面丰富。"""
    set_config(home, "plan.richness.sparse_max", 0)
    set_config(home, "plan.richness.rich_min", 2)


def _pools(ctx, family_id):
    inputs = planmod.unit_pools(ctx, planmod.planning_family(ctx, family_id))
    return {k: {i["field_id"] for i in v} for k, v in inputs["pools"].items()}, inputs


def test_dictionary_06_element_fields() -> None:
    """字典 0.6：增删元素三个字段在新维度，加的挂整幅、删的挂装饰群与道具；动态字段只认显式标记；配色基调 16 种。"""
    assert fields.schema_version() == "0.6"
    assert {fields.dimension(f) for f in ELEMENTS} == {"15 元素增删"}
    assert [fields.op(f) for f in ELEMENTS] == ["add", "add", "remove"]
    assert [fields.label(f) for f in ELEMENTS] == ["加元素", "加背景", "删元素"]
    assert fields.scope("D61") == fields.scope("D62") == "canvas"
    assert fields.scope("D63") == "unit" and fields.applies_to("D63") == [
        "decoration",
        "prop",
    ]
    assert (
        fields.slot_kinds("D61")
        == fields.slot_kinds("D62")
        == ["small", "big", "combo"]
    )
    assert fields.slot_kinds("D63") == ["small", "combo"]
    assert fields.richness_levels("D61") == ("sparse", "normal")
    assert fields.richness_levels("D63") == ("rich",)
    assert fields.richness_levels("D09") == fields.RICHNESS_LEVELS
    assert all(fields.since(f) == "0.6" and fields.small_change(f) for f in ELEMENTS)
    assert fields.big_change("D61") and fields.big_change("D62")
    assert not fields.big_change("D63") and fields.op("D09") is None
    # 动态字段只认显式标记：整体配色、加元素进了单字段大改也不算动态
    assert [f for f in fields.variation_field_ids() if fields.is_dynamic(f)] == [
        "D10",
        "D18",
        "D19",
        "D23",
        "D25",
    ]
    assert not fields.is_dynamic("D37") and not fields.is_dynamic("D61")
    tones = fields.palette_families()
    assert len(tones) == 16 == len(set(tones)) and all("（" in t for t in tones)


def test_richness_counts_visible_units(home) -> None:
    """丰富度数中 / 大档、非文字的单元（组和成员都算）；开关关着、按字段策划都算适中；阈值写错报配置错。"""
    small = _unit("U03", "角落小花", "decoration", ["E04"], "small")
    title = _unit("U04", "标题", "text", ["E05"], "large")
    units = [COW, STARS, small, title]
    ctx = reopen(home)
    assert subjects.richness(ctx, units) == {
        "level": "normal",
        "count": None,
        "label": "适中",
    }
    set_config(home, "plan.richness.enabled", True)
    ctx = reopen(home)
    assert subjects.visible_units(units) == 2
    assert subjects.richness(ctx, units) == {
        "level": "sparse",
        "count": 2,
        "label": "主体少",
    }
    assert subjects.richness(ctx, None)["level"] == "normal"
    many = [COW] + [
        _unit(f"U{i:02d}", f"装饰{i}", "decoration", [f"E{i:02d}"], "medium")
        for i in range(2, 16)
    ]
    assert subjects.richness(ctx, many) == {
        "level": "rich",
        "count": 15,
        "label": "画面丰富",
    }
    assert subjects.richness(ctx, many[:4])["level"] == "normal"
    set_config(home, "plan.richness.sparse_max", 5)
    set_config(home, "plan.richness.rich_min", 5)
    with pytest.raises(subjects.ConfigError, match="sparse_max"):
        subjects.richness_thresholds(reopen(home))
    check = doctor._richness_checks(reopen(home))[0]
    assert check["ok"] is False and "sparse_max" in check["detail"]


def test_element_fields_follow_switch_and_richness(home, fake, seed_image) -> None:
    """主体少的图：加元素 / 加背景三类槽位都进（挂整幅），删元素不进；丰富的图反过来，删元素挂在星星这组装饰上；
    plan.elements 关着时三个都不进。"""
    ctx = _elements_home(home, fake)
    family_id = _family(ctx, seed_image)
    pools, inputs = _pools(ctx, family_id)
    assert inputs["richness"] == {"level": "sparse", "count": 2, "label": "主体少"}
    for kind in ("small", "big", "combo"):
        assert {"D61", "D62"} <= pools[kind], kind
    assert "D63" not in pools["small"] | pools["combo"]
    assert {"canvas:D61", "canvas:D62"} <= {
        p["pair_id"] for p in inputs["pairs"]["small"]
    }
    _rich(home)
    ctx = reopen(home)
    pools, inputs = _pools(ctx, family_id)
    assert inputs["richness"]["level"] == "rich"
    assert "D63" in pools["small"] and "D63" in pools["combo"]
    assert not {"D61", "D62"} & (pools["small"] | pools["big"] | pools["combo"])
    removes = {p["pair_id"] for p in inputs["pairs"]["small"] if p["field_id"] == "D63"}
    assert removes == {"U02:D63"}
    set_config(home, "plan.elements.enabled", False)
    pools, _ = _pools(reopen(home), family_id)
    assert not set(ELEMENTS) & set().union(*pools.values())


def test_element_fields_judged_not_variable_stay_out(home, fake, seed_image) -> None:
    """拆解判定增删元素不能变（没有留白、背景已经是完整场景）：不像以前的构图字段那样放进三处组合。"""
    ctx = _elements_home(home, fake, extra=())
    set_config(home, "plan.combo_layout_fields", True)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    pools, _ = _pools(ctx, family_id)
    assert not set(ELEMENTS) & set().union(*pools.values())


def test_remove_slot_rules() -> None:
    """删元素只挂装饰群与道具；删掉的单元整个没了：它和组、成员上都不能再有别的改动；一个槽位最多删一处。"""
    group = _unit("U03", "全部装饰", "decoration", ["E02", "E03", "E04"], "large")
    member = _unit("U04", "星星", "decoration", ["E02"], "medium", "U03")
    gifts = _unit("U05", "礼盒", "prop", ["E05"], "medium")
    pool = subjects.pair_pool(
        [COW, group, member, gifts],
        [_info(f) for f in ("D09", "D11", "D59", "D37", "D63")],
    )
    by = {p["pair_id"]: p for p in pool}

    def ok(*ids: str) -> bool:
        return subjects.slot_ok([by[i] for i in ids])

    assert {"U03:D63", "U04:D63", "U05:D63"} <= set(by) and "U01:D63" not in by
    assert ok("U05:D63", "U01:D09")
    assert ok("U05:D63", "canvas:D37")
    assert ok("U05:D63", "U04:D11", "U01:D09")
    assert not ok("U03:D63", "U04:D11")
    assert not ok("U04:D63", "U03:D59")
    assert not ok("U05:D63", "U05:D59")
    assert not ok("U05:D63", "U04:D63")


def test_remove_only_in_its_quota_group(home, fake, seed_image) -> None:
    """丰富的图池里有删元素：不配删元素的配额时一个都不出；配了只出在它的组里（小变化 6 个里 2 个、三处组合 4 个里 1 个）。"""
    _elements_home(home, fake)
    _rich(home)
    set_config(home, "plan.small_count", 6)
    set_config(home, "plan.big_count", 4)
    set_config(home, "plan.big_single_count", 0)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)

    def removes(out: dict, kind: str) -> list[dict]:
        return [
            s for s in out["slots"] if s["kind"] == kind and "D63" in s["field_ids"]
        ]

    fam = planmod.planning_family(ctx, family_id)
    for seed in range(5):
        out = planmod.plan_slots(ctx, fam, rng=random.Random(seed))
        assert out["counts"]["small"] == 6 and out["counts"]["combo"] == 4
        assert not removes(out, "small") and not removes(out, "combo")
    set_config(home, "plan.small_quota", {"remove": 0.34})
    set_config(home, "plan.combo_quota", {"remove": 0.25})
    ctx = reopen(home)
    fam = planmod.planning_family(ctx, family_id)
    for seed in range(5):
        out = planmod.plan_slots(ctx, fam, rng=random.Random(seed))
        assert out["counts"]["small_quota"] == {"remove": 2, "rest": 4}
        small = removes(out, "small")
        assert len(small) == 2 and {s.get("quota") for s in small} == {"remove"}
        (combo,) = removes(out, "combo")
        assert combo["quota"] == "remove"
        assert all(
            sum(fields.is_remove(f) for f in s["field_ids"]) <= 1 for s in out["slots"]
        )
    preview = planmod.preview_slots(ctx, family_id)
    assert preview["small_quota"] == "删元素 2 · 其余 4"
    assert preview["element_fields"] == ["删元素"]


def test_counts_follow_the_richness_level(home, fake, seed_image) -> None:
    """主体少的图按 plan.by_richness.sparse 出数量（按钮、预览同口径，前面写档位）；分档关着照 plan.*；档位名写错报错。"""
    _elements_home(home, fake)
    set_config(home, "plan.small_count", 4)
    set_config(home, "plan.big_count", 2)
    set_config(home, "plan.big_single_count", 1)
    set_config(
        home,
        "plan.by_richness",
        {"sparse": {"small_count": 2, "big_count": 4, "big_single_count": 2}},
    )
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    preview = planmod.preview_slots(ctx, family_id)
    assert preview["richness"]["level"] == "sparse"
    counts = preview["counts"]
    assert (counts["small"], counts["big"], counts["combo"]) == (2, 2, 2)
    assert counts["richness"] == "sparse"
    assert preview["counts_text"].startswith("主体少 · 小变化 2")
    swap_counts = {**counts, "small_swap": 1}
    assert planmod.counts_text(swap_counts).startswith("主体少 · 小变化 2（换主体 1）")
    assert planmod.slot_counts(ctx, family_id)["small"] == 2
    set_config(home, "plan.richness.enabled", False)
    ctx = reopen(home)
    counts = planmod.preview_slots(ctx, family_id)["counts"]
    assert (counts["small"], counts["big"], counts["combo"]) == (4, 1, 1)
    assert "richness" not in counts
    set_config(home, "plan.by_richness", {"tiny": {}})
    with pytest.raises(planmod.ConfigError, match="by_richness"):
        planmod.level_ctx(reopen(home), "sparse")


@pytest.mark.usefixtures("spawned")
def test_sparse_derived_takes_add_bases(home, fake, seed_image) -> None:
    """主体少的图：小变化分换主体 / 加元素两组；出完后二次大变化的底图换主体的和加了元素的都收，每个底图按
    by_richness 的 per_parent 当两次；加元素底图的二次方向简述最前面是底图加了什么。"""
    _elements_home(home, fake)
    set_config(home, "plan.small_swap_ratio", 0.5)
    set_config(home, "plan.small_count", 4)
    set_config(home, "plan.small_quota", {"add": 0.5})
    set_config(home, "plan.big_count", 0)
    set_config(home, "plan.derived.enabled", True)
    set_config(home, "plan.derived.count", 2)
    set_config(
        home, "plan.by_richness", {"sparse": {"derived": {"count": 8, "per_parent": 2}}}
    )
    set_config(
        home, "image_generation.fanout", [{"model": SUNBURST, "n": 1, "enabled": True}]
    )
    set_config(home, "image_generation.i2i_edit", False)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: (
        _swap_tasks(group) if group["kind"] == "small" else None
    )
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 4}
    assert plan["richness"] == {"level": "sparse", "count": 2, "label": "主体少"}
    stored = loads(
        ctx.db.q1(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )["plan_json"]
    )
    assert stored["richness"]["level"] == "sparse"
    assert stored["slots"]["small_quota"] == {"add": 2, "rest": 0}
    variants = [
        loads(r["plan_json"]) for r in ctx.db.q("SELECT plan_json FROM variants")
    ]

    def has(v: dict, test) -> bool:
        return any(test(cf["field_id"]) for cf in v["changed_fields"])

    swaps = [v for v in variants if has(v, lambda f: f == "D09")]
    adds = [v for v in variants if has(v, fields.is_add) and v not in swaps]
    assert len(swaps) == 2 and len(adds) == 2
    # P05 拿到画面丰富度
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    assert group["richness"] == {
        "level": "sparse",
        "label": "主体少",
        "visible_units": 2,
    }
    confirm_all(ctx, plan)
    Worker(ctx, max_minutes=5).run()
    preview = planmod.preview_derived(ctx, plan["batch_id"])
    assert preview["richness"] == "sparse"
    bases = [s["base"] for s in preview["slots"]]
    assert set(bases) == {v["variant_id"] for v in swaps + adds}
    assert len(bases) == 8 and all(bases.count(b) == 2 for b in set(bases))
    fake.p05_tasks = None
    derived = planmod.plan_derived(ctx, plan["batch_id"])
    assert derived["richness"] == "sparse" and derived["counts"]["derived"] >= 2
    add_ids = {v["variant_id"] for v in adds}
    rows = ctx.db.q(
        "SELECT plan_json, parent_variant_id FROM variants WHERE batch_id = ?",
        (derived["batch_id"],),
    )
    on_adds = [loads(r["plan_json"]) for r in rows if r["parent_variant_id"] in add_ids]
    assert on_adds and all(
        v["brief"][0]["inherited"] and fields.is_add(v["brief"][0]["field_id"])
        for v in on_adds
    )
    # 不是主体少的图（适中）：加了元素的小变化不当底图
    assert planmod.derived_parents(ctx, plan["batch_id"], level="normal")
    assert {
        p["variant_id"]
        for p in planmod.derived_parents(ctx, plan["batch_id"], level="normal")
    } == {v["variant_id"] for v in swaps}


def test_known_characters_stay_forced_with_element_quota(
    home, fake, seed_image
) -> None:
    """既有角色单元照样每个槽位强制换掉：小变化另分了加元素组也一样，forced 不算在两处里。"""
    _elements_home(home, fake, objects=HERD)
    set_config(home, "plan.small_count", 4)
    set_config(home, "plan.small_quota", {"add": 0.5})
    set_config(home, "plan.big_count", 0)
    fake.p16_known = [dict(COW_KING)]
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fam = planmod.planning_family(ctx, family_id)
    out = planmod.plan_slots(ctx, fam, rng=random.Random(3))
    small = [s for s in out["slots"] if s["kind"] == "small"]
    assert len(small) == 4 and all(s["forced"] for s in small)
    assert sum(s.get("quota") == "add" for s in small) == 2
    assert all(len(s["field_ids"]) == 2 for s in small)
