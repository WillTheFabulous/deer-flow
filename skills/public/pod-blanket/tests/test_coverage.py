"""覆盖改动（2026-11-06，plan.coverage）：小变化 / 三处组合不止改程序挑的锚点——槽位另带 coverage（这张图其余看得见的单元
和各自能改的字段），P05 按同一个构思给每个单元至少改一处；覆盖改动写进 changed_fields 并标 coverage，不进指纹、去重、
历史与简述（简述最后一行汇总）；被改到的单元不足 min_ratio 的方向退回重写一次，仍不够丢掉（low_coverage）；
开关关着时和以前一样。P05 另拿到底图（plan.p05_image）并写构思与联动自查。"""

from __future__ import annotations

import json
import random

import pytest
from conftest import confirm_all, domains, p05_task, reopen, set_config, slot_changes
from podflow import doctor, fields, subjects
from podflow.stages import plan as planmod
from podflow.stages.common import variant_view
from podflow.util import loads
from podflow.worker import Worker
from test_derived_big import SUNBURST, spawned  # noqa: F401
from test_small_swap import _swap_tasks
from test_subject_pairs import UNIT_VARIABLE, _family, _home, _info, _unit
from test_variant_rules import _chat_messages

# 三只动物（组 + 三个成员）、一根承托枝条、一组星星
SCENE = [
    {"object_id": "E01", "role": "subject", "attributes": {"species": "长颈鹿"}, "visual_function": "左"},
    {"object_id": "E02", "role": "subject", "attributes": {"species": "小象"}, "visual_function": "中"},
    {"object_id": "E03", "role": "subject", "attributes": {"species": "小熊"}, "visual_function": "右"},
    {"object_id": "E04", "role": "prop", "attributes": {"category": "枝条"}, "visual_function": "承托"},
    {"object_id": "E05", "role": "decoration", "attributes": {"category": "星星"}, "visual_function": "点缀"},
    {"object_id": "E06", "role": "decoration", "attributes": {"category": "星星"}, "visual_function": "点缀"},
]
SETTINGS = {"kinds": ("small", "combo"), "min_ratio": 0.7, "salience": ("large", "medium"), "per_call": 2}


def _cover_home(home, fake, *, objects=SCENE, min_ratio=0.7):
    """三只动物 + 枝条 + 星星；可变字段多加单元配色（D59），让承托枝条也有能改的字段。"""
    _home(home, fake, objects=objects)
    variable = (*UNIT_VARIABLE, "D59")
    fake.p02_variable = set(variable)
    fake.p04_domains = domains(variable)
    set_config(home, "plan.coverage", {"enabled": True, "min_ratio": min_ratio})
    set_config(home, "plan.small_count", 2)
    set_config(home, "plan.big_count", 0)
    return reopen(home)


def _cover_tasks(group: dict, *, skip: int = 0, unchanged: int = 0, tag: str = "换皮") -> list[dict]:
    """假 P05：锚点照槽位改，coverage 里的单元（跳过前 skip 个）各改第一个字段；前 unchanged 个写进 unchanged。"""
    out = []
    for slot in group["slots"]:
        anchors = slot_changes(slot, slot["slot_id"])
        changes = list(anchors)
        units = (slot.get("coverage") or {}).get("units") or []
        for c in units[skip:]:
            f = c["fields"][0]
            changes.append((f["field_id"], f"{c['unit']['name']}{f['label']}{tag}", c["unit_id"]))
        task = p05_task(slot["slot_id"], changes, title=f"换皮{slot['slot_id']}")
        task["brief"] = task["brief"][: len(anchors)]
        task["concept"] = f"{slot['slot_id']} 整组换成秋日装扮"
        task["coherence_checks"] = ["文字与主题：不涉及", "装饰道具与主题：星星换成落叶"]
        task["unchanged"] = [
            {"unit_id": c["unit_id"], "reason": "和构思相符"} for c in units[:unchanged]
        ]
        out.append(task)
    return out


