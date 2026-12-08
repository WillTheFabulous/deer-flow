"""主题大改加码与换主体大类（2026-11-06）：主题叙事三个字段有大改下限（big_change，可以跳出参考图原主题），系列规则里
「新增主题须送审 / 不得超出已批准范围」的旧条目不再给 P05；二次大变化只保底图里的新主体；P13 给单元标大类（category）并写
卖点（core_appeal），P14 / P05 换主体不跨大类，旧画面档案没标注时让模型自己判断；P04 / P05 / P06 / P07 / P14 文案同步。"""

from __future__ import annotations

import json

from conftest import domains, input_block, p05_task, reopen, set_config
from jsonschema import Draft202012Validator
from podflow import fields, prompts, subjects
from podflow.paths import SCHEMAS_DIR
from podflow.stages import plan as planmod
from podflow.stages import profile
from podflow.stages import seed as seedmod
from test_subject_pairs import UNIT_VARIABLE, _family, _home
from test_variant_rules import _chat_messages, _text

OLD_SCOPE = [
    "仅用于该字段允许的单字段大改，保留可理解的祝愿体验。",
    "以上为主题提案；主题相对已批准范围发生新增时，应形成新 family_version 并送审后再扩展。",
    "换主体本身不视为新增主题。",
]


def test_theme_fields_have_big_change_and_scope_words_are_filtered() -> None:
    """D05 / D06 / D07 的 big_change 写明换成另一种主题 / 另一件事 / 另一个季节、不能只改文字；主题字段兼容条件里
    含 family_version / 送审 / 批准范围的旧条目过滤掉，别的字段原样。"""
    for fid in ("D05", "D06", "D07"):
        assert fields.tier(fid) == "big" and "缩略图" in fields.big_change(fid), fid
    assert "跳出参考图原来的主题" in fields.big_change("D05")
    assert "只改文字" in fields.big_change("D05") and "子主题" in fields.big_change("D05")
    assert "另一件事" in fields.big_change("D06") and "连带调整" in fields.big_change("D06")
    assert "换季节" in fields.big_change("D07") and "应季符号" in fields.big_change("D07")
    assert planmod.theme_scope_free("D05", OLD_SCOPE) == [OLD_SCOPE[0]]
    assert planmod.theme_scope_free("D07", ["新增主题须报备", "保留祝愿体验"]) == ["保留祝愿体验"]
    assert planmod.theme_scope_free("D09", OLD_SCOPE) == OLD_SCOPE
    assert planmod.theme_scope_free("D05", None) == []
    spec = {
        "variable_domains": [
            {"field_id": "D05", "options": ["复活节"], "compatibility": list(OLD_SCOPE)},
            {"field_id": "D09", "options": [], "compatibility": ["同一大类"]},
            {"field_id": "D41"},
        ],
        "variation": {"notes": "x", "keep": 1},
    }
    out = planmod._spec_for_prompt(spec)
    assert out["variable_domains"][0]["compatibility"] == [OLD_SCOPE[0]]
    assert out["variable_domains"][1]["compatibility"] == ["同一大类"]
    assert out["variable_domains"][2] == {"field_id": "D41"}
    assert out["variation"] == {"keep": 1} and spec["variable_domains"][0]["compatibility"] == OLD_SCOPE


