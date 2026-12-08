"""节日锁与中文字（2026-11-25）：S02H（P20）认参考图是不是某个公共节日的主题图、印花里有没有中文字，按拆解存
（fission_locks）。节日图每一组 P05 带 holiday_lock、主题叙事字段的 big_change 换成同一节日里换的 holiday_change，
P18 复核带节日与人这一轮的要求、P19 底图检查带节日；中文字对得上文字单元的每个槽位都强制改成英文（D49，originalize
带 reason），to 的引号里还是汉字的退回重写一次、仍不合格丢掉（chinese_text_left），方向记 no_chinese_text 给 P06；
P06 提示词里有汉字退回重写；DNA 编译带节日要求与 english_text_only。没识别过 / 不是节日 / 没有中文字时一切照旧。

起因：用户 11-25 要求「节日主题的不要变换节日；参考图有中文字，裂变也不要出现中文字」。"""

from __future__ import annotations

import json

import pytest
from conftest import (
    default_p05_tasks,
    domains,
    envelope,
    p05_task,
    reopen,
    set_config,
    use_small,
)
from podflow import cli, doctor, fields, prompts, subjects
from podflow import dna as dnamod
from podflow.config import ConfigError
from podflow.paths import PROMPTS_DIR, SCHEMAS_DIR
from podflow.stages import job as jobmod
from podflow.stages import locks as locksmod
from podflow.stages import plan as planmod
from podflow.stages import seed as seedmod
from podflow.stages.common import variant_view
from podflow.util import loads
from test_derived_big import _derived_ctx, _small_round, spawned  # noqa: F401 — spawned 是夹具
from test_known_characters import HERD, SLOGAN, TEXT_UNITS
from test_subject_pairs import COW, UNIT_VARIABLE, _family, _home
from test_theme_coherence import GOOD_FIT, TREE_UNITS, _theme_task
from test_variant_rules import _chat_messages, _text

pytestmark = pytest.mark.usefixtures("spawned")

XMAS = {"name": "圣诞节", "name_en": "Christmas", "evidence": "中央圣诞树、红绿配色"}
LNY = {"name": "春节", "name_en": "Lunar New Year", "evidence": "红灯笼与金色福字"}
# 春节图：上方标语（文字单元 U05）是「新年快乐」，角落一个「福」没对上单元，另有一条不是汉字的会被丢掉
P20_LNY = {
    "holiday": dict(LNY),
    "chinese_text": [
        {"text": "新年快乐", "where": "上方正中", "unit_id": "U05"},
        {"text": "Happy", "where": "左下", "unit_id": None},
        {"text": "福", "where": "右下角", "unit_id": None},
    ],
    "notes": "满屏春节元素，上方中文祝福",
}
P20_CN = {
    "holiday": None,
    "chinese_text": [
        {"text": "新年快乐", "where": "上方正中", "unit_id": "U05"},
        {"text": "福", "where": "右下角", "unit_id": None},
    ],
}
ENGLISH_TO = '整段换成 "Happy New Year"，红色毛笔字体照原样'
THEME_VARIABLE = (*UNIT_VARIABLE, "D05")


def _locks_ctx(home, fake, *, small: int = 3, big: int = 2, single: int = 1):
    """两只动物 + 星星 + 上方标语（文字单元 U05）的图，节日锁与中文字开着。"""
    _home(home, fake, objects=[*HERD, SLOGAN])
    set_config(home, "plan.fission_locks", {"holiday": True, "chinese_text": True})
    set_config(home, "plan.small_count", small)
    set_config(home, "plan.big_count", big)
    set_config(home, "plan.big_single_count", single)
    fake.p02_traits = {"layout_kind": "scene", "has_text": True}
    fake.p13_units = [dict(u) for u in TEXT_UNITS]
    return reopen(home)


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _english_tasks(fake):
    """默认任务，标语那处（U05 的 D49）写成换成的英文。"""

    def tasks(group: dict) -> list[dict]:
        out = default_p05_tasks(fake, group)
        for task in out:
            for cf in task["changed_fields"]:
                if cf.get("unit_id") == "U05":
                    cf["to"] = ENGLISH_TO
        return out

    return tasks


