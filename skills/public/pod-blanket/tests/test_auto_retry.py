"""后台长时间重试（2026-11-13 拆解 / 策划，2026-11-19 扩到出图任务、二次大变化、飞书表格、OSS，batch.auto_retry）：
调 LLM 时连接被中途断开、输出被截断、上游 5xx、进程退出没做成的，巡检按 15 分钟、1 小时、2 小时、3 小时、之后每 3 小时
替人重做，从第一次失败起满 24 小时放弃并在 doctor 里列出来。2026-11-12 殷慧敏 15 张图、11-17 / 18 的 27 张图都因为
短重试用完没人管，一直没有方向、没有候选表。"""

from __future__ import annotations

import datetime as dt
import json
import os

import pytest

from conftest import SLOTS_PER_JOB, make_png, reopen, set_config
from podflow import auto_retry, cli, doctor, feishu_table, maintenance, store
from podflow.config import ConfigError
from podflow.db import next_id
from podflow.stages import seed as seedmod
from podflow.util import dumps, iso, loads, parse_iso, utcnow
from podflow.worker import Worker
from test_pipeline import bootstrap
from test_storage import _enable_oss
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import _enable_feishu

pytestmark = pytest.mark.usefixtures("spawned")

# 线上 11-09 / 11-12 后台任务和批次里记的原话
UNKNOWN = {"error": "result_unknown", "detail": "P04 调用结果未知（RemoteProtocolError）"}
TRUNCATED = {
    "error": "stage_output_invalid",
    "detail": "['无法解析为 JSON 对象：Unterminated string starting at: line 110 column 93 (char 18935)']",
}
EXITED = {"error": "exited", "detail": "进程已退出，没有留下结果"}
GROUPS = {
    "small:1": "LLMResultUnknown：P05 调用结果未知（RemoteProtocolError）",
    "big:1": "LLMResultUnknown：P05 调用结果未知（ReadError）",
    "combo:1": "StageOutputInvalid：P05 输出多次未通过校验：['无法解析为 JSON 对象：Unterminated string']",
}
QUOTA = 'LLMPermanentError：P05 HTTP 403：{"error":{"message":"user quota is not enough"}}'
# 线上 11-18：模型只写 result 本体（现在程序包上，剩下的是半个外壳）、图案提取时 sunburst 两个调用池都超时
NO_ENVELOPE_RESULT = {
    "error": "stage_output_invalid",
    "detail": "['缺少公共外壳：必须包含 schema_version / job_id / stage / status / result / unknowns / evidence_refs / next_action']",
}
PATTERN_DOWN = {
    "error": "PatternUnavailable",
    "detail": 'S536 图案提取没成功：gpt-image-2.5-sunburst HTTP 500: {"error":{"message":"litellm.APIConnectionError: '
    "所有调用池均失败(2次尝试): L0:anyaigc25_sunburst(anyaigc25_sunburst:image_2_5)=; L1:anyaigc25_sunburst(anyaigc25_sunburst:image_2_5)=",
}


def _at(minutes: float) -> str:
    """现在之前 minutes 分钟的时刻。"""
    return iso(utcnow() - dt.timedelta(minutes=minutes))


def _later(minutes: float) -> dt.datetime:
    return utcnow() + dt.timedelta(minutes=minutes)


def _seed(ctx, tmp_path, n: int = 1) -> str:
    path = tmp_path / f"ref-{n}.png"
    path.write_bytes(make_png(100 + n, size=(988, 1282)))
    return seedmod.add_seed(ctx, path)["seed_id"]


def _family(ctx, tmp_path, n: int = 1) -> tuple[str, str]:
    """拆完、还没策划的参考图：(参考图, 待认可的系列)。"""
    seed_id = _seed(ctx, tmp_path, n)
    return seed_id, seedmod.analyze(ctx, seed_id)["steps"][-1]["family_id"]


def _task(ctx, kind: str, subject: str, result: dict, *, minutes: float = 30.0, status: str = "failed") -> str:
    """登记一条 minutes 分钟前结束（跑了 20 分钟）的后台任务；status 是 running 时还在跑（pid 是测试进程自己）。"""
    running = status == "running"
    with ctx.db.tx() as conn:
        task_id = next_id(conn, "bgtask")
        conn.execute(
            "INSERT INTO bg_tasks(task_id, kind, subject, pid, status, notify, result_json, started_at, updated_at, finished_at)"
            " VALUES(?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
            (
                task_id,
                kind,
                subject,
                os.getpid() if running else None,
                status,
                None if running else dumps(result),
                _at(minutes + 20),
                _at(minutes),
                None if running else _at(minutes),
            ),
        )
    return task_id


def _finish(
    ctx, task_id: str, result: dict, *, status: str = "failed", at: str | None = None
) -> None:
    """拉起的后台跑完了（缺省刚刚；假 Popen 的 pid 是测试进程自己，不改状态就一直算活着）。"""
    at = at or _at(0)
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE bg_tasks SET status = ?, result_json = ?, finished_at = ?, updated_at = ? WHERE task_id = ?",
            (status, dumps(result), at, at, task_id),
        )