def test_coverage_settings_and_doctor(home) -> None:
    """plan.coverage：缺省关着；开着时 kinds / min_ratio / salience / per_call 都要合法；doctor 写清模式。"""
    ctx = reopen(home)
    assert planmod.coverage_settings(ctx) is None
    assert "覆盖改动关着" in doctor._coverage_checks(ctx)[0]["detail"]
    set_config(home, "plan.coverage", {"enabled": True})
    ctx = reopen(home)
    assert planmod.coverage_settings(ctx) == SETTINGS
    detail = doctor._coverage_checks(ctx)[0]["detail"]
    assert "小变化 / 三处组合带覆盖改动" in detail and "70%" in detail
    assert "P05 看图策划" in detail
    for key, value in (
        ("kinds", ["big"]),
        ("min_ratio", 0),
        ("min_ratio", 1.5),
        ("salience", ["tiny"]),
        ("per_call", 0),
    ):
        set_config(home, "plan.coverage", {"enabled": True, key: value})
        with pytest.raises(planmod.ConfigError, match=f"plan.coverage.{key}"):
            planmod.coverage_settings(reopen(home))
        assert doctor._coverage_checks(reopen(home))[0]["ok"] is False
    set_config(home, "plan.coverage", {"enabled": True})
    set_config(home, "plan.p05_image", False)
    assert "P05 不附图" in doctor._coverage_checks(reopen(home))[0]["detail"]
    assert planmod.coverage_need(6, 0.7) == 5 and planmod.coverage_need(0, 0.7) == 0
    assert planmod.coverage_need(3, 1.0) == 3 and planmod.coverage_need(10, 0.7) == 7


def test_slot_coverage_excludes_anchors_members_swap_and_elements() -> None:
    """覆盖池：锚点占住的单元（同一个、成员重叠）不进；组进了成员不单独进；小档不进；
    换主体、增删元素、整幅字段不是覆盖字段；没有能改字段的单元不进。"""
    group = _unit("U01", "全部动物", "character", ["E01", "E02", "E03"], "large")
    giraffe = _unit("U02", "长颈鹿", "character", ["E01"], "medium", "U01")
    elephant = _unit("U03", "小象", "character", ["E02"], "medium", "U01")
    branch = _unit("U04", "枝条", "prop", ["E04"], "medium")
    stars = _unit("U05", "星星", "decoration", ["E05", "E06"], "medium")
    tiny = _unit("U06", "角落小花", "decoration", ["E07"], "small")
    units = [group, giraffe, elephant, branch, stars, tiny]
    pool = subjects.pair_pool(
        units, [_info(f) for f in ("D09", "D11", "D17", "D20", "D37", "D59", "D63")]
    )
    by = {p["pair_id"]: p for p in pool}
    # 锚点在组上：成员都被占住，剩枝条与星星
    cover = planmod.slot_coverage([by["U01:D09"], by["canvas:D37"]], pool, units, SETTINGS)
    assert [c["unit_id"] for c in cover["units"]] == ["U04", "U05"]
    assert cover["need"] == 2 and cover["max_unchanged"] == 0
    assert all("D09" not in c["fields"] and "D63" not in c["fields"] for c in cover["units"])
    assert "D59" in cover["units"][1]["fields"]
    # 锚点在一个成员上：组被占住，另一个成员单独进
    cover = planmod.slot_coverage([by["U02:D20"]], pool, units, SETTINGS)
    assert [c["unit_id"] for c in cover["units"]] == ["U03", "U04", "U05"]
    assert cover["need"] == 3
    # 没有锚点占住动物：组进、成员不单独进；角色单元上换主体（D09）不是覆盖字段，表情 / 穿戴是
    cover = planmod.slot_coverage([by["canvas:D37"]], pool, units, SETTINGS)
    assert [c["unit_id"] for c in cover["units"]] == ["U01", "U04", "U05"]
    assert set(cover["units"][0]["fields"]) == {"D17", "D20", "D59"}
    # 显著度只收大档时只剩组
    only_large = {**SETTINGS, "salience": ("large",)}
    assert [c["unit_id"] for c in planmod.slot_coverage([], pool, units, only_large)["units"]] == ["U01"]
    # 全被占住：没有覆盖池
    assert planmod.slot_coverage([by["U01:D09"], by["U04:D59"], by["U05:D11"]], pool, units, SETTINGS) is None
    # 给 P05 的写法：单元信息 + 字段短名与 small_change，不带 current / options
    prompt = planmod.coverage_for_prompt(planmod.slot_coverage([by["canvas:D37"]], pool, units, SETTINGS))
    assert prompt["need"] == 3 and prompt["units"][0]["unit"]["name"] == "全部动物"
    field = prompt["units"][0]["fields"][0]
    assert set(field) <= {"field_id", "label", "small_change", "layout_change"}
    assert field["small_change"] == fields.small_change(field["field_id"])