def _forced(task: dict) -> list[dict]:
    return [cf for cf in task["changed_fields"] if cf.get("forced")]


def _batch(ctx, batch_id: str) -> dict:
    return loads(
        ctx.db.scalar("SELECT plan_json FROM batches WHERE batch_id = ?", (batch_id,))
    )


def _stored(ctx, batch_id: str) -> dict[str, dict]:
    return {
        r["variant_id"]: loads(r["plan_json"])
        for r in ctx.db.q(
            "SELECT variant_id, plan_json FROM variants WHERE batch_id = ?", (batch_id,)
        )
    }


def _feedback(fake, stage: str = "P05") -> list[str]:
    return [
        _text(messages[-1]["content"])
        for messages in _chat_messages(fake, stage)
        if len(messages) > 2
    ]


# ---------------------------------------------------------------- 识别（S02H / P20）


def test_settings_accept_bool_or_dict(home) -> None:
    set_config(home, "plan.fission_locks", True)
    assert locksmod.settings(reopen(home)) == {"holiday": True, "chinese_text": True}
    set_config(home, "plan.fission_locks", {"holiday": False})
    ctx = reopen(home)
    assert locksmod.settings(ctx) == {"holiday": False, "chinese_text": True}
    assert locksmod.enabled(ctx)
    set_config(home, "plan.fission_locks", False)
    ctx = reopen(home)
    assert not locksmod.enabled(ctx)
    # 都关着时不查库，也不要这张图存在
    assert locksmod.for_seed(ctx, "S99") == {"holiday": None, "chinese_text": []}
    for bad in ({"holidays": True}, "yes"):
        set_config(home, "plan.fission_locks", bad)
        with pytest.raises(ConfigError, match="fission_locks"):
            locksmod.settings(reopen(home))


def test_analyze_records_holiday_and_chinese_text(
    home, fake, seed_image, capsys
) -> None:
    """拆解后 S02H 只把文字单元给 P20；节日与中文字记进业务库（不是汉字的条目丢掉），文字单元带 chinese_text；
    seed show / seed locks 都看得到；识别过的再跑不调模型，--force 重新识别。"""
    ctx = _locks_ctx(home, fake)
    fake.p20_result = P20_LNY
    seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, "S01")
    assert "S02H" in [s["stage"] for s in out["steps"]]
    assert out["fission_locks"] == "节日 春节 · 中文字 2 段（新年快乐、福）"
    (sent,) = fake.p20_inputs
    assert [u["unit_id"] for u in sent["text_units"]] == ["U05"]
    rec = locksmod.get_record(ctx, "S01-A01")
    assert rec["holiday"] == LNY and rec["source"] == locksmod.SOURCE_AUTO
    assert rec["chinese_text"] == [
        {"text": "新年快乐", "where": "上方正中", "unit_id": "U05"},
        {"text": "福", "where": "右下角", "unit_id": None},
    ]
    assert rec["detail"]["dropped_texts"] == ["Happy"]
    inv = {u["unit_id"]: u for u in subjects.inventory(ctx, "S01-A01")}
    assert inv["U05"]["chinese_text"] == ["新年快乐"]
    assert not any("chinese_text" in u for uid, u in inv.items() if uid != "U05")
    code, shown = _cli(capsys, "seed", "show", "S01")
    assert code == 0 and shown["fission_locks"]["holiday"]["name"] == "春节"
    code, again = _cli(capsys, "seed", "locks", "S01")
    assert code == 0 and again["skipped"] and fake.stage_counts["P20"] == 1
    code, again = _cli(capsys, "seed", "locks", "S01", "--force")
    assert code == 0 and fake.stage_counts["P20"] == 2


def test_p20_unknown_unit_is_sent_back(home, fake, seed_image) -> None:
    ctx = _locks_ctx(home, fake)

    def respond(payload: dict) -> str:
        texts = [
            {
                "text": "新年快乐",
                "unit_id": "U09" if fake.stage_counts["P20"] == 1 else "U05",
            }
        ]
        return json.dumps(
            envelope("P20", {"holiday": None, "chinese_text": texts}),
            ensure_ascii=False,
        )

    fake.overrides["P20"] = respond
    seedmod.add_seed(ctx, seed_image)
    seedmod.analyze(ctx, "S01")
    assert fake.stage_counts["P20"] == 2
    assert "U09" in _feedback(fake, "P20")[-1]
    rec = locksmod.get_record(ctx, "S01-A01")
    assert rec["holiday"] is None and rec["chinese_text"][0]["unit_id"] == "U05"


