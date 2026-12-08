"""裂变方向合理性（2026-11-19）：IMG38835（雪人搬到夏日海滩）、IMG37911（圣诞树配万圣节）、IMG39341（咖啡文字配可乐瓶）
三类不合理变化的治理——画面档案给单元与配色标主题绑定（theme_tie）；主题叙事槽位带 theme_bound，P05 每一项都在
theme_fit 里写 converted / compatible，没写全的退回重写一次、仍不全丢弃（theme_conflict）；出图前合理性复核（P18）
不过的方向退回重写一次、仍不过丢弃（coherence_rejected），复核调用失败放行；二次大变化的底图先过 P19，不过的不当底图
（按图缓存）；plan --dry-run 试策划不建批次。"""

from __future__ import annotations

import json
from collections import Counter

import pytest
from conftest import domains, input_block, p05_task, reopen, set_config
from jsonschema import Draft202012Validator
from podflow import cli, directions, doctor, fields, prompts, subjects
from podflow.config import ConfigError
from podflow.paths import SCHEMAS_DIR
from podflow.stages import plan as planmod
from podflow.stages import profile
from podflow.stages.common import variant_view
from podflow.util import loads
from test_derived_big import _derived_ctx, _small_round, spawned  # noqa: F401 — spawned 是夹具
from test_subject_pairs import COW, UNIT_VARIABLE, _family, _home
from test_variant_rules import _chat_messages, _text

pytestmark = pytest.mark.usefixtures("spawned")

THEME_VARIABLE = (*UNIT_VARIABLE, "D05")
# 圣诞树图：中央一株圣诞树（绑定圣诞 / 冬季）、一圈星星装饰（不绑定）
TREE_UNITS = [
    {
        "unit_id": "U01",
        "name": "分层圣诞树",
        "kind": "object",
        "category": "植物",
        "theme_tie": ["圣诞", "冬季", "圣诞"],
        "object_ids": ["E01"],
        "parent": None,
        "salience": "large",
        "not_applicable": [],
        "en": "the layered christmas tree",
    },
    {
        "unit_id": "U02",
        "name": "满屏星星",
        "kind": "decoration",
        "theme_tie": [],
        "object_ids": ["E02", "E03"],
        "parent": None,
        "salience": "medium",
        "not_applicable": [],
        "en": "all the little stars",
    },
]
XMAS_PALETTE = {
    "background": "高饱和正红",
    "subjects": "深绿与草绿",
    "accents": "浅米与黄橙",
    "relationships": "红绿对比",
    "theme_tie": ["圣诞"],
}


def _theme_ctx(home, fake, *, palette: bool = True, review: bool = False):
    """一张圣诞树图、一轮只出一个改主题（D05）的单字段大改。"""
    _home(home, fake, objects=COW)
    fake.p02_variable = set(THEME_VARIABLE)
    fake.p04_domains = domains(THEME_VARIABLE)
    fake.p13_units = TREE_UNITS
    if palette:
        fake.p13_extra = {"palette": dict(XMAS_PALETTE)}
    set_config(home, "plan.small_count", 0)
    set_config(home, "plan.big_count", 1)
    set_config(home, "plan.big_single_count", 1)
    set_config(home, "plan.big_single_quota", {"story": 1})
    if review:
        set_config(home, "plan.coherence_review", {"enabled": True})
    return reopen(home)


def _theme_task(
    slot: dict,
    fit: list | None,
    title: str = "万圣节庭院",
    to: str = "改成万圣节南瓜庭院",
) -> dict:
    task = p05_task(slot["slot_id"], [("D05", to, "canvas")], title=title)
    if fit is not None:
        task["theme_fit"] = fit
    return task


GOOD_FIT = [
    {
        "unit_id": "U01",
        "verdict": "converted",
        "to": "挂着南瓜灯的弯枝枯树，位置大小不变",
    },
    {"unit_id": "palette", "verdict": "converted", "to": "橙黑紫的万圣节配色"},
]


def _feedback(fake, stage: str = "P05") -> list[str]:
    """某阶段每次重答前程序回给模型的说明（最后一条 user 消息）。"""
    return [
        _text(messages[-1]["content"])
        for messages in _chat_messages(fake, stage)
        if len(messages) > 2
    ]


