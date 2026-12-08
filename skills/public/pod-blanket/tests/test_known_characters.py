"""既有角色原创化（2026-11-04）：S02K（P16）认出参考图里本身就是可识别既有角色的单元，之后每个裂变方向都
强制把它们整个换成原创主体（槽位 forced，三类槽位都有、不算在 FIELDS_PER_KIND 里），这些单元上的其他改动
不进组合池；P14 给每个单元几套原创主体、槽位轮流用；方向带 originalize 给 P06 / P07，二次大变化照抄父方向的。

起因：F102（圣诞夜惊魂群像）、F101（格林奇）的方向都要求原角色照留，和「不出现可识别的既有角色」冲突，
三十多个方向在 P06 被拦下。"""

from __future__ import annotations

import json

import pytest
from conftest import confirm_all, envelope, input_block, reopen, set_config
from podflow import cli, derive, subjects
from podflow.stages import known as knownmod
from podflow.stages import plan as planmod
from podflow.stages import seed as seedmod
from podflow.stages.common import variant_view
from podflow.util import loads
from podflow.worker import Worker
from test_small_swap import _swap_tasks
from test_subject_pairs import _home
from test_variant_rules import _chat_messages, _text

SUNBURST = "gpt-image-2.5-sunburst"
# 两只动物（一个组 + 两个成员单元）和一组星星：U01 全部动物、U02 高地牛、U03 小羊、U04 满屏星星
HERD = [
    {
        "object_id": "E01",
        "role": "subject",
        "attributes": {"species": "高地牛"},
        "visual_function": "左边主角",
    },
    {
        "object_id": "E02",
        "role": "subject",
        "attributes": {"species": "小羊"},
        "visual_function": "右边配角",
    },
    {
        "object_id": "E03",
        "role": "decoration",
        "attributes": {"category": "星星"},
        "visual_function": "左上点缀",
    },
    {
        "object_id": "E04",
        "role": "decoration",
        "attributes": {"category": "星星"},
        "visual_function": "右上点缀",
    },
]
COW_KING = {
    "unit_id": "U02",
    "source": "《测试动画》牛大王",
    "evidence": "金色长卷毛、弯角、红领巾",
}


def _ctx(home, fake, *, small: int = 3, big: int = 2, single: int = 1, known=True):
    _home(home, fake, objects=HERD)
    set_config(home, "plan.small_count", small)
    set_config(home, "plan.big_count", big)
    set_config(home, "plan.big_single_count", single)
    fake.p16_known = [dict(COW_KING)] if known else None
    return reopen(home)


def _family(ctx, seed_image) -> str:
    seed = seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, seed["seed_id"])
    family_id = out["steps"][-1]["family_id"]
    seedmod.decide_family(ctx, family_id, approve=True, by="tester")
    return family_id


def _forced(task: dict) -> list[dict]:
    return [cf for cf in task["changed_fields"] if cf.get("forced")]


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_known_units_keep_the_topmost() -> None:
    """组和它的成员都标了时只换组；只标了成员时换那几个成员；没标的不算。"""
    group = {"unit_id": "U01", "object_ids": ["E01", "E02"], "known": {"source": "x"}}
    cow = {"unit_id": "U02", "object_ids": ["E01"], "known": {"source": "x"}}
    sheep = {"unit_id": "U03", "object_ids": ["E02"], "known": {"source": "x"}}
    stars = {"unit_id": "U04", "object_ids": ["E03", "E04"]}
    assert [u["unit_id"] for u in planmod.known_units([group, cow, sheep, stars])] == [
        "U01"
    ]
    assert [u["unit_id"] for u in planmod.known_units([cow, sheep, stars])] == [
        "U02",
        "U03",
    ]
    assert planmod.known_units([stars]) == [] and planmod.known_units(None) == []


