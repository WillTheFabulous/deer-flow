"""收图后的拆解排队（2026-11-30，batch.analyze_max_running）。

11-29 20:31 一次收了 26 张图，网关给每张图起一个 `seed analyze --detach`，26 个进程（拆解时每个 250–400MB）同时跑，
把网关容器的 6G 吃满，网关 worker 被 OOM 杀掉，飞书机器人和每分钟的巡检停了 6 个多小时。现在 `seed analyze --detach`
（网关收图、人设、命令行）先看在跑的拆解类后台（analyze / extract / describe，含后台长重试拉起的）有没有满 max_running 个：

- 没满、内存也够（memguard：实占 + 在跑拆解还会涨的 + 这一个的峰值不超过上限 70%）、前面也没人排队：照旧马上拉起；
- 不然：记进 analyze_queue（一张参考图一行，argv 是去掉 --detach 的原命令，notify 照原命令），返回 queued 和前面还有几张；
- 补拉：每个拆解类后台结束时（cli.main）和网关定时器每分钟（cli._auto_tick）各 kick 一次，按排进来的先后补满空位；
  轮到时这张图已经有拆解在跑（人手动起的、长重试起的），这一条作废，不再起第二个；
- 一个拆解都没在跑时，内存实占不超过 85% 也放 1 个，免得内存一直被别的后台占着时整队卡住。

后台长重试拉起拆解前也看这个上限和内存（auto_retry.kick）。写 false 回到以前：每张图马上起拆解。暂停（podctl pause）
不影响拆解，和以前一样。2026-11-30 中午起上限缺省 6 → 8（有了按内存放行，网关容器同日 6G → 7G）。
"""

from __future__ import annotations

from typing import Any

from . import bg, lease, memguard
from .db import log_event
from .stages.common import StageError
from .util import dumps, loads, now_iso, parse_iso, utcnow

SETTING = "batch.analyze_max_running"
DEFAULT_MAX = 8
# 占拆解名额的后台：拆解（含拆完接着的自动策划）、图案提取、画面描述
KINDS = ("analyze", "extract", "describe")
# 轮到时这张图上有这些后台在跑，就不再起
_SAME_SEED = ("analyze", "extract")
LEASE_KEY = "analyze_queue.kick"
LEASE_SECONDS = 60
CHECK = "拆解排队（batch.analyze_max_running）"
# 排在最前面的等了这么久还没轮到：doctor 报 warn（在跑的拆解可能卡住了）
WAIT_WARN_MINUTES = 60
_SHOWN = 6


def setting_error(ctx: Any) -> str | None:
    """配置写错时的说明（正整数或 false 才对）；写对了返回 None。"""
    raw = ctx.setting(SETTING, DEFAULT_MAX)
    if raw is None or raw is False:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return f"{SETTING} 写错了（{raw!r}）：按 {DEFAULT_MAX} 个算；写正整数，或 false（不排队，每张图马上拆）"
    return None


def max_running(ctx: Any) -> int | None:
    """同时最多几个拆解类后台；None = 不限（写了 false）。写错了按缺省，不挡收图（doctor 报错）。"""
    raw = ctx.setting(SETTING, DEFAULT_MAX)
    if raw is False:
        return None
    if raw is None or setting_error(ctx):
        return DEFAULT_MAX
    return int(raw)


def busy(running: list[dict[str, Any]]) -> int:
    return sum(1 for t in running if t["kind"] in KINDS)


def free_slots(ctx: Any, running: list[dict[str, Any]] | None = None) -> int | None:
    """还能再起几个拆解类后台；None = 不限。"""
    limit = max_running(ctx)
    if limit is None:
        return None
    return limit - busy(bg.running(ctx) if running is None else running)


def can_start(ctx: Any, running: list[dict[str, Any]]) -> bool:
    """再起一个拆解行不行：名额没满，内存也够（实占 + 在跑拆解还会涨的 + 这一个的峰值 ≤ 上限 × start_ratio）；
    一个拆解都没在跑时内存按 idle_ratio 放宽。写了 false（不排队）时一律行。"""
    slots = free_slots(ctx, running)
    if slots is None:
        return True
    if slots <= 0:
        return False
    need = memguard.ANALYZE_MB + memguard.ramp_mb(
        running, memguard.HEAVY_KINDS, memguard.ANALYZE_MB
    )
    if memguard.room(ctx, need):
        return True
    return busy(running) == 0 and memguard.room(ctx, memguard.ANALYZE_MB, "idle_ratio")