def test_theme_tags_normalize_and_flow_into_units() -> None:
    """theme_tie 规范化：只收非空字符串、去重保序、截 12 字、最多 4 个；null / 没写 / 不是列表都是空列表。"""
    assert profile.theme_tags(
        ["圣诞", " 圣诞 ", "", None, "冬季", "一个很长很长很长的节日名字啊"]
    ) == [
        "圣诞",
        "冬季",
        "一个很长很长很长的节日名",
    ]
    assert profile.theme_tags(["a", "b", "c", "d", "e"]) == ["a", "b", "c", "d"]
    assert profile.theme_tags(None) == [] and profile.theme_tags("圣诞") == []
    assert profile.palette_theme({"palette": {"theme_tie": ["圣诞"]}}) == ["圣诞"]
    assert (
        profile.palette_theme({"palette": "红绿"}) == []
        and profile.palette_theme(None) == []
    )
    # 单元带进组合与给 P05 的单元信息；没绑定的不写这个键（旧档案零足迹）
    unit = {
        **subjects.canvas_unit(),
        "unit_id": "U01",
        "name": "圣诞树",
        "kind": "object",
        "salience": "large",
        "object_ids": ["E01"],
        "key": "E01",
        "members": ["圣诞树"],
        "theme_tie": ["圣诞"],
    }
    pair = subjects._pair(unit, {"field_id": "D09"}, "large")
    assert pair["theme_tie"] == ["圣诞"] and subjects.unit_for_prompt(pair)[
        "theme_tie"
    ] == ["圣诞"]
    plain = subjects._pair({**unit, "theme_tie": []}, {"field_id": "D09"}, "large")
    assert "theme_tie" not in subjects.unit_for_prompt(plain)
    assert subjects.unit_overview([unit])[0]["theme_tie"] == ["圣诞"]
    assert "theme_tie" not in subjects.unit_overview([{**unit, "theme_tie": []}])[0]


def test_p13_schema_and_inventory_carry_theme_tie(home, fake, seed_image) -> None:
    """P13 的单元与配色可以写 theme_tie（schema 认 null）；清单里规范化，配色进画面档案；旧描述没有时为空、doctor 列出。"""
    from conftest import p13_result

    sample = {
        **p13_result({"objects": COW}),
        "change_units": [dict(u) for u in TREE_UNITS],
        "palette": dict(XMAS_PALETTE),
    }
    schema = json.loads(
        (SCHEMAS_DIR / "P13.result.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(sample)
    Draft202012Validator(schema).validate(
        {**sample, "palette": {**XMAS_PALETTE, "theme_tie": None}}
    )
    ctx = _theme_ctx(home, fake)
    family_id = _family(ctx, seed_image)
    fam = planmod.planning_family(ctx, family_id)
    units = {
        u["unit_id"]: u for u in subjects.inventory(ctx, fam["spec"]["analysis_id"])
    }
    assert (
        units["U01"]["theme_tie"] == ["圣诞", "冬季"]
        and units["U02"]["theme_tie"] == []
    )
    view = profile.reference_profile(ctx, fam["spec"]["analysis_id"])
    assert view["palette"]["theme_tie"] == ["圣诞"]
    assert subjects.missing_theme_tags(ctx) == []
    # 旧描述（没有 theme_tie）：清单为空、doctor 列出这张图
    fake.p13_units = [
        {k: v for k, v in u.items() if k != "theme_tie"} for u in TREE_UNITS
    ]
    fake.p13_extra = None
    profile.describe_seed(ctx, fam["seed_id"], force=True)
    assert all(
        u["theme_tie"] == []
        for u in subjects.inventory(ctx, fam["spec"]["analysis_id"])
    )
    assert subjects.missing_theme_tags(ctx) == [fam["seed_id"]]


def test_theme_slot_carries_theme_bound_and_rule(home, fake, seed_image) -> None:
    """改主题的槽位带 theme_bound（绑定的单元 + 配色）与 theme_rule；批次与预览记下；收下的方向 theme_fit 规范化并进 P06 的视图。"""
    ctx = _theme_ctx(home, fake)
    family_id = _family(ctx, seed_image)
    preview = planmod.preview_slots(ctx, family_id)
    assert preview["theme_bound"] == {"B1": ["分层圣诞树", "配色"]}
    fake.p05_tasks = lambda group: [
        _theme_task(
            s,
            GOOD_FIT
            + [{"unit_id": "U02", "verdict": "compatible", "reason": "星星不绑主题"}],
        )
        for s in group["slots"]
    ]
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"big": 1} and not plan["dropped"]
    group = next(g for g in fake.p05_groups if g["kind"] == "big")
    (slot,) = group["slots"]
    assert slot["theme_bound"] == {
        "units": [
            {
                "unit_id": "U01",
                "name": "分层圣诞树",
                "kind": "object",
                "theme_tie": ["圣诞", "冬季"],
                "category": "植物",
            }
        ],
        "palette": ["圣诞"],
    }
    assert group["theme_rule"] == planmod.THEME_RULE
    assert fake.stage_counts["P05"] == 1
    batch = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )
    )
    assert batch["theme_bound"] == {"B1": ["分层圣诞树", "配色"]}
    variant = plan["accepted"][0]["variant_id"]
    stored = loads(
        ctx.db.scalar("SELECT plan_json FROM variants WHERE variant_id = ?", (variant,))
    )
    # theme_bound 之外的条目去掉，补上单元名
    assert stored["theme_fit"] == [
        {
            "unit_id": "U01",
            "unit_name": "分层圣诞树",
            "verdict": "converted",
            "to": GOOD_FIT[0]["to"],
        },
        {
            "unit_id": "palette",
            "unit_name": "配色",
            "verdict": "converted",
            "to": GOOD_FIT[1]["to"],
        },
    ]
    assert variant_view(ctx, variant)["theme_fit"] == stored["theme_fit"]