def test_analyze_records_known_units(home, fake, seed_image, capsys) -> None:
    """拆解后 S02K 只把角色 / 物件 / 文字单元给 P16；认出来的记进业务库，单元清单里带 known，seed show / known 都看得到。"""
    ctx = _ctx(home, fake)
    seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, "S01")
    assert "S02K" in [s["stage"] for s in out["steps"]]
    assert out["known_characters"] == ["U02 高地牛（《测试动画》牛大王）"]
    (units,) = fake.p16_inputs
    assert [u["unit_id"] for u in units] == ["U01", "U02", "U03"]
    assert {u["kind"] for u in units} == {"character"}
    rec = knownmod.get_record(ctx, "S01-A01")
    assert rec["unit_ids"] == ["U02"] and rec["source"] == knownmod.SOURCE_AUTO
    inv = {u["unit_id"]: u for u in subjects.inventory(ctx, "S01-A01")}
    assert inv["U02"]["known"]["source"] == COW_KING["source"]
    assert "known" not in inv["U01"] and "known" not in inv["U03"]
    code, shown = _cli(capsys, "seed", "show", "S01")
    assert code == 0 and shown["known_characters"]["known"][0]["unit_id"] == "U02"
    # 识别过的再跑不调模型；--force 重新识别
    code, again = _cli(capsys, "seed", "known", "S01")
    assert code == 0 and again["skipped"] and fake.stage_counts["P16"] == 1
    code, again = _cli(capsys, "seed", "known", "S01", "--force")
    assert code == 0 and fake.stage_counts["P16"] == 2


def test_p16_unknown_unit_is_sent_back(home, fake, seed_image) -> None:
    ctx = _ctx(home, fake)

    def respond(payload: dict) -> str:
        units = (
            [{"unit_id": "U09", "source": "x"}]
            if fake.stage_counts["P16"] == 1
            else [dict(COW_KING)]
        )
        return json.dumps(envelope("P16", {"known_units": units}), ensure_ascii=False)

    fake.overrides["P16"] = respond
    seedmod.add_seed(ctx, seed_image)
    seedmod.analyze(ctx, "S01")
    assert fake.stage_counts["P16"] == 2
    feedback = _text(_chat_messages(fake, "P16")[-1][-1]["content"])
    assert "U09" in feedback
    assert knownmod.get_record(ctx, "S01-A01")["unit_ids"] == ["U02"]


def test_p16_failure_does_not_block_analysis(home, fake, seed_image) -> None:
    ctx = _ctx(home, fake)
    fake.overrides["P16"] = lambda payload: "不是 JSON"
    seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, "S01")
    assert out["known_error"].startswith("StageOutputInvalid")
    assert out["steps"][-1]["stage"] == "S04"
    assert knownmod.get_record(ctx, "S01-A01") is None