def test_rules_and_prompts_say_theme_can_leave_the_original(home, fake, seed_image) -> None:
    """单字段大改 / 二次大变化的规则与 P04 / P05 / P06 / P07 文案：主题按 big_change 改、可以跳出原主题，旧写法不挡；
    二次大变化只保新主体、不逐条抄保留项；P05 单字段大改组里主题字段带 big_change，兼容条件已过滤。"""
    for rule in (planmod.BIG_RULE, planmod.DERIVED_RULE):
        assert "跳出" in rule and "big_change" in rule
    assert "送审" in planmod.BIG_RULE and "只改文字" in planmod.BIG_RULE
    assert "只写新主体" in planmod.DERIVED_RULE and "逐条列成保留项" in planmod.DERIVED_RULE
    assert "同一大类" in planmod.FORCED_RULE
    p04 = prompts.load_prompt("P04")
    assert "新增主题或改变保留项应生成新 family_version 并送审" not in p04.sections["结束与回流"]
    assert "可以跳出参考图原来的主题" in p04.sections["结束与回流"]
    assert "跨出参考图原主题" in p04.sections["执行规则"] and "core_appeal" in p04.sections["执行规则"]
    assert "同一大类" in p04.sections["执行规则"]
    p05 = prompts.load_prompt("P05").sections["执行规则"]
    assert "不挡主题叙事字段的大改" in p05 and "换主体不跨大类" in p05
    assert "preserve 和 keep 只写新主体" in p05 and "联动合理性" in p05 and "coherence_checks" in p05
    assert "两处锚点加覆盖改动" in p05 and "concept" in p05
    p06 = prompts.load_prompt("P06").sections["执行规则"]
    assert "不把 variant_job.preserve 里其余条目逐条抄" in p06 and "variant_job.concept" in p06
    assert "改 changed_fields 里的每一处" in p06
    p07 = prompts.load_prompt("P07").sections["执行规则"]
    assert "换主体的方向另查大类" in p07 and "coherence_checks" in p07
    p14 = prompts.load_prompt("P14")
    assert "category" in p14.sections["输入"] and "候选不跨大类" in p14.sections["执行规则"]
    p13 = prompts.load_prompt("P13")
    assert "category 是单元的大类" in p13.sections["执行规则"] and "core_appeal" in p13.sections["执行规则"]
    assert "hypotheses 是 2–4 条购买吸引力假设" in p13.sections["执行规则"]
    assert "同一大类" in prompts.load_prompt("P02").sections["执行规则"]
    # 端到端：系列规则里主题字段带旧条目，P05 的单字段大改组拿到 big_change、兼容条件已过滤，spec 里也过滤了
    _home(home, fake)
    variable = (*UNIT_VARIABLE, "D05")
    fake.p02_variable = set(variable)
    fake.p04_domains = [
        {**d, "compatibility": list(OLD_SCOPE)} if d["field_id"] == "D05" else d
        for d in domains(variable)
    ]
    set_config(home, "plan.small_count", 0)
    set_config(home, "plan.big_count", 1)
    set_config(home, "plan.big_single_count", 1)
    set_config(home, "plan.big_single_quota", {"story": 1})
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [
        p05_task(s["slot_id"], [("D05", "改成复活节花园", "canvas")], title="复活节花园")
        for s in group["slots"]
    ]
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"big": 1}
    group = next(g for g in fake.p05_groups if g["kind"] == "big")
    (field,) = group["slots"][0]["fields"]
    assert field["field_id"] == "D05" and "跳出参考图原来的主题" in field["big_change"]
    assert field["compatibility"] == [OLD_SCOPE[0]]
    (messages,) = _chat_messages(fake, "P05")
    spec = input_block({"messages": messages}, "approved_family_spec")
    d05 = next(d for d in spec["variable_domains"] if d["field_id"] == "D05")
    assert d05["compatibility"] == [OLD_SCOPE[0]]
    # P05 带参考图附图；P04 的保留项要求守住 core_appeal
    assert any(p.get("type") == "image_url" for p in messages[1]["content"])
    (p04_messages,) = _chat_messages(fake, "P04")
    assert "core_appeal" in _text(p04_messages[0]["content"])


COW_UNITS = [
    {
        "unit_id": "U01",
        "name": "两个孩子",
        "kind": "character",
        "category": "人物",
        "object_ids": ["E01", "E02"],
        "parent": None,
        "salience": "large",
        "not_applicable": [],
        "en": "the two children",
    },
    {
        "unit_id": "U02",
        "name": "小狗",
        "kind": "character",
        "category": "动物",
        "object_ids": ["E03"],
        "parent": None,
        "salience": "medium",
        "not_applicable": [],
        "en": "the puppy",
    },
]
KIDS = [
    {"object_id": "E01", "role": "subject", "attributes": {"species": "女孩"}, "visual_function": "左"},
    {"object_id": "E02", "role": "subject", "attributes": {"species": "男孩"}, "visual_function": "右"},
    {"object_id": "E03", "role": "subject", "attributes": {"species": "小狗"}, "visual_function": "脚边"},
]


