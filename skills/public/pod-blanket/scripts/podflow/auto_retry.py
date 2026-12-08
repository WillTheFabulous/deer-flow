"""后台长时间重试（2026-11-13 起拆解 / 策划，2026-11-19 起各后台环节，batch.auto_retry）。

各处的短重试（LLM / 出图请求几秒到几分钟、飞书表格和 OSS 每行 8 次）用完就记成失败；上游线路一挂就是半小时到几个小时，
精简通知下又不推送：2026-11-12 殷慧敏的 15 张、11-17 / 18 的 27 张图都这样一直没有候选表。现在由巡检按 long_retry 的节奏
替人重做（缺省 15 分钟、1 小时、2 小时、3 小时，之后每 3 小时一次，第一次失败起满 24 小时放弃）：

- 拆解（analyze，S…）：最近一次 analyze 后台任务瞬时失败、这张图还没策划过批次 → `seed analyze S…`（已完成的阶段跳过，
  从失败那一步接着跑；拆完自动策划，开着方向自动确认时直接出图）。
- 策划（plan，F…）：最新版本待认可 / 已批准、没归档，最近一个以原图为底的批次（二次大变化、DNA 补批不算）failed / empty
  且失败的组全是瞬时错误、或 Pattern DNA 编译一时失败（dna_error），或停在 planning 而建它的后台已经瞬时失败退出
  → `plan --family F…`。
- 出图任务（job，J…）：任务停在写指令等步骤，原因是线路、模型漏外壳 / 截断、领取次数用完；或出图槽位因线路没出成
  → maintenance.retry_jobs 把没做成的部分放回队列（已出的图不动），再 directions.start_runs 接上出图。
- 二次大变化（derive，原批次 B…）：派生批次的 P05 组全是瞬时失败（记成 skipped）或派生时程序遇到瞬时错误（failed）
  → `plan --derive-from B…`。
- 飞书表格（table，全局一条）：有行写满 8 次停了 → `table sync --retry`（全部清零重来）。
- OSS 上传（oss，全局一条）：有文件传满 8 次停了 → `storage sync --retry`。
- 瞬时错误（transient_failure / transient_group / long_retry.line_failure）：结果未知、连不上 LiteLLM / 库、流式中途断开、
  HTTP 408 / 409 / 425 / 429 / 5xx（里层包着别的 4xx 的不算）、输出截断、缺少公共外壳、图案提取时出图接口一时出错
  （seed.PatternUnavailable）、进程退出。预算不够、授权受限、没有可变字段、其它 HTTP 4xx（额度不足、请求不对）、
  安全审核、缺密钥、程序出错、P06 判 blocked、结果未知的出图请求（要人对账）都不重试。
- 节奏：已经重试过 n 次、最近一次在 t 失败，下一次在 t + delays_minutes[n]；从这一轮第一次失败起满 give_up_hours 放弃
  （doctor 里列出来）；只看 window_hours 小时内的失败；拆解 / 策划 / 二次大变化同时在跑的不超过 max_running 个；
  拆解还和收图后的拆解排队共用 batch.analyze_max_running（analyze_queue.py），已经在排的交给排队；拆解 / 策划 /
  二次大变化起之前还要容器内存够（memguard.py，按 batch.memory_guard 的 start_ratio），不够就记下时间等着；
  暂停时、这个对象正有后台在跑时都不拉。
- 记录：表 auto_retries（主键 subject）记次数、最近一次拉起的后台、下次最早什么时候、放弃时间，created_at 是这一轮第一次
  失败的时刻（放弃从它算起）。对象不再失败、拉起的也做完了就删掉这一行（之后再失败从头算）；飞书表格 / OSS 计数清零后
  再过 GLOBAL_GRACE_MINUTES 没再满才删，免得每次又从 15 分钟算起。
- 入口：cli._auto_tick 的巡检段（10 分钟一次）调 kick；doctor 调 doctor_checks。
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

from . import analyze_queue, bg, long_retry, memguard, shelf
from .config import ConfigError
from .context import Ctx
from .db import log_event
from .llm import NO_ENVELOPE
from .stages.common import StageError
from .stages.seed import PatternUnavailable
from .util import clip, iso, loads, now_iso, parse_iso, utcnow

SETTING = long_retry.SETTING
AUTO_BY = "system:auto-retry"
ANALYZE = "analyze"
PLAN = "plan"
JOB = "job"
DERIVE = "derive"
TABLE = "table"
OSS = "oss"
KIND_TEXT = {
    ANALYZE: "拆解",
    PLAN: "策划",
    JOB: "出图任务",
    DERIVE: "二次大变化",
    TABLE: "飞书表格",
    OSS: "OSS 上传",
}
# 整步重跑的后台（同时最多 max_running 个）
_HEAVY = (ANALYZE, PLAN, DERIVE)
# 全局的两条用固定的 subject
TABLE_SUBJECT = "feishu-table"
OSS_SUBJECT = "oss-upload"
_GLOBAL = (TABLE, OSS)
# 飞书表格 / OSS：清零重来后这么久没再满才算恢复（重来后的同步会马上又满）
GLOBAL_GRACE_MINUTES = 60
# 拉起的后台：kind 与命令
_SPAWN = {
    ANALYZE: ("analyze", lambda s: ["seed", "analyze", s]),
    PLAN: ("plan", lambda s: ["plan", "--family", s]),
    DERIVE: ("derive", lambda s: ["plan", "--derive-from", s, "--by", AUTO_BY]),
    TABLE: ("table", lambda s: ["table", "sync", "--retry"]),
    OSS: ("sync", lambda s: ["storage", "sync", "--retry"]),
}
CHECK = "后台长重试（batch.auto_retry）"

# 后台任务结果的错误码（cli._execute → bg.summarize 的 {error, detail}；进程没了是 bg.running 记的 exited；
# 业务库连接数满是 db_busy；图案提取时出图接口一时出错是异常类名 PatternUnavailable）
_ALWAYS = frozenset(
    {"result_unknown", "exited", "db_busy", PatternUnavailable.__name__}
)
# 策划失败的组、程序出错（internal）记的是「异常类名：说明」；这些类名是连接 / 网络这一类
_TRANSIENT_TYPES = frozenset(
    {
        "LLMResultUnknown",
        "LLMStreamError",
        "LLMError",
        # psycopg：连不上库、角色连接数满
        "OperationalError",
        "InterfaceError",
        "ConnectError",
        "ConnectTimeout",
        "ReadError",
        "ReadTimeout",
        "WriteError",
        "WriteTimeout",
        "PoolTimeout",
        "RemoteProtocolError",
        "TimeoutError",
        "ConnectionError",
    }
)
_TRUNCATED = "无法解析为 JSON"
# 输出校验没过时这两种是模型一时的写法问题，重跑通常就好；别的 schema 错误（缺字段、取值不对）不重试
_FLAKY_OUTPUT = (_TRUNCATED, NO_ENVELOPE)
_NO_KEY = "secrets.env 缺少"
_MOOYA_DOWN = "连不上 mooya"
_NAME = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*[：:]")
# 建批次（策划）的后台：它退出了，批次就停在 planning
_PLANNERS = ("plan", "analyze", "revise")
_ERROR_CHARS = 200
# doctor 里每类最多列几个
_SHOWN = 6


# ---------------------------------------------------------------- 配置


def settings(ctx: Ctx) -> dict[str, Any]:
    """batch.auto_retry（见 long_retry.settings）；写错时报 ConfigError。"""
    return long_retry.settings(ctx)


# ---------------------------------------------------------------- 什么算瞬时错误


def _http_transient(text: str) -> bool | None:
    """说明里带 HTTP 状态码时它算不算瞬时（long_retry.line_failure：5xx / 408 / 409 / 425 / 429，里层带别的 4xx 不算）；
    没带状态码时 None。"""
    if not long_retry.http_codes(text):
        return None
    return long_retry.line_failure(text)


def transient_group(text: Any) -> bool:
    """「异常类名：说明」形式的一条错误（策划失败的组、程序出错 internal 的说明）是不是瞬时的。"""
    text = str(text or "")
    found = _NAME.match(text)
    name = found[1] if found else ""
    if name == "LLMPermanentError":
        # HTTP 4xx（额度不足、请求不对）和缺密钥不重试；408 / 429 / 5xx 是上游一时出错
        return bool(_http_transient(text))
    if name == "StageOutputInvalid":
        return _flaky_output(text)
    return name in _TRANSIENT_TYPES and _NO_KEY not in text


def _flaky_output(text: str) -> bool:
    return any(mark in text for mark in _FLAKY_OUTPUT)


def transient_failure(result: dict[str, Any] | None) -> bool:
    """后台任务失败的结果（{error, detail}）是不是瞬时的。"""
    result = result or {}
    code = str(result.get("error") or "")
    detail = str(result.get("detail") or "")
    if code in _ALWAYS:
        return True
    if code == "llm_error":
        # LLMError 与 LLMPermanentError 都记成 llm_error：带 HTTP 状态码的按状态码，缺密钥不重试
        return _NO_KEY not in detail and _http_transient(detail) is not False
    if code == "stage_output_invalid":
        return _flaky_output(detail)
    if code == "internal":
        return transient_group(detail)
    return False


def _dna_transient(text: str) -> bool:
    """Pattern DNA 编译的失败（batches.plan_json.dna_error）：连不上 mooya、mooya 回 429 / 5xx 算瞬时。"""
    return text.startswith(_MOOYA_DOWN) or bool(_http_transient(text))


def batch_failure(plan_json: str | None) -> str | None:
    """以原图为底、没策划成的批次（failed / empty）：失败的组全是瞬时错误、或 DNA 编译一时失败时返回一条原因；
    正常的 empty（去重后没有新方向）、有非瞬时原因的返回 None。failed 的 failed_groups 是 {组: 错误}，empty 的是
    [{group, error}]。"""
    plan = loads(plan_json, {}) or {}
    if not isinstance(plan, dict):
        return None
    if plan.get("dna_error"):
        text = str(plan["dna_error"])
        return f"Pattern DNA 编译失败：{text}" if _dna_transient(text) else None
    groups = plan.get("failed_groups")
    if isinstance(groups, dict):
        errors = [str(v) for v in groups.values()]
    elif isinstance(groups, list):
        errors = [str(g.get("error") if isinstance(g, dict) else g) for g in groups]
    else:
        errors = []
    if errors and all(transient_group(e) for e in errors):
        return errors[0]
    return None


# ---------------------------------------------------------------- 找出该重试的


def _detail(result: dict[str, Any]) -> str:
    code = str(result.get("error") or "")
    detail = str(result.get("detail") or "")
    return f"{code}：{detail}" if detail else code


def _item(
    kind: str,
    subject: str,
    seed_id: str | None,
    family_id: str | None,
    failed_at: str,
    error: str,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "subject": subject,
        "seed_id": seed_id,
        "family_id": family_id,
        "failed_at": failed_at,
        "error": clip(error, _ERROR_CHARS),
    }


def _analyze_due(ctx: Ctx, since: str, archived: set[str]) -> list[dict[str, Any]]:
    """拆解没做完的参考图：最近一次 analyze 后台任务在窗口内瞬时失败，这张图还没策划过批次。"""
    latest: dict[str, dict[str, Any]] = {}
    for row in ctx.db.q(
        "SELECT task_id, subject, status, result_json, finished_at FROM bg_tasks WHERE kind = ? AND subject IN ("
        " SELECT subject FROM bg_tasks WHERE kind = ? AND status = 'failed' AND finished_at >= ?)"
        " ORDER BY started_at, task_id",
        (ANALYZE, ANALYZE, since),
    ):
        latest[row["subject"]] = dict(row)
    out = []
    for seed_id, task in latest.items():
        if task["status"] != "failed" or (task["finished_at"] or "") < since or seed_id in archived:
            continue
        result = loads(task["result_json"], {}) or {}
        if not transient_failure(result):
            continue
        # 已经策划过批次的，之后的失败归策划那一路（plan --family）
        planned = ctx.db.q1(
            "SELECT 1 FROM batches b JOIN families f ON f.family_id = b.family_id WHERE f.seed_id = ?",
            (seed_id,),
        )
        if planned or not ctx.db.q1("SELECT 1 FROM seeds WHERE seed_id = ?", (seed_id,)):
            continue
        out.append(_item(ANALYZE, seed_id, seed_id, None, task["finished_at"], _detail(result)))
    return out


def _original(ctx: Ctx, batch: str, rounds: str) -> str:
    """SQL 条件：batch 这个别名的批次以原图为底（不是二次大变化：plan_json 没有 derived_from、也不在 derived_rounds 里；
    也不是只有 Pattern DNA 的补批：没有 dna_backfill_of）。"""
    derived_from = ctx.db.json_text(f"{batch}.plan_json", "derived_from")
    dna_backfill_of = ctx.db.json_text(f"{batch}.plan_json", "dna_backfill_of")
    return (
        f"{derived_from} IS NULL AND {dna_backfill_of} IS NULL AND NOT EXISTS"
        f" (SELECT 1 FROM derived_rounds {rounds} WHERE {rounds}.batch_id = {batch}.batch_id)"
    )


def _dead_planner(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any] | None:
    """停在 planning 的批次：建它的后台（plan / analyze / revise，跑的时候盖住了建批次那一刻）已经瞬时失败退出时返回它。"""
    marks = ",".join("?" for _ in _PLANNERS)
    task = ctx.db.q1(
        f"SELECT result_json, finished_at FROM bg_tasks WHERE kind IN ({marks}) AND subject IN (?, ?)"
        " AND status = 'failed' AND started_at <= ? AND finished_at >= ? ORDER BY finished_at DESC LIMIT 1",
        (*_PLANNERS, row["family_id"], row["seed_id"], row["created_at"], row["created_at"]),
    )
    if task and transient_failure(loads(task["result_json"], {}) or {}):
        return dict(task)
    return None


def _plan_due(ctx: Ctx, since: str, archived: set[str]) -> list[dict[str, Any]]:
    """策划没成的系列：最新版本待认可 / 已批准，最近一个以原图为底的批次在窗口内瞬时失败（或建它的后台退出了）。"""
    rows = ctx.db.q(
        "SELECT b.batch_id, b.family_id, b.status, b.plan_json, b.created_at, b.updated_at, f.seed_id"
        " FROM batches b JOIN families f ON f.family_id = b.family_id AND f.family_version = ("
        "  SELECT MAX(f2.family_version) FROM families f2 WHERE f2.family_id = b.family_id)"
        " WHERE b.status IN ('failed', 'empty', 'planning') AND b.updated_at >= ?"
        " AND f.status IN ('pending', 'approved')"
        f" AND {_original(ctx, 'b', 'd')}"
        " AND NOT EXISTS (SELECT 1 FROM batches b2 WHERE b2.family_id = b.family_id AND b2.created_at > b.created_at"
        f"  AND {_original(ctx, 'b2', 'd2')})"
        " ORDER BY b.created_at",
        (since,),
    )
    out = []
    for row in map(dict, rows):
        if row["seed_id"] in archived:
            continue
        if row["status"] == "planning":
            task = _dead_planner(ctx, row)
            if task is None:
                continue
            failed_at = task["finished_at"]
            error = _detail(loads(task["result_json"], {}) or {})
        else:
            error = batch_failure(row["plan_json"])
            if error is None:
                continue
            failed_at = row["updated_at"]
        out.append(_item(PLAN, row["family_id"], row["seed_id"], row["family_id"], failed_at, error))
    return out


def _job_due(ctx: Ctx, since: str, archived: set[str]) -> list[dict[str, Any]]:
    """出图任务：窗口内结束的任务里，停在写指令等步骤的原因是线路类，或有出图槽位因线路没出成（maintenance.retry_reason）。"""
    from . import maintenance  # 依赖出图、表格等模块，放到用时再导入

    rows = ctx.db.q(
        "SELECT j.job_id, j.status, j.stage, j.last_error, j.updated_at, b.family_id, f.seed_id"
        " FROM jobs j JOIN batches b ON b.batch_id = j.batch_id"
        " JOIN families f ON f.family_id = b.family_id AND f.family_version = b.family_version"
        " WHERE j.updated_at >= ? AND b.status IN ('planned', 'running', 'done')"
        " AND (j.status = 'failed' OR (j.status = 'complete' AND EXISTS ("
        "  SELECT 1 FROM job_slots s WHERE s.job_id = j.job_id AND s.status = 'failed')))"
        " ORDER BY j.updated_at, j.job_id",
        (since,),
    )
    out = []
    for row in map(dict, rows):
        if row["seed_id"] in archived:
            continue
        slots = [
            dict(r)
            for r in ctx.db.q(
                "SELECT slot_id, status, last_error FROM job_slots WHERE job_id = ?",
                (row["job_id"],),
            )
        ]
        reason = maintenance.retry_reason(row, slots)
        if reason:
            out.append(
                _item(
                    JOB,
                    row["job_id"],
                    row["seed_id"],
                    row["family_id"],
                    row["updated_at"],
                    reason,
                )
            )
    return out


def _derive_due(ctx: Ctx, since: str, archived: set[str]) -> list[dict[str, Any]]:
    """二次大变化：派生时程序遇到瞬时错误（failed），或这一轮派生出的批次 P05 组全是瞬时失败（skipped，批次记 failed / empty）。"""
    out = []
    for row in map(
        dict,
        ctx.db.q(
            "SELECT d.source_batch_id, d.family_id, d.status, d.batch_id, d.reason, d.updated_at, f.seed_id"
            " FROM derived_rounds d JOIN batches b ON b.batch_id = d.source_batch_id"
            " JOIN families f ON f.family_id = b.family_id AND f.family_version = b.family_version"
            " WHERE d.status IN ('failed', 'skipped') AND d.updated_at >= ? ORDER BY d.updated_at",
            (since,),
        ),
    ):
        if row["seed_id"] in archived:
            continue
        error = None
        if row["status"] == "failed":
            error = row["reason"] if transient_group(row["reason"]) else None
        elif row["batch_id"]:
            batch = ctx.db.q1(
                "SELECT status, plan_json FROM batches WHERE batch_id = ?",
                (row["batch_id"],),
            )
            if batch and batch["status"] in ("failed", "empty"):
                error = batch_failure(batch["plan_json"])
        if error:
            out.append(
                _item(
                    DERIVE,
                    row["source_batch_id"],
                    row["seed_id"],
                    row["family_id"],
                    row["updated_at"],
                    error,
                )
            )
    return out


def _global_failed_at(ctx: Ctx, row: dict[str, Any] | None, now: dt.datetime) -> str:
    """飞书表格 / OSS 这类全局一条的：最近一次重来的后台结束的时刻，还没重来过就是第一次发现的时刻。"""
    if row and row.get("last_task_id"):
        task = ctx.db.q1(
            "SELECT finished_at FROM bg_tasks WHERE task_id = ?", (row["last_task_id"],)
        )
        if task and task["finished_at"]:
            return task["finished_at"]
    if row:
        return row.get("failed_at") or row["created_at"]
    return iso(now)


def _table_due(
    ctx: Ctx, rows: dict[str, dict[str, Any]], now: dt.datetime
) -> list[dict[str, Any]]:
    from . import feishu_table  # 表格依赖很多模块，放到用时再导入

    counts = feishu_table.exhausted(ctx)
    if not counts:
        return []
    text = "、".join(f"{k} {v}" for k, v in counts.items())
    failed_at = _global_failed_at(ctx, rows.get(TABLE_SUBJECT), now)
    error = f"飞书表格写满 {feishu_table.MAX_ATTEMPTS} 次停下：{text}"
    return [_item(TABLE, TABLE_SUBJECT, None, None, failed_at, error)]


def _oss_due(
    ctx: Ctx, rows: dict[str, dict[str, Any]], now: dt.datetime
) -> list[dict[str, Any]]:
    from . import store  # 存储依赖 OSS 客户端，放到用时再导入

    count = store.exhausted(ctx)
    if not count:
        return []
    failed_at = _global_failed_at(ctx, rows.get(OSS_SUBJECT), now)
    error = f"{count} 个文件传满 {store.MAX_UPLOAD_ATTEMPTS} 次没传上 OSS"
    return [_item(OSS, OSS_SUBJECT, None, None, failed_at, error)]


def due(
    ctx: Ctx,
    now: dt.datetime | None = None,
    *,
    rows: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """现在处在瞬时失败里的对象（不看冷却、次数、有没有后台在跑），按失败时间先后：
    [{kind, subject, seed_id, family_id, failed_at, error}]。"""
    conf = settings(ctx)
    now = now or utcnow()
    rows = _rows(ctx) if rows is None else rows
    since = iso(now - dt.timedelta(hours=conf["window_hours"]))
    archived = shelf.archived_seeds(ctx) if shelf.enabled(ctx) else set()
    items = (
        _analyze_due(ctx, since, archived)
        + _plan_due(ctx, since, archived)
        + _job_due(ctx, since, archived)
        + _derive_due(ctx, since, archived)
        + _table_due(ctx, rows, now)
        + _oss_due(ctx, rows, now)
    )
    return sorted(items, key=lambda i: (i["failed_at"] or "", i["subject"]))


# ---------------------------------------------------------------- 拉起与记录


def _rows(ctx: Ctx) -> dict[str, dict[str, Any]]:
    return {r["subject"]: dict(r) for r in ctx.db.q("SELECT * FROM auto_retries ORDER BY subject")}


def _save(
    ctx: Ctx,
    item: dict[str, Any],
    *,
    attempts: int,
    task_id: str | None,
    next_at: str | None = None,
    gave_up_at: str | None = None,
    event: str | None = None,
) -> None:
    """新的一行 created_at 记这一轮第一次失败的时刻（放弃从它算起），之后不改。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO auto_retries(subject, kind, attempts, last_task_id, last_error, failed_at, next_at, gave_up_at,"
            " created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(subject) DO UPDATE SET"
            " kind = excluded.kind, attempts = excluded.attempts, last_task_id = excluded.last_task_id,"
            " last_error = excluded.last_error, failed_at = excluded.failed_at, next_at = excluded.next_at,"
            " gave_up_at = excluded.gave_up_at, updated_at = excluded.updated_at",
            (
                item["subject"],
                item["kind"],
                attempts,
                task_id,
                item["error"],
                item["failed_at"],
                next_at,
                gave_up_at,
                item["failed_at"] or now,
                now,
            ),
        )
        if event:
            log_event(
                conn,
                item["subject"],
                event,
                {"kind": item["kind"], "attempts": attempts, "task_id": task_id, "error": item["error"]},
            )


