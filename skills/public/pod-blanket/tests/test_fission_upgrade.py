"""裂变一轮 50 张升级：Pattern DNA 条目、出图方式 2:1 抽签、每方向单 mode、round_image_cap，
S06 按方向的出图方式核对槽位、DNA 与 P05 同时编译、编译没做成时补一批 DNA。"""

from __future__ import annotations

import datetime as dt
import json
import random
import time

import httpx
import pytest
from conftest import EDIT_MODELS, FANOUT_MODELS, reopen, set_config, use_small
from podflow import auto_retry, directions, dna_backfill, doctor, http, ui
from podflow import dna as dnamod
from podflow.stages import job as jobmod
from podflow.stages.common import StageError, get_job, variant_modes
from podflow.stages import plan as planmod
from podflow.stages import seed as seedmod
from podflow.util import dumps, iso, loads, parse_iso, utcnow
from test_temu import spawned  # noqa: F401 - 夹具

RATIO = {"i2i": 2, "t2i": 1}


def test_dna_build_tasks_six_items() -> None:
    compiled = {
        "target_model": "gpt_image_25_sunburst",
        "items": [
            {
                "similarity_level": lv,
                "generation_mode": md,
                "gen_mode": "i2i" if "plus" in md else "t2i",
                "prompt": f"p-{lv}-{md}",
                "fallback": False,
            }
            for lv in ("low", "medium", "high")
            for md in (
                "dna_only_generation",
                "dna_plus_reference_image_generation",
            )
        ],
    }
    tasks = dnamod.build_dna_tasks(compiled)
    assert len(tasks) == 6
    assert {t["slot_id"] for t in tasks} == {f"N{i:02d}" for i in range(1, 7)}
    assert all(t["kind"] == "dna" and t["task_type"] == "dna" for t in tasks)
    assert sum(1 for t in tasks if t["gen_mode"] == "i2i") == 3
    assert sum(1 for t in tasks if t["gen_mode"] == "t2i") == 3
    assert planmod.direction_tag("dna", ["中相似 · 图生图链路"], "dna").startswith(
        "大变化 · "
    )


def test_assign_gen_modes_ratio_and_small_fixed() -> None:
    # 模拟适中档主批：DNA6 + S9 + B22 = 37；目标 2:1 → want_i2i=25
    tasks = []
    for i in range(3):
        tasks.append({"kind": "dna", "gen_mode": "i2i", "slot_id": f"Ni{i}"})
    for i in range(3):
        tasks.append({"kind": "dna", "gen_mode": "t2i", "slot_id": f"Nt{i}"})
    for i in range(9):
        tasks.append({"kind": "small", "task_type": "small", "slot_id": f"S{i}"})
    for i in range(22):
        tasks.append({"kind": "big", "task_type": "big", "slot_id": f"B{i}"})
    summary = dnamod.assign_gen_modes(
        tasks,
        ratio_i2i=2,
        ratio_t2i=1,
        rights_restricted=False,
        rng=random.Random(0),
    )
    assert summary["total"] == 37
    assert summary["want_i2i"] == 25
    assert summary["i2i"] == 25 and summary["t2i"] == 12
    assert all(t["gen_mode"] == "i2i" for t in tasks if t["kind"] == "small")


def test_assign_gen_modes_restricted_forces_t2i() -> None:
    tasks = [
        {"kind": "dna", "gen_mode": "i2i", "slot_id": "N1"},
        {"kind": "small", "task_type": "small", "slot_id": "S1"},
        {"kind": "big", "task_type": "big", "slot_id": "B1"},
        {"kind": "big", "task_type": "big", "slot_id": "B2"},
    ]
    summary = dnamod.assign_gen_modes(
        tasks,
        ratio_i2i=2,
        ratio_t2i=1,
        rights_restricted=True,
        rng=random.Random(1),
    )
    assert summary["i2i"] == 0 and summary["t2i"] == 4
    assert all(t["gen_mode"] == "t2i" for t in tasks)