def test_missing_theme_fit_is_sent_back_once_then_dropped(
    home, fake, seed_image
) -> None:
    """theme_fit 漏了配色、单元那条只写了 verdict：退回重写一次（说明里点名缺哪几项）；第二次仍不全丢弃 theme_conflict。"""
    ctx = _theme_ctx(home, fake)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [
        _theme_task(s, [{"unit_id": "U01", "verdict": "converted", "to": "  "}])
        for s in group["slots"]
    ]
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P05"] == 2
    (feedback,) = _feedback(fake)
    assert "theme_bound 里这些没在 theme_fit 里写清：分层圣诞树、配色" in feedback
    assert plan["accepted"] == [] and [d["reason"] for d in plan["dropped"]] == [
        "theme_conflict"
    ]
    batch = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )
    )
    assert (
        batch["coherence"]["theme_conflict"] == 1
        and "B1" in batch["coherence"]["flagged"]
    )
    assert batch["dropped"][0]["detail"].startswith(
        "theme_bound 里这些没在 theme_fit 里写清"
    )


def test_second_answer_with_full_theme_fit_is_kept(home, fake, seed_image) -> None:
    """第一次没写 theme_fit、退回后写全了：收下，不再退回第二次。"""
    ctx = _theme_ctx(home, fake, palette=False)
    family_id = _family(ctx, seed_image)
    calls = Counter()

    def tasks(group):
        calls["n"] += 1
        fit = (
            None
            if calls["n"] == 1
            else [
                {
                    "unit_id": "U01",
                    "verdict": "compatible",
                    "reason": "改成冬日庆典，圣诞树仍相符",
                }
            ]
        )
        return [_theme_task(s, fit, title="冬日庆典") for s in group["slots"]]

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P05"] == 2 and len(plan["accepted"]) == 1
    # 配色没绑定主题：theme_bound 不带 palette，也不要求写配色那条
    group = fake.p05_groups[0]
    assert "palette" not in group["slots"][0]["theme_bound"]