def _job_active(ctx: Ctx, job_id: str) -> bool:
    return bool(
        ctx.db.q1(
            "SELECT 1 FROM jobs WHERE job_id = ? AND status IN ('ready', 'running', 'blocked')",
            (job_id,),
        )
    )


def _in_progress(ctx: Ctx, row: dict[str, Any], running_ids: set[str]) -> bool:
    """这一行拉起的重做还在进行：后台还在跑，或放回队列的出图任务还没出完。"""
    if row["kind"] == JOB:
        return _job_active(ctx, row["subject"])
    return row.get("last_task_id") in running_ids


def _keep(
    ctx: Ctx, row: dict[str, Any], running_ids: set[str], now: dt.datetime
) -> bool:
    """不再失败的记录要不要先留着：重做还在进行；飞书表格 / OSS 清零重来后不到 GLOBAL_GRACE_MINUTES。"""
    if _in_progress(ctx, row, running_ids):
        return True
    if row["kind"] in _GLOBAL:
        since = parse_iso(_global_failed_at(ctx, row, now)) or now
        return now - since < dt.timedelta(minutes=GLOBAL_GRACE_MINUTES)
    return False


def _forget(ctx: Ctx, rows: list[dict[str, Any]]) -> None:
    """不再失败（重做成了、人手动重跑好了、过了窗口、归档了）的记录删掉，之后再失败从头算。"""
    if not rows:
        return
    with ctx.db.tx() as conn:
        for row in rows:
            conn.execute("DELETE FROM auto_retries WHERE subject = ?", (row["subject"],))
            log_event(conn, row["subject"], "auto_retry_cleared", {"kind": row["kind"], "attempts": row["attempts"]})