def test_every_slot_swaps_the_known_unit(home, fake, seed_image) -> None:
    """三类槽位都带高地牛的强制换主体；高地牛和包含它的组上没有别的改动；方向带 originalize；批次记下几套原创主体。"""
    ctx = _ctx(home, fake)
    set_config(home, "plan.known_cast_count", 2)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 3, "big": 1, "combo": 1}
    for task in plan["accepted"]:
        (forced,) = _forced(task)
        assert forced["unit_id"] == "U02" and forced["field_id"] == "D09"
        others = [cf for cf in task["changed_fields"] if not cf.get("forced")]
        assert len(others) == planmod.FIELDS_PER_KIND[task["kind"]]
        assert not [cf for cf in others if cf.get("unit_id") in ("U01", "U02")]
    rows = ctx.db.q(
        "SELECT plan_json FROM variants WHERE batch_id = ?", (plan["batch_id"],)
    )
    for row in rows:
        vplan = loads(row["plan_json"])
        (orig,) = vplan["originalize"]
        assert orig["unit_id"] == "U02" and orig["drop_traits"] == COW_KING["evidence"]
        assert orig["to"] == _forced(vplan)[0]["to"]
    # P14：高地牛只要 2 套（+ 备用），带出处与特征；五个槽位轮流用这 2 套（普通换主体的单元照旧按次数要）
    (units,) = fake.p14_inputs
    unit = next(u for u in units if u["unit_id"] == "U02")
    assert all("known_character" not in u for u in units if u["unit_id"] != "U02")
    assert unit["known_character"] == {
        "source": COW_KING["source"],
        "evidence": COW_KING["evidence"],
    }
    assert unit["need"] == 2 + planmod.SWAP_SPARE
    given = [
        f["swap_to"]["name"]
        for g in fake.p05_groups
        for s in g["slots"]
        for f in s["fields"]
        if f.get("forced")
    ]
    assert len(given) == 5 and set(given) == {"高地牛新主体1", "高地牛新主体2"}
    # P05：每组带强制换主体的规则，那一处带要去掉的特征
    assert all(g["forced_rule"] == planmod.FORCED_RULE for g in fake.p05_groups)
    assert all(
        f["drop_traits"] == COW_KING["evidence"]
        for g in fake.p05_groups
        for s in g["slots"]
        for f in s["fields"]
        if f.get("forced")
    )
    batch = loads(
        ctx.db.scalar(
            "SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)
        )
    )
    (record,) = batch["known"]["units"]
    assert record["unit_id"] == "U02" and record["source"] == COW_KING["source"]
    assert record["casts"][:2] == ["高地牛新主体1", "高地牛新主体2"]
    # 预览同口径，不补做识别、不花钱
    preview = planmod.preview_slots(ctx, family_id)
    assert preview["known_units"][0]["unit_id"] == "U02"
    assert all(s["changes"][-1] == "高地牛·换成原创" for s in preview["slots"])


SLOGAN = {
    "object_id": "E05",
    "role": "text",
    "attributes": {"text": "MOO MOO"},
    "visual_function": "上方标语",
}
TEXT_UNITS = [
    {
        "unit_id": "U01",
        "name": "全部动物",
        "kind": "character",
        "object_ids": ["E01", "E02"],
        "parent": None,
        "salience": "large",
        "not_applicable": [],
        "en": "all the baby animals",
    },
    {
        "unit_id": "U02",
        "name": "高地牛",
        "kind": "character",
        "object_ids": ["E01"],
        "parent": "U01",
        "salience": "medium",
        "not_applicable": [],
        "en": "the highland cow on the left",
    },
    {
        "unit_id": "U03",
        "name": "小羊",
        "kind": "character",
        "object_ids": ["E02"],
        "parent": "U01",
        "salience": "medium",
        "not_applicable": [],
        "en": "the lamb on the right",
    },
    {
        "unit_id": "U04",
        "name": "满屏星星",
        "kind": "decoration",
        "object_ids": ["E03", "E04"],
        "parent": None,
        "salience": "medium",
        "not_applicable": [],
        "en": "all the little stars",
    },
    {
        "unit_id": "U05",
        "name": "上方标语",
        "kind": "text",
        "object_ids": ["E05"],
        "parent": None,
        "salience": "medium",
        "not_applicable": [],
        "en": "the slogan text at the top",
    },
]
CATCHPHRASE = {
    "unit_id": "U05",
    "source": "《测试动画》牛大王口头禅",
    "evidence": "上方「MOO MOO」",
}