def test_non_theme_slots_have_no_theme_bound_and_drop_stray_theme_fit(
    home, fake, seed_image
) -> None:
    """不是主题叙事的槽位（换画法）不带 theme_bound，模型顺手写的 theme_fit 去掉；画面没有绑定主题的单元时主题槽位也不带。"""
    ctx = _theme_ctx(home, fake)
    set_config(home, "plan.big_single_quota", {"technique": 1})
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [
        {
            **p05_task(
                s["slot_id"], [("D41", "改成剪纸拼贴", "canvas")], title="剪纸拼贴"
            ),
            "theme_fit": GOOD_FIT,
        }
        for s in group["slots"]
    ]
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"big": 1}
    assert (
        "theme_bound" not in fake.p05_groups[0]["slots"][0]
        and "theme_rule" not in fake.p05_groups[0]
    )
    stored = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM variants WHERE variant_id = ?",
            (plan["accepted"][0]["variant_id"],),
        )
    )
    assert "theme_fit" not in stored
    # 主题槽位、但画面里没有绑定主题的单元和配色：不带 theme_bound，不要求 theme_fit
    units = [
        {**u, "theme_tie": []}
        for u in subjects.inventory(
            ctx, planmod.planning_family(ctx, family_id)["spec"]["analysis_id"]
        )
    ]
    slot = {"slot_id": "B1", "kind": "big", "fields": [{"field_id": "D05"}]}
    assert planmod.theme_bound_for(slot, units, []) is None
    assert planmod.theme_shortfall({"slot_id": "B1"}, slot) is None


def test_theme_bound_for_lists_groups_and_skips_base_swaps() -> None:
    """组和成员都绑定只列组；二次大变化去掉底图已经换掉主体的单元（成员相交的都算），底图改过整体配色不列配色。"""
    units = [
        {
            "unit_id": "U01",
            "name": "雪人与兔子",
            "kind": "character",
            "theme_tie": ["冬季"],
            "object_ids": ["E01", "E02"],
            "parent": None,
        },
        {
            "unit_id": "U02",
            "name": "提灯雪人",
            "kind": "character",
            "theme_tie": ["冬季"],
            "object_ids": ["E01"],
            "parent": "U01",
        },
        {
            "unit_id": "U03",
            "name": "垂耳兔",
            "kind": "character",
            "theme_tie": [],
            "object_ids": ["E02"],
            "parent": "U01",
        },
        {
            "unit_id": "U04",
            "name": "覆雪装饰树",
            "kind": "decoration",
            "theme_tie": ["圣诞"],
            "object_ids": ["E05"],
            "parent": None,
        },
    ]
    slot = {"slot_id": "B1", "kind": "big", "fields": [{"field_id": "D07"}]}
    bound = planmod.theme_bound_for(slot, units, ["冬季"])
    assert [u["unit_id"] for u in bound["units"]] == ["U01", "U04"] and bound[
        "palette"
    ] == ["冬季"]
    derived = {
        "slot_id": "D1",
        "kind": "derived",
        "fields": [{"field_id": "D07"}],
        "base": {"swapped_units": ["U02"], "recolored": True},
    }
    bound = planmod.theme_bound_for(derived, units, ["冬季"])
    assert [u["unit_id"] for u in bound["units"]] == ["U04"] and "palette" not in bound
    assert (
        planmod.theme_bound_for(
            {**derived, "fields": [{"field_id": "D41"}]}, units, ["冬季"]
        )
        is None
    )
    assert planmod.theme_bound_for({**slot, "kind": "combo"}, units, ["冬季"]) is None
    swapped, recolored = planmod._base_swaps(
        {
            "changed_fields": [
                {"field_id": "D09", "unit_id": "U02"},
                {"field_id": "D37", "unit_id": "canvas"},
                "x",
            ]
        }
    )
    assert swapped == ["U02"] and recolored is True


def test_group_check_sends_coverage_theme_and_review_back_once() -> None:
    """GroupCheck：覆盖不够、theme_fit 不全、复核不过合在一次退回；第二次照收，但复核结论仍按最后一次记下。"""
    cover = {
        "units": [{"unit_id": "U05", "unit_name": "云朵", "fields": {"D20": {}}}],
        "need": 1,
        "max_unchanged": 0,
    }
    group = {
        "key": "big:1",
        "slots": [
            {
                "slot_id": "B1",
                "kind": "big",
                "fields": [{"field_id": "D05"}],
                "theme_bound": {"units": [{"unit_id": "U01", "name": "圣诞树"}]},
            },
            {"slot_id": "T1", "kind": "combo", "fields": [], "coverage": cover},
        ],
    }
    answers = iter(
        [
            {"B1": {"verdict": "rewrite", "issues": ["圣诞树还在"], "fix": "换成枯树"}},
            {"B1": {"verdict": "drop", "issues": ["仍矛盾"], "fix": ""}},
        ]
    )
    check = planmod.group_check(group, review=lambda tasks: next(answers))
    errors = check(
        {"tasks": [{"slot_id": "B1"}, {"slot_id": "T1", "changed_fields": []}]}
    )
    assert (
        len(errors) == 3
        and any("theme_fit" in e for e in errors)
        and any("圣诞树还在；改法：换成枯树" in e for e in errors)
    )
    assert set(check.flagged) == {"B1", "T1"}
    assert (
        check({"tasks": [{"slot_id": "B1"}]}) == []
        and check.verdicts["B1"]["verdict"] == "drop"
    )
    assert planmod.group_check({"key": "small:1", "slots": [{"slot_id": "S1"}]}) is None
    assert "换一个成立的构思" in planmod.review_feedback(
        {"verdict": "drop", "issues": ["x"]}
    )