def _batch(ctx, family_id: str, status: str, plan: dict | None, *, minutes: float = 30.0) -> str:
    """登记一个批次：minutes + 5 分钟前建、minutes 分钟前最后改。"""
    version = ctx.db.scalar("SELECT MAX(family_version) FROM families WHERE family_id = ?", (family_id,))
    with ctx.db.tx() as conn:
        batch_id = next_id(conn, "batch")
        conn.execute(
            "INSERT INTO batches(batch_id, family_id, family_version, status, size, plan_json, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, 0, ?, ?, ?)",
            (batch_id, family_id, version, status, None if plan is None else dumps(plan), _at(minutes + 5), _at(minutes)),
        )
    return batch_id


def _argvs(spawned) -> list[list[str]]:  # noqa: F811
    return [argv[2:] for argv in spawned]


def _record(ctx, subject: str):
    return ctx.db.q1("SELECT * FROM auto_retries WHERE subject = ?", (subject,))


def _check(home) -> dict:
    return next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == auto_retry.CHECK)


def test_what_counts_as_transient() -> None:
    assert auto_retry.transient_failure(UNKNOWN)
    assert auto_retry.transient_failure(TRUNCATED)
    assert auto_retry.transient_failure(EXITED)
    assert auto_retry.transient_failure({"error": "llm_error", "detail": "P02 连接 LiteLLM 失败：[Errno 111] Connection refused"})
    assert auto_retry.transient_failure({"error": "llm_error", "detail": "P02 HTTP 502：bad gateway"})
    assert auto_retry.transient_failure(
        {"error": "internal", "detail": 'OperationalError: connection failed: FATAL:  too many connections for role "pod_blanket"'}
    )
    assert auto_retry.transient_failure(NO_ENVELOPE_RESULT)
    assert auto_retry.transient_failure(PATTERN_DOWN)
    assert seedmod.PatternUnavailable.__name__ == PATTERN_DOWN["error"]
    for result in (
        {"error": "llm_error", "detail": "P05 HTTP 403：user quota is not enough"},
        {"error": "llm_error", "detail": "secrets.env 缺少 LITELLM_API_KEY"},
        {"error": "stage_output_invalid", "detail": "[\"$.result: 'units' is a required property\"]"},
        {"error": "budget_blocked", "detail": "日预算用完"},
        {"error": "StageError", "detail": "授权受限的参考图不拆解"},
        {
            "error": "PatternRefused",
            "detail": "S574 图案提取没成功：HTTP 400: rejected by the safety system",
        },
        {"error": "internal", "detail": "KeyError: 'units'"},
        {},
    ):
        assert not auto_retry.transient_failure(result), result
    assert all(auto_retry.transient_group(e) for e in GROUPS.values())
    assert auto_retry.transient_group(
        "StageOutputInvalid：P05 输出多次未通过校验：['缺少公共外壳：必须包含 …']"
    )
    assert not auto_retry.transient_group(
        "StageOutputInvalid：P05 输出多次未通过校验：[\"$.result: 'tasks' is a required property\"]"
    )
    assert auto_retry.transient_group("LLMPermanentError：P05 HTTP 429：rate limited")
    assert not auto_retry.transient_group(QUOTA)
    assert not auto_retry.transient_group("StageError：没有可以裂变的字段")
    # failed 批次的 failed_groups 是 {组: 错误}，empty 的是 [{group, error}]；混着非瞬时原因的、正常的 empty 都不算
    assert auto_retry.batch_failure(dumps({"failed_groups": GROUPS}))
    assert auto_retry.batch_failure(
        dumps({"failed_groups": [{"group": "小变化 S1–S2", "error": GROUPS["big:1"]}]})
    )
    assert (
        auto_retry.batch_failure(dumps({"failed_groups": {**GROUPS, "big:2": QUOTA}}))
        is None
    )
    assert auto_retry.batch_failure(dumps({"failed_groups": [], "picked": []})) is None
    assert auto_retry.batch_failure(
        dumps({"dna_error": "连不上 mooya：ReadTimeout: timed out"})
    ).startswith("Pattern DNA")
    assert auto_retry.batch_failure(dumps({"dna_error": "mooya 返回 HTTP 503：busy"}))
    assert (
        auto_retry.batch_failure(
            dumps({"dna_error": "mooya 返回 HTTP 403：没有 pattern_dna 权限"})
        )
        is None
    )
    assert auto_retry.batch_failure(None) is None