def test_p20_failure_does_not_block_and_planning_fills_it_in(
    home, fake, seed_image
) -> None:
    """识别没做成：拆解照常往下走（结果带 locks_error），下一次策划前补识别，这一轮就用上。"""
    ctx = _locks_ctx(home, fake, small=1, big=0, single=0)
    fake.overrides["P20"] = lambda payload: "不是 JSON"
    seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, "S01")
    family_id = out["steps"][-1]["family_id"]
    assert out["locks_error"].startswith("StageOutputInvalid")
    assert out["steps"][-1]["stage"] == "S04"
    assert locksmod.get_record(ctx, "S01-A01") is None
    seedmod.decide_family(ctx, family_id, approve=True, by="tester")
    del fake.overrides["P20"]
    fake.p20_result = P20_CN
    fake.p05_tasks = _english_tasks(fake)
    plan = planmod.plan_batch(ctx, family_id)
    assert locksmod.get_record(ctx, "S01-A01")["chinese_text"][0]["text"] == "新年快乐"
    assert plan["locks"]["chinese_text"] == ["新年快乐", "福"]
    assert plan["locks"]["check"]["analysis_id"] == "S01-A01"
    assert all(_forced(t) for t in plan["accepted"])


def test_manual_holiday_overrides_and_is_kept(home, fake, seed_image, capsys) -> None:
    """人改节日：中文字照自动识别、记下自动识别当时的节日；人改过的不被策划前的补识别覆盖，--force 才重跑。"""
    ctx = _locks_ctx(home, fake)
    fake.p20_result = P20_LNY
    family_id = _family(ctx, seed_image)
    code, out = _cli(
        capsys, "seed", "locks", "S01", "--holiday", "圣诞节：Christmas", "--by", "韦笑"
    )
    assert code == 0 and out["holiday"] == {
        "name": "圣诞节",
        "name_en": "Christmas",
        "evidence": locksmod.MANUAL_EVIDENCE,
    }
    assert out["source"] == "manual" and out["decided_by"] == "韦笑"
    assert [t["text"] for t in out["chinese_text"]] == ["新年快乐", "福"]
    rec = locksmod.get_record(ctx, "S01-A01")
    assert rec["detail"]["auto_holiday"]["name"] == "春节"
    assert locksmod.ensure(ctx, planmod.planning_family(ctx, family_id)) is None
    assert fake.stage_counts["P20"] == 1
    code, out = _cli(capsys, "seed", "locks", "S01", "--no-holiday", "--by", "韦笑")
    assert code == 0 and out["holiday"] is None and out["source"] == "manual"
    assert (
        locksmod.get_record(ctx, "S01-A01")["detail"]["auto_holiday"]["name"] == "春节"
    )
    for argv in (
        ["--holiday", "圣诞节:Christmas", "--no-holiday", "--by", "x"],
        ["--holiday", "圣诞节:Christmas"],
        ["--holiday", "圣诞节", "--by", "x"],
        ["--holiday", "圣诞节:Christmas", "--force", "--by", "x"],
    ):
        code, _ = _cli(capsys, "seed", "locks", "S01", *argv)
        assert code != 0, argv
    code, out = _cli(capsys, "seed", "locks", "S01", "--force")
    assert code == 0 and out["source"] == "auto" and out["holiday"]["name"] == "春节"
    assert fake.stage_counts["P20"] == 2


# ---------------------------------------------------------------- 节日锁


def _xmas_ctx(home, fake, *, review: bool = True):
    """圣诞树图（test_theme_coherence 那张）、一轮只出一个改主题（D05）的单字段大改，节日锁开着。"""
    _home(home, fake, objects=COW)
    fake.p02_variable = set(THEME_VARIABLE)
    fake.p04_domains = domains(THEME_VARIABLE)
    fake.p13_units = TREE_UNITS
    set_config(home, "plan.small_count", 0)
    set_config(home, "plan.big_count", 1)
    set_config(home, "plan.big_single_count", 1)
    set_config(home, "plan.big_single_quota", {"story": 1})
    set_config(home, "plan.fission_locks", True)
    if review:
        set_config(home, "plan.coherence_review", {"enabled": True})
    return reopen(home)