def _brief(item: dict[str, Any], attempts: int) -> dict[str, Any]:
    return {"subject": item["subject"], "kind": item["kind"], "attempt": attempts, "error": item["error"]}


def _start(ctx: Ctx, item: dict[str, Any]) -> tuple[bool, str | None]:
    """重做一次：(做了没有, 拉起的后台编号)。出图任务直接在库里放回队列，不拉后台。"""
    kind = item["kind"]
    if kind == JOB:
        from . import maintenance  # 依赖出图、表格等模块，放到用时再导入

        try:
            out = maintenance.retry_jobs(ctx, [item["subject"]], by=AUTO_BY)
        except StageError:
            return False, None
        return bool(out["jobs"]), None
    bg_kind, argv = _SPAWN[kind]
    notify = (
        kind in _HEAVY and str(ctx.setting("notify.style", "full") or "full") == "full"
    )
    task = bg.spawn(
        ctx, argv(item["subject"]), kind=bg_kind, subject=item["subject"], notify=notify
    )
    return True, task["task_id"]


def kick(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any] | None:
    """巡检调：到点的重做一次，满期限的记放弃。没重做、也没新放弃的返回 None。"""
    conf = settings(ctx)
    if not conf["enabled"] or ctx.db.get_meta("paused") == "1":
        return None
    now = now or utcnow()
    rows = _rows(ctx)
    items = due(ctx, now, rows=rows)
    running = bg.running(ctx)
    running_ids = {t["task_id"] for t in running}
    busy = {t["subject"] for t in running if t.get("subject")}
    # 拆解和收图后的拆解排队共用 batch.analyze_max_running 与内存放行；已经在排的交给排队拉起
    queued = analyze_queue.queued_ids(ctx)
    failing = {i["subject"] for i in items}
    _forget(
        ctx,
        [
            r
            for s, r in rows.items()
            if s not in failing and not _keep(ctx, r, running_ids, now)
        ],
    )
    slots = conf["max_running"] - sum(
        1
        for r in rows.values()
        if r["kind"] in _HEAVY and r.get("last_task_id") in running_ids
    )
    started: list[dict[str, Any]] = []
    gave_up: list[dict[str, Any]] = []
    jobs = False
    for item in items:
        row = rows.get(item["subject"]) or {}
        heavy = item["kind"] in _HEAVY
        # 这个对象正有后台在跑（我们拉起的、人手动重跑的、别的阶段）：等它结束；整步重跑的连参考图、系列上的也等
        keys = (
            {item["subject"], item["seed_id"], item["family_id"]}
            if heavy
            else {item["subject"]}
        )
        if busy & keys:
            continue
        if item["kind"] == ANALYZE and item["subject"] in queued:
            continue
        if row.get("gave_up_at"):
            continue
        attempts = int(row.get("attempts") or 0)
        last_task = row.get("last_task_id")
        last = parse_iso(item["failed_at"]) or now
        first = parse_iso(row.get("created_at")) or last
        ready_at = long_retry.next_at(
            conf, first_failed=first, last_failed=last, attempts=attempts
        )
        if ready_at is None:
            _save(
                ctx,
                item,
                attempts=attempts,
                task_id=last_task,
                gave_up_at=now_iso(),
                event="auto_retry_gave_up",
            )
            gave_up.append(_brief(item, attempts))
            continue
        if item["kind"] == ANALYZE:
            no_room = not analyze_queue.can_start(ctx, running)
        else:
            no_room = heavy and not memguard.room(
                ctx,
                memguard.ANALYZE_MB
                + memguard.ramp_mb(running, memguard.HEAVY_KINDS, memguard.ANALYZE_MB),
            )
        if now < ready_at or (heavy and slots <= 0) or no_room:
            # 等到点或等空位：记下最早什么时候重做（doctor 里看），没变就不写
            ready = iso(ready_at)
            if (
                not row
                or row.get("next_at") != ready
                or row.get("failed_at") != item["failed_at"]
            ):
                _save(ctx, item, attempts=attempts, task_id=last_task, next_at=ready)
            continue
        done, task_id = _start(ctx, item)
        if not done:
            continue
        _save(ctx, item, attempts=attempts + 1, task_id=task_id, event="auto_retry")
        if heavy:
            slots -= 1
            # 刚起的还没占上内存：记进在跑的，后面的拆解名额和内存余量都把它算上
            running.append(
                {
                    "kind": _SPAWN[item["kind"]][0],
                    "subject": item["subject"],
                    "task_id": task_id,
                    "pid": ctx.db.scalar(
                        "SELECT pid FROM bg_tasks WHERE task_id = ?", (task_id,)
                    ),
                }
            )
        jobs = jobs or item["kind"] == JOB
        started.append(
            {**_brief(item, attempts + 1), **({"task_id": task_id} if task_id else {})}
        )
    if jobs:
        from . import directions  # 方向依赖 worker，放到用时再导入

        directions.start_runs(ctx)
    if not (started or gave_up):
        return None
    return {"started": started, "gave_up": gave_up}