def queued(ctx: Any) -> list[dict[str, Any]]:
    """排着的，先排进来的在前。"""
    return [
        dict(r)
        for r in ctx.db.q("SELECT * FROM analyze_queue ORDER BY queued_at, seed_id")
    ]


def positions(ctx: Any) -> dict[str, int]:
    """参考图 → 排第几（从 1 数）。"""
    return {row["seed_id"]: n for n, row in enumerate(queued(ctx), 1)}


def queued_ids(ctx: Any) -> set[str]:
    return {r[0] for r in ctx.db.q("SELECT seed_id FROM analyze_queue")}


def _arrival() -> str:
    """排进来的时刻，精确到微秒：一次收几十张图时同一秒里会排进好几张，先来的先拆。"""
    return utcnow().isoformat(timespec="microseconds")


def _seed_busy(running: list[dict[str, Any]], seed_id: str) -> dict[str, Any] | None:
    return next(
        (t for t in running if t["kind"] in _SAME_SEED and t["subject"] == seed_id),
        None,
    )


def _queued_reply(seed_id: str, position: int, limit: int | None) -> dict[str, Any]:
    ahead = position - 1
    return {
        "seed_id": seed_id,
        "queued": True,
        "position": position,
        "ahead": ahead,
        "max_running": limit,
        "message": (
            f"{seed_id} 排队拆解：同时最多拆 {limit} 张（内存紧时更少），"
            + (f"前面还有 {ahead} 张，" if ahead else "下一个就轮到它，")
            + "轮到会自动开始，不用再发命令"
        ),
    }


def request(ctx: Any, seed_id: str, argv: list[str], *, notify: bool) -> dict[str, Any]:
    """`seed analyze S… --detach`：名额和内存都够、前面没人排队就马上拉起（返回后台任务），否则排进队（返回 queued）。

    这张图正有拆解 / 图案提取在跑时报错，不再起第二个；已经在排的保住原来的位置，命令换成新的，notify 只加不减。
    """
    running = bg.running(ctx)
    current = _seed_busy(running, seed_id)
    if current:
        raise StageError(
            f"{seed_id} 正在{bg.KIND_LABELS.get(current['kind'], current['kind'])}（{current['task_id']}），"
            "做完会接着往下走，不用再起"
        )
    limit = max_running(ctx)
    waiting = queued(ctx)
    if not waiting and can_start(ctx, running):
        return bg.spawn(ctx, argv, kind="analyze", subject=seed_id, notify=notify)
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO analyze_queue(seed_id, argv_json, notify, queued_at, updated_at) VALUES(?, ?, ?, ?, ?)"
            " ON CONFLICT(seed_id) DO UPDATE SET argv_json = excluded.argv_json,"
            " notify = CASE WHEN analyze_queue.notify = 1 THEN 1 ELSE excluded.notify END, updated_at = excluded.updated_at",
            (seed_id, dumps(argv), int(notify), _arrival(), now_iso()),
        )
        log_event(
            conn,
            seed_id,
            "analyze_queued",
            {
                "argv": argv,
                "notify": notify,
                "running": busy(running),
                "max_running": limit,
            },
        )
    started = {t["seed_id"]: t for t in kick(ctx)}
    if seed_id in started:
        return {**started[seed_id]["task"], "seed_id": seed_id}
    position = positions(ctx).get(seed_id)
    if position is None:
        # 这一下被别的进程拉起了（或作废了：刚好有拆解在跑）
        return {
            "seed_id": seed_id,
            "queued": False,
            "message": f"{seed_id} 已经轮到，开始拆解",
        }
    return _queued_reply(seed_id, position, limit)


def _claim(ctx: Any, row: dict[str, Any]) -> bool:
    """从队里取出这一行（别的进程先取走了返回 False）。"""
    with ctx.db.tx() as conn:
        return (
            conn.execute(
                "DELETE FROM analyze_queue WHERE seed_id = ? AND queued_at = ?",
                (row["seed_id"], row["queued_at"]),
            ).rowcount
            == 1
        )


def _put_back(ctx: Any, row: dict[str, Any]) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO analyze_queue(seed_id, argv_json, notify, queued_at, updated_at) VALUES(?, ?, ?, ?, ?)"
            " ON CONFLICT(seed_id) DO NOTHING",
            (
                row["seed_id"],
                row["argv_json"],
                row["notify"],
                row["queued_at"],
                now_iso(),
            ),
        )


def _waited(row: dict[str, Any]) -> float:
    try:
        return round((utcnow() - parse_iso(row["queued_at"])).total_seconds() / 60, 1)
    except (TypeError, ValueError):
        return 0.0