def test_known_text_is_rewritten_in_every_slot(home, fake, seed_image) -> None:
    """作品关联文字（文字单元）：P16 能看到它；每个方向都强制改写（D49 文字内容，不走 P14），和角色的换主体一起；
    这段文字上的其他改动不再挑；originalize 带 kind text；P05 拿到文案库；P05 没写 unit_id 的那处 D49 照样认。"""
    _home(home, fake, objects=[*HERD, SLOGAN])
    set_config(home, "plan.small_count", 3)
    set_config(home, "plan.big_count", 2)
    set_config(home, "plan.big_single_count", 1)
    fake.p02_traits = {"layout_kind": "scene", "has_text": True}
    fake.p13_units = [dict(u) for u in TEXT_UNITS]
    fake.p16_known = [dict(COW_KING), dict(CATCHPHRASE)]
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    (units,) = fake.p16_inputs
    assert [u["unit_id"] for u in units] == ["U01", "U02", "U03", "U05"]

    def tasks(group: dict) -> list[dict]:
        from conftest import default_p05_tasks

        out = default_p05_tasks(fake, group)
        for cf in out[0]["changed_fields"]:
            if cf.get("unit_id") == "U05":
                cf.pop("unit_id")
        return out

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 3, "big": 1, "combo": 1}
    for task in plan["accepted"]:
        forced = {cf["unit_id"]: cf["field_id"] for cf in _forced(task)}
        assert forced == {"U02": "D09", "U05": planmod.REWRITE_FIELD}
        others = [cf for cf in task["changed_fields"] if not cf.get("forced")]
        assert len(others) == planmod.FIELDS_PER_KIND[task["kind"]]
        assert not [cf for cf in others if cf.get("unit_id") in ("U01", "U02", "U05")]
    rows = ctx.db.q(
        "SELECT plan_json FROM variants WHERE batch_id = ?", (plan["batch_id"],)
    )
    for row in rows:
        orig = {o["unit_id"]: o for o in loads(row["plan_json"])["originalize"]}
        assert orig["U05"]["kind"] == "text" and orig["U05"]["field_id"] == "D49"
        assert orig["U05"]["drop_traits"] == CATCHPHRASE["evidence"]
        assert orig["U02"]["kind"] == "character" and orig["U02"]["field_id"] == "D09"
    # 文字不要 P14 清单；P05 每组带文案库，文字那处是 forced、没有 swap_to
    assert all(u["unit_id"] != "U05" for units in fake.p14_inputs for u in units)
    assert all(g.get("text_bank") for g in fake.p05_groups)
    text_spots = [
        f
        for g in fake.p05_groups
        for s in g["slots"]
        for f in s["fields"]
        if f.get("forced") and f["unit_id"] == "U05"
    ]
    assert len(text_spots) == 5 and not any("swap_to" in f for f in text_spots)
    preview = planmod.preview_slots(ctx, family_id)
    assert all("上方标语·改写成原创" in s["changes"] for s in preview["slots"])
    assert all("高地牛·换成原创" in s["changes"] for s in preview["slots"])


def test_group_casts_are_not_clipped(home, fake, seed_image) -> None:
    """组单元的新主体按成员一一列：名字 / 英文按成员数放宽，不截成「…」（线上 B200：12 个角色的群像名单
    被截到 24 个字，P05 对不上成员，54 个槽位全跳过）。"""
    ctx = _ctx(home, fake, small=2, big=0)
    fake.p16_known = [
        {"unit_id": "U01", "source": "《测试动画》牛羊组合", "evidence": "x"}
    ]
    family_id = _family(ctx, seed_image)
    name = "披着红色长围巾的圆滚滚小北极熊、戴着毛线帽的小企鹅宝宝"
    en = (
        "a chubby baby polar bear wrapped in a long red scarf, " * 2
        + "and a tiny penguin chick"
    )
    assert len(name) > planmod.SWAP_NAME_CHARS and len(en) > planmod.SWAP_TEXT_CHARS
    fake.p14_result = lambda units: {
        "units": [
            {
                "unit_id": u["unit_id"],
                "candidates": [
                    {"name": name, "en": en, "features": "白毛红围巾；黑白羽毛"}
                ],
            }
            for u in units
        ]
    }
    planmod.plan_batch(ctx, family_id)
    given = [
        f["swap_to"]
        for g in fake.p05_groups
        for s in g["slots"]
        for f in s["fields"]
        if f.get("forced")
    ]
    assert given and all(g["name"] == name and g["en"] == en for g in given)
    assert planmod.swap_limits({"members": ["a"] * 12}) == (90, 560)
    assert planmod.swap_limits({}) == (planmod.SWAP_NAME_CHARS, planmod.SWAP_TEXT_CHARS)