def test_coherence_review_rewrites_once_then_drops(home, fake, seed_image) -> None:
    """开着复核：第一次 rewrite 的意见退回 P05；重写后复核仍不过就丢弃 coherence_rejected；事件与批次记录写清。"""
    ctx = _theme_ctx(home, fake, review=True)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    verdicts = iter(["rewrite", "drop"])

    def review(directions):
        verdict = next(verdicts)
        return {
            "reviews": [
                {
                    "slot_id": d["slot_id"],
                    "verdict": verdict,
                    "issues": [f"{verdict}：南瓜灯枯树和红色底冲突"],
                    "fix": "底色改成夜空紫",
                }
                for d in directions
            ]
        }

    fake.p18_result = review
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P05"] == 2 and fake.stage_counts["P18"] == 2
    (feedback,) = _feedback(fake)
    assert (
        "合理性复核：有冲突要改——rewrite：南瓜灯枯树和红色底冲突；改法：底色改成夜空紫"
        in feedback
    )
    (dropped,) = plan["dropped"]
    assert dropped["reason"] == "coherence_rejected" and dropped["verdict"] == "drop"
    assert dropped["issues"] == ["drop：南瓜灯枯树和红色底冲突"]
    # 复核员看到的：槽位的 theme_bound、方向的 theme_fit 与改动
    first = fake.p18_inputs[0]
    assert first["review_group"]["slots"][0]["theme_bound"]["palette"] == ["圣诞"]
    assert first["directions"][0]["theme_fit"] == GOOD_FIT
    assert first["directions"][0]["changed_fields"][0]["label"] == fields.label("D05")
    # 复核员和 P05 看同一张底图
    assert any(
        p.get("type") == "image_url"
        for p in _chat_messages(fake, "P18")[0][1]["content"]
    )
    batch = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )
    )
    assert batch["coherence"]["rejected"] == 1
    assert batch["coherence"]["review"] == {
        "groups": 1,
        "rounds": 2,
        "calls": 2,
        "errors": [],
    }
    events = [
        r["event"]
        for r in ctx.db.q(
            "SELECT event FROM events WHERE scope = ?", (plan["batch_id"],)
        )
    ]
    assert events.count("coherence_reviewed") == 2


def test_coherence_review_pass_keeps_one_call_and_failure_lets_directions_through(
    home, fake, seed_image
) -> None:
    """复核全过：只复核一次、P05 不重写；复核调用本身失败（输出几次都不合格）：放行，记 errors 与事件。"""
    ctx = _theme_ctx(home, fake, review=True)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    plan = planmod.plan_batch(ctx, family_id)
    assert (
        fake.stage_counts["P05"] == 1
        and fake.stage_counts["P18"] == 1
        and len(plan["accepted"]) == 1
    )
    # 换一轮：复核输出总是缺结论
    directions.reject(ctx, plan["batch_id"], by="tester", replan=False)
    fake.p05_tasks = lambda group: [
        _theme_task(s, GOOD_FIT, title="复活节花园", to="改成复活节彩蛋花园")
        for s in group["slots"]
    ]
    fake.p18_result = lambda directions: {"reviews": []}
    plan = planmod.plan_batch(ctx, family_id)
    assert len(plan["accepted"]) == 1 and not plan["dropped"]
    batch = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )
    )
    assert (
        batch["coherence"]["review"]["errors"]
        and "StageOutputInvalid" in batch["coherence"]["review"]["errors"][0]
    )
    assert (
        ctx.db.scalar(
            "SELECT COUNT(*) FROM events WHERE scope = ? AND event = 'coherence_review_failed'",
            (plan["batch_id"],),
        )
        == 1
    )