def _slot_with_coverage(units, pool_fids, anchor_ids, *, kind="small", min_ratio=0.7):
    pool = subjects.pair_pool(units, [_info(f) for f in pool_fids])
    by = {p["pair_id"]: p for p in pool}
    anchors = [by[i] for i in anchor_ids]
    cover = planmod.slot_coverage(anchors, pool, units, {**SETTINGS, "min_ratio": min_ratio})
    return {
        "slot_id": "S1",
        "kind": kind,
        "field_ids": [p["field_id"] for p in anchors],
        "fields": anchors,
        "pairs": anchors,
        "unit_ids": [p["unit_id"] for p in anchors],
        "swap": False,
        "coverage": cover,
    }


def test_fit_task_keeps_coverage_changes_and_drops_low_coverage() -> None:
    """核对方向：锚点照旧对上；落在覆盖池上的改动收下、标 coverage 并补单元信息；池外的小变化丢掉、三处组合转联动；
    unchanged 只留覆盖池里没改到的；被改到的不足 need 丢 low_coverage。"""
    group = _unit("U01", "全部动物", "character", ["E01", "E02"], "large")
    branch = _unit("U04", "枝条", "prop", ["E04"], "medium")
    stars = _unit("U05", "星星", "decoration", ["E05"], "medium")
    units = [group, branch, stars]
    slot = _slot_with_coverage(units, ("D09", "D11", "D20", "D37", "D59"), ["U01:D09", "canvas:D37"])
    assert [c["unit_id"] for c in slot["coverage"]["units"]] == ["U04", "U05"]

    def task(*extra, unchanged=()):
        return {
            "slot_id": "S1",
            "title": "秋日",
            "brief": [],
            "changed_fields": [
                {"unit_id": "U01", "field_id": "D09", "from": "动物", "to": "换成狐狸"},
                {"unit_id": "canvas", "field_id": "D37", "from": "暖", "to": "秋日暖棕"},
                *extra,
            ],
            "unchanged": list(unchanged),
            "acceptance_criteria": ["x"],
        }

    full = task(
        {"unit_id": "U04", "field_id": "D59", "to": "枝条换成深棕"},
        {"unit_id": "U05", "field_id": "D11", "to": "星星换成落叶"},
        {"unit_id": "U05", "field_id": "D11", "to": "重复的一条"},
        {"unit_id": "U05", "field_id": "D09", "to": "池外：装饰不能换主体"},
        unchanged=[{"unit_id": "U05", "reason": "其实改了"}, {"unit_id": "U99", "reason": "不存在"}],
    )
    assert planmod._fit_task(full, slot) is None
    covered = planmod.cover_changes(full["changed_fields"])
    assert [(c["unit_id"], c["field_id"]) for c in covered] == [("U04", "D59"), ("U05", "D11")]
    assert covered[0]["unit_name"] == "枝条" and covered[0]["unit_en"] == "the 枝条"
    assert covered[0]["unit_key"] == "E04" and covered[0]["coverage"] is True
    assert [c["field_id"] for c in planmod.anchor_changes(full["changed_fields"])] == ["D09", "D37"]
    assert full["extra_fields_dropped"] == ["D11", "D09"] and "coupled_changes" not in full
    assert full["unchanged"] == [] and full["coverage"] == {
        "units": 2,
        "changed": 2,
        "need": 2,
        "unchanged": 0,
    }
    # 只改到一个覆盖单元（需要两个）：丢掉，记录里看得到改到几个
    short = task({"unit_id": "U04", "field_id": "D59", "to": "枝条换成深棕"}, unchanged=[{"unit_id": "U05", "reason": "和构思相符"}])
    assert planmod._fit_task(short, slot) == planmod.LOW_COVERAGE
    assert short["coverage"]["changed"] == 1 and short["unchanged"][0]["unit_name"] == "星星"
    # 阈值放宽到一半：一个就够，unchanged 留下来
    loose = _slot_with_coverage(units, ("D09", "D11", "D20", "D37", "D59"), ["U01:D09", "canvas:D37"], min_ratio=0.5)
    short = task({"unit_id": "U04", "field_id": "D59", "to": "枝条换成深棕"}, unchanged=[{"unit_id": "U05", "reason": "和构思相符"}])
    assert planmod._fit_task(short, loose) is None
    assert short["unchanged"] == [{"unit_id": "U05", "unit_name": "星星", "reason": "和构思相符"}]
    # 三处组合：池外的改动照旧转成联动改动
    combo = _slot_with_coverage(units, ("D09", "D11", "D20", "D37", "D59"), ["U01:D09", "canvas:D37", "U04:D59"], kind="combo")
    assert [c["unit_id"] for c in combo["coverage"]["units"]] == ["U05"]
    t = task(
        {"unit_id": "U04", "field_id": "D59", "to": "枝条换成深棕"},
        {"unit_id": "U05", "field_id": "D11", "to": "星星换成落叶"},
        {"unit_id": "U05", "field_id": "D09", "to": "池外"},
    )
    assert planmod._fit_task(t, combo) is None
    assert t["coupled_changes"] == ["主体随之改成：池外"]
    # 没有覆盖池的槽位：unchanged 不留
    plain = {**slot}
    plain.pop("coverage")
    t = task(unchanged=[{"unit_id": "U05", "reason": "x"}])
    assert planmod._fit_task(t, plain) is None and "unchanged" not in t