def test_holiday_lock_reaches_p05_story_fields_and_p18(home, fake, seed_image) -> None:
    """节日图：P05 每一组带 holiday_lock，改主题那处的 big_change 换成同一节日里换的写法；P18 复核带节日和这一轮的
    要求；批次、返回值和预览都记下守住的节日。"""
    ctx = _xmas_ctx(home, fake)
    fake.p20_result = {"holiday": dict(XMAS), "chinese_text": []}
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [
        _theme_task(s, GOOD_FIT, title="雪夜圣诞集市", to="改成雪夜圣诞集市")
        for s in group["slots"]
    ]
    plan = planmod.plan_batch(ctx, family_id, hint="多出几个配色")
    assert plan["counts"] == {"big": 1}
    group = next(g for g in fake.p05_groups if g["kind"] == "big")
    assert group["holiday_lock"] == {
        "name": "圣诞节",
        "name_en": "Christmas",
        "rule": planmod.HOLIDAY_RULE,
    }
    assert "chinese_text" not in group
    (slot,) = group["slots"]
    (field,) = slot["fields"]
    assert field["field_id"] == "D05"
    assert (
        field["big_change"] == fields.holiday_change("D05") != fields.big_change("D05")
    )
    review = fake.p18_inputs[0]["review_group"]
    assert review["holiday"] == {"name": "圣诞节", "name_en": "Christmas"}
    assert review["user_direction_request"] == "多出几个配色"
    assert plan["locks"] == {"holiday": "圣诞节"}
    assert _batch(ctx, plan["batch_id"])["locks"] == {"holiday": "圣诞节"}
    # 没有中文字：方向不带 no_chinese_text
    assert not any(
        p.get("no_chinese_text") for p in _stored(ctx, plan["batch_id"]).values()
    )
    assert planmod.preview_slots(ctx, family_id)["locks"] == {"holiday": "圣诞节"}


def test_without_holiday_everything_stays_as_before(home, fake, seed_image) -> None:
    """不是节日图（P20 缺省）：P05 / P18 的输入和以前一样，批次不记 locks。"""
    ctx = _xmas_ctx(home, fake)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    plan = planmod.plan_batch(ctx, family_id, hint="多出几个配色")
    group = next(g for g in fake.p05_groups if g["kind"] == "big")
    assert "holiday_lock" not in group and "chinese_text" not in group
    (field,) = group["slots"][0]["fields"]
    assert field["big_change"] == fields.big_change("D05")
    review = fake.p18_inputs[0]["review_group"]
    assert "holiday" not in review and "user_direction_request" not in review
    assert plan["locks"] is None and "locks" not in _batch(ctx, plan["batch_id"])
    assert "locks" not in planmod.preview_slots(ctx, family_id)


def test_holiday_setting_off_ignores_the_record(home, fake, seed_image) -> None:
    """识别结果留着，plan.fission_locks.holiday 关掉后策划不再锁节日。"""
    ctx = _xmas_ctx(home, fake, review=False)
    fake.p20_result = {"holiday": dict(XMAS), "chinese_text": []}
    family_id = _family(ctx, seed_image)
    set_config(home, "plan.fission_locks", {"holiday": False, "chinese_text": True})
    ctx = reopen(home)
    fake.p05_tasks = lambda group: [_theme_task(s, GOOD_FIT) for s in group["slots"]]
    plan = planmod.plan_batch(ctx, family_id)
    assert locksmod.get_record(ctx, "S01-A01")["holiday"]["name"] == "圣诞节"
    group = next(g for g in fake.p05_groups if g["kind"] == "big")
    assert "holiday_lock" not in group and plan["locks"] is None