def test_variant_modes_respects_gen_mode(home) -> None:
    ctx = reopen(home)
    assert variant_modes(ctx, {"task_type": "big", "gen_mode": "i2i"}) == ["i2i"]
    assert variant_modes(ctx, {"task_type": "big", "gen_mode": "t2i"}) == ["t2i"]
    # 旧方向没有 gen_mode：仍可能双开
    assert variant_modes(ctx, {"task_type": "big"}) == ["t2i", "i2i"]
    assert variant_modes(
        ctx,
        {
            "kind": "dna",
            "dna": {"generation_mode": "dna_plus_reference_image_generation"},
        },
    ) == ["i2i"]


def test_round_image_cap(home) -> None:
    set_config(home, "plan.round_image_cap", 50)
    ctx = reopen(home)
    dnamod.assert_round_cap(ctx, 50, where="ok")
    with pytest.raises(StageError, match="round_image_cap"):
        dnamod.assert_round_cap(ctx, 51, where="overflow")
    set_config(home, "plan.round_image_cap", 0)
    assert dnamod.round_image_cap(reopen(home)) is None


def test_mode_ratio_and_dna_settings(home) -> None:
    ctx = reopen(home)
    assert dnamod.dna_settings(ctx) is None
    # mode_ratio 写成 null = 不抽签（回退用；测试的默认配置这样写着，只删掉键会用样例的 2:1）
    assert dnamod.mode_ratio(ctx) is None
    tasks = [{"kind": "dna", "gen_mode": "i2i"}, {"kind": "big", "task_type": "big"}]
    summary = dnamod.assign_gen_modes(
        tasks, ratio_i2i=None, ratio_t2i=None, rights_restricted=True, rng=random.Random(0)
    )
    assert summary["disabled"] and [t.get("gen_mode") for t in tasks] == ["t2i", None]
    assert dnamod.backfill_settings(ctx) == {"enabled": True}
    set_config(
        home,
        "plan.dna",
        {
            "enabled": True,
            "levels": ["low", "medium", "high"],
            "modes": [
                "dna_only_generation",
                "dna_plus_reference_image_generation",
            ],
        },
    )
    set_config(home, "plan.mode_ratio", {"i2i": 2, "t2i": 1})
    ctx = reopen(home)
    s = dnamod.dna_settings(ctx)
    assert s is not None and s["count"] == 6
    assert s["output_intent"] == "auto"
    assert dnamod.mode_ratio(ctx) == (2, 1)


def test_dna_output_intent_rejects_unknown_value(home) -> None:
    set_config(home, "plan.dna", {"enabled": True, "output_intent": "tile"})
    with pytest.raises(dnamod.ConfigError, match="output_intent"):
        dnamod.dna_settings(reopen(home))


def test_dna_intent_follows_mooya_recognition_by_default(home, fake, seed_image) -> None:
    """缺省不带 output_intent，由 mooya 按识图定；生效的意图记进批次与每个 DNA 方向。11-13 起线上写死
    seamless_pattern，单幅参考图（约一半）的 DNA 被编成四方连续，出图把整幅画面平铺成 2×2。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True})
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    [meta] = fake.mooya_dna_requests
    assert "output_intent" not in meta
    assert plan["dna"]["output_intent"] == "standalone_pattern"
    stored = loads(ctx.db.scalar("SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)))
    assert stored["dna"]["output_intent"] == "standalone_pattern"
    dna = [p for p in _stored(ctx, plan["batch_id"]).values() if p["kind"] == "dna"]
    assert len(dna) == 6 and {p["dna"]["output_intent"] for p in dna} == {"standalone_pattern"}


def test_dna_intent_forced_by_config(home, fake, seed_image) -> None:
    """写了具体意图就整批强制，原样带给 mooya。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True, "output_intent": "seamless_pattern"})
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    [meta] = fake.mooya_dna_requests
    assert meta["output_intent"] == "seamless_pattern"
    assert plan["dna"]["output_intent"] == "seamless_pattern"


def test_counts_text_includes_dna() -> None:
    text = planmod.counts_text({"dna": 6, "small": 9, "big": 13, "combo": 9})
    assert "Pattern DNA 6" in text
    assert "小变化 9" in text