def test_analyze_retried_on_the_long_schedule_then_given_up(
    home,
    fake,
    tmp_path,
    spawned,  # noqa: F811
) -> None:
    ctx = reopen(home)
    seed_id = _seed(ctx, tmp_path)
    _task(ctx, "analyze", seed_id, UNKNOWN, minutes=5)
    # 刚失败 5 分钟：先不重跑，记下最早什么时候（失败后 15 分钟）；created_at 记第一次失败的时刻
    assert auto_retry.kick(ctx) is None and spawned == []
    row = _record(ctx, seed_id)
    assert row["attempts"] == 0 and row["kind"] == "analyze"
    assert parse_iso(row["next_at"]) - parse_iso(row["created_at"]) == dt.timedelta(
        minutes=15
    )
    out = auto_retry.kick(ctx, _later(11))
    assert out["started"][0]["subject"] == seed_id and out["started"][0]["attempt"] == 1
    assert _argvs(spawned) == [["seed", "analyze", seed_id]]
    task_id = out["started"][0]["task_id"]
    # 拉起的还在跑：不再拉
    assert auto_retry.kick(ctx, _later(600)) is None and len(spawned) == 1
    # 又失败了：之后隔 1 小时、2 小时、3 小时，再往后每 3 小时
    for attempt, wait, result in (
        (2, 60, UNKNOWN),
        (3, 120, TRUNCATED),
        (4, 180, UNKNOWN),
        (5, 180, EXITED),
    ):
        _finish(ctx, task_id, result)
        assert auto_retry.kick(ctx, _later(wait - 2)) is None
        out = auto_retry.kick(ctx, _later(wait + 1))
        assert out["started"][0]["attempt"] == attempt, attempt
        task_id = out["started"][0]["task_id"]
    assert len(spawned) == 5 and _record(ctx, seed_id)["attempts"] == 5
    assert "等着重做" not in _check(home)["detail"]
    # 第五次 23 小时后才失败：下一次已超出第一次失败起 24 小时，记放弃，之后不再拉，doctor 里列出来
    _finish(ctx, task_id, UNKNOWN, at=_at(-23 * 60))
    out = auto_retry.kick(ctx, _later(23 * 60 + 1))
    assert out == {
        "started": [],
        "gave_up": [
            {
                "subject": seed_id,
                "kind": "analyze",
                "attempt": 5,
                "error": out["gave_up"][0]["error"],
            }
        ],
    }
    assert auto_retry.kick(ctx, _later(48 * 60)) is None and len(spawned) == 5
    check = _check(home)
    assert (
        check["level"] == "warn"
        and seed_id in check["detail"]
        and "podctl seed analyze" in check["detail"]
    )
    assert "满 24 小时没成" in check["detail"]


