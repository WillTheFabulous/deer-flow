"""动态 / 换画法 / 配色 / 布局四类加重、主题季节保底（2026-11-05）：配额分七类（plan.*_quota），配色组和换画法组一样
每个槽位各分一种不重复的（配色基调清单；plan.palette 开着时整体配色也进单字段大改）；plan.focus_weights 让几类在随机
挑选里机会更大、个数不变；doctor 按档位核对合并后的数量与配额。"""

from __future__ import annotations

import random
from collections import Counter

from conftest import domains, p05_task, reopen, set_config
from podflow import doctor, fields, subjects
from podflow.stages import plan as planmod
from podflow.util import loads
from test_subject_pairs import UNIT_VARIABLE, _family, _home, _info, _unit

# 单只高地牛 + 一组星星；另判定主题、叙事、构图类型、视觉中心与两个动态字段能变
THEME_EXTRA = ("D05", "D06", "D27", "D28", "D18", "D10")


def _theme_home(home, fake, extra=THEME_EXTRA):
    _home(home, fake)
    variable = (*UNIT_VARIABLE, *extra)
    fake.p02_variable = set(variable)
    fake.p04_domains = domains(variable)
    set_config(home, "plan.small_count", 0)
    return reopen(home)


def _theme_tasks(texts: dict[str, list[str]] | None = None):
    """P05：绘制技法写「整幅换成<technique_to>」，整体配色写「整套配色换成<palette_to>」（给了 texts 就按字段顺序用），
    其余处写短名 + 槽位号。"""
    queues = {k: list(v) for k, v in (texts or {}).items()}

    def tasks(group: dict) -> list[dict]:
        out = []
        for slot in group["slots"]:
            changes = []
            for f in slot["fields"]:
                fid = f["field_id"]
                if queues.get(fid):
                    to = queues[fid].pop(0)
                elif fid == "D41" and f.get("technique_to"):
                    to = f"整幅换成{f['technique_to']}"
                elif fid == "D37" and f.get("palette_to"):
                    to = f"整套配色换成{f['palette_to']}"
                else:
                    to = f"{f['label']}{slot['slot_id']}"
                changes.append(
                    (fid, to, f["unit_id"]) if f.get("unit_id") else (fid, to)
                )
            out.append(
                p05_task(slot["slot_id"], changes, title=f"方向{slot['slot_id']}")
            )
        return out

    return tasks


def test_quota_kinds_follow_dimensions() -> None:
    """七类按字段认：主题季节 = 02 主题叙事，布局 = 08 整体构图 + 09 排列重复，配色 = 10 配色结构，加 / 删按 op。"""
    kinds = {
        fid: planmod.quota_kind(_info(fid))
        for fid in (
            "D05",
            "D07",
            "D27",
            "D30",
            "D33",
            "D34",
            "D37",
            "D59",
            "D41",
            "D10",
            "D18",
            "D61",
            "D62",
            "D63",
            "D09",
            "D17",
        )
    }
    assert kinds == {
        "D05": "story",
        "D07": "story",
        "D27": "layout",
        "D30": "layout",
        "D33": "layout",
        "D34": "layout",
        "D37": "color",
        "D59": "color",
        "D41": "technique",
        "D10": "dynamic",
        "D18": "dynamic",
        "D61": "add",
        "D62": "add",
        "D63": "remove",
        "D09": None,
        "D17": None,
    }
    labels = {*planmod.QUOTA_KINDS, planmod.QUOTA_REST}
    assert set(planmod.QUOTA_LABELS) == labels == set(planmod.COMBO_QUOTA_LABELS)
    # 删元素只落进自己的组：别的组都排除它；没配它的配额时其余组也排除它
    remove, rest = planmod.quota_split(
        10, {"remove": 0.2}, lambda limits, name, target: 10, restricted=("remove",)
    )
    assert remove["limits"] == {"must": planmod.QUOTA_TESTS["remove"]}
    assert rest["limits"]["forbid"](_info("D63")) and not rest["limits"]["forbid"](
        _info("D37")
    )
    (only,) = planmod.quota_split(
        10, {}, lambda limits, name, target: 10, restricted=("remove",)
    )
    assert only["limits"]["forbid"](_info("D63"))