def test_hash_signature_and_brief_only_count_anchors() -> None:
    """指纹与方向签名只看锚点：同样的锚点、不同的覆盖改动算同一个方向；简述锚点逐条、覆盖改动汇总成最后一行。"""
    anchors = [
        {"unit_id": "U01", "unit_key": "E01+E02", "unit_name": "全部动物", "field_id": "D09", "from": "动物", "to": "换成狐狸"},
        {"unit_id": "canvas", "field_id": "D37", "from": "暖", "to": "秋日暖棕"},
    ]
    covers = [
        {"unit_id": "U04", "unit_key": "E04", "unit_name": "枝条", "field_id": "D59", "to": "深棕", "coverage": True},
        {"unit_id": "U05", "unit_key": "E05", "unit_name": "星星", "field_id": "D11", "to": "落叶", "coverage": True},
    ]
    a = {"title": "秋日", "brief": [], "changed_fields": anchors}
    b = {"title": "秋日", "brief": [], "changed_fields": anchors + covers}
    assert planmod.plan_hash("F01", a) == planmod.plan_hash("F01", b)
    assert planmod.direction_signature(a) == planmod.direction_signature(b)
    brief = planmod.reconcile_brief(b)["brief"]
    assert [x.get("field_id") for x in brief] == ["D09", "D37", None]
    assert brief[-1] == {
        "aspect": "其余",
        "from": "照原图",
        "to": "另 2 处随构思换（单元配色、背景装饰）",
        "coverage": True,
    }
    assert planmod.brief_line(brief[-1]) == "其余：照原图 → 另 2 处随构思换（单元配色、背景装饰）"
    assert planmod.reconcile_brief(a)["brief"][-1]["field_id"] == "D37"
    assert [f["field_id"] for f in planmod._base_changes(b)] == ["D09", "D37", "D59", "D11"]
    assert planmod._base_changes(b)[2]["coverage"] is True and "coverage" not in planmod._base_changes(b)[0]