def test_review_without_issues_is_asked_again(home, fake, seed_image) -> None:
    """复核判了 rewrite 却没写 issues：P18 自己重答一次（说明里点名要写清冲突），写清了才退回给 P05。"""
    ctx = _theme_ctx(home, fake, review=True)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    answers = iter(
        [
            {"verdict": "rewrite", "issues": [], "fix": ""},
            {
                "verdict": "rewrite",
                "issues": ["红绿底色还是圣诞配色"],
                "fix": "换成夜空紫",
            },
            {"verdict": "pass", "issues": [], "fix": ""},
        ]
    )
    fake.p18_result = lambda directions: {
        "reviews": [{"slot_id": d["slot_id"], **next(answers)} for d in directions]
    }
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P18"] == 3 and fake.stage_counts["P05"] == 2
    (p18_feedback,) = _feedback(fake, "P18")
    assert "issues 里要逐条写清冲突" in p18_feedback
    (p05_feedback,) = _feedback(fake)
    assert "红绿底色还是圣诞配色" in p05_feedback
    assert len(plan["accepted"]) == 1


def test_coherence_settings_validate_kinds(home, fake) -> None:
    ctx = reopen(home)
    assert planmod.coherence_settings(ctx) is None
    set_config(home, "plan.coherence_review", {"enabled": True, "kinds": ["big"]})
    assert planmod.coherence_settings(reopen(home)) == {
        "enabled": True,
        "kinds": ["big"],
    }
    set_config(home, "plan.coherence_review", {"enabled": True, "kinds": ["huge"]})
    with pytest.raises(ConfigError):
        planmod.coherence_settings(reopen(home))
    set_config(home, "plan.coherence_review", True)
    assert planmod.coherence_settings(reopen(home))["kinds"] == list(
        planmod.REVIEW_KINDS
    )
    # doctor：写错报 error；开着 ok
    set_config(home, "plan.coherence_review", {"enabled": True, "kinds": ["huge"]})
    (check,) = doctor._coherence_checks(reopen(home))
    assert not check["ok"] and check["level"] == "error"
    set_config(home, "plan.coherence_review", {"enabled": True})
    (check,) = doctor._coherence_checks(reopen(home))
    assert check["ok"] and "P18" in check["detail"]
    assert any(c["check"] == check["check"] for c in doctor.run(reopen(home))["checks"])


def test_review_kinds_limit_which_groups_are_reviewed(home, fake, seed_image) -> None:
    """kinds 只写 combo：单字段大改那组不复核（只做 theme_fit 核对）。"""
    ctx = _theme_ctx(home, fake)
    set_config(home, "plan.coherence_review", {"enabled": True, "kinds": ["combo"]})
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    plan = planmod.plan_batch(ctx, family_id)
    assert len(plan["accepted"]) == 1 and fake.stage_counts["P18"] == 0


def _base_ctx(home, fake, seed_image):
    set_config(home, "plan.derived.base_check", True)
    ctx = _derived_ctx(home, fake)
    family_id, plan = _small_round(ctx, fake, seed_image)
    return ctx, family_id, plan


def test_base_check_excludes_failed_bases_and_caches(home, fake, seed_image) -> None:
    """开着底图检查：P19 判 fail 的小变化不当底图（记进批次的 base_check）；结论按图缓存，预览只看缓存、不再调 P19。"""
    ctx, family_id, plan = _base_ctx(home, fake, seed_image)
    bad = plan["accepted"][0]
    fake.p19_result = lambda direction: (
        {
            "verdict": "fail",
            "issues": ["文字写咖啡，画面主体是可乐瓶"],
            "reason": "图文题材不一致",
        }
        if direction["title"] == bad["title"]
        else None
    )
    derived = planmod.plan_derived(ctx, plan["batch_id"])
    assert fake.stage_counts["P19"] == 2
    assert {s for s in derived["parents"]} == {
        t["variant_id"] for t in plan["accepted"][1:]
    }
    batch = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (derived["batch_id"],)
        )
    )
    assert batch["base_check"]["excluded"] == {
        bad["variant_id"]: "底图合理性不过：图文题材不一致"
    }
    rows = {
        r["variant_id"]: r["verdict"]
        for r in ctx.db.q("SELECT variant_id, verdict FROM base_checks")
    }
    assert rows == {
        bad["variant_id"]: "fail",
        plan["accepted"][1]["variant_id"]: "pass",
    }
    # P19 拿到的是底图的方向（标题、改了什么）与参考图摘要
    assert fake.p19_inputs[0]["changes"] and "title" in fake.p19_inputs[0]
    # 预览只看缓存
    preview = planmod.preview_derived(ctx, plan["batch_id"])
    assert fake.stage_counts["P19"] == 2
    assert preview["base_check_excluded"] == {
        bad["variant_id"]: "底图合理性不过：图文题材不一致"
    }
    # 手动指定底图不查、不排除
    picks = planmod.derived_parents(
        ctx, plan["batch_id"], parents=[bad["variant_id"]], check=planmod.BASE_CHECK_RUN
    )
    assert [p["variant_id"] for p in picks] == [bad["variant_id"]]