def test_single_big_quota_by_kind_and_palette_roster(home, fake, seed_image) -> None:
    """单字段大改按五类配额各 2 个（主题季节也保底）；整体配色进单字段大改，两个配色方向各分一种不重复的基调，P05 拿到
    palette_to / palette_spare 与配色大改法；批次与方向记下分到的基调，下一轮避开做过的。plan.palette 关着时配色不进大改。"""
    _theme_home(home, fake)
    set_config(home, "plan.big_count", 10)
    set_config(home, "plan.big_single_count", 10)
    set_config(home, "plan.big_single_repeat", 2)
    quota = {k: 0.2 for k in ("dynamic", "technique", "color", "layout", "story")}
    set_config(home, "plan.big_single_quota", quota)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    off = planmod.preview_slots(ctx, family_id)
    assert off["counts"]["big_quota"]["color"] == 0 and not off["palettes"]
    set_config(home, "plan.palette.enabled", True)
    ctx = reopen(home)
    preview = planmod.preview_slots(ctx, family_id)
    assert preview["counts"]["big"] == 10
    assert preview["counts"]["big_quota"] == {
        "dynamic": 2,
        "technique": 2,
        "color": 2,
        "layout": 2,
        "story": 2,
        "rest": 0,
    }
    assert (
        preview["big_quota"]
        == "动态 2 · 换画法 2 · 配色 2 · 布局 2 · 主题季节 2 · 其余 0"
    )
    big = [s for s in preview["slots"] if s["kind"] == "单字段大改"]
    assert Counter(s["quota"] for s in big) == {k: 2 for k in quota}
    planned = list(preview["palettes"].values())
    assert len(planned) == 2 == len(set(planned))

    fake.p05_tasks = _theme_tasks()
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"big": 10}
    slots = [s for g in fake.p05_groups if g["kind"] == "big" for s in g["slots"]]
    colors = [f for s in slots for f in s["fields"] if f["field_id"] == "D37"]
    assigned = set(plan["palette"]["assigned"].values())
    assert len(colors) == 2 and {f["palette_to"] for f in colors} == assigned
    assert all(
        f["palette_spare"] and not set(f["palette_spare"]) & assigned for f in colors
    )
    assert all("色彩基调" in f["big_change"] for f in colors)
    stories = [
        f
        for s in slots
        for f in s["fields"]
        if fields.dimension(f["field_id"]) == "02 主题叙事"
    ]
    assert len(stories) == 2
    assert not plan["palette"]["off_roster"]
    stored = {
        loads(r["plan_json"]).get("palette")
        for r in ctx.db.q("SELECT plan_json FROM variants")
    } - {None}
    assert stored == assigned
    batch = loads(
        ctx.db.q1(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )["plan_json"]
    )
    assert batch["palette"]["assigned"] == plan["palette"]["assigned"]
    again = planmod.preview_slots(ctx, family_id)
    assert again["palettes"] and not set(again["palettes"].values()) & stored


def test_same_palette_twice_is_dropped(home, fake, seed_image) -> None:
    """两个配色大改写成同一种基调（说法不同）：后出来的丢掉（duplicate_palette）。"""
    _theme_home(home, fake)
    set_config(home, "plan.palette.enabled", True)
    set_config(home, "plan.big_count", 2)
    set_config(home, "plan.big_single_count", 2)
    set_config(home, "plan.big_single_quota", {"color": 1.0})
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = _theme_tasks(
        {"D37": ["整套换成深色夜景：深蓝底、亮黄主体", "深色夜景配色，墨绿底"]}
    )
    plan = planmod.plan_batch(ctx, family_id)
    reasons = [d["reason"] for d in plan["dropped"]]
    assert reasons.count("duplicate_palette") == 1 and plan["counts"] == {"big": 1}
    (kept,) = [
        loads(r["plan_json"]) for r in ctx.db.q("SELECT plan_json FROM variants")
    ]
    assert kept["palette"].startswith("深色夜景")


def test_palette_roster_avoids_reference_and_history() -> None:
    """配色基调清单：不分原图同基调的；没做过的先分、做过的排后面；大改先分，小变化排在后面；同一个种子能复现。"""
    tones = fields.palette_families()
    pastel = next(t for t in tones if t.startswith("粉彩"))
    night = next(t for t in tones if t.startswith("深色夜景"))
    profile = {"palette": {"background": "柔和粉彩底", "subjects": "浅黄、浅灰"}}
    records = [
        {
            "kind": "big",
            "task_type": "big",
            "changed_fields": [{"field_id": "D37", "to": "整套换成深色夜景"}],
            "brief": [{"field_id": "D37", "to": "深色夜景"}],
        }
    ]
    assert planmod.palettes_done(records) == {night: 1}

    def slot(sid: str, kind: str = "big") -> dict:
        return {
            "slot_id": sid,
            "kind": kind,
            "field_ids": ["D37"],
            "fields": [_info("D37")],
        }

    slots = [slot(f"B{i}") for i in range(1, 4)]
    info = planmod.assign_palettes(slots, records, profile, "F01:B001:palette")
    picked = list(info["assigned"].values())
    assert len(set(picked)) == 3 and info["reference"] == [pastel]
    assert pastel not in picked and night not in picked
    assert all(
        s["palette"]["palette_to"] == info["assigned"][s["slot_id"]] for s in slots
    )
    assert len(info["spare"]) == planmod.PALETTE_SPARE and not set(info["spare"]) & set(
        picked
    )
    again = planmod.assign_palettes(
        [slot(f"B{i}") for i in range(1, 4)], records, profile, "F01:B001:palette"
    )
    assert again["assigned"] == info["assigned"]
    mixed = [slot("S1", "small"), slot("T1", "combo"), slot("B1")]
    order = list(planmod.assign_palettes(mixed, [], profile, "x")["assigned"])
    assert order == ["B1", "T1", "S1"]
    # 做过的排在最后：16 种去掉原图同基调的剩 15 种，没做过的 14 种分完了才轮到它
    crowd = [slot(f"B{i}") for i in range(1, 16)]
    info = planmod.assign_palettes(crowd, records, profile, "F01:B002:palette")
    assert night not in [info["assigned"][f"B{i}"] for i in range(1, 15)]
    assert info["assigned"]["B15"] == night
    assert (
        planmod.assign_palettes(
            [{**slot("B1"), "fields": [_info("D41")]}], [], profile, "x"
        )
        == {}
    )