def test_group_input_is_unchanged_without_locks() -> None:
    """不带锁、或锁是空的：plan_group 逐字和以前一样；带上锁才多 holiday_lock / chinese_text 与文案库。"""
    group = {
        "kind": "big",
        "slots": [
            {
                "slot_id": "B1",
                "kind": "big",
                "field_ids": ["D05"],
                "fields": [{"field_id": "D05", "label": "主题", "current": "圣诞"}],
            }
        ],
    }
    plain = planmod._group_input(group, {}, [])
    empty = planmod._group_input(
        group, {}, [], None, {"holiday": None, "chinese_text": []}
    )
    assert plain == empty
    assert "holiday_lock" not in plain[0] and "text_bank" not in plain[0]
    locked, _ = planmod._group_input(
        group,
        {},
        [],
        None,
        {
            "holiday": dict(XMAS),
            "chinese_text": [{"text": "圣诞快乐", "where": "上方", "unit_id": None}],
        },
    )
    assert locked["slots"][0]["fields"][0]["big_change"] == fields.holiday_change("D05")
    assert locked["chinese_text"] == {
        "texts": [{"text": "圣诞快乐", "where": "上方"}],
        "rule": planmod.CHINESE_RULE,
    }
    assert locked["text_bank"] and "forced_rule" not in locked


def test_reference_summary_carries_holiday_and_no_chinese() -> None:
    profile = {
        "summary": "圣诞树",
        "text_elements": "上方「圣诞快乐」",
        "core_appeal": "红绿配色",
        "mood": "x",
    }
    base = planmod._reference_summary(profile)
    assert base == {k: profile[k] for k in ("summary", "text_elements", "core_appeal")}
    assert (
        planmod._reference_summary(profile, {"holiday": None, "chinese_text": []})
        == base
    )
    locked = planmod._reference_summary(
        profile, {"holiday": dict(XMAS), "chinese_text": [{"text": "圣诞快乐"}]}
    )
    assert locked == {
        **base,
        "holiday": {"name": "圣诞节", "name_en": "Christmas"},
        "no_chinese_text": True,
    }


def test_derived_round_keeps_the_holiday_and_drops_chinese(
    home, fake, seed_image
) -> None:
    """二次大变化：P19 底图检查带节日与 no_chinese_text，P05 每组带节日锁与中文字规则，方向记 no_chinese_text。"""
    set_config(home, "plan.derived.base_check", True)
    _derived_ctx(home, fake)
    set_config(home, "plan.fission_locks", True)
    ctx = reopen(home)
    fake.p20_result = {
        "holiday": dict(XMAS),
        "chinese_text": [{"text": "圣诞快乐", "where": "上方", "unit_id": None}],
    }
    family_id, plan = _small_round(ctx, fake, seed_image)
    small_plans = _stored(ctx, plan["batch_id"]).values()
    assert all(p["no_chinese_text"] for p in small_plans)
    derived = planmod.plan_derived(ctx, plan["batch_id"])
    p19 = [_text(m[-1]["content"]) for m in _chat_messages(fake, "P19")]
    assert p19 and all(
        '"name_en": "Christmas"' in t and '"no_chinese_text": true' in t for t in p19
    )
    group = next(g for g in fake.p05_groups if g["kind"] == "derived")
    assert group["holiday_lock"]["name"] == "圣诞节"
    assert group["chinese_text"]["texts"] == [{"text": "圣诞快乐", "where": "上方"}]
    assert _batch(ctx, derived["batch_id"])["locks"] == {
        "holiday": "圣诞节",
        "chinese_text": ["圣诞快乐"],
    }
    assert all(p["no_chinese_text"] for p in _stored(ctx, derived["batch_id"]).values())


# ---------------------------------------------------------------- 中文字