# ---------------------------------------------------------------- 自检


def status(ctx: Ctx) -> dict[str, Any]:
    """开关与设置，加上在做的、等着重做的、满期限放弃了的。"""
    conf = settings(ctx)
    running_ids = {t["task_id"] for t in bg.running(ctx)}
    waiting: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []
    gave_up: list[dict[str, Any]] = []
    for row in _rows(ctx).values():
        if row.get("gave_up_at"):
            gave_up.append(row)
        elif _in_progress(ctx, row, running_ids):
            active.append(row)
        else:
            waiting.append(row)
    return {**conf, "running": active, "waiting": waiting, "gave_up": gave_up}


def _label(row: dict[str, Any]) -> str:
    kind = KIND_TEXT.get(row["kind"], row["kind"])
    return kind if row["kind"] in _GLOBAL else f"{row['subject']}（{kind}）"


def _names(rows: list[dict[str, Any]], tz: ZoneInfo, *, when: bool = False) -> str:
    def one(row: dict[str, Any]) -> str:
        at = parse_iso(row.get("next_at")) if when else None
        return _label(row) + (f" {at.astimezone(tz):%m-%d %H:%M} 起" if at else "")

    text = "、".join(one(r) for r in rows[:_SHOWN])
    return text + (f" 等 {len(rows)} 个" if len(rows) > _SHOWN else "")