def test_plan_batch_with_coverage(home, fake, seed_image) -> None:
    """端到端：槽位带 coverage、P05 拿到覆盖规则与参考图；覆盖改动进 changed_fields 与 base.changes，不进历史；
    卡片与候选表看到构思和「其余」一行；预览写出每个槽位的覆盖池。"""
    ctx = _cover_home(home, fake)
    family_id = _family(ctx, seed_image)
    preview = planmod.preview_slots(ctx, family_id)
    assert preview["coverage"]["min_ratio"] == 0.7
    assert preview["coverage"]["kinds"] == ["小变化", "三处组合"]
    # 锚点占满了看得见的单元的槽位没有覆盖池；这张图六个单元，至少有一个槽位带
    assert preview["coverage"]["slots"] and set(preview["coverage"]["slots"]) <= {"S1", "S2"}
    assert all(
        ("coverage" in s) == (s["slot_id"] in preview["coverage"]["slots"])
        for s in preview["slots"]
    )
    assert all("其余" in v and "至少改" in v for v in preview["coverage"]["slots"].values())
    fake.p05_tasks = _cover_tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 2}
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    assert group["coverage_rule"] == planmod.COVERAGE_RULE
    assert group["coverage"] == {"min_ratio": 0.7}
    covered_slots = [s for s in group["slots"] if s.get("coverage")]
    assert covered_slots
    for slot in covered_slots:
        assert slot["coverage"]["need"] >= 1 and slot["coverage"]["units"]
        assert all(set(u) == {"unit_id", "unit", "fields"} for u in slot["coverage"]["units"])
        assert set(slot["coverage"]) == {"need", "max_unchanged", "units"}
    # 带 coverage 的槽位每次 P05 写 2 个（plan.coverage.per_call），两个小变化刚好一组
    assert fake.stage_counts["P05"] == 1
    # P05 看到参考图：user 消息里带一张附图，标签写是底图
    (messages,) = _chat_messages(fake, "P05")
    parts = messages[1]["content"]
    assert sum(1 for p in parts if p.get("type") == "image_url") == 1
    assert any("底图（参考图）" in p.get("text", "") for p in parts if p.get("type") == "text")
    covered_ids = {s["slot_id"] for s in covered_slots}
    rows = ctx.db.q("SELECT plan_json FROM variants WHERE batch_id = ?", (plan["batch_id"],))
    assert len(rows) == 2
    for row in rows:
        vplan = loads(row["plan_json"])
        assert vplan["concept"].endswith("秋日装扮")
        assert vplan["coherence_checks"][0].startswith("文字与主题")
        view = variant_view(ctx, vplan["variant_id"])
        assert view["concept"] == vplan["concept"]
        assert len(view["changed_fields"]) == len(vplan["changed_fields"])
        if vplan["slot_id"] not in covered_ids:
            assert "coverage" not in vplan and "unchanged" not in vplan
            continue
        covered = planmod.cover_changes(vplan["changed_fields"])
        assert covered and vplan["coverage"]["changed"] >= vplan["coverage"]["need"]
        assert all(c["unit_name"] and c["unit_key"] for c in covered)
        assert vplan["brief"][-1]["aspect"] == "其余" and vplan["unchanged"] == []
        assert view["coverage"] == vplan["coverage"]
    stored = loads(ctx.db.q1("SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],))["plan_json"])
    assert stored["coverage"]["min_ratio"] == 0.7 and stored["coverage"]["low_coverage"] == 0
    assert set(stored["coverage"]["slots"]) == covered_ids
    assert set(stored["coverage"]["changed"]) == covered_ids
    assert all("/" in v for v in stored["coverage"]["changed"].values())
    # 历史只算锚点：做过的方向里没有覆盖改动，字段历史里没有覆盖字段
    records = planmod.direction_records(ctx, family_id)
    assert all(not planmod.cover_changes(r["changed_fields"]) for r in records)
    assert all(len(r["changed_fields"]) == 2 for r in records)
    done = planmod.field_history(records)
    cover_fids = {c["field_id"] for r in rows for c in planmod.cover_changes(loads(r["plan_json"])["changed_fields"])}
    anchor_fids = {c["field_id"] for r in records for c in r["changed_fields"]}
    assert not (cover_fids - anchor_fids) & set(done)
    # 挑选卡：段标题写锚点 + 换皮，每个方向先一行构思
    from podflow import ui

    card = json.dumps(ui.directions_view(ctx, plan["batch_id"]), ensure_ascii=False)
    assert "两处锚点 + 其余单元换皮" in card and "构思：" in card and "其余：照原图 →" in card


def test_low_coverage_is_retried_once_then_dropped(home, fake, seed_image) -> None:
    """覆盖改动不够：第一次退回重写（带说明），第二次够了就收；一直不够的丢掉（low_coverage），批次里记个数。"""
    ctx = _cover_home(home, fake, min_ratio=1.0)
    family_id = _family(ctx, seed_image)
    calls = {"n": 0}

    def tasks(group):
        calls["n"] += 1
        return _cover_tasks(group, skip=99 if calls["n"] == 1 else 0)

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 2} and fake.stage_counts["P05"] == 2
    (first, second) = _chat_messages(fake, "P05")
    assert len(first) == 2 and len(second) == 4
    feedback = second[-1]["content"]
    assert "coverage" in feedback and "至少要改到" in feedback and "没改到：" in feedback
    for row in ctx.db.q("SELECT plan_json FROM variants WHERE batch_id = ?", (plan["batch_id"],)):
        assert planmod.cover_changes(loads(row["plan_json"])["changed_fields"])


def test_always_low_coverage_drops_the_direction(home, fake, seed_image) -> None:
    """一直只改锚点：重写一次后仍然不够，方向丢掉（low_coverage），批次里记个数与改到几个，槽位进缺口。"""
    ctx = _cover_home(home, fake, min_ratio=1.0)
    family_id = _family(ctx, seed_image)
    fake.p05_tasks = lambda group: _cover_tasks(group, skip=99)
    plan = planmod.plan_batch(ctx, family_id)
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    covered = {s["slot_id"] for s in group["slots"] if s.get("coverage")}
    assert covered and fake.stage_counts["P05"] == 2
    # 带覆盖池的槽位都丢了，没有覆盖池的（锚点占满了单元）照常收下
    assert plan["counts"].get("small", 0) == 2 - len(covered)
    stored = loads(ctx.db.q1("SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],))["plan_json"])
    assert stored["coverage"]["low_coverage"] == len(covered) and stored["coverage"]["changed"] == {}
    assert {d["reason"] for d in stored["dropped"]} == {planmod.LOW_COVERAGE}
    assert all(d["coverage"]["changed"] == 0 for d in stored["dropped"])
    assert {g["slot_id"] for g in stored["coverage_gaps"]} == covered


def test_coverage_off_keeps_old_behaviour(home, fake, seed_image) -> None:
    """开关关着：槽位不带 coverage、P05 组里没有覆盖规则、多写的改动照旧丢掉；预览里没有 coverage。"""
    _home(home, fake, objects=SCENE)
    set_config(home, "plan.small_count", 2)
    set_config(home, "plan.big_count", 0)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    assert "coverage" not in planmod.preview_slots(ctx, family_id)
    fake.p05_tasks = lambda group: [
        {**t, "changed_fields": t["changed_fields"] + [{"unit_id": "U05", "field_id": "D11", "to": "多写的"}]}
        for t in _cover_tasks(group)
    ]
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 2}
    group = next(g for g in fake.p05_groups if g["kind"] == "small")
    assert "coverage_rule" not in group and all("coverage" not in s for s in group["slots"])
    for row in ctx.db.q("SELECT plan_json FROM variants"):
        vplan = loads(row["plan_json"])
        assert len(vplan["changed_fields"]) == 2 and "coverage" not in vplan
        assert vplan["extra_fields_dropped"] and "unchanged" not in vplan


def test_p05_image_switch_and_derived_bases(home, fake, seed_image) -> None:
    """plan.p05_image 关着：P05 不附图；二次大变化附各槽位的底图（标签写槽位号），底图读不到时记原因、照常策划；
    父方向的覆盖改动进 base.changes（标 coverage、排在锚点后）。"""
    _home(home, fake)
    set_config(home, "plan.coverage", {"enabled": True, "min_ratio": 0.5})
    set_config(home, "plan.small_swap_ratio", 1.0)
    set_config(home, "plan.small_count", 2)
    set_config(home, "plan.big_count", 0)
    set_config(home, "plan.derived.enabled", True)
    set_config(home, "plan.derived.count", 2)
    set_config(home, "image_generation.fanout", [{"model": SUNBURST, "n": 1, "enabled": True}])
    set_config(home, "image_generation.i2i_edit", False)
    set_config(home, "plan.p05_image", False)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)

    def tasks(group):
        out = _swap_tasks(group)
        for task, slot in zip(out, group["slots"]):
            for c in (slot.get("coverage") or {}).get("units") or []:
                f = c["fields"][0]
                task["changed_fields"].append(
                    {"unit_id": c["unit_id"], "field_id": f["field_id"], "from": "原样", "to": f"{c['unit']['name']}随之换"}
                )
        return out

    fake.p05_tasks = tasks
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["counts"] == {"small": 2}
    (messages,) = _chat_messages(fake, "P05")
    assert not any(p.get("type") == "image_url" for p in messages[1]["content"])
    assert any("见附图：无" in p.get("text", "") for p in messages[1]["content"])
    confirm_all(ctx, plan)
    Worker(ctx, max_minutes=5).run()
    set_config(home, "plan.p05_image", True)
    ctx = reopen(home)
    fake.p05_tasks = None
    fake.requests.clear()
    derived = planmod.plan_derived(ctx, plan["batch_id"])
    assert derived["counts"]["derived"] == 2
    (messages,) = _chat_messages(fake, "P05")
    images = [p for p in messages[1]["content"] if p.get("type") == "image_url"]
    labels = [p["text"] for p in messages[1]["content"] if p.get("type") == "text" and "的底图：" in p.get("text", "")]
    assert len(images) == 2 and len(labels) == 2 and all("槽位 D" in t for t in labels)
    group = next(g for g in fake.p05_groups if g["kind"] == "derived")
    for slot in group["slots"]:
        changes = slot["base"]["changes"]
        assert changes[0]["field_id"] == "D09" and "coverage" not in changes[0]
        covered = [c for c in changes if c.get("coverage")]
        assert covered and all(len(c["to"]) <= planmod.COVER_CHANGE_CHARS for c in covered)
        assert changes.index(covered[0]) > 0
    # 底图读不到：记原因、不附图、照常策划
    errors: dict[str, str] = {}
    fake_group = {"slots": [{"slot_id": "D1", "base": {"asset_id": "IMG99999", "title": "x"}}]}
    assert planmod.derived_plan_images(ctx, fake_group, errors) == [] and "D1" in errors
    assert "IMG99999" in errors["D1"]


def test_groups_chunk_covered_slots_smaller() -> None:
    """带 coverage 的那类槽位每块最多 cover_per_call 个，别的类照 per_call。"""
    slots = {
        "slots": [
            {"slot_id": f"S{i}", "kind": "small", "coverage": {"units": []}} for i in range(1, 6)
        ]
        + [{"slot_id": f"B{i}", "kind": "big"} for i in range(1, 6)]
    }
    groups = planmod._groups(slots, None, None, per_call=4, cover_per_call=2)
    sizes = {g["key"]: len(g["slots"]) for g in groups}
    assert sizes == {"small:1": 2, "small:2": 2, "small:3": 1, "big:1": 4, "big:2": 1}
    groups = planmod._groups(slots, None, None, per_call=4)
    assert {g["key"]: len(g["slots"]) for g in groups} == {"small:1": 4, "small:2": 1, "big:1": 4, "big:2": 1}


def test_combo_slots_get_coverage_too(home, fake, seed_image) -> None:
    """三处组合同样带覆盖池（kinds 缺省 small + combo）；只开 small 时三处组合不带。"""
    _cover_home(home, fake)
    set_config(home, "plan.small_count", 1)
    set_config(home, "plan.big_count", 3)
    set_config(home, "plan.big_single_count", 0)
    ctx = reopen(home)
    family_id = _family(ctx, seed_image)
    fam = planmod.planning_family(ctx, family_id)
    combos = [
        s
        for seed in range(4)
        for s in planmod.plan_slots(ctx, fam, rng=random.Random(seed))["slots"]
        if s["kind"] == "combo"
    ]
    covered = [s for s in combos if s.get("coverage")]
    assert combos and covered
    # 覆盖池里的单元和锚点不重叠（同一个单元、组与成员都不行）
    for s in covered:
        anchors = {o for p in s["pairs"] for o in p["objects"]}
        assert all(not (set(c["objects"]) & anchors) for c in s["coverage"]["units"])
    set_config(home, "plan.coverage", {"enabled": True, "kinds": ["small"]})
    ctx = reopen(home)
    out = planmod.plan_slots(ctx, planmod.planning_family(ctx, family_id), rng=random.Random(1))
    assert all("coverage" not in s for s in out["slots"] if s["kind"] == "combo")
    assert out["coverage"]["kinds"] == ("small",)