def test_chinese_text_is_rewritten_in_every_slot(home, fake, seed_image) -> None:
    """对上了文字单元的中文字：三类槽位都强制改成英文（D49，不算在几处改动里、不要 P14 清单），这段文字上不再挑别的
    改动；originalize 带 reason chinese_text；方向记 no_chinese_text，P06 的视图看得到；P05 每组带中文字规则与文案库，
    没有既有角色时不带 forced_rule；预览写「·改成英文」。"""
    ctx = _locks_ctx(home, fake)
    fake.p20_result = P20_CN
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = _english_tasks(fake)
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 3, "big": 1, "combo": 1} and not plan["dropped"]
    for task in plan["accepted"]:
        (forced,) = _forced(task)
        assert (
            forced["unit_id"] == "U05" and forced["field_id"] == planmod.REWRITE_FIELD
        )
        assert forced["forced"] == planmod.FORCED_CHINESE and forced["to"] == ENGLISH_TO
        others = [cf for cf in task["changed_fields"] if not cf.get("forced")]
        assert len(others) == planmod.FIELDS_PER_KIND[task["kind"]]
        assert not [cf for cf in others if cf.get("unit_id") == "U05"]
    for variant_id, stored in _stored(ctx, plan["batch_id"]).items():
        (orig,) = stored["originalize"]
        assert (
            orig["unit_id"] == "U05"
            and orig["kind"] == "text"
            and orig["field_id"] == "D49"
        )
        assert orig["reason"] == "chinese_text" and "drop_traits" not in orig
        assert stored["no_chinese_text"] is True
        view = variant_view(ctx, variant_id)
        assert (
            view["no_chinese_text"] is True
            and view["originalize"][0]["reason"] == "chinese_text"
        )
    for group in fake.p05_groups:
        assert group["chinese_text"]["rule"] == planmod.CHINESE_RULE
        assert [t["text"] for t in group["chinese_text"]["texts"]] == ["新年快乐", "福"]
        assert "forced_rule" not in group and group.get("text_bank")
        spots = [f for s in group["slots"] for f in s["fields"] if f.get("forced")]
        assert spots and all(
            f["chinese_text"] == ["新年快乐"] and "swap_to" not in f for f in spots
        )
    assert all(u["unit_id"] != "U05" for units in fake.p14_inputs for u in units)
    assert plan["known"] is None
    assert _batch(ctx, plan["batch_id"])["locks"] == {
        "chinese_text": ["新年快乐", "福"]
    }
    preview = planmod.preview_slots(ctx, family_id)
    assert all("上方标语·改成英文" in s["changes"] for s in preview["slots"])
    assert preview["known_units"] == [] and preview["locks"] == {
        "chinese_text": ["新年快乐", "福"]
    }


def test_known_slogan_in_chinese_keeps_known_rule(home, fake, seed_image) -> None:
    """既有角色的台词本身是中文：照既有角色强制改写（forced_rule 照旧），同一处另带 chinese_text，不重复强制。"""
    ctx = _locks_ctx(home, fake, small=2, big=0, single=0)
    fake.p16_known = [
        {"unit_id": "U05", "source": "《测试动画》口头禅", "evidence": "上方台词"}
    ]
    fake.p20_result = P20_CN
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = _english_tasks(fake)
    plan = planmod.plan_batch(ctx, family_id)
    for task in plan["accepted"]:
        (forced,) = _forced(task)
        assert forced["unit_id"] == "U05" and forced["forced"] == planmod.FORCED_KNOWN
    group = fake.p05_groups[0]
    assert group["forced_rule"] == planmod.FORCED_RULE and group["chinese_text"]
    (spot,) = [f for s in group["slots"][:1] for f in s["fields"] if f.get("forced")]
    assert spot["chinese_text"] == ["新年快乐"] and spot["drop_traits"] == "上方台词"


def test_chinese_left_in_quotes_is_sent_back_then_dropped(
    home, fake, seed_image
) -> None:
    """to 的引号里还是汉字：退回重写一次（带说明）；第二次仍是汉字就丢掉（chinese_text_left），记进合理性核对。"""
    ctx = _locks_ctx(home, fake, small=1, big=0, single=0)
    fake.p20_result = P20_CN
    family_id = _family(ctx, seed_image)

    def tasks(group: dict) -> list[dict]:
        out = default_p05_tasks(fake, group)
        for task in out:
            for cf in task["changed_fields"]:
                if cf.get("unit_id") == "U05":
                    cf["to"] = '改成 "新年好"'
        return out

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P05"] == 2
    assert "中文字要整段换成意思相近的英文" in _feedback(fake)[-1]
    assert [d["reason"] for d in plan["dropped"]] == [planmod.CHINESE_TEXT_LEFT]
    assert plan["coherence"]["chinese_text_left"] == 1