def test_missing_forced_swap_drops_the_direction(home, fake, seed_image) -> None:
    """P05 漏写了强制换主体：这个方向丢掉（known_not_swapped），写了的照收。"""
    ctx = _ctx(home, fake, small=2, big=0)
    family_id = _family(ctx, seed_image)

    def tasks(group: dict) -> list[dict]:
        from conftest import default_p05_tasks

        out = default_p05_tasks(fake, group)
        # 槽位里除了强制那处没有别的换主体的：它的强制换主体不写 unit_id，照样算它的
        plain = [
            i
            for i, s in enumerate(group["slots"])
            if not any(
                f["field_id"] == "D09" and not f.get("forced") for f in s["fields"]
            )
        ]
        loose = plain[0]
        for cf in out[loose]["changed_fields"]:
            if cf.get("unit_id") == "U02":
                cf.pop("unit_id")
        missing = out[1 - loose]
        missing["changed_fields"] = [
            cf for cf in missing["changed_fields"] if cf.get("unit_id") != "U02"
        ]
        return out

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert len(plan["accepted"]) == 1
    assert [d["reason"] for d in plan["dropped"]] == ["known_not_swapped"]
    (forced,) = _forced(plan["accepted"][0])
    assert forced["unit_id"] == "U02" and forced["unit_key"] == "E01"


def test_rotated_casts_are_not_duplicate_swaps(home, fake, seed_image) -> None:
    """开着小变化换主体分组时：轮流用同一套原创主体的方向不算 duplicate_swap。"""
    ctx = _ctx(home, fake, small=4, big=0)
    set_config(home, "plan.small_swap_ratio", 0.5)
    set_config(home, "plan.known_cast_count", 1)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: _swap_tasks(group)
    plan = planmod.plan_batch(ctx, family_id)
    assert len(plan["accepted"]) == 4
    assert "duplicate_swap" not in [d["reason"] for d in plan["dropped"]]
    forced = {_forced(t)[0]["to"] for t in plan["accepted"]}
    assert forced == {"换成高地牛新主体1"}
    # 小羊（不是既有角色）照常走换主体分组，清单另算
    names = {u["unit_id"] for u in fake.p14_inputs[0]}
    assert names == {"U02", "U03"}


def test_p06_and_derived_get_originalize(home, fake, seed_image) -> None:
    """出图指令拿到 originalize；二次大变化照抄父方向的（in_base），底图里已经换好了。"""
    ctx = _ctx(home, fake, small=2, big=0)
    set_config(home, "plan.small_swap_ratio", 1.0)
    set_config(home, "plan.derived.enabled", True)
    set_config(home, "plan.derived.count", 1)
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
    confirm_all(ctx, plan)
    Worker(ctx, max_minutes=5).run()
    variant = input_block({"messages": _chat_messages(fake, "P06")[-1]}, "variant_job")
    assert variant["originalize"][0]["unit_id"] == "U02"
    assert variant_view(ctx, plan["accepted"][0]["variant_id"])["originalize"]
    (derived,) = derive.run_due(ctx)["planned"]
    row = ctx.db.q1(
        "SELECT plan_json FROM variants WHERE batch_id = ?", (derived["batch_id"],)
    )
    vplan = loads(row["plan_json"])
    (orig,) = vplan["originalize"]
    assert orig["unit_id"] == "U02" and orig["in_base"] is True
    assert "originalize" not in vplan["base"]
    # 二次大变化只改大字段，不再强制换（底图里已经换过）
    assert not _forced(vplan)