def test_pattern_outage_and_bare_output_are_retried(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    """11-18 王小雪 8 张（图案提取时 sunburst 回 500）、盘帅等 7 张（缺少公共外壳）以前不算瞬时，一直没人重跑。"""
    ctx = reopen(home)
    first, second = _seed(ctx, tmp_path, 1), _seed(ctx, tmp_path, 2)
    _task(ctx, "analyze", first, PATTERN_DOWN)
    _task(ctx, "analyze", second, NO_ENVELOPE_RESULT)
    out = auto_retry.kick(ctx)
    assert {s["subject"] for s in out["started"]} == {first, second}
    assert sorted(_argvs(spawned)) == [
        ["seed", "analyze", first],
        ["seed", "analyze", second],
    ]


def test_failed_plan_batches_are_replanned(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    names = ("failed", "empty", "dna", "normal", "quota", "old")
    families = {name: _family(ctx, tmp_path, n)[1] for n, name in enumerate(names, 1)}
    _batch(ctx, families["failed"], "failed", {"failed_groups": GROUPS})
    _batch(ctx, families["empty"], "empty", {"failed_groups": [{"group": "小变化 S1–S2", "error": GROUPS["big:1"]}], "picked": []})
    _batch(ctx, families["dna"], "empty", {"dna_error": "连不上 mooya：ReadTimeout: timed out", "picked": []})
    # 去重后没有新方向的 empty、额度不足的、失败超过 72 小时的都不重跑
    _batch(ctx, families["normal"], "empty", {"failed_groups": [], "picked": []})
    _batch(ctx, families["quota"], "failed", {"failed_groups": {"small:1": QUOTA}})
    _batch(ctx, families["old"], "failed", {"failed_groups": GROUPS}, minutes=73 * 60)
    set_config(home, "batch.auto_retry", {"max_running": 5})
    out = auto_retry.kick(reopen(home))
    wanted = sorted(families[k] for k in ("failed", "empty", "dna"))
    assert sorted(i["subject"] for i in out["started"]) == wanted
    assert sorted(_argvs(spawned)) == sorted(["plan", "--family", f] for f in wanted)
    assert all(i["kind"] == "plan" for i in out["started"])


def test_only_the_latest_batch_from_the_reference_counts(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    _seed_id, replanned = _family(ctx, tmp_path, 1)
    _seed_id, derived = _family(ctx, tmp_path, 2)
    # 失败之后又策划成了：不重跑
    _batch(ctx, replanned, "failed", {"failed_groups": GROUPS}, minutes=60)
    _batch(ctx, replanned, "proposed", {"picked": []}, minutes=30)
    # 二次大变化没策划成不归这里（derive 自己按原批次记着）
    source = _batch(ctx, derived, "done", {"picked": []}, minutes=90)
    _batch(ctx, derived, "failed", {"failed_groups": GROUPS, "derived_from": source}, minutes=30)
    assert auto_retry.kick(ctx) is None and spawned == []


def test_waits_while_something_else_runs_for_it(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    seed_id, family_id = _family(ctx, tmp_path)
    _batch(ctx, family_id, "failed", {"failed_groups": GROUPS})
    # 人在 POD 对话里修订系列（修订完会自动策划）：等它结束
    revise = _task(ctx, "revise", family_id, {}, status="running")
    assert auto_retry.kick(ctx) is None and spawned == []
    _finish(ctx, revise, {"family_id": family_id}, status="done")
    # 参考图那边在重新提取图案也算
    extract = _task(ctx, "extract", seed_id, {}, status="running")
    assert auto_retry.kick(ctx) is None and spawned == []
    _finish(ctx, extract, {"seed_id": seed_id}, status="done")
    assert _argvs(spawned) == [] and auto_retry.kick(ctx)["started"][0]["subject"] == family_id
    assert _argvs(spawned) == [["plan", "--family", family_id]]


def test_window_archive_pause_busy_and_max_running(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    old, archived, busy, first, second = (_seed(ctx, tmp_path, n) for n in range(1, 6))
    # 失败超过 72 小时的不管
    _task(ctx, "analyze", old, UNKNOWN, minutes=73 * 60)
    for seed_id in (archived, busy, first, second):
        _task(ctx, "analyze", seed_id, UNKNOWN, minutes=30)
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_shelf(seed_id, state, created_at, updated_at) VALUES(?, 'archived', ?, ?)",
            (archived, _at(1), _at(1)),
        )
    # 有人正在手动重跑这一张
    _task(ctx, "analyze", busy, {}, status="running")
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, "paused", "1")
    assert auto_retry.kick(ctx) is None
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, "paused", "0")
    set_config(home, "batch.auto_retry", {"max_running": 1})
    ctx = reopen(home)
    out = auto_retry.kick(ctx)
    assert [i["subject"] for i in out["started"]] == [first]
    # 上限 1、在跑一个：第二张等空位
    assert auto_retry.kick(ctx) is None
    assert _record(ctx, second)["next_at"]
    _finish(ctx, out["started"][0]["task_id"], {"seed_id": first}, status="done")
    out = auto_retry.kick(ctx)
    assert [i["subject"] for i in out["started"]] == [second]
    # 第一张重跑成了：记录删掉
    assert _record(ctx, first) is None
    assert _argvs(spawned) == [["seed", "analyze", first], ["seed", "analyze", second]]


def test_planning_batch_left_by_a_dead_process(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    seed_id, dead = _family(ctx, tmp_path, 1)
    _seed_id, alive = _family(ctx, tmp_path, 2)
    # 拆完自动策划到一半网关重启：analyze 那条后台记成 exited，它建的批次停在 planning
    _task(ctx, "analyze", seed_id, EXITED, minutes=20)
    _batch(ctx, dead, "planning", None, minutes=30)
    # 还在策划的不动
    _batch(ctx, alive, "planning", None, minutes=5)
    _task(ctx, "plan", alive, {}, status="running")
    out = auto_retry.kick(ctx)
    assert [i["subject"] for i in out["started"]] == [dead]
    assert _argvs(spawned) == [["plan", "--family", dead]]


def test_record_cleared_after_a_successful_replan(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    _seed_id, family_id = _family(ctx, tmp_path)
    _batch(ctx, family_id, "failed", {"failed_groups": GROUPS})
    task_id = auto_retry.kick(ctx)["started"][0]["task_id"]
    assert _record(ctx, family_id)["attempts"] == 1 and _record(ctx, family_id)["last_task_id"] == task_id
    assert f"在做：{family_id}（策划）" in _check(home)["detail"]
    # 重跑成了：新批次已策划好
    _batch(ctx, family_id, "proposed", {"picked": []}, minutes=0)
    _finish(ctx, task_id, {"batch_id": "B999"}, status="done")
    assert auto_retry.kick(ctx) is None
    assert _record(ctx, family_id) is None and len(spawned) == 1
    assert _check(home)["ok"]


def test_auto_tick_retries_in_the_inspection_round(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    ctx = reopen(home)
    seed_id = _seed(ctx, tmp_path)
    _task(ctx, "analyze", seed_id, UNKNOWN, minutes=30)
    out = cli._auto_tick(ctx)
    assert out["auto_retry"]["started"][0]["subject"] == seed_id
    assert ["seed", "analyze", seed_id] in _argvs(spawned)


def test_turned_off_or_misconfigured(home, fake, tmp_path, spawned) -> None:  # noqa: F811
    set_config(home, "batch.auto_retry", False)
    ctx = reopen(home)
    seed_id = _seed(ctx, tmp_path)
    _task(ctx, "analyze", seed_id, UNKNOWN, minutes=30)
    assert auto_retry.kick(ctx) is None and spawned == []
    assert _check(home)["level"] == "warn"
    set_config(home, "batch.auto_retry", {"delays_minutes": []})
    with pytest.raises(ConfigError, match="delays_minutes"):
        auto_retry.settings(reopen(home))
    assert _check(home)["level"] == "error"
    # 写错了巡检照常跑，错误写进结果
    out = cli._auto_tick(reopen(home))
    assert "delays_minutes" in out["auto_retry_error"] and spawned == []
    # 2026-11-19 前的写法（after_minutes 起翻倍、最多 max_attempts 次）照新节奏跑，doctor 提示换掉
    set_config(home, "batch.auto_retry", {"max_attempts": 3, "after_minutes": 15})
    check = _check(home)
    assert check["ok"] and "max_attempts / after_minutes 已不用" in check["detail"]
    assert auto_retry.kick(reopen(home))["started"][0]["subject"] == seed_id


# ---------------------------------------------------------------- 出图任务


def _job(ctx) -> dict:
    return dict(ctx.db.q1("SELECT * FROM jobs"))


def _void_reasons(ctx) -> list[str | None]:
    return [
        (loads(r["request_meta_json"], {}) or {}).get("void_reason")
        for r in ctx.db.q(
            "SELECT request_meta_json FROM provider_calls WHERE kind = 'image' ORDER BY call_id"
        )
    ]


def _events(ctx, name: str) -> list[dict]:
    return [
        loads(r["payload_json"])
        for r in ctx.db.q(
            "SELECT payload_json FROM events WHERE event = ? ORDER BY event_id", (name,)
        )
    ]


def test_which_jobs_wait_for_the_line() -> None:
    reason = maintenance.retry_reason
    failed = {"status": "failed", "stage": "S06"}
    for error in (
        "P06 HTTP 502：bad gateway",
        "P06 连接 LiteLLM 失败：[Errno 111] Connection refused",
        "任务已被领取 21 次仍未完成",
        "P06 输出多次未通过校验：['无法解析为 JSON 对象：Unterminated string']",
    ):
        assert reason({**failed, "last_error": error}, []) == error
    for error in (
        "生成指令没写出来（P06 返回 blocked，没有出图）：参考图读取 timed out，无法确认授权",
        "P06 HTTP 403：user quota is not enough",
        'P06 HTTP 500：{"error":{"message":"litellm.BadRequestError: invalid_request_error"}}',
        "P06 输出多次未通过校验：[\"$.result: 'prompt_sets' is a required property\"]",
        None,
    ):
        assert reason({**failed, "last_error": error}, []) is None, error
    done = {"status": "complete", "stage": "done", "last_error": None}
    made = {"status": "generated", "last_error": None}
    line = {"status": "failed", "last_error": "HTTP 503: upstream unavailable"}
    assert reason(done, [made, line]) == line["last_error"]
    assert reason(done, [made, {**line, "last_error": "已尝试 4 次"}])
    assert reason(
        done, [made, {**line, "last_error": "连接失败：[Errno 111] Connection refused"}]
    )
    for error in (
        "HTTP 400: content policy",
        "与已有素材字节完全相同",
        "HTTP 500: litellm.APIConnectionError: 所有调用池均失败(2次尝试): L0:x=HTTP 400: Unknown parameter: 'format'.",
    ):
        assert reason(done, [made, {**line, "last_error": error}]) is None, error
    # 都因内容没出成、有结果未知的出图请求（要人对账）：不自动重出
    all_failed = {**failed, "stage": "done", "last_error": "所有槽位均未出图"}
    assert (
        reason(all_failed, [{**line, "last_error": "HTTP 400: content policy"}]) is None
    )
    assert (
        reason(
            all_failed,
            [
                line,
                {"status": "unknown", "last_error": "已提交但未拿到结果：ReadTimeout"},
            ],
        )
        is None
    )


def test_jobs_whose_images_failed_on_the_line_are_reopened(
    home,
    fake,
    seed_image,
    spawned,  # noqa: F811
) -> None:
    """11-05 出图线路挂了几个小时：22 个任务的槽位全没出成，以前只能人手动重出。现在线路恢复后把没出成的槽位放回队列：
    失败的出图调用作废（不计次数），任务从出图接着做，出完的批次放回 planned。"""
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    fake.image_mode = "503"
    Worker(ctx, max_minutes=5).run()
    job = _job(ctx)
    assert job["status"] == "failed" and job["last_error"] == "所有槽位均未出图"
    assert all(
        "503" in s["last_error"] for s in ctx.db.q("SELECT last_error FROM job_slots")
    )
    assert ctx.db.scalar("SELECT status FROM batches") == "done"
    # 刚失败：先不重出，记下 15 分钟后
    assert auto_retry.kick(ctx) is None
    row = _record(ctx, job["job_id"])
    assert row["kind"] == "job" and row["attempts"] == 0 and row["next_at"]
    assert f"等着重做：{job['job_id']}（出图任务）" in _check(home)["detail"]
    calls = len(_void_reasons(ctx))
    # 系列上正在策划下一轮：出图任务的重出不用等它
    family_id = ctx.db.scalar("SELECT family_id FROM batches")
    plan_task = _task(ctx, "plan", family_id, {}, status="running")
    out = auto_retry.kick(ctx, _later(16))
    assert [(s["subject"], s["kind"], s["attempt"]) for s in out["started"]] == [
        (job["job_id"], "job", 1)
    ]
    _finish(ctx, plan_task, {"family_id": family_id}, status="done")
    assert ["worker", "--source", "directions"] in _argvs(spawned)
    job = _job(ctx)
    assert (job["status"], job["stage"], job["attempt"], job["last_error"]) == (
        "ready",
        "T01",
        0,
        None,
    )
    assert {s["status"] for s in ctx.db.q("SELECT status FROM job_slots")} == {
        "pending"
    }
    assert _void_reasons(ctx) == [maintenance.RETRY_NOTE] * calls
    assert ctx.db.scalar("SELECT status FROM batches") == "planned"
    assert _events(ctx, "job_retry")[0]["by"] == auto_retry.AUTO_BY
    # 在出：不再重出
    assert auto_retry.kick(ctx, _later(120)) is None
    assert f"在做：{job['job_id']}（出图任务）" in _check(home)["detail"]
    # 线路恢复了：出完，记录删掉
    fake.image_mode = "ok"
    Worker(ctx, max_minutes=5).run()
    assert _job(ctx)["status"] == "complete"
    assert ctx.db.scalar("SELECT COUNT(*) FROM assets") == SLOTS_PER_JOB
    assert ctx.db.scalar("SELECT status FROM batches") == "done"
    assert (
        auto_retry.kick(ctx, _later(130)) is None
        and _record(ctx, job["job_id"]) is None
    )


def test_complete_job_with_failed_slots_keeps_its_images(
    home,
    fake,
    seed_image,
    spawned,  # noqa: F811
) -> None:
    """出完的任务里有槽位因线路没出成：只把这几个槽位放回队列，已出的图不动，补出后任务照常收尾。"""
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    fake.image_modes_by_model["gpt-image-2.5-sunburst"] = "503"
    Worker(ctx, max_minutes=5).run()
    job = _job(ctx)
    failed = {
        r["slot_id"]
        for r in ctx.db.q("SELECT slot_id FROM job_slots WHERE status = 'failed'")
    }
    assert job["status"] == "complete" and failed
    kept = {r["asset_id"] for r in ctx.db.q("SELECT asset_id FROM assets")}
    assert len(kept) == SLOTS_PER_JOB - len(failed)
    out = auto_retry.kick(ctx, _later(16))
    assert out["started"][0]["subject"] == job["job_id"]
    assert {
        r["slot_id"]
        for r in ctx.db.q("SELECT slot_id FROM job_slots WHERE status = 'pending'")
    } == failed
    assert _job(ctx)["stage"] == "T01"
    del fake.image_modes_by_model["gpt-image-2.5-sunburst"]
    Worker(ctx, max_minutes=5).run()
    assert _job(ctx)["status"] == "complete"
    assert (
        ctx.db.scalar("SELECT COUNT(*) FROM job_slots WHERE status = 'generated'")
        == SLOTS_PER_JOB
    )
    assets = {
        r["asset_id"]: r["status"]
        for r in ctx.db.q("SELECT asset_id, status FROM assets")
    }
    assert len(assets) == SLOTS_PER_JOB and kept <= set(assets)
    assert all(assets[a] != "superseded" for a in kept)


def test_jobs_stuck_writing_prompts_resume_there(
    home,
    fake,
    seed_image,
    spawned,  # noqa: F811
    capsys,
) -> None:
    """写指令时 LiteLLM 回 5xx（11-05 有 96 个任务这样停在 S06）：线路恢复后从 S06 接着做；手动 podctl job retry 一样。"""
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    fake.stage_status["P06"] = 502
    Worker(ctx, max_minutes=5).run()
    job = _job(ctx)
    assert (job["status"], job["stage"]) == ("failed", "S06") and "HTTP 502" in job[
        "last_error"
    ]
    assert cli.main(["job", "retry", job["job_id"], "--by", "tester", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (
        out["dry_run"]
        and out["jobs"] == [job["job_id"]]
        and _job(ctx)["status"] == "failed"
    )
    assert cli.main(["job", "retry", job["job_id"], "--by", "tester"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (
        out["jobs"] == [job["job_id"]]
        and out["slots"] == 0
        and out["directions"]["directions_started"]
    )
    assert (_job(ctx)["status"], _job(ctx)["stage"]) == ("ready", "S06")
    # 还没结束的跳过并写原因
    assert cli.main(["job", "retry", job["job_id"], "--by", "tester"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["jobs"] == [] and out["skipped"] == [
        {"job_id": job["job_id"], "reason": "还没结束（ready）"}
    ]
    del fake.stage_status["P06"]
    Worker(ctx, max_minutes=5).run()
    assert _job(ctx)["status"] == "complete"
    assert ctx.db.scalar("SELECT COUNT(*) FROM assets") == SLOTS_PER_JOB


def test_s06_rewrite_is_counted_again_after_a_retry(
    home,
    fake,
    seed_image,
    spawned,  # noqa: F811
) -> None:
    """模型输出截断这类停在 S06 的也等线路恢复后重做；「新开对话重写一次」的次数从这次重做重新算。"""
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    fake.overrides["P06"] = lambda payload: "写不出来"
    Worker(ctx, max_minutes=5).run()
    assert (
        _job(ctx)["status"] == "failed" and len(_events(ctx, "s06_output_retry")) == 1
    )
    out = auto_retry.kick(ctx, _later(16))
    assert out["started"][0]["subject"] == _job(ctx)["job_id"]
    Worker(ctx, max_minutes=5).run()
    assert (
        len(_events(ctx, "s06_output_retry")) == 2 and _job(ctx)["status"] == "failed"
    )


# ---------------------------------------------------------------- 二次大变化


def _derived(
    ctx,
    source: str,
    family_id: str,
    status: str,
    *,
    batch_id: str | None = None,
    reason: str | None = None,
) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO derived_rounds(source_batch_id, family_id, status, batch_id, reason, created_by, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, 'system:auto', ?, ?)",
            (source, family_id, status, batch_id, reason, _at(35), _at(30)),
        )


def test_derived_rounds_lost_to_the_line_are_derived_again(
    home,
    fake,
    tmp_path,
    spawned,  # noqa: F811
) -> None:
    """二次大变化：派生出的批次 P05 组全是瞬时失败（记成 skipped）、派生时连不上库（failed），以前没人再派生（线上 9 个原批次）。
    现在按节奏拉起 plan --derive-from；额度不足、没有能当底图的不再派生；派生出的批次不当成策划失败。"""
    ctx = reopen(home)
    names = ("groups", "crash", "bug", "quota", "no_base", "planned")
    families = {name: _family(ctx, tmp_path, n)[1] for n, name in enumerate(names, 1)}
    sources = {
        name: _batch(ctx, f, "done", {"picked": []}, minutes=120)
        for name, f in families.items()
    }
    lost = _batch(
        ctx,
        families["groups"],
        "failed",
        {"failed_groups": GROUPS, "derived_from": sources["groups"]},
    )
    _derived(
        ctx,
        sources["groups"],
        families["groups"],
        "skipped",
        batch_id=lost,
        reason="这一轮没出方向",
    )
    _derived(
        ctx,
        sources["crash"],
        families["crash"],
        "failed",
        reason='OperationalError：connection failed: FATAL:  too many connections for role "pod_blanket"',
    )
    _derived(ctx, sources["bug"], families["bug"], "failed", reason="KeyError：'units'")
    quota = _batch(
        ctx,
        families["quota"],
        "failed",
        {"failed_groups": {"derived:1": QUOTA}, "derived_from": sources["quota"]},
    )
    _derived(
        ctx,
        sources["quota"],
        families["quota"],
        "skipped",
        batch_id=quota,
        reason="这一轮没出方向",
    )
    _derived(
        ctx,
        sources["no_base"],
        families["no_base"],
        "skipped",
        reason="没有能当底图的小变化",
    )
    proposed = _batch(
        ctx,
        families["planned"],
        "proposed",
        {"picked": [], "derived_from": sources["planned"]},
    )
    _derived(ctx, sources["planned"], families["planned"], "planned", batch_id=proposed)
    set_config(home, "batch.auto_retry", {"max_running": 5})
    out = auto_retry.kick(reopen(home))
    wanted = sorted([sources["groups"], sources["crash"]])
    assert sorted(i["subject"] for i in out["started"]) == wanted and {
        i["kind"] for i in out["started"]
    } == {"derive"}
    assert sorted(_argvs(spawned)) == sorted(
        ["plan", "--derive-from", s, "--by", auto_retry.AUTO_BY] for s in wanted
    )


# ---------------------------------------------------------------- 飞书表格 / OSS


def _names(ctx, seed_id: str, attempts: int) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_names(seed_id, name, description, name_date, source, table_attempts, created_at, updated_at)"
            " VALUES(?, '小熊', '小熊', '2026-11-19', 'model', ?, ?, ?)"
            " ON CONFLICT(seed_id) DO UPDATE SET table_attempts = excluded.table_attempts",
            (seed_id, attempts, _at(0), _at(0)),
        )


def test_feishu_table_rows_that_ran_out_are_retried(
    home,
    fake,
    tmp_path,
    spawned,  # noqa: F811
) -> None:
    """飞书表格的行写满 8 次就停下等人 table sync --retry（线路挂一阵就攒一堆）：按节奏替人清零重来；重来后 60 分钟内
    没再满才算好了（免得每次又从 15 分钟算起）；一直满着的从第一次发现起满 24 小时放弃。"""
    set_config(home, "table.enabled", True)
    ctx = reopen(home)
    seed_id = _seed(ctx, tmp_path)
    _names(ctx, seed_id, feishu_table.MAX_ATTEMPTS)
    assert feishu_table.exhausted(ctx) == {"表名": 1}
    assert auto_retry.kick(ctx) is None and spawned == []
    assert "等着重做：飞书表格" in _check(home)["detail"]
    out = auto_retry.kick(ctx, _later(16))
    assert out["started"][0]["subject"] == auto_retry.TABLE_SUBJECT
    assert _argvs(spawned) == [["table", "sync", "--retry"]]
    task_id = out["started"][0]["task_id"]
    # 同步还在跑：不再拉
    assert auto_retry.kick(ctx, _later(30)) is None and len(spawned) == 1
    # 重来后又写满了（线路还没好）：隔 1 小时再来
    _finish(ctx, task_id, {"added": 0}, status="done")
    assert auto_retry.kick(ctx, _later(58)) is None
    task_id = auto_retry.kick(ctx, _later(61))["started"][0]["task_id"]
    # 这次写进去了：60 分钟内先留着记录，过了才删
    _finish(ctx, task_id, {"added": 1}, status="done")
    _names(ctx, seed_id, 0)
    assert auto_retry.kick(ctx, _later(30)) is None and _record(
        ctx, auto_retry.TABLE_SUBJECT
    )
    assert (
        auto_retry.kick(ctx, _later(61)) is None
        and _record(ctx, auto_retry.TABLE_SUBJECT) is None
    )
    # 又满了、一直满着：从这次发现起满 24 小时放弃，doctor 里列出来
    _names(ctx, seed_id, feishu_table.MAX_ATTEMPTS)
    assert auto_retry.kick(ctx) is None
    task_id = auto_retry.kick(ctx, _later(16))["started"][0]["task_id"]
    _finish(ctx, task_id, {"added": 0}, status="done", at=_at(-24 * 60))
    out = auto_retry.kick(ctx, _later(24 * 60 + 1))
    assert (
        out["gave_up"][0]["subject"] == auto_retry.TABLE_SUBJECT
        and out["started"] == []
    )
    check = _check(home)
    assert check["level"] == "warn" and "满 24 小时没成：飞书表格" in check["detail"]
    assert "podctl table sync --retry" in check["detail"]


def test_table_retry_command_clears_every_counter(
    home,
    fake,
    tmp_path,
    spawned,  # noqa: F811
    capsys,
) -> None:
    """长重试拉起的 table sync --retry 要把 exhausted() 数到的计数都清零，不然重来之后还一直认成「写满了」。"""
    _enable_feishu(home)
    set_config(home, "table.enabled", True)
    set_config(home, "temu.listed.source", "mooya")
    ctx = reopen(home)
    seed_id = _seed(ctx, tmp_path)
    _names(ctx, seed_id, feishu_table.MAX_ATTEMPTS)
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_shelf(seed_id, state, folder_attempts, created_at, updated_at) VALUES(?, 'archived', ?, ?, ?)",
            (seed_id, feishu_table.MAX_ATTEMPTS, _at(1), _at(1)),
        )
        conn.execute(
            "INSERT INTO listed_rows(code, client, store_key, listed_at, snapshot_json, ledger_json, attempts, created_at, updated_at)"
            " VALUES('Deer0001', 'deerflow', 's3', ?, '{}', '{}', ?, ?, ?)",
            (_at(1), feishu_table.MAX_ATTEMPTS, _at(1), _at(1)),
        )
    assert feishu_table.exhausted(ctx) == {"表名": 1, "归档文件夹": 1, "已上架的款": 1}
    assert cli.main(["table", "sync", "--retry"]) == 0
    capsys.readouterr()
    assert feishu_table.exhausted(reopen(home)) == {}


def test_oss_uploads_that_ran_out_are_retried(home, fake, spawned) -> None:  # noqa: F811
    _enable_oss(home)
    ctx = reopen(home)
    assert store.exhausted(ctx) == 0
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO storage_objects(path, status, attempts, last_error, created_at, updated_at)"
            " VALUES('assets/x.png', 'pending', ?, 'HTTP 503', ?, ?)",
            (store.MAX_UPLOAD_ATTEMPTS, _at(0), _at(0)),
        )
    assert store.exhausted(ctx) == 1
    # 全局一条的从巡检第一次看到算起
    assert auto_retry.kick(ctx) is None
    out = auto_retry.kick(ctx, _later(16))
    assert out["started"][0]["subject"] == auto_retry.OSS_SUBJECT
    assert _argvs(spawned) == [["storage", "sync", "--retry"]]
    assert (
        ctx.db.scalar(
            "SELECT kind FROM bg_tasks WHERE task_id = ?",
            (out["started"][0]["task_id"],),
        )
        == "sync"
    )
    assert "在做：OSS 上传" in _check(home)["detail"]