def test_focus_weights_shift_picks_not_counts(home, fake, seed_image) -> None:
    """配色、布局权重 ×4：单字段大改里它们被挑中的比例明显变高，个数和配额分组不变；写错报配置错。"""
    _theme_home(home, fake)
    set_config(home, "plan.palette.enabled", True)
    # 一轮挑 3 个（大字段 9 个里配色、布局 3 个）：比例上限不卡住比较
    set_config(home, "plan.big_count", 3)
    set_config(home, "plan.big_single_count", 3)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)

    def share(ctx) -> tuple[float, dict]:
        fam = planmod.planning_family(ctx, family_id)
        n = hit = 0
        counts: dict = {}
        for seed in range(40):
            out = planmod.plan_slots(ctx, fam, rng=random.Random(seed))
            counts = out["counts"]
            for s in out["slots"]:
                n += 1
                hit += planmod.quota_kind(s["fields"][0]) in ("color", "layout")
        return hit / n, counts

    base, base_counts = share(ctx)
    set_config(home, "plan.focus_weights", {"color": 4, "layout": 4})
    boosted, boosted_counts = share(reopen(home))
    assert boosted_counts == base_counts and boosted > base + 0.15
    for bad in ({"motion": 2}, {"color": 0}, {"color": 20}, {"color": "多"}, "high"):
        set_config(home, "plan.focus_weights", bad)
        try:
            planmod.focus_weights(reopen(home))
        except planmod.ConfigError as exc:
            assert "plan.focus_weights" in str(exc)
        else:
            raise AssertionError(bad)


def test_focus_weights_favour_pairs_too() -> None:
    """按单元挑的组合也乘权重：配色 ×10 时换主体之外的那一处多半落在整体配色上。"""
    units = [
        _unit("U01", "高地牛", "character", ["E01"], "large"),
        _unit("U02", "星星", "decoration", ["E02", "E03"], "medium"),
    ]
    pool = subjects.pair_pool(
        units, [_info(f) for f in ("D09", "D17", "D20", "D11", "D37")]
    )

    def color_share(boost) -> float:
        hits = total = 0
        for seed in range(60):
            for s in subjects.pick_pair_sets(
                pool,
                2,
                1,
                random.Random(seed),
                must=lambda p: p["field_id"] == "D09",
                boost=boost,
            ):
                total += 1
                hits += any(p["field_id"] == "D37" for p in s)
        return hits / total

    weights = {"color": 10.0}
    assert (
        color_share(lambda p: weights.get(planmod.quota_kind(p) or "", 1.0))
        > color_share(None) + 0.2
    )


def test_doctor_reports_levels_and_checks_merged_quotas(home) -> None:
    """doctor 写出各档数量、增删元素与配色清单的开关、权重；各档合并后配额超过 1、小变化分组合计超过 1 都报错。"""
    set_config(home, "plan.richness.enabled", True)
    set_config(home, "plan.elements.enabled", True)
    set_config(home, "plan.palette.enabled", True)
    set_config(home, "plan.focus_weights", {"dynamic": 2, "color": 2})
    set_config(
        home,
        "plan.by_richness",
        {"sparse": {"small_count": 8, "big_count": 33, "big_single_count": 18}},
    )
    check = doctor._richness_checks(reopen(home))[0]
    assert check["ok"], check
    assert "主体少：小变化 8 · 大变化 33（单字段大改 18）" in check["detail"]
    assert "动态 ×2、配色 ×2" in check["detail"]
    assert "增删元素开着" in check["detail"] and "配色基调清单" in check["detail"]
    set_config(home, "plan.focus_weights", {})
    set_config(
        home,
        "plan.by_richness",
        {"sparse": {"combo_quota": {"dynamic": 0.8, "add": 0.5}}},
    )
    check = doctor._richness_checks(reopen(home))[0]
    assert check["ok"] is False and "plan.combo_quota" in check["detail"]
    set_config(home, "plan.by_richness", {})
    set_config(home, "plan.small_swap_ratio", 0.8)
    set_config(home, "plan.small_quota", {"add": 0.3})
    check = doctor._richness_checks(reopen(home))[0]
    assert check["ok"] is False and "合计不能超过 1" in check["detail"]