def kick(ctx: Any) -> list[dict[str, Any]]:
    """名额和内存都够就按排进来的先后拉起排着的拆解：[{seed_id, task_id, task}]。没排着的、别的进程在拉时什么也不做。"""
    if not ctx.db.q1("SELECT 1 FROM analyze_queue LIMIT 1"):
        return []
    if not lease.take(ctx, LEASE_KEY, LEASE_SECONDS):
        return []
    started: list[dict[str, Any]] = []
    try:
        running = bg.running(ctx)
        for row in queued(ctx):
            seed_id = row["seed_id"]
            current = _seed_busy(running, seed_id)
            gone = not ctx.db.q1("SELECT 1 FROM seeds WHERE seed_id = ?", (seed_id,))
            if current or gone:
                # 这张图已经有拆解在跑（人手动起的、长重试起的），或参考图删了：这一条作废，满名额时也清
                if _claim(ctx, row):
                    with ctx.db.tx() as conn:
                        log_event(
                            conn,
                            seed_id,
                            "analyze_queue_dropped",
                            {
                                "reason": "seed_gone" if gone else "already_running",
                                "task_id": (current or {}).get("task_id"),
                            },
                        )
                continue
            if not can_start(ctx, running):
                break
            if not _claim(ctx, row):
                continue
            try:
                task = bg.spawn(
                    ctx,
                    loads(row["argv_json"], []),
                    kind="analyze",
                    subject=seed_id,
                    notify=bool(row["notify"]),
                )
            except Exception:
                _put_back(ctx, row)
                raise
            with ctx.db.tx() as conn:
                log_event(
                    conn,
                    seed_id,
                    "analyze_dequeued",
                    {"task_id": task["task_id"], "waited_minutes": _waited(row)},
                )
            started.append(
                {"seed_id": seed_id, "task_id": task["task_id"], "task": task}
            )
            # 刚起的还没占上内存：带上 pid，下一张按它还会涨到的峰值留余量
            running.append(
                {
                    "kind": "analyze",
                    "subject": seed_id,
                    "task_id": task["task_id"],
                    "pid": task.get("pid"),
                }
            )
    finally:
        lease.drop(ctx, LEASE_KEY)
    return started


def after_task(ctx: Any, task_id: str) -> list[dict[str, Any]]:
    """后台任务做完时调（cli.main）：拆解类的空出一个名额，接着拉排着的。"""
    row = ctx.db.q1("SELECT kind FROM bg_tasks WHERE task_id = ?", (task_id,))
    if not row or row["kind"] not in KINDS:
        return []
    return kick(ctx)


def status(ctx: Any) -> dict[str, Any]:
    running = bg.running(ctx)
    rows = queued(ctx)
    return {
        "max_running": max_running(ctx),
        "running": busy(running),
        "queued": [
            {
                "seed_id": r["seed_id"],
                "queued_at": r["queued_at"],
                "waited_minutes": _waited(r),
            }
            for r in rows
        ],
    }


def doctor_checks(ctx: Any) -> list[dict[str, Any]]:
    """doctor 里的一项：上限、在跑几个、排着几张；配置写错报错，关着、排最前的等太久报 warn。"""
    error = setting_error(ctx)
    if error:
        return [{"check": CHECK, "ok": False, "level": "error", "detail": error}]
    info = status(ctx)
    if info["max_running"] is None:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "warn",
                "detail": "关着（false）：每张图马上起拆解，一次进几十张图会把网关容器的内存吃满（2026-11-29 网关被 OOM 杀掉过）",
            }
        ]
    detail = (
        f"同时最多 {info['max_running']} 个拆解（含图案提取、画面描述、长重试拉起的，内存紧时更少）；"
        f"在跑 {info['running']} 个，{memguard.describe()}"
    )
    rows = info["queued"]
    if not rows:
        return [
            {
                "check": CHECK,
                "ok": True,
                "level": "ok",
                "detail": detail + "，没有排队的",
            }
        ]
    names = "、".join(r["seed_id"] for r in rows[:_SHOWN]) + (
        f" 等 {len(rows)} 张" if len(rows) > _SHOWN else ""
    )
    oldest = rows[0]["waited_minutes"]
    detail += f"，排队 {len(rows)} 张：{names}（最前面的排了 {oldest:g} 分钟）"
    if oldest < WAIT_WARN_MINUTES:
        return [{"check": CHECK, "ok": True, "level": "ok", "detail": detail}]
    return [
        {
            "check": CHECK,
            "ok": False,
            "level": "warn",
            "detail": detail
            + f"；超过 {WAIT_WARN_MINUTES} 分钟没轮到，看在跑的拆解是不是卡住了（podctl status）",
        }
    ]