def test_second_answer_in_english_is_kept(home, fake, seed_image) -> None:
    ctx = _locks_ctx(home, fake, small=1, big=0, single=0)
    fake.p20_result = P20_CN
    family_id = _family(ctx, seed_image)
    english = _english_tasks(fake)

    def tasks(group: dict) -> list[dict]:
        out = english(group)
        if fake.stage_counts["P05"] == 1:
            for task in out:
                for cf in task["changed_fields"]:
                    if cf.get("unit_id") == "U05":
                        cf["to"] = "改成英文祝福"
        return out

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P05"] == 2 and not plan["dropped"]
    assert "引号中要写换成的英文原文" in _feedback(fake)[-1]
    assert plan["coherence"]["flagged"]


def test_missing_chinese_rewrite_is_dropped_as_chinese(home, fake, seed_image) -> None:
    """强制改写那处漏写：退回重写一次，仍漏写丢掉，原因是 chinese_text_left（不是既有角色的 known_not_swapped）。"""
    ctx = _locks_ctx(home, fake, small=1, big=0, single=0)
    fake.p20_result = P20_CN
    family_id = _family(ctx, seed_image)

    def tasks(group: dict) -> list[dict]:
        out = default_p05_tasks(fake, group)
        for task in out:
            task["changed_fields"] = [
                cf for cf in task["changed_fields"] if cf.get("unit_id") != "U05"
            ]
        return out

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P05"] == 2
    assert "没写换成什么英文" in _feedback(fake)[-1]
    assert [d["reason"] for d in plan["dropped"]] == [planmod.CHINESE_TEXT_LEFT]


def test_chinese_shortfall_reads_quotes() -> None:
    slot = {
        "forced": [
            {
                "unit_id": "U05",
                "unit_name": "上方标语",
                "field_id": "D49",
                "forced": "chinese_text",
                "chinese_text": ["新年快乐"],
            }
        ]
    }

    def task(to: str, unit: str | None = "U05") -> dict:
        cf = {"field_id": "D49", "to": to, **({"unit_id": unit} if unit else {})}
        return {"changed_fields": [cf]}

    assert planmod.chinese_shortfall(task('换成 "Happy New Year"'), slot) is None
    assert planmod.chinese_shortfall(task("换成“Good Fortune”"), slot) is None
    # 没写 unit_id 的那处 D49 也认
    assert planmod.chinese_shortfall(task('换成 "Happy New Year"', None), slot) is None
    # 「」是引用原文用的，不算新文字
    assert (
        planmod.chinese_shortfall(task('把「新年快乐」换成 "Happy New Year"'), slot)
        is None
    )
    for bad in ('换成 "新年好"', "换成英文祝福", '换成 "2026"', '换成 "Happy 新年"'):
        assert planmod.chinese_shortfall(task(bad), slot), bad
    assert planmod.chinese_shortfall(task('"Happy"', "U04"), slot)
    assert planmod.chinese_shortfall(task("x"), {"forced": []}) is None


def test_p06_prompts_with_han_are_sent_back() -> None:
    check = jobmod._validate_p06(["gemini", "gpt"], ["t2i", "i2i"])
    good = 'A flat print with the red brush-lettered text "Happy New Year" at the top; no Chinese characters.'
    ok = {
        "prompts": {"gemini": good, "gpt": good},
        "i2i_prompts": {"gemini": good, "gpt": good},
    }
    assert check(ok) == []
    bad = {
        "prompts": {"gemini": good, "gpt": good},
        "i2i_prompts": {
            "gemini": 'Replace the 新年快乐 slogan with "Happy New Year".',
            "gpt": good,
        },
    }
    (error,) = check(bad)
    assert error.startswith("i2i_prompts/gemini 出现了汉字「新年快乐」")


# ---------------------------------------------------------------- Pattern DNA


def _dna_ctx(home, fake, *, locks_on: bool = True):
    set_config(home, "plan.mode_ratio", {"i2i": 2, "t2i": 1})
    set_config(home, "plan.dna", {"enabled": True, "user_requirement": "Soft colours."})
    set_config(home, "plan.fission_locks", locks_on)
    ctx = reopen(home)
    use_small(fake)
    return ctx