def test_dna_compile_waits_longer_than_other_mooya_calls(
    home, seed_image, monkeypatch
) -> None:
    """mooya 编译同步做完才回（6 条实测约 3 分钟）：只有这个请求按 plan.dna.timeout_seconds 等，客户端其余请求照旧
    mooya.timeout_seconds。2026-11-13 线上按 60 秒等，每次都 ReadTimeout、整批作废。"""
    seen: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.extensions["timeout"]))
        return httpx.Response(
            200, json={"items": [], "target_model": "gpt_image_25_sunburst", "count": 0}
        )

    monkeypatch.setattr(
        http,
        "make_client",
        lambda timeout: httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=httpx.Timeout(timeout, connect=30.0),
        ),
    )
    set_config(home, "plan.dna", {"enabled": True})
    ctx = reopen(home)
    seed = seedmod.add_seed(ctx, seed_image)
    dnamod.compile_for_seed(ctx, seed["seed_id"], idempotency_key="dna:test")
    path, timeout = seen[-1]
    assert path.endswith("/pattern-dna/compile")
    assert (
        timeout["read"] == dnamod.DEFAULT_TIMEOUT_SECONDS == 600
        and timeout["connect"] == 30.0
    )
    set_config(home, "plan.dna", {"enabled": True, "timeout_seconds": 240})
    dnamod.compile_for_seed(reopen(home), seed["seed_id"], idempotency_key="dna:test")
    assert seen[-1][1]["read"] == 240
    set_config(home, "plan.dna", {"enabled": True, "timeout_seconds": "三分钟"})
    with pytest.raises(dnamod.ConfigError, match="timeout_seconds"):
        dnamod.dna_settings(reopen(home))


def test_doctor_counts_dna_in_a_round(home) -> None:
    """开着 DNA 时 doctor 照常跑完，一轮张数里写上 DNA（11-13 doctor 里 `from .. import dna` 越界导入，整个 doctor 报错）。"""
    set_config(home, "plan.dna", {"enabled": True})
    set_config(home, "plan.mode_ratio", {"i2i": 2, "t2i": 1})
    # 一轮张数写在「方向自动确认」那一项里
    set_config(home, "batch.auto_confirm_directions", True)
    checks = doctor.run(reopen(home))["checks"]
    assert any("含 DNA 6" in str(c.get("detail")) for c in checks)
    assert any(c["check"].startswith("Pattern DNA 补批") and c["ok"] for c in checks)


# ---------------------------------------------------------------- S06 与补批（真走策划 / 出图前编译）


def _approved_family(ctx, seed_image) -> str:
    seed = seedmod.add_seed(ctx, seed_image)
    analysis = seedmod.analyze(ctx, seed["seed_id"])
    family_id = analysis["steps"][-1]["family_id"]
    seedmod.decide_family(ctx, family_id, approve=True, by="tester")
    return family_id


def _stored(ctx, batch_id: str) -> dict[str, dict]:
    return {
        r["variant_id"]: loads(r["plan_json"])
        for r in ctx.db.q(
            "SELECT variant_id, plan_json FROM variants WHERE batch_id = ? ORDER BY variant_id",
            (batch_id,),
        )
    }


def _set_gen_mode(ctx, variant_id: str, mode: str) -> None:
    plan = loads(ctx.db.scalar("SELECT plan_json FROM variants WHERE variant_id = ?", (variant_id,)))
    plan["gen_mode"] = mode
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE variants SET plan_json = ? WHERE variant_id = ?", (dumps(plan), variant_id)
        )


def _slots(ctx, job_id: str) -> set[str]:
    return {
        r["slot_id"]
        for r in ctx.db.q("SELECT slot_id FROM job_slots WHERE job_id = ?", (job_id,))
    }


def _render(ctx, job_id: str) -> dict:
    return loads(ctx.db.scalar("SELECT render_spec_json FROM jobs WHERE job_id = ?", (job_id,)))


def _s06(ctx, job_ids) -> None:
    for job_id in job_ids:
        jobmod.step_s06(ctx, get_job(ctx, job_id))


def _stage_calls(fake, stage: str) -> int:
    n = 0
    for r in fake.requests:
        if r["path"] != "/v1/chat/completions":
            continue
        first = json.loads(r["body"])["messages"][0]["content"]
        text = first if isinstance(first, str) else " ".join(p.get("text", "") for p in first)
        n += f"# 当前阶段：{stage}" in text
    return n


def _backfill(ctx) -> dict | None:
    row = ctx.db.q1("SELECT * FROM dna_backfills")
    return dict(row) if row else None