def test_p13_category_and_core_appeal_flow_to_profile_and_p14(home, fake, seed_image) -> None:
    """P13 的 category / core_appeal / hypotheses 过 schema；大类进单元清单、槽位单元信息与 P14 输入；卖点进画面档案
    （P04 / P05 / P06 / P07 都看得到）；旧描述没标大类时 P14 拿到「未标注」。"""
    sample = {**_sample_p13(), "change_units": [dict(u) for u in COW_UNITS]}
    sample["core_appeal"] = "两个孩子和小狗互相依偎的温馨场面"
    sample["hypotheses"] = [
        {"hypothesis_id": "H01", "feature_refs": ["D23", "E01"], "possible_effect": "亲密互动带来陪伴感", "test_axis": "并排 vs 依偎"}
    ]
    schema = json.loads((SCHEMAS_DIR / "P13.result.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(sample)
    assert "core_appeal" in profile.PROFILE_KEYS
    _home(home, fake, objects=KIDS)
    fake.p13_units = COW_UNITS
    fake.p13_extra = {"core_appeal": sample["core_appeal"]}
    set_config(home, "plan.small_swap_ratio", 1.0)
    set_config(home, "plan.small_count", 2)
    set_config(home, "plan.big_count", 0)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fam = planmod.planning_family(ctx, family_id)
    units = subjects.inventory(ctx, fam["spec"]["analysis_id"])
    assert [u["category"] for u in units] == ["人物", "动物"]
    view = profile.reference_profile(ctx, fam["spec"]["analysis_id"])
    assert view["core_appeal"] == sample["core_appeal"]
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 2}
    (p14_units,) = fake.p14_inputs
    by_unit = {u["unit_id"]: u for u in p14_units}
    assert all(by_unit[u]["category"] == c for u, c in (("U01", "人物"), ("U02", "动物")) if u in by_unit)
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    swaps = [f for s in group["slots"] for f in s["fields"] if f["field_id"] == "D09"]
    assert swaps and all(f["unit"]["category"] in ("人物", "动物") for f in swaps)
    (p14_messages,) = _chat_messages(fake, "P14")
    assert "候选不跨大类" in _text(p14_messages[0]["content"])
    assert sample["core_appeal"] in _text(p14_messages[1]["content"])


def test_units_without_category_let_the_model_judge(home, fake, seed_image) -> None:
    """2026-11-06 前的画面档案没有 category：单元清单里为空、P05 的单元信息不带它，P14 拿到「未标注」占位。"""
    _home(home, fake)
    set_config(home, "plan.small_swap_ratio", 1.0)
    set_config(home, "plan.small_count", 1)
    set_config(home, "plan.big_count", 0)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fam = planmod.planning_family(ctx, family_id)
    assert all(u["category"] == "" for u in subjects.inventory(ctx, fam["spec"]["analysis_id"]))
    assert "core_appeal" not in profile.reference_profile(ctx, fam["spec"]["analysis_id"])
    planmod.plan_batch(ctx, family_id)
    (p14_units,) = fake.p14_inputs
    assert all(u["category"] == planmod.CATEGORY_UNKNOWN for u in p14_units)
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    assert all("category" not in f["unit"] for s in group["slots"] for f in s["fields"] if f.get("unit"))


def _sample_p13() -> dict:
    from conftest import p13_result

    return p13_result({"objects": KIDS})


def test_s03_takes_hypotheses_from_the_description(home, fake, seed_image) -> None:
    """P13 写了假设：S03 直接落库（source P13、status unvalidated、补齐 P03 的字段），不调 P03；没写时照旧调 P03。"""
    _home(home, fake)
    fake.p13_extra = {
        "hypotheses": [
            {"hypothesis_id": "H01", "feature_refs": ["D13"], "possible_effect": "圆润造型显得亲切", "test_axis": "圆 vs 方"},
            {"hypothesis_id": "H02", "feature_refs": ["E01"], "possible_effect": "依偎的姿态带来陪伴感", "test_axis": "并排 vs 依偎"},
        ]
    }
    ctx = reopen(home)
    seed = seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, seed["seed_id"])
    s03 = next(s for s in out["steps"] if s["stage"] == "S03")
    assert s03["source"] == "P13" and s03["hypotheses"] == 2
    assert fake.stage_counts["P03"] == 0 and fake.stage_counts["P13"] == 1
    row = ctx.db.q1("SELECT * FROM hypotheses")
    result = json.loads(row["result_json"])
    assert result["source"] == "P13" and row["prompt_version"].startswith("P13-")
    assert result["hypotheses"][0] == {
        "hypothesis_id": "H01",
        "feature_refs": ["D13"],
        "possible_effect": "圆润造型显得亲切",
        "evidence_refs": [],
        "alternative_explanations": [],
        "missing_evidence": [],
        "test_axis": "圆 vs 方",
        "status": "unvalidated",
    }
    # P04 照常拿到假设
    (p04_messages,) = _chat_messages(fake, "P04")
    assert input_block({"messages": p04_messages}, "hypotheses")["hypotheses"][0]["hypothesis_id"] == "H01"
    # 补形状：没写 possible_effect 的丢掉、没编号的补编号；没写假设的描述为 None
    got = profile.hypotheses_from_description(
        {"result": {"hypotheses": [{"possible_effect": "", "test_axis": "丢掉"}, {"possible_effect": "x"}]}}
    )
    assert got == [
        {
            "hypothesis_id": "H02",
            "feature_refs": [],
            "possible_effect": "x",
            "evidence_refs": [],
            "alternative_explanations": [],
            "missing_evidence": [],
            "test_axis": "",
            "status": "unvalidated",
        }
    ]
    assert profile.hypotheses_from_description(None) is None
    assert profile.hypotheses_from_description({"result": {"hypotheses": []}}) is None
    assert profile.hypotheses_from_description({"result": {}}) is None


def test_s03_falls_back_to_p03_without_description_hypotheses(home, fake, seed_image) -> None:
    """描述关着 / 描述里没写假设：S03 照旧调 P03。"""
    ctx = reopen(home)
    seed = seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, seed["seed_id"])
    s03 = next(s for s in out["steps"] if s["stage"] == "S03")
    assert s03["source"] == "P03" and fake.stage_counts["P03"] == 1
    _home(home, fake)
    ctx = reopen(home)
    fake.stage_counts.clear()
    seed2 = seedmod.add_seed(ctx, _other_image(seed_image))
    out = seedmod.analyze(ctx, seed2["seed_id"])
    s03 = next(s for s in out["steps"] if s["stage"] == "S03")
    assert s03["source"] == "P03" and fake.stage_counts["P03"] == 1 and fake.stage_counts["P13"] == 1


def _other_image(seed_image):
    from PIL import Image

    path = seed_image.parent / "seed2.png"
    Image.new("RGB", (640, 800), (200, 120, 80)).save(path)
    return path