def test_manual_set_and_clear(home, fake, seed_image, capsys) -> None:
    """人工改：--set 只认角色 / 物件 / 文字单元，--clear 一个都不是；人改过的策划前不被自动识别覆盖。"""
    ctx = _ctx(home, fake)
    family_id = _family(ctx, seed_image)
    code, err = _cli(capsys, "seed", "known", "S01", "--set", "U04", "--by", "tester")
    assert code == 2 and "U04" in err["detail"]
    code, err = _cli(capsys, "seed", "known", "S01", "--set", "U03")
    assert code == 2 and "--by" in err["detail"]
    code, out = _cli(capsys, "seed", "known", "S01", "--set", "U03", "--by", "tester")
    assert code == 0 and [k["unit_id"] for k in out["known"]] == ["U03"]
    assert out["source"] == knownmod.SOURCE_MANUAL and out["decided_by"] == "tester"
    ctx = reopen(home)
    plan = planmod.plan_batch(ctx, family_id)
    assert {_forced(t)[0]["unit_id"] for t in plan["accepted"]} == {"U03"}
    assert fake.stage_counts["P16"] == 1
    confirm_all(ctx, plan)
    code, out = _cli(capsys, "seed", "known", "S01", "--clear", "--by", "tester")
    assert code == 0 and out["known"] == [] and out["checked"] is True
    plan = planmod.plan_batch(reopen(home), family_id)
    assert plan["accepted"] and not any(_forced(t) for t in plan["accepted"])


def test_switch_off_keeps_the_old_plan_and_backfills_when_on(
    home, fake, seed_image
) -> None:
    """plan.known_characters 关着：拆解不识别、策划不强制换；打开后第一次正式策划先补识别一次。"""
    _ctx(home, fake)
    set_config(home, "plan.known_characters", False)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    assert fake.stage_counts["P16"] == 0
    plan = planmod.plan_batch(ctx, family_id)
    assert not any(_forced(t) for t in plan["accepted"]) and plan["known"] is None
    assert fake.p14_inputs == []
    confirm_all(ctx, plan)
    set_config(home, "plan.known_characters", True)
    ctx = reopen(home)
    assert planmod.preview_slots(ctx, family_id)["known_units"] == []
    assert fake.stage_counts["P16"] == 0
    plan = planmod.plan_batch(ctx, family_id)
    assert fake.stage_counts["P16"] == 1
    assert plan["known"]["check"]["known"][0]["unit_id"] == "U02"
    assert all(_forced(t) for t in plan["accepted"])
    # 再关掉：识别结果留着，但策划不再用
    confirm_all(ctx, plan)
    set_config(home, "plan.known_characters", False)
    ctx = reopen(home)
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["accepted"] and not any(_forced(t) for t in plan["accepted"])
    assert knownmod.get_record(ctx, "S01-A01")["unit_ids"] == ["U02"]


def test_seed_known_cli_when_switched_off(home, fake, seed_image, capsys) -> None:
    _ctx(home, fake)
    set_config(home, "plan.known_characters", False)
    ctx = reopen(home)
    seedmod.add_seed(ctx, seed_image)
    seedmod.analyze(ctx, "S01")
    code, err = _cli(capsys, "seed", "known", "S01")
    assert code == 2 and "plan.known_characters" in err["detail"]
    code, out = _cli(capsys, "seed", "known", "S01", "--show")
    assert code == 0 and out["checked"] is False and out["enabled"] is False


@pytest.mark.parametrize("flags", [("--set", "U02", "--clear"), ("--clear", "--force")])
def test_seed_known_cli_rejects_mixed_flags(
    home, fake, seed_image, capsys, flags
) -> None:
    ctx = _ctx(home, fake)
    seedmod.add_seed(ctx, seed_image)
    seedmod.analyze(ctx, "S01")
    code, err = _cli(capsys, "seed", "known", "S01", *flags, "--by", "tester")
    assert code == 2
    assert "只能选一个" in err["detail"] or "不和" in err["detail"]