def _due_now(ctx) -> None:
    with ctx.db.tx() as conn:
        conn.execute("UPDATE dna_backfills SET next_at = ?", (iso(utcnow() - dt.timedelta(seconds=1)),))


def test_s06_keeps_the_mode_each_direction_drew(home, fake, seed_image) -> None:
    """S06 按方向落库时抽中的 gen_mode 核对槽位，大变化只出那一种。11-13 线上 S06 读的 variant_view 没带 gen_mode，
    确认时建好的单槽位又被补成文生图 + 图生图两张（一轮约 79 张）。"""
    set_config(home, "plan.mode_ratio", RATIO)
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    stored = _stored(ctx, plan["batch_id"])
    assert all(p["gen_mode"] in ("t2i", "i2i") for p in stored.values())
    bigs = [v for v, p in stored.items() if p["task_type"] == "big"][:2]
    _set_gen_mode(ctx, bigs[0], "t2i")
    _set_gen_mode(ctx, bigs[1], "i2i")
    result = directions.confirm(ctx, plan["batch_id"], by="tester", pick=bigs)
    assert result["images_per_direction"] == {bigs[0]: 3, bigs[1]: 6}
    t2i_job, i2i_job = result["jobs"]
    _s06(ctx, result["jobs"])
    assert _slots(ctx, t2i_job) == {f"{m}#1" for m in FANOUT_MODELS}
    assert _slots(ctx, i2i_job) == {f"{m}#1@i2i" for m in FANOUT_MODELS + EDIT_MODELS}
    assert [_render(ctx, j)["modes"] for j in result["jobs"]] == [["t2i"], ["i2i"]]
    # 挑选卡写「每个出 3 或 6 张图」，不再按双开写 9 张
    assert "3 或 6 张图（3 个模型 · 文生图或图生图）" in ui._slots_text(ctx, "big")


def test_drawn_i2i_falls_back_to_t2i_when_rights_turn_restricted(home, fake, seed_image) -> None:
    """抽签定了图生图、之后参考图授权才改成受限：S06 改出文生图，不卡在「没有可出图的槽位」。"""
    set_config(home, "plan.mode_ratio", RATIO)
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    big = next(v for v, p in _stored(ctx, plan["batch_id"]).items() if p["task_type"] == "big")
    _set_gen_mode(ctx, big, "i2i")
    [job_id] = directions.confirm(ctx, plan["batch_id"], by="tester", pick=[big])["jobs"]
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seeds SET rights_status = 'restricted'")
    _s06(ctx, [job_id])
    assert _slots(ctx, job_id) == {f"{m}#1" for m in FANOUT_MODELS}
    render = _render(ctx, job_id)
    assert render["modes"] == ["t2i"] and any("改出文生图" in n for n in render["notes"])


def test_dna_directions_draw_from_the_compiled_prompt(home, fake, seed_image) -> None:
    """DNA 方向跳过 P06，S06 直接用策划时存下的 mooya 提示词，槽位里每个模型家族各一份。11-13 线上 S06 从
    variant_view 读不到 dna，DNA 任务全部失败「没有编译好的提示词」。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True})
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["dna"]["count"] == 6 and len(fake.mooya_dna_requests) == 1
    dna = {v: p for v, p in _stored(ctx, plan["batch_id"]).items() if p["kind"] == "dna"}
    assert sorted(p["gen_mode"] for p in dna.values()) == ["i2i"] * 3 + ["t2i"] * 3
    pick = [next(v for v, p in dna.items() if p["gen_mode"] == m) for m in ("t2i", "i2i")]
    result = directions.confirm(ctx, plan["batch_id"], by="tester", pick=pick)
    before = _stage_calls(fake, "P06")
    _s06(ctx, result["jobs"])
    assert _stage_calls(fake, "P06") == before
    for variant_id, job_id in zip(pick, result["jobs"]):
        mode = dna[variant_id]["gen_mode"]
        render = _render(ctx, job_id)
        assert render["prompt_version"] == "pattern-dna" and render["modes"] == [mode]
        prompts = render["i2i_prompts" if mode == "i2i" else "prompts"]
        assert set(prompts) == {"gemini", "gpt"}
        assert set(prompts.values()) == {dna[variant_id]["dna"]["prompt"]}
        assert render["reference_seed_id"] == ("S01" if mode == "i2i" else None)


def test_second_dna_round_does_not_collide_with_the_first(home, fake, seed_image) -> None:
    """同一系列第二轮带 DNA（继续裂变、补批）：DNA 方向的计划指纹带上提示词，不和上一轮撞 variants 的唯一约束。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True})
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    first = planmod.plan_batch(ctx, family_id)
    directions.confirm(ctx, first["batch_id"], by="tester", pick=["all"])
    second = planmod.plan_batch(ctx, family_id)
    assert second["dna"]["count"] == 6
    hashes = [
        r["plan_hash"]
        for r in ctx.db.q(
            "SELECT plan_hash FROM variants WHERE family_id = ? AND batch_id IN (?, ?)",
            (family_id, first["batch_id"], second["batch_id"]),
        )
    ]
    assert len(hashes) == len(set(hashes))


