"""Pattern DNA 补批（2026-11-13）：原批次策划时 DNA 编译没做成，普通方向照常出图，DNA 之后单独补一批。

- 记录：表 dna_backfills（主键 source_batch_id），原批次落库时由 dna.queue_backfill 写 pending，next_at 是最早什么时候补。
- due()：pending 且到了 next_at（或 running 但超过编译时限还没收尾，说明那个进程没了）；暂停时、plan.dna 关着、
  plan.dna.backfill.enabled 关着时为空。原批次已作废、系列已归档的不补，记 cancelled。
- kick()：有 due、没有 kind=dna 的后台在跑时拉起 `plan --dna-due`（单实例，一次只编一个，免得压垮 mooya），
  巡检（cli._auto_tick）调。
- run_due()：逐个认领 → mooya 编译 → stages/plan.plan_dna_backfill 落一批只有 DNA 的方向 → 开着方向自动确认时全部确认、
  开始出图；失败 attempts + 1：线路类（连不上 mooya、超时、5xx）按 batch.auto_retry 的节奏排下一次（long_retry，
  从原批次落库算起满 24 小时放弃），别的原因（mooya 回 4xx 等）直接记 gave_up（doctor 里列出来）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from . import bg, directions, long_retry
from . import dna as dnamod
from .config import ConfigError
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .stages.plan import plan_dna_backfill
from .util import iso, parse_iso, utcnow

KIND = "dna"
AUTO_BY = "system:auto"
# 原批次在这几种状态时才补（作废、换批、没出方向的不补）
SOURCE_STATUSES = ("proposed", "planned", "running", "done")
# running 超过「编译时限 + 这么多秒」还没收尾：认领它的进程已经没了，重新补
_STALE_GRACE_SECONDS = 600


def enabled(ctx: Ctx) -> bool:
    return (
        dnamod.dna_settings(ctx) is not None
        and dnamod.backfill_settings(ctx)["enabled"]
    )


def _archived(ctx: Ctx) -> set[str]:
    from . import shelf  # 归档模块依赖任务视图，放到用时再导入

    return shelf.archived_families(ctx)


def _stale_before(ctx: Ctx, now: dt.datetime) -> dt.datetime:
    timeout = float(
        (dnamod.dna_settings(ctx) or {}).get("timeout_seconds")
        or dnamod.DEFAULT_TIMEOUT_SECONDS
    )
    return now - dt.timedelta(seconds=timeout + _STALE_GRACE_SECONDS)


def due(ctx: Ctx, now: dt.datetime | None = None) -> list[dict[str, Any]]:
    """到点该补的记录（按原批次号）。"""
    if ctx.db.get_meta("paused") == "1":
        return []
    try:
        if not enabled(ctx):
            return []
    except ConfigError:
        return []
    now = now or utcnow()
    stale = _stale_before(ctx, now)
    out = []
    for row in ctx.db.q(
        "SELECT * FROM dna_backfills WHERE status IN ('pending', 'running') ORDER BY source_batch_id"
    ):
        row = dict(row)
        if row["status"] == "pending":
            when = parse_iso(row["next_at"])
            if when is not None and when > now:
                continue
        elif (parse_iso(row["updated_at"]) or now) > stale:
            continue
        out.append(row)
    return out


def kick(ctx: Ctx) -> dict[str, Any] | None:
    """有该补的、又没有补批进程在跑时，拉起一个后台 `plan --dna-due`。"""
    if any(t["kind"] == KIND for t in bg.running(ctx)):
        return None
    try:
        if not due(ctx):
            return None
    except (ConfigError, StageError):
        return None
    return bg.spawn(ctx, ["plan", "--dna-due"], kind=KIND)


def _update(ctx: Ctx, source: str, event: str, **fields: Any) -> None:
    fields["updated_at"] = iso(utcnow())
    sets = ", ".join(f"{k} = ?" for k in fields)
    with ctx.db.tx() as conn:
        conn.execute(
            f"UPDATE dna_backfills SET {sets} WHERE source_batch_id = ?",
            (*fields.values(), source),
        )
        log_event(
            conn, source, event, {k: v for k, v in fields.items() if k != "updated_at"}
        )


def _claim(ctx: Ctx, row: dict[str, Any]) -> bool:
    """pending / 过期的 running 改成 running；别的进程先改了（行数为 0）返回 False。"""
    with ctx.db.tx() as conn:
        return bool(
            conn.execute(
                "UPDATE dna_backfills SET status = 'running', updated_at = ?"
                " WHERE source_batch_id = ? AND status = ? AND updated_at = ?",
                (
                    iso(utcnow()),
                    row["source_batch_id"],
                    row["status"],
                    row["updated_at"],
                ),
            ).rowcount
        )


def _skip_reason(ctx: Ctx, row: dict[str, Any], archived: set[str]) -> str | None:
    batch = ctx.db.q1(
        "SELECT status FROM batches WHERE batch_id = ?", (row["source_batch_id"],)
    )
    if batch is None or batch["status"] not in SOURCE_STATUSES:
        return f"原批次 {row['source_batch_id']} 已是 {batch['status'] if batch else '不存在'}，不补"
    if row["family_id"] in archived:
        return f"{row['family_id']} 已归档，不补"
    return None


def run_one(ctx: Ctx, row: dict[str, Any], *, by: str = AUTO_BY) -> dict[str, Any]:
    """补一个原批次的 DNA：编译 → 落批 → 自动确认。失败记次数与原因后抛出。"""
    source = row["source_batch_id"]
    src = ctx.db.q1(
        "SELECT b.family_id, f.seed_id FROM batches b JOIN families f"
        " ON f.family_id = b.family_id AND f.family_version = b.family_version WHERE b.batch_id = ?",
        (source,),
    )
    attempts = int(row["attempts"] or 0) + 1
    try:
        compiled = dnamod.compile_for_seed(
            ctx, src["seed_id"], idempotency_key=f"dna-backfill:{source}:{attempts}"
        )
        plan = plan_dna_backfill(ctx, source, compiled)
    except Exception as exc:  # noqa: BLE001 — 记下原因、按节奏排下一次，下一个原批次照常补
        error = dnamod.error_text(exc)
        when = None
        if long_retry.line_failure(error):
            now = utcnow()
            when = long_retry.next_at(
                long_retry.settings_or_defaults(ctx),
                first_failed=parse_iso(row["created_at"]) or now,
                last_failed=now,
                attempts=attempts,
            )
        if when is None:
            _update(
                ctx,
                source,
                "dna_backfill_gave_up",
                status="gave_up",
                attempts=attempts,
                last_error=error,
            )
        else:
            _update(
                ctx,
                source,
                "dna_backfill_failed",
                status="pending",
                attempts=attempts,
                last_error=error,
                next_at=iso(when),
            )
        raise StageError(f"{source} 补 Pattern DNA 没成：{error}") from exc
    _update(
        ctx,
        source,
        "dna_backfill_done",
        status="done",
        attempts=attempts,
        batch_id=plan["batch_id"],
    )
    plan.update(directions.auto_confirm(ctx, plan))
    return plan


def run_due(ctx: Ctx, *, by: str = AUTO_BY) -> dict[str, Any]:
    """把到点的补批逐个做完：{planned: [策划结果], failed: [{source, reason}], skipped: [{source, reason}]}。"""
    planned: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    archived = _archived(ctx)
    for row in due(ctx):
        source = row["source_batch_id"]
        reason = _skip_reason(ctx, row, archived)
        if reason:
            _update(
                ctx,
                source,
                "dna_backfill_cancelled",
                status="cancelled",
                last_error=reason,
            )
            skipped.append({"source": source, "reason": reason})
            continue
        if not _claim(ctx, row):
            continue
        bg.step(ctx, f"补 Pattern DNA：{source}")
        try:
            planned.append(run_one(ctx, row, by=by))
        except StageError as exc:
            failed.append({"source": source, "reason": str(exc)[:300]})
    return {"planned": planned, "failed": failed, "skipped": skipped}


def status(ctx: Ctx) -> dict[str, Any]:
    """补批记录与现在该补的（doctor / 命令输出用）。"""
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT source_batch_id, family_id, status, attempts, next_at, batch_id, last_error, updated_at"
            " FROM dna_backfills ORDER BY source_batch_id DESC LIMIT 20"
        )
    ]
    return {
        "enabled": enabled(ctx),
        "due": [r["source_batch_id"] for r in due(ctx)],
        "records": rows,
    }


CHECK = "Pattern DNA 补批（plan.dna.backfill）"
_STATUS_LABELS = {
    "pending": "等着补",
    "running": "在补",
    "done": "补好",
    "gave_up": "没补成",
    "cancelled": "不补了",
}


def doctor_checks(ctx: Ctx) -> list[dict[str, Any]]:
    """doctor 一项（开着 DNA 才有）：各状态几条；补了几次都没成（gave_up）的列出来并 warn。"""
    try:
        if dnamod.dna_settings(ctx) is None:
            return []
        settings = dnamod.backfill_settings(ctx)
        pace = long_retry.settings(ctx)
    except ConfigError as exc:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "error",
                "detail": f"plan.dna 或 batch.auto_retry 写错了：{exc}",
            }
        ]
    if not settings["enabled"]:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "warn",
                "detail": "关着：DNA 编译没做成的批次只出普通方向，不再补 DNA",
            }
        ]
    counts = {
        r["status"]: int(r["n"])
        for r in ctx.db.q(
            "SELECT status, COUNT(*) AS n FROM dna_backfills GROUP BY status"
        )
    }
    gave_up = [
        r["source_batch_id"]
        for r in ctx.db.q(
            "SELECT source_batch_id FROM dna_backfills WHERE status = 'gave_up'"
            " ORDER BY source_batch_id DESC LIMIT 10"
        )
    ]
    detail = f"开着：编译没做成的批次按 {long_retry.describe(pace)}（mooya 回 4xx 这类不是线路问题的不再补）"
    if counts:
        detail += "；" + "，".join(
            f"{_STATUS_LABELS.get(k, k)} {v}" for k, v in sorted(counts.items())
        )
    if not gave_up:
        return [{"check": CHECK, "ok": True, "level": "ok", "detail": detail}]
    detail += (
        f"；没补成：{'、'.join(gave_up)}（`podctl plan --dna-due --preview` 看原因）"
    )
    return [{"check": CHECK, "ok": False, "level": "warn", "detail": detail}]