def doctor_checks(ctx: Ctx) -> list[dict[str, Any]]:
    """doctor 里的一项：开没开、节奏、在做 / 等着重做的、满期限没成的（有就 warn）。"""
    try:
        info = status(ctx)
    except ConfigError as exc:
        return [{"check": CHECK, "ok": False, "level": "error", "detail": f"{SETTING} 写错了：{exc}"}]
    if not info["enabled"]:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "warn",
                "detail": "关着：拆解 / 策划 / 出图任务 / 二次大变化 / 飞书表格 / OSS 上传因线路没做成的，要人手动重做"
                "（seed analyze S… / plan --family F… / job retry J… / plan --derive-from B… / table sync --retry / storage sync --retry）",
            }
        ]
    tz = ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))
    detail = (
        f"开着：{long_retry.describe(info)}；只看 {info['window_hours']:g} 小时内的失败，"
        f"拆解 / 策划 / 二次大变化同时最多 {info['max_running']} 个"
    )
    if info["legacy"]:
        detail += f"（{' / '.join(info['legacy'])} 已不用，节奏看 delays_minutes / give_up_hours）"
    if info["running"]:
        detail += f"；在做：{_names(info['running'], tz)}"
    if info["waiting"]:
        detail += f"；等着重做：{_names(info['waiting'], tz, when=True)}"
    if not info["gave_up"]:
        return [{"check": CHECK, "ok": True, "level": "ok", "detail": detail}]
    detail += (
        f"；满 {info['give_up_hours']:g} 小时没成：{_names(info['gave_up'], tz)}，看后台日志找原因后手动重做"
        "（拆解 podctl seed analyze S…，策划 podctl plan --family F…，出图任务 podctl job retry J…，"
        "二次大变化 podctl plan --derive-from B…，飞书表格 podctl table sync --retry，OSS podctl storage sync --retry）"
    )
    return [{"check": CHECK, "ok": False, "level": "warn", "detail": detail}]