def test_dna_compile_runs_alongside_p05(home, fake, seed_image) -> None:
    """DNA 编译在策划开头就发出去，和 P05 同时跑：P05 的第一次调用等 DNA 请求到了才回（最多 5 秒）。
    改成 P05 跑完才编译时，P05 等不到、这里记 False。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True})
    ctx = reopen(home)
    use_small(fake)
    family_id = _approved_family(ctx, seed_image)
    seen: list[bool] = []

    def p05(payload):
        from conftest import default_result, envelope

        deadline = time.monotonic() + 5
        while not fake.mooya_dna_requests and time.monotonic() < deadline:
            time.sleep(0.02)
        seen.append(bool(fake.mooya_dna_requests))
        return json.dumps(envelope("P05", default_result("P05", payload, fake)), ensure_ascii=False)

    fake.overrides["P05"] = p05
    plan = planmod.plan_batch(ctx, family_id)
    assert seen and seen[0] is True
    assert plan["dna"]["count"] == 6


def test_dna_failure_keeps_the_batch_and_backfills_later(home, fake, seed_image) -> None:
    """DNA 编译没做成不再作废整批：普通方向照常待挑选，记一行补批（等 batch.auto_retry 的第一个间隔 15 分钟）；到点由
    `plan --dna-due` 补一批只有 DNA 的方向，线路类失败按 1 小时、2 小时、3 小时……接着补。11-13 线上 F308 等 DNA 超时整批
    empty，P05 白跑。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True, "backfill": {"enabled": True}})
    set_config(home, "plan.round_image_cap", 50)
    ctx = reopen(home)
    use_small(fake)
    fake.mooya_dna_timeout = True
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    assert plan["status"] == "proposed" and plan["accepted"]
    assert not any(t["kind"] == "dna" for t in plan["accepted"])
    assert plan["dna"]["count"] == 0 and plan["dna"]["expected"] == 6
    assert plan["dna"]["backfill"] == "pending" and plan["dna"]["error"].startswith("连不上 mooya")
    stored_plan = loads(ctx.db.scalar("SELECT plan_json FROM batches WHERE batch_id = ?", (plan["batch_id"],)))
    assert stored_plan["dna_error"].startswith("连不上 mooya")
    row = _backfill(ctx)
    assert (row["source_batch_id"], row["status"], row["attempts"]) == (plan["batch_id"], "pending", 0)
    # 第一次补要等 15 分钟：现在不补，14 分钟后也不补，16 分钟后才到点
    assert dna_backfill.due(ctx) == []
    assert dna_backfill.due(ctx, utcnow() + dt.timedelta(minutes=14)) == []
    later = utcnow() + dt.timedelta(minutes=16)
    assert [r["source_batch_id"] for r in dna_backfill.due(ctx, later)] == [plan["batch_id"]]

    # 补的那次 mooya 回 503：记一次，下一次等 1 小时
    fake.mooya_dna_timeout = False
    fake.mooya_fail["dna"] = 503
    _due_now(ctx)
    out = dna_backfill.run_due(ctx)
    assert out["planned"] == [] and out["failed"][0]["source"] == plan["batch_id"]
    row = _backfill(ctx)
    assert (row["status"], row["attempts"]) == ("pending", 1) and "503" in row[
        "last_error"
    ]
    assert (
        dt.timedelta(minutes=59)
        < parse_iso(row["next_at"]) - utcnow()
        <= dt.timedelta(minutes=60)
    )

    # 再到点：补成一批只有 DNA 的方向，待挑选
    del fake.mooya_fail["dna"]
    _due_now(ctx)
    [dna_plan] = dna_backfill.run_due(ctx)["planned"]
    assert (
        dna_plan["dna_backfill_of"] == plan["batch_id"]
        and dna_plan["status"] == "proposed"
    )
    stored = _stored(ctx, dna_plan["batch_id"])
    assert len(stored) == 6 and {p["kind"] for p in stored.values()} == {"dna"}
    assert sorted(p["gen_mode"] for p in stored.values()) == ["i2i"] * 3 + ["t2i"] * 3
    row = _backfill(ctx)
    assert (row["status"], row["attempts"], row["batch_id"]) == (
        "done",
        2,
        dna_plan["batch_id"],
    )
    assert dna_backfill.due(ctx, later) == []
    # 补批不算「最近一个以原图为底的批次」：原批次失败时 auto_retry 照样认原批次
    latest = ctx.db.q1(
        "SELECT b.batch_id FROM batches b WHERE b.family_id = ? AND "
        + auto_retry._original(ctx, "b", "d")
        + " ORDER BY b.batch_id DESC LIMIT 1",
        (family_id,),
    )
    assert latest["batch_id"] == plan["batch_id"]