def test_dna_request_carries_holiday_and_english_only(home, fake, seed_image) -> None:
    """节日图 + 中文字：编译请求的用户要求后面加一句英文节日要求、带 english_text_only；批次记下；DNA 方向不记
    no_chinese_text（不经 P06），其余方向都记；补批（compile_for_seed）同样带上。"""
    ctx = _dna_ctx(home, fake)
    fake.p20_result = {
        "holiday": dict(XMAS),
        "chinese_text": [{"text": "圣诞快乐", "where": "上方", "unit_id": None}],
    }
    family_id = _family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    [meta] = fake.mooya_dna_requests
    assert meta["english_text_only"] is True
    assert meta["user_requirement"] == "Soft colours.\n" + dnamod.holiday_requirement(
        XMAS
    )
    assert "keep it clearly a Christmas design" in meta["user_requirement"]
    assert plan["dna"]["locks"] == {"holiday": "圣诞节", "english_text_only": True}
    stored = _stored(ctx, plan["batch_id"]).values()
    assert all(p.get("no_chinese_text") is None for p in stored if p["kind"] == "dna")
    assert all(p["no_chinese_text"] for p in stored if p["kind"] != "dna")
    dnamod.compile_for_seed(ctx, "S01", idempotency_key="dna:test")
    assert fake.mooya_dna_requests[-1]["english_text_only"] is True


@pytest.mark.parametrize("locks_on", [True, False])
def test_dna_request_unchanged_without_locks(home, fake, seed_image, locks_on) -> None:
    """不是节日、没有中文字（或开关关着）：请求和以前一样，不带 english_text_only，用户要求不加句子。"""
    ctx = _dna_ctx(home, fake, locks_on=locks_on)
    family_id = _family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    [meta] = fake.mooya_dna_requests
    assert (
        "english_text_only" not in meta and meta["user_requirement"] == "Soft colours."
    )
    assert "locks" not in plan["dna"]
    assert fake.stage_counts["P20"] == (1 if locks_on else 0)


# ---------------------------------------------------------------- 资产与 doctor


def test_prompt_assets_carry_the_contract() -> None:
    p20 = prompts.load_prompt("P20")
    assert set(prompts.SECTIONS) <= set(p20.sections)
    assert p20.variables == ["source_image", "text_units", "reference_profile"]
    assert (SCHEMAS_DIR / "P20.result.schema.json").exists()
    for fid in ("D05", "D06", "D07"):
        assert "节日图" in fields.holiday_change(fid)
    assert fields.holiday_change("D09") == "" and fields.holiday_change("D37") == ""
    p05 = (PROMPTS_DIR / "P05.md").read_text(encoding="utf-8")
    assert "holiday_lock" in p05 and "chinese_text" in p05
    p06 = (PROMPTS_DIR / "P06.md").read_text(encoding="utf-8")
    assert "no_chinese_text" in p06 and "中文字除外" in p06
    assert "6. 换了节日" in (PROMPTS_DIR / "P18.md").read_text(encoding="utf-8")
    p19 = (PROMPTS_DIR / "P19.md").read_text(encoding="utf-8")
    assert "no_chinese_text" in p19 and "holiday" in p19


def test_doctor_reports_the_locks(home) -> None:
    set_config(home, "plan.fission_locks", True)
    checks = doctor.run(reopen(home))["checks"]
    item = next(c for c in checks if c["check"].startswith("裂变节日锁与中文字"))
    assert item["ok"] and "已识别 0 份拆解" in str(item["detail"])
    set_config(home, "plan.fission_locks", {"bad": True})
    item = next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"].startswith("裂变节日锁与中文字")
    )
    assert not item["ok"] and "fission_locks" in str(item["detail"])
    set_config(home, "plan.fission_locks", False)
    item = next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"].startswith("裂变节日锁与中文字")
    )
    assert not item["ok"] and "节日锁关着" in str(item["detail"])


def test_p05_task_helper_still_matches() -> None:
    """测试辅助：p05_task 写出来的改动能被 chinese_shortfall 读（防止辅助函数改了形状这里全假绿）。"""
    task = p05_task("S1", [("D49", ENGLISH_TO, "U05")])
    slot = {"forced": [{"unit_id": "U05", "unit_name": "标语", "chinese_text": ["福"]}]}
    assert planmod.chinese_shortfall(task, slot) is None