def test_base_check_failure_keeps_the_base(home, fake, seed_image) -> None:
    """P19 调用本身失败：这张照常能当底图，不记缓存（下次再查），记事件 base_check_failed；关着开关时不查。"""
    ctx, family_id, plan = _base_ctx(home, fake, seed_image)
    fake.overrides["P19"] = lambda payload: "这不是 JSON"
    picks = planmod.derived_parents(
        ctx,
        plan["batch_id"],
        check=planmod.BASE_CHECK_RUN,
        fam=planmod.planning_family(ctx, family_id),
    )
    assert len(picks) == 2 and ctx.db.scalar("SELECT COUNT(*) FROM base_checks") == 0
    assert (
        ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'base_check_failed'")
        == 2
    )
    set_config(home, "plan.derived.base_check", False)
    ctx = reopen(home)
    before = fake.stage_counts["P19"]
    assert (
        len(
            planmod.derived_parents(ctx, plan["batch_id"], check=planmod.BASE_CHECK_RUN)
        )
        == 2
    )
    assert fake.stage_counts["P19"] == before


def test_dry_run_plans_without_writing(home, fake, seed_image, capsys) -> None:
    """plan --dry-run：真调 P05、返回方向与 theme_bound，不建批次、不写方向；--fields 只在这几个字段里挑，离开试策划报错。"""
    ctx = _theme_ctx(home, fake)
    set_config(home, "plan.big_single_quota", {})
    set_config(home, "plan.big_count", 2)
    set_config(home, "plan.big_single_count", 2)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    batches = ctx.db.scalar("SELECT COUNT(*) FROM batches")
    code = cli.main(["plan", "--family", family_id, "--dry-run", "--fields", "d05"])
    out = json.loads(capsys.readouterr().out)
    assert (
        code == 0
        and out["dry_run"] is True
        and out["batch_id"].startswith(planmod.DRY_PREFIX)
    )
    assert [s["changes"] for s in out["slots"]] == [[fields.label("D05")]]
    assert out["slots"][0]["theme_bound"]["palette"] == ["圣诞"]
    assert out["accepted"][0]["theme_fit"][0]["unit_name"] == "分层圣诞树"
    assert ctx.db.scalar("SELECT COUNT(*) FROM batches") == batches
    assert ctx.db.scalar("SELECT COUNT(*) FROM variants") == 0
    assert cli.main(["plan", "--family", family_id, "--fields", "D05"]) != 0
    assert "--dry-run" in capsys.readouterr().out
    assert (
        cli.main(["plan", "--family", family_id, "--dry-run", "--fields", "D99"]) != 0
    )
    capsys.readouterr()


def test_derived_dry_run_uses_base_check_and_writes_no_batch(
    home, fake, seed_image, capsys
) -> None:
    ctx, family_id, plan = _base_ctx(home, fake, seed_image)
    batches = ctx.db.scalar("SELECT COUNT(*) FROM batches")
    code = cli.main(["plan", "--derive-from", plan["batch_id"], "--dry-run"])
    out = json.loads(capsys.readouterr().out)
    assert (
        code == 0 and out["dry_run"] is True and out["derived_from"] == plan["batch_id"]
    )
    assert len(out["slots"]) == 2 and all(s["base"] for s in out["slots"])
    assert fake.stage_counts["P19"] == 2
    assert ctx.db.scalar("SELECT COUNT(*) FROM batches") == batches
    assert ctx.db.scalar("SELECT COUNT(*) FROM derived_rounds") == 0


