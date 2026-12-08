"""模型只写 result 本体、不带公共外壳（2026-11-17 / 18 上游高峰时一千多次，三次重答都一样，拆解 / 策划因此失败）：
程序替它包上外壳；可选字段写成 null 的按没写处理；写了外壳字段却没写 result 的照旧退回重答。"""

from __future__ import annotations

import json

from conftest import default_result, envelope
from podflow import llm, schemas
from podflow.stages import seed as seedmod
from podflow.stages.common import get_seed
from podflow.util import loads
from test_p06_tolerance import _events
from test_pipeline import bootstrap


def _bare(stage: str, fake):
    return lambda payload: json.dumps(
        default_result(stage, payload, fake), ensure_ascii=False
    )


def test_bare_result_is_wrapped_without_asking_again(ctx, fake, seed_image) -> None:
    """线上 S540 / S553：P01 三次都只写 result 本体，以前判「缺少公共外壳」、拆解失败；现在包上外壳直接用。"""
    fake.overrides["P01"] = _bare("P01", fake)
    fake.overrides["P04"] = _bare("P04", fake)
    seedmod.add_seed(ctx, seed_image)
    out = seedmod.analyze(ctx, "S01")
    assert [s["stage"] for s in out["steps"]] == ["S01", "S02", "S03", "S04"]
    assert fake.stage_counts["P01"] == 1 and fake.stage_counts["P04"] == 1
    record = loads(get_seed(ctx, "S01")["seed_record_json"])
    assert (
        record["status"] == "complete"
        and record["unknowns"] == []
        and record["next_action"] == ""
    )
    repaired = _events(ctx, "stage_output_repaired")
    assert [r["stage"] for r in repaired] == ["P01", "P04"]
    assert all(r["wrapped"] is True and r["objects"] == 1 for r in repaired)
    assert _events(ctx, "stage_output_rejected") == []


def test_half_envelope_is_still_sent_back(ctx, fake, seed_image) -> None:
    """写了外壳字段（status 等）却没有 result：分不清哪些是结果，照旧退回重答。"""

    def respond(payload: dict) -> str:
        result = default_result("P01", payload, fake)
        if fake.stage_counts["P01"] == 1:
            return json.dumps({"status": "complete", **result}, ensure_ascii=False)
        return json.dumps(envelope("P01", result), ensure_ascii=False)

    fake.overrides["P01"] = respond
    seedmod.add_seed(ctx, seed_image)
    seedmod.analyze(ctx, "S01")
    assert fake.stage_counts["P01"] == 2
    (rejected,) = _events(ctx, "stage_output_rejected")
    assert rejected["stage"] == "P01" and rejected["errors"][0].startswith(
        llm.NO_ENVELOPE
    )
    assert _events(ctx, "stage_output_repaired") == []


def test_optional_nulls_in_a_bare_plan_are_dropped(ctx, fake, seed_image) -> None:
    """线上 11-17 P05 的样子：不带外壳，没用上的可选字段一律写 null（unit_id / unchanged / axis / task_type）。
    以前 503 份因此退回；现在当没写，不重答。"""

    def respond(payload: dict) -> str:
        result = default_result("P05", payload, fake)
        for task in result["tasks"]:
            task.update({"unchanged": None, "axis": None, "task_type": None})
            for item in task["brief"] + task["changed_fields"]:
                item.setdefault("unit_id", None)
        result.update({"skipped": None, "coverage_gaps": None})
        return json.dumps(result, ensure_ascii=False)

    fake.overrides["P05"] = respond
    plan = bootstrap(ctx, seed_image, limit=2)
    assert len(plan["accepted"]) == 2
    assert _events(ctx, "stage_output_rejected") == []
    notes = [
        n
        for e in _events(ctx, "stage_output_normalized")
        if e["stage"] == "P05"
        for n in e["notes"]
    ]
    assert notes and all(
        n.startswith("可选字段写成了 null，按没写处理：") for n in notes
    )
    for row in ctx.db.q("SELECT plan_json FROM variants"):
        stored = loads(row["plan_json"])
        assert stored.get("unchanged") is None and "unchanged" not in stored
        assert all("unit_id" not in item for item in stored["changed_fields"])


def test_nulls_only_dropped_where_optional_and_not_allowed() -> None:
    p01 = {
        "seed_id": "S01",
        "image_kind": "mockup",
        # bbox 认 null（oneOf）：留着
        "design_region": {"bbox": None, "estimated": True},
        "excluded_regions": [],
        "material_uncertainties": [],
        # 必填写成 null：照旧报错
        "readability": None,
        "rights_status": "unknown",
        "source_ref": "x",
    }
    assert schemas.drop_optional_nulls("P01", p01) == []
    assert p01["design_region"]["bbox"] is None and p01["readability"] is None
    env, errors, info = llm.parse_envelope(json.dumps(p01), "P01", "seed:S01")
    assert info["wrapped"] is True and env["status"] == "complete"
    assert [e for e in errors if e.startswith("$.result/readability")]

    item = {"field_id": "D09", "to": "小鹿", "unit_id": None}
    p05 = {
        "family_id": "F01",
        "tasks": [
            {
                "slot_id": "S1",
                "title": "换小鹿",
                "brief": [dict(item)],
                "changed_fields": [dict(item)],
                "acceptance_criteria": ["看得出是小鹿"],
                "unchanged": None,
            },
            {
                "slot_id": "S2",
                "title": "换小熊",
                "brief": [{"field_id": "D09", "to": "小熊"}],
                "changed_fields": [{"field_id": "D09", "to": "小熊"}],
                "acceptance_criteria": ["看得出是小熊"],
                # reason 认 null（类型里有 null）：留着
                "unchanged": [{"unit_id": "U02", "reason": None}],
            },
        ],
        "skipped": None,
    }
    env, errors, info = llm.parse_envelope(
        json.dumps(p05, ensure_ascii=False), "P05", "plan:B001"
    )
    assert errors == [] and info["wrapped"] is True
    assert info["notes"] == [
        "可选字段写成了 null，按没写处理：tasks/0/brief/0/unit_id、tasks/0/changed_fields/0/unit_id、"
        "tasks/0/unchanged、skipped"
    ]
    task = env["result"]["tasks"][0]
    assert (
        "unchanged" not in task
        and "unit_id" not in task["brief"][0]
        and "skipped" not in env["result"]
    )
    assert env["result"]["tasks"][1]["unchanged"] == [
        {"unit_id": "U02", "reason": None}
    ]
    assert llm._null_note([f"p{i}" for i in range(8)]).endswith("p5 等 8 处")


def test_which_schemas_accept_null() -> None:
    assert schemas._accepts_null({"type": ["string", "null"]})
    assert schemas._accepts_null({"type": "null"})
    assert schemas._accepts_null({"oneOf": [{"type": "null"}, {"type": "array"}]})
    assert schemas._accepts_null({"anyOf": [{"type": "string"}, {"enum": [None]}]})
    assert schemas._accepts_null({"enum": ["a", None]})
    assert schemas._accepts_null({"description": "什么限制都没写"})
    assert not schemas._accepts_null({"type": "string"})
    assert not schemas._accepts_null({"type": ["string", "array"]})
    assert not schemas._accepts_null({"enum": ["a", "b"]})
    assert not schemas._accepts_null({"const": "a"})
    assert not schemas._accepts_null({"oneOf": [{"type": "string"}, {"type": "array"}]})