def test_backfill_gives_up_and_skips_dead_sources(home, fake, seed_image, spawned) -> None:  # noqa: F811
    """mooya 回 4xx 这类不是线路问题的直接记 gave_up（doctor 警告），线路类的从原批次落库起满 24 小时记 gave_up；
    原批次已作废的不补，记 cancelled；巡检只在到点时拉起一个后台。"""
    set_config(home, "plan.mode_ratio", RATIO)
    set_config(home, "plan.dna", {"enabled": True, "backfill": {"enabled": True}})
    ctx = reopen(home)
    use_small(fake)
    fake.mooya_fail["dna"] = 500
    family_id = _approved_family(ctx, seed_image)
    plan = planmod.plan_batch(ctx, family_id)
    assert _backfill(ctx)["status"] == "pending"
    # 还没到点：不拉
    assert dna_backfill.kick(ctx) is None
    _due_now(ctx)
    task = dna_backfill.kick(ctx)
    assert (
        ctx.db.scalar("SELECT kind FROM bg_tasks WHERE task_id = ?", (task["task_id"],))
        == "dna"
    )
    assert spawned and spawned[-1][-2:] == ["plan", "--dna-due"]
    # 已经有一个补批后台（还在 starting）：不再拉第二个
    assert dna_backfill.kick(ctx) is None
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE bg_tasks SET status = 'done' WHERE task_id = ?", (task["task_id"],)
        )
    # 原批次 23 个半小时前落库、mooya 还回 500：下一次（1 小时后）已超出 24 小时，记 gave_up
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE dna_backfills SET created_at = ?",
            (iso(utcnow() - dt.timedelta(hours=23.5)),),
        )
    out = dna_backfill.run_due(ctx)
    assert (
        out["failed"]
        and _backfill(ctx)["status"] == "gave_up"
        and "500" in _backfill(ctx)["last_error"]
    )
    [check] = [
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"].startswith("Pattern DNA 补批")
    ]
    assert check["level"] == "warn" and plan["batch_id"] in check["detail"]
    assert "第一次失败起满 24 小时放弃" in check["detail"]
    assert dna_backfill.kick(ctx) is None
    # mooya 回 403（没有 pattern_dna 权限）：不是线路问题，补一次没成就记 gave_up
    fake.mooya_fail["dna"] = 403
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE dna_backfills SET status = 'pending', attempts = 0, created_at = ?",
            (iso(utcnow()),),
        )
    _due_now(ctx)
    out = dna_backfill.run_due(ctx)
    assert out["failed"] and (_backfill(ctx)["status"], _backfill(ctx)["attempts"]) == (
        "gave_up",
        1,
    )

    # 原批次作废了：不补
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE dna_backfills SET status = 'pending', attempts = 0, next_at = ?",
            (iso(utcnow() - dt.timedelta(seconds=1)),),
        )
        conn.execute("UPDATE batches SET status = 'superseded' WHERE batch_id = ?", (plan["batch_id"],))
    out = dna_backfill.run_due(ctx)
    assert out["skipped"] and _backfill(ctx)["status"] == "cancelled"