def test_prompts_rules_and_dictionary_carry_the_new_contract() -> None:
    """文案：字典去掉跨节日 / 跨季节的诱导示例，按主题绑定分流；P05 / P06 / P07 / P13 / P14 / P18 / P19 与三条规则同步。"""
    for fid in ("D05", "D06", "D07"):
        text = fields.big_change(fid)
        assert "theme_tie" in text and "不带主题的主体保留身份" in text, fid
    assert "圣诞换成万圣节" not in fields.big_change(
        "D05"
    ) and "海边夏日" not in fields.big_change("D05")
    assert "雪夜换成夏日海滩" not in fields.big_change("D07")
    assert "主体的身份、数量和画法保留" not in fields.big_change("D05")
    assert "文字只写画面上真画了的东西" in fields.tier_rule("small")
    assert "theme_fit" in planmod.BIG_RULE and "theme_fit" in planmod.DERIVED_RULE
    assert "不把这种不一致当保留项" in planmod.DERIVED_RULE
    assert "文字只写画面上真画了的" in planmod.COVERAGE_RULE
    p05 = prompts.load_prompt("P05").sections
    assert (
        "主题绑定（theme_bound" in p05["执行规则"]
        and "不带主题的主体保留身份" in p05["执行规则"]
    )
    assert (
        "文字只写画面上真画了的东西" in p05["执行规则"] and "theme_tie" in p05["输入"]
    )
    assert '"theme_fit"' in p05["输出约定"] and "合理性复核" in p05["结束与回流"]
    assert "variant_job.theme_fit" in prompts.load_prompt("P06").sections["执行规则"]
    assert "theme_fit" in prompts.load_prompt("P07").sections["执行规则"]
    p13 = prompts.load_prompt("P13").sections
    assert (
        "theme_tie 是单元本身绑定的主题" in p13["执行规则"]
        and "palette.theme_tie" in p13["执行规则"]
    )
    assert "theme_tie" in prompts.load_prompt("P14").sections["执行规则"]
    assert prompts.load_prompt("P18").variables == [
        "review_group",
        "directions",
        "reference_profile",
        "reference_image",
    ]
    assert prompts.load_prompt("P19").variables == [
        "candidate_image",
        "base_direction",
        "reference_summary",
    ]
    for pid in ("P18", "P19"):
        assert set(prompts.SECTIONS) <= set(prompts.load_prompt(pid).sections)
        assert (SCHEMAS_DIR / f"{pid}.result.schema.json").exists()
    schema = json.loads(
        (SCHEMAS_DIR / "P05.result.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(
        {
            "family_id": "F01",
            "tasks": [{**p05_task("B1", [("D05", "x")]), "theme_fit": GOOD_FIT}],
        }
    )
    with pytest.raises(Exception):
        Draft202012Validator(schema).validate(
            {
                "family_id": "F01",
                "tasks": [
                    {
                        **p05_task("B1", [("D05", "x")]),
                        "theme_fit": [{"unit_id": "U01", "verdict": "kept"}],
                    }
                ],
            }
        )


def test_swap_units_tell_p14_the_theme(home, fake, seed_image) -> None:
    """换主体清单：绑定了主题的单元把 theme_tie 交给 P14（候选守同一主题），P05 的单元信息也带上。"""
    _home(home, fake, objects=COW)
    fake.p13_units = TREE_UNITS
    set_config(home, "plan.small_swap_ratio", 1.0)
    set_config(home, "plan.small_count", 1)
    set_config(home, "plan.big_count", 0)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    planmod.plan_batch(ctx, family_id)
    (units,) = fake.p14_inputs
    assert {u["unit_id"]: u.get("theme_tie") for u in units} == {
        "U01": ["圣诞", "冬季"]
    }
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    swap = next(f for f in group["slots"][0]["fields"] if f["field_id"] == "D09")
    assert swap["unit"]["theme_tie"] == ["圣诞", "冬季"]
    (messages,) = _chat_messages(fake, "P14")
    assert "单元带 theme_tie 时" in _text(messages[0]["content"])
    assert input_block({"messages": messages}, "swap_units")[0]["theme_tie"] == [
        "圣诞",
        "冬季",
    ]
