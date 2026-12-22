"""地毯扩图后台与地毯款落地（2026-12-18，feature-plans/pod-rug）。

地毯候选表上定下来的地毯选中（犹豫期过了 / 选款完成 / 只勾了「选中」）交到这里：没有地毯素材的排队扩图（mooya
`/outpaint`，4:5 → 2:3），扩完另建一张地毯素材 R（`rug.RUG_STATUS`），再按勾的地毯店领号、交 `mooya.preset_rug`
出地毯套图、全自动确认上架；已有 R 的直接定店（apply_stores）。接口契约见 feature-plans/pod-rug/impl-notes.md。

- 扩图后台 `podctl rug canvases`（租约 rug_canvases，同一时刻一个进程）：领排着的（canvas_next_at 没到的不领），按
  `rug.outpaint.max_in_flight` 路并发交 mooya（交套图的客户端），等回图时续租约、不占库连接。出错分类同套图：
  401 / 403（令牌、租户）记 meta 全局退避 SERVICE_RETRY_MINUTES 分钟；连不上 / 5xx / 429 / 超时只结束这一轮、不记次数
  （这一张隔 RETRY_MINUTES 再领）；其余 4xx、端点判的扩图没成（502 + JSON error）、回图不对记一次（canvas_attempts），满 `rug.outpaint.max_attempts` 记没扩成
  （failed，进「POD 待办」的「上架要你看」；`podctl rug canvases --retry` 或在地毯表里重新勾接着扩）。
  进程中途没了留下的 running，下一个拿到租约的进程放回排队。
- 地毯素材：存 assets/rug/<原图>/<R>.png 和缩略图（本机，开 OSS 时登记待上传），slot_id rug@<原图>、job / variant 同原图，
  不设 parent_asset_id，human_decision approved（撤掉 = rejected，没有 reviews 记录）；mooya 的读数（X-Outpaint）记在
  rug_items.canvas_meta_json。建之前再看一眼选款结论：扩图期间被改成没选中的不建。
- 撤掉（cancel）：还没有地毯素材的停扩图（在扩的那张扩完也不建）；有的把素材改 rejected、停没出完的地毯套图，
  店铺记录不动（取消勾由地毯表先按规则撤店）。毛毯那边的选款结论（reviews、原图的 human_decision）一律不碰。
"""

from __future__ import annotations

import datetime as dt
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from . import bg, images, lease, mooya, rug, store, stores, trace
from .config import ConfigError
from .context import Ctx
from .db import log_event, next_id
from .stages.common import StageError
from .util import dumps, iso, loads, now_iso, parse_iso, sha256_bytes, utcnow

LEASE_KEY = "rug_canvases"
LEASE_SECONDS = 300
BG_KIND = "rug"
SERVICE_ERROR_META_KEY = "rug.outpaint_service_error"
SERVICE_RETRY_MINUTES = 30
# 连不上 / 5xx / 限流（不记次数）、mooya 拒收（记次数）之后这一张隔多久再领
RETRY_MINUTES = 10
# 等 mooya 回图时多久续一次租约
WAIT_SECONDS = 60
# 一个后台进程最多跑多久，没扩完的由下一次巡检接着扩
SYNC_MAX_MINUTES = 60
CANVAS_DIR = "assets/rug"
BY_SYSTEM = "system:rug"
# 回图的宽高比和要的画幅差多少算对不上
RATIO_TOLERANCE = 0.01
TRACE_SELECT = "rug"
TRACE_CANVAS = "rug_canvas"
# mooya /temu/stores 里地毯店的标题规则（titleRules）：按地毯规则写、复核标题
TITLE_RULES = "rug"
_READ_FAILURES = (store.StorageError, OSError)


class CanvasError(ValueError):
    """mooya 回的图不是要的画布（打不开、比例不对）：算这一张的错，记一次。"""


# ---------------------------------------------------------------- 小工具


def _rug_keys(ctx: Ctx, keys: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """只留配着的地毯店 key，按配置顺序。"""
    wanted = set(keys or [])
    return [s.key for s in rug.rug_stores(ctx) if s.key in wanted]


def _merge(ctx: Ctx, old: list[str], new: list[str]) -> list[str]:
    """两次勾的地毯店并在一起，按配置顺序；配置里已经没有的老 key 原样留在最后。"""
    configured = [s.key for s in rug.rug_stores(ctx)]
    both = set(old) | set(new)
    return [k for k in configured if k in both] + [k for k in old if k not in configured]


def _source(ctx: Ctx, source_id: str) -> dict[str, Any]:
    """原图（裂变图）那一行；不是裂变图（没有、或本身就是地毯素材）抛 StageError。"""
    row = ctx.db.q1("SELECT asset_id, job_id, variant_id, path, status FROM assets WHERE asset_id = ?", (source_id,))
    if not row:
        raise StageError(f"没有素材 {source_id}")
    if row["status"] == rug.RUG_STATUS:
        raise StageError(f"{source_id} 是地毯素材，地毯选款按它的原图记")
    return dict(row)


def _service_error(ctx: Ctx) -> dict[str, Any]:
    return loads(ctx.db.get_meta(SERVICE_ERROR_META_KEY), {}) or {}


def _backing_off(ctx: Ctx) -> bool:
    error = _service_error(ctx)
    at = parse_iso(error.get("at"))
    return bool(at) and utcnow() - at < dt.timedelta(minutes=SERVICE_RETRY_MINUTES)


def _record_service_error(ctx: Ctx, exc: BaseException) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, SERVICE_ERROR_META_KEY, dumps({"at": now_iso(), "error": str(exc)[:500]}))
        log_event(conn, "rug", "rug_canvas_service_error", {"error": str(exc)[:300]})


def _clear_service_error(ctx: Ctx) -> None:
    if ctx.db.get_meta(SERVICE_ERROR_META_KEY):
        with ctx.db.tx() as conn:
            ctx.db.del_meta(conn, SERVICE_ERROR_META_KEY)


def _later(minutes: float) -> str:
    return iso(utcnow() + dt.timedelta(minutes=minutes))


# ---------------------------------------------------------------- 地毯选中


def queue(
    ctx: Ctx, source_id: str, *, keys: list[str], by: str, at: str | None = None, note: str | None = None
) -> dict[str, Any]:
    """地毯选中定下来时调（地毯候选表）：记 approved、并入勾的地毯店；没有地毯素材排扩图并 kick，已有的 apply_stores。

    keys 只收地毯店（毛毯店的 key 丢掉），只勾了「选中」时为空；picked_by / picked_at 只记第一次（at 是人第一次勾的时刻，
    缺省现在，交给 stores.choose 当选中时刻）。扩图排队：canvas_state 不在 queued / running / done 时排成 queued（清次数、
    原因、下次时间）。已有地毯素材的：撤掉过的改回 approved，再对 keys 定店（撤掉过的套图重出）。
    返回 {source_id, rug_asset_id, queued, applied}。"""
    _source(ctx, source_id)
    seed_id = stores._seed_of(ctx, source_id)
    picked = _rug_keys(ctx, keys)
    now = now_iso()
    queued = False
    with ctx.db.tx() as conn:
        row = conn.execute("SELECT * FROM rug_items WHERE asset_id = ?", (source_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO rug_items(asset_id, seed_id, created_at, updated_at) VALUES(?, ?, ?, ?)",
                (source_id, seed_id, now, now),
            )
            row = conn.execute("SELECT * FROM rug_items WHERE asset_id = ?", (source_id,)).fetchone()
        item = dict(row)
        rug_id = item.get("rug_asset_id")
        was = item.get("decision")
        values: dict[str, Any] = {}
        if was != rug.DECISION_APPROVED:
            values.update(decision=rug.DECISION_APPROVED, decided_by=by, decided_at=now, note=note, reason=None)
        if not rug_id:
            old = rug.picked_keys(item)
            merged = _merge(ctx, old, picked)
            if merged != old:
                values["stores_json"] = dumps(merged)
        if not item.get("picked_at"):
            values.update(picked_by=by, picked_at=stores.chosen_moment(at))
        if not rug_id and item.get("canvas_state") not in (rug.CANVAS_QUEUED, rug.CANVAS_RUNNING, rug.CANVAS_DONE):
            values.update(
                canvas_state=rug.CANVAS_QUEUED, canvas_attempts=0, canvas_error=None, canvas_next_at=None
            )
            queued = True
        if values:
            values["updated_at"] = now
            conn.execute(
                f"UPDATE rug_items SET {', '.join(f'{k} = ?' for k in values)} WHERE asset_id = ?",
                (*values.values(), source_id),
            )
        if was != rug.DECISION_APPROVED:
            log_event(conn, source_id, "rug_selected", {"by": by, "stores": picked, "note": note})
            trace.record(
                conn, source_id, TRACE_SELECT, frm=was, to=rug.DECISION_APPROVED, actor=by, source="table",
                reason=note, payload={"stores": picked} if picked else None,
            )
        if queued:
            trace.record(
                conn, source_id, TRACE_CANVAS, frm=item.get("canvas_state"), to=rug.CANVAS_QUEUED, actor=by,
                source="table",
            )
    applied = None
    if rug_id:
        revived = _revive(ctx, rug_id, by=by)
        applied = _apply(ctx, rug_id, picked, by=by, at=at, retry_failed=revived)
    elif queued:
        kick(ctx)
    return {"source_id": source_id, "rug_asset_id": rug_id, "queued": queued, "applied": applied}


def _revive(ctx: Ctx, rug_asset_id: str, *, by: str) -> bool:
    """撤掉过的地毯素材又选中了：改回 approved。返回是否改了。"""
    with ctx.db.tx() as conn:
        current = conn.execute("SELECT human_decision FROM assets WHERE asset_id = ?", (rug_asset_id,)).fetchone()
        if current is None or current["human_decision"] == rug.DECISION_APPROVED:
            return False
        conn.execute(
            "UPDATE assets SET human_decision = ?, updated_at = ? WHERE asset_id = ?",
            (rug.DECISION_APPROVED, now_iso(), rug_asset_id),
        )
        log_event(conn, rug_asset_id, "rug_asset_restored", {"by": by})
        trace.record(
            conn, rug_asset_id, TRACE_SELECT, frm=current["human_decision"], to=rug.DECISION_APPROVED, actor=by,
            source="table",
        )
    return True


def apply_stores(ctx: Ctx, rug_asset_id: str, keys: list[str], *, by: str, at: str | None = None) -> dict[str, Any]:
    """地毯素材定店：选店、领号、交地毯套图、全自动确认上架、写「选中的款」（同毛毯 candidate_stores._apply 的后几步）。

    只收地毯店；不跑毛毯的图位校验（candidate_stores._refusal）。地毯素材已经撤掉的不收（先走 queue 改回选中）。
    返回 {chosen: {R: [新加的店]}, codes, scenes, confirmed?, selected, prepare}，不收时 {chosen: {}, refused: {R: 原因}}。"""
    row = ctx.db.q1("SELECT status, human_decision FROM assets WHERE asset_id = ?", (rug_asset_id,))
    if not row or row["status"] != rug.RUG_STATUS:
        raise StageError(f"{rug_asset_id} 不是地毯素材")
    if row["human_decision"] != rug.DECISION_APPROVED:
        return {"chosen": {}, "refused": {rug_asset_id: "地毯素材已经撤掉了（在候选表的地毯视图里重新勾地毯店）"}}
    return _apply(ctx, rug_asset_id, keys, by=by, at=at)


def _apply(
    ctx: Ctx,
    rug_asset_id: str,
    keys: list[str],
    *,
    by: str,
    at: str | None = None,
    retry_failed: bool = False,
) -> dict[str, Any]:
    """记地毯店（只加不减）→ 领号 → 交地毯套图（出过、在出的跳过；retry_failed 时停掉 / 没出成的也重出）→
    全自动确认上架 → 写「选中的款」→ 拉起上架后台与表格同步。没勾店的（只勾了「选中」）照样出套图。"""
    from . import feishu_table, temu  # 上架 / 表格模块依赖本模块之外的很多表，用时再导入

    out: dict[str, Any] = {"chosen": {}}
    picked = _rug_keys(ctx, keys)
    added = stores.choose(ctx, rug_asset_id, picked, by=by, source="table", at=at) if picked else []
    if added:
        out["chosen"][rug_asset_id] = added
    out["codes"] = stores.allocate_codes(ctx, asset_ids=[rug_asset_id])
    out["scenes"] = _enqueue_scenes(ctx, rug_asset_id, by=by, retry_failed=retry_failed)
    confirmed = temu.auto_confirm(ctx, [rug_asset_id])
    if confirmed.get("queued"):
        out["confirmed"] = confirmed["queued"]
    # 「选中的款」先写上店铺和货号；上架由后台 temu sync 交给 mooya
    out["selected"] = temu.write_now(ctx, [rug_asset_id])
    out["prepare"] = bool(temu.kick(ctx))
    feishu_table.kick(ctx)
    return out


def _enqueue_scenes(ctx: Ctx, rug_asset_id: str, *, by: str, retry_failed: bool) -> dict[str, Any]:
    """地毯素材交地毯套图（预设 rug.preset，scenes.enqueue 认得出地毯素材）。"""
    from . import scenes  # 套图模块依赖本模块之外的很多表，用时再导入

    if not scenes.enabled(ctx):
        return {"enabled": False, "queued": 0}
    try:
        got = scenes.enqueue(ctx, by=by, asset_ids=[rug_asset_id], retry_failed=retry_failed)
    except StageError as exc:
        return {"error": str(exc)[:300]}
    task = scenes.kick(ctx) if got["queued"] else None
    return {
        "queued": len(got["queued"]),
        "skipped": len(got["skipped"]),
        "sync_task": (task or {}).get("task_id"),
    }


# ---------------------------------------------------------------- 撤掉


def cancel(ctx: Ctx, source_id: str, *, by: str, reason: str) -> dict[str, Any]:
    """地毯改没选中：decision rejected；还没出地毯素材的停扩图，有的把地毯素材改 rejected、停没出完的地毯套图。
    reason 是为什么撤（记进 rug_items.note 与轨迹）；没选原因（rug_items.reason）由地毯表读回，这里不动。"""
    return _withdraw(ctx, source_id, rug.DECISION_REJECTED, by=by, note=reason)


def _withdraw(ctx: Ctx, source_id: str, decision: str, *, by: str, note: str | None) -> dict[str, Any]:
    from . import feishu_table  # 表格模块依赖本模块之外的很多表，用时再导入

    _source(ctx, source_id)
    seed_id = stores._seed_of(ctx, source_id)
    now = now_iso()
    with ctx.db.tx() as conn:
        row = conn.execute("SELECT * FROM rug_items WHERE asset_id = ?", (source_id,)).fetchone()
        item = dict(row) if row else {}
        if row is None:
            conn.execute(
                "INSERT INTO rug_items(asset_id, seed_id, created_at, updated_at) VALUES(?, ?, ?, ?)",
                (source_id, seed_id, now, now),
            )
        was = item.get("decision")
        canvas = item.get("canvas_state")
        values: dict[str, Any] = {}
        if was != decision:
            values.update(decision=decision, decided_by=by, decided_at=now, note=note)
        stop = not item.get("rug_asset_id") and canvas in (rug.CANVAS_QUEUED, rug.CANVAS_RUNNING, rug.CANVAS_FAILED)
        if stop:
            values.update(canvas_state=rug.CANVAS_CANCELLED, canvas_next_at=None)
        if values:
            values["updated_at"] = now
            conn.execute(
                f"UPDATE rug_items SET {', '.join(f'{k} = ?' for k in values)} WHERE asset_id = ?",
                (*values.values(), source_id),
            )
        if was != decision:
            log_event(conn, source_id, "rug_withdrawn", {"by": by, "decision": decision, "note": note})
            trace.record(conn, source_id, TRACE_SELECT, frm=was, to=decision, actor=by, source="table", reason=note)
        if stop:
            # 在扩的那一张：后台扩完看到这里不是 running 就不建地毯素材
            trace.record(
                conn, source_id, TRACE_CANVAS, frm=canvas, to=rug.CANVAS_CANCELLED, actor=by, source="table", reason=note
            )
    out: dict[str, Any] = {
        "source_id": source_id,
        "decision": decision,
        "rug_asset_id": item.get("rug_asset_id"),
        "canvas_state": rug.CANVAS_CANCELLED if stop else canvas,
        "scenes_cancelled": [],
        "errors": [],
    }
    if item.get("rug_asset_id"):
        _retire(ctx, item["rug_asset_id"], by=by, note=note, out=out)
    if was != decision or out["rug_asset_id"]:
        feishu_table.kick(ctx)
    return out


def _retire(ctx: Ctx, rug_asset_id: str, *, by: str, note: str | None, out: dict[str, Any]) -> None:
    """地毯素材撤掉：human_decision rejected、停最近一套没出完的地毯套图（mooya 停不掉记进 errors）。店铺记录不动。"""
    from . import scenes  # 套图模块依赖本模块之外的很多表，用时再导入

    with ctx.db.tx() as conn:
        current = conn.execute("SELECT human_decision FROM assets WHERE asset_id = ?", (rug_asset_id,)).fetchone()
        if current is not None and current["human_decision"] != rug.DECISION_REJECTED:
            conn.execute(
                "UPDATE assets SET human_decision = ?, updated_at = ? WHERE asset_id = ?",
                (rug.DECISION_REJECTED, now_iso(), rug_asset_id),
            )
            log_event(conn, rug_asset_id, "rug_asset_withdrawn", {"by": by, "note": note})
            trace.record(
                conn, rug_asset_id, TRACE_SELECT, frm=current["human_decision"], to=rug.DECISION_REJECTED,
                actor=by, source="table", reason=note,
            )
    latest = scenes.latest_sets(ctx, [rug_asset_id]).get(rug_asset_id)
    if latest and latest["status"] in scenes.ACTIVE:
        try:
            scenes.cancel(ctx, latest["set_id"], by=by)
            out["scenes_cancelled"].append(latest["set_id"])
        except StageError as exc:
            out["errors"].append({"set_id": latest["set_id"], "error": str(exc)[:300]})


# ---------------------------------------------------------------- 后台


def _due(ctx: Ctx) -> bool:
    """有现在就能领的扩图（排着、到点了），或上一个进程中途没了留下的 running。"""
    return bool(
        ctx.db.scalar(
            "SELECT COUNT(*) FROM rug_items WHERE decision = ? AND ((canvas_state = ?"
            " AND (canvas_next_at IS NULL OR canvas_next_at <= ?)) OR canvas_state = ?)",
            (rug.DECISION_APPROVED, rug.CANVAS_QUEUED, now_iso(), rug.CANVAS_RUNNING),
        )
    )


def kick(ctx: Ctx) -> bool:
    """有排着的扩图时拉起后台 `podctl rug canvases`（已经在跑、mooya 配置出错在退避时不拉）。"""
    if not rug.enabled(ctx) or lease.active(ctx, LEASE_KEY) or _backing_off(ctx) or not _due(ctx):
        return False
    if any(t["kind"] == BG_KIND for t in bg.running(ctx)):
        return False
    bg.spawn(ctx, ["rug", "canvases"], kind=BG_KIND)
    return True


def retry(ctx: Ctx) -> list[str]:
    """没扩成的（还是地毯选中）放回排队、次数清零；排着等下次时间的也马上能领。返回放回去的原图。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        failed = [
            r["asset_id"]
            for r in conn.execute(
                "SELECT asset_id FROM rug_items WHERE decision = ? AND canvas_state = ? AND rug_asset_id IS NULL",
                (rug.DECISION_APPROVED, rug.CANVAS_FAILED),
            ).fetchall()
        ]
        for source_id in failed:
            conn.execute(
                "UPDATE rug_items SET canvas_state = ?, canvas_attempts = 0, canvas_next_at = NULL, updated_at = ?"
                " WHERE asset_id = ?",
                (rug.CANVAS_QUEUED, now, source_id),
            )
            trace.record(conn, source_id, TRACE_CANVAS, frm=rug.CANVAS_FAILED, to=rug.CANVAS_QUEUED, source="retry")
        conn.execute(
            "UPDATE rug_items SET canvas_next_at = NULL, updated_at = ? WHERE canvas_state = ? AND canvas_next_at IS NOT NULL",
            (now, rug.CANVAS_QUEUED),
        )
    return failed


def _recover(ctx: Ctx) -> list[str]:
    """拿到租约之后：上一个进程中途没了留下的 running 放回排队（不算次数）。"""
    with ctx.db.tx() as conn:
        stale = [
            r["asset_id"]
            for r in conn.execute("SELECT asset_id FROM rug_items WHERE canvas_state = ?", (rug.CANVAS_RUNNING,)).fetchall()
        ]
        for source_id in stale:
            conn.execute(
                "UPDATE rug_items SET canvas_state = ?, updated_at = ? WHERE asset_id = ? AND canvas_state = ?",
                (rug.CANVAS_QUEUED, now_iso(), source_id, rug.CANVAS_RUNNING),
            )
    return stale


def _claim(ctx: Ctx, limit: int) -> list[dict[str, Any]]:
    """领至多 limit 张到点的排队扩图，改成 running（同一个事务里，别的进程领不到同一张）。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM rug_items WHERE canvas_state = ? AND decision = ?"
                " AND (canvas_next_at IS NULL OR canvas_next_at <= ?) ORDER BY decided_at, asset_id LIMIT ?",
                (rug.CANVAS_QUEUED, rug.DECISION_APPROVED, now, int(limit)),
            ).fetchall()
        ]
        for row in rows:
            conn.execute(
                "UPDATE rug_items SET canvas_state = ?, updated_at = ? WHERE asset_id = ? AND canvas_state = ?",
                (rug.CANVAS_RUNNING, now, row["asset_id"], rug.CANVAS_QUEUED),
            )
            trace.record(conn, row["asset_id"], TRACE_CANVAS, frm=rug.CANVAS_QUEUED, to=rug.CANVAS_RUNNING, source="mooya")
    return rows


def _left(ctx: Ctx) -> int:
    return int(
        ctx.db.scalar(
            "SELECT COUNT(*) FROM rug_items WHERE decision = ? AND canvas_state IN (?, ?)",
            (rug.DECISION_APPROVED, rug.CANVAS_QUEUED, rug.CANVAS_RUNNING),
        )
        or 0
    )


def sync(ctx: Ctx, *, once: bool = False) -> dict[str, Any]:
    """后台扩图：持租约，按 rug.outpaint.max_in_flight 并发调 mooya，成功建地毯素材并 apply_stores。
    once 只扩一批；否则一批接一批，直到没有到点的、mooya 不通（这一轮停下）或到了 SYNC_MAX_MINUTES。"""
    if not rug.enabled(ctx):
        return {"skipped": True, "reason": "rug.enabled 为 false：地毯没有打开"}
    try:
        settings = rug.outpaint_settings(ctx)
    except ConfigError as exc:
        return {"skipped": True, "reason": str(exc)}
    if _backing_off(ctx):
        return {
            "skipped": True,
            "reason": f"mooya 的令牌或租户配置有问题，{SERVICE_RETRY_MINUTES} 分钟内不再试：{_service_error(ctx).get('error')}",
        }
    if not lease.take(ctx, LEASE_KEY, LEASE_SECONDS):
        return {"skipped": True, "reason": "另一个扩图进程正在运行"}
    out: dict[str, Any] = {
        "built": [],
        "retry": [],
        "failed": [],
        "cancelled": [],
        "errors": [],
        "applied": {},
        "passes": 0,
    }
    deadline = time.monotonic() + SYNC_MAX_MINUTES * 60
    result = "ok"
    try:
        recovered = _recover(ctx)
        if recovered:
            out["recovered"] = recovered
        try:
            api = mooya.Client(ctx, client=mooya.submit_client(ctx))
        except mooya.MooyaError as exc:
            _record_service_error(ctx, exc)
            out["stopped"] = str(exc)[:300]
            return out
        with api:
            while True:
                lease.take(ctx, LEASE_KEY, LEASE_SECONDS)
                items = _claim(ctx, settings["max_in_flight"])
                if not items:
                    break
                out["passes"] += 1
                bg.step(ctx, f"地毯扩图：在扩 {len(items)} 张，还排着 {max(0, _left(ctx) - len(items))} 张")
                result = _run(ctx, api, items, settings, out)
                if result == "service":
                    out["stopped"] = "mooya 的令牌或租户配置有问题，修好后巡检会接着扩"
                    break
                if result == "transient":
                    out["stopped"] = "mooya 暂时不通（连不上 / 5xx / 限流 / 超时），下一轮再扩"
                    break
                if once or time.monotonic() > deadline:
                    break
        if result != "service":
            _clear_service_error(ctx)
    finally:
        lease.drop(ctx, LEASE_KEY)
    if out["built"]:
        store.kick(ctx)
    out["left"] = _left(ctx)
    return out


def _source_bytes(ctx: Ctx, source_id: str) -> tuple[bytes, str]:
    path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (source_id,))
    if not path:
        raise store.StorageError(f"素材 {source_id} 不见了")
    local = store.ensure_local(ctx, path)
    return local.read_bytes(), f"{source_id}{local.suffix or '.png'}"


def _call(api: mooya.Client, data: bytes, filename: str, source_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    return api.outpaint(
        data=data,
        filename=filename,
        aspect=settings["aspect"],
        rules=settings["rules"],
        placement=settings["placement"],
        client_ref=source_id,
        timeout=float(settings["timeout_seconds"]),
    )


def _run(
    ctx: Ctx, api: mooya.Client, items: list[dict[str, Any]], settings: dict[str, Any], out: dict[str, Any]
) -> str:
    """扩一批（领到的这几张同时交 mooya），逐张收结果。返回 ok / transient / service（这一轮要不要停）。"""
    jobs = []
    for item in items:
        try:
            data, filename = _source_bytes(ctx, item["asset_id"])
        except _READ_FAILURES as exc:
            _count(ctx, item, f"原图读不到：{type(exc).__name__}: {exc}", settings, out)
            continue
        jobs.append((item, data, filename))
    if not jobs:
        return "ok"
    # 一张要一到三分钟：等的时候不占数据库连接，隔一阵续一次租约
    ctx.db.release()
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {
            pool.submit(_call, api, data, filename, item["asset_id"], settings): item for item, data, filename in jobs
        }
        pending = set(futures)
        while pending:
            _done, pending = wait(pending, timeout=WAIT_SECONDS)
            lease.take(ctx, LEASE_KEY, LEASE_SECONDS)
            ctx.db.release()
    result = "ok"
    for future, item in futures.items():
        try:
            reply = future.result()
        except mooya.MooyaError as exc:
            kind = _failed(ctx, item, exc, settings, out)
            if kind == "service" or (kind == "transient" and result == "ok"):
                result = kind
            continue
        try:
            image, meta = _checked(reply, settings)
        except CanvasError as exc:
            _count(ctx, item, str(exc), settings, out)
            continue
        try:
            rug_id = _build(ctx, item, image, meta)
        except CanvasError as exc:
            _count(ctx, item, str(exc), settings, out)
            continue
        except _READ_FAILURES as exc:
            _count(ctx, item, f"画布没存上：{type(exc).__name__}: {exc}", settings, out)
            continue
        if rug_id is None:
            out["cancelled"].append(item["asset_id"])
            continue
        out["built"].append(rug_id)
        try:
            out["applied"][rug_id] = _after_build(ctx, item["asset_id"], rug_id)
        except Exception as exc:  # noqa: BLE001 - 定店出了意外不挡这一批别的图；地毯表再勾一次（queue）会接着定
            error = f"{type(exc).__name__}: {exc}"[:300]
            out["errors"].append({"asset_id": rug_id, "error": f"地毯素材建好了，定店没成：{error}"})
            with ctx.db.tx() as conn:
                log_event(conn, rug_id, "rug_apply_failed", {"source": item["asset_id"], "error": error})
    return result


def _checked(reply: Any, settings: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    """mooya 回的画布：打得开、宽高比是要的画幅。返回 (图, 读数 + 本机量的宽高)。"""
    if not isinstance(reply, dict) or not reply.get("image") or not isinstance(reply.get("meta"), dict):
        raise CanvasError(f"mooya 回的不是扩图结果：{str(reply)[:120]}")
    data = reply["image"]
    try:
        fmt, width, height = images.probe(data)
    except (OSError, ValueError) as exc:
        raise CanvasError(f"mooya 回的图打不开：{type(exc).__name__}: {exc}") from exc
    w, h = (float(x) for x in str(settings["aspect"]).split(":"))
    if not height or abs((width / height) / (w / h) - 1) > RATIO_TOLERANCE:
        raise CanvasError(f"mooya 回的图是 {width}x{height}，不是 {settings['aspect']}")
    return data, {**reply["meta"], "local": {"format": fmt, "width": width, "height": height}}


def _failed(ctx: Ctx, item: dict[str, Any], exc: mooya.MooyaError, settings: dict[str, Any], out: dict[str, Any]) -> str:
    """mooya 出错：令牌 / 租户问题全局退避；连不上、5xx、限流、超时放回排队不记次数；其余 4xx 与扩图端点自己判的
    「扩图没成」（502 + JSON error）记一次。返回分类。"""
    error = str(exc)[:300]
    if exc.service:
        _record_service_error(ctx, exc)
        _requeue(ctx, item, error)
        out["errors"].append({"asset_id": item["asset_id"], "error": error})
        return "service"
    if _outpaint_refused(exc):
        _count(ctx, item, error, settings, out)
        return "item"
    if exc.transient:
        _requeue(ctx, item, error, delay=RETRY_MINUTES)
        out["errors"].append({"asset_id": item["asset_id"], "error": error})
        return "transient"
    _count(ctx, item, error, settings, out)
    return "item"


def _outpaint_refused(exc: mooya.MooyaError) -> bool:
    """mooya `/outpaint` 回 502 且带 JSON 的 error：是端点自己判的「这张扩图没成」（上游没出图 / 尺寸不对），同一张图一直
    这样就一直花钱，要记次数；网关层的 502（mooya 没起来，回的不是 JSON）照旧当暂时性的。"""
    return exc.status == 502 and isinstance(exc.body, dict) and bool(exc.body.get("error"))


def _requeue(ctx: Ctx, item: dict[str, Any], error: str, *, delay: float | None = None) -> None:
    """放回排队、不记次数（中途被撤掉的不动）。"""
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE rug_items SET canvas_state = ?, canvas_error = ?, canvas_next_at = ?, updated_at = ?"
            " WHERE asset_id = ? AND canvas_state = ?",
            (
                rug.CANVAS_QUEUED,
                error,
                _later(delay) if delay else None,
                now_iso(),
                item["asset_id"],
                rug.CANVAS_RUNNING,
            ),
        )


def _count(ctx: Ctx, item: dict[str, Any], error: str, settings: dict[str, Any], out: dict[str, Any]) -> None:
    """这一张本身的错记一次：没满次数隔 RETRY_MINUTES 再领，满了记没扩成（进「POD 待办」）。中途被撤掉的不动。"""
    error = error[:300]
    with ctx.db.tx() as conn:
        row = conn.execute(
            "SELECT canvas_state, canvas_attempts FROM rug_items WHERE asset_id = ?", (item["asset_id"],)
        ).fetchone()
        if row is None or row["canvas_state"] != rug.CANVAS_RUNNING:
            return
        attempts = int(row["canvas_attempts"] or 0) + 1
        failed = attempts >= int(settings["max_attempts"])
        state = rug.CANVAS_FAILED if failed else rug.CANVAS_QUEUED
        conn.execute(
            "UPDATE rug_items SET canvas_state = ?, canvas_attempts = ?, canvas_error = ?, canvas_next_at = ?,"
            " updated_at = ? WHERE asset_id = ?",
            (state, attempts, error, None if failed else _later(RETRY_MINUTES), now_iso(), item["asset_id"]),
        )
        trace.record(
            conn, item["asset_id"], TRACE_CANVAS, frm=rug.CANVAS_RUNNING, to=state, source="mooya", reason=error,
            payload={"attempts": attempts},
        )
        if failed:
            log_event(conn, item["asset_id"], "rug_canvas_failed", {"attempts": attempts, "error": error})
    (out["failed"] if failed else out["retry"]).append({"asset_id": item["asset_id"], "error": error})


def _save_file(ctx: Ctx, conn: Any, path: Path, data: bytes) -> Path:
    """写新文件（开 OSS 时登记待上传）。上一次写好了文件、事务却没提交的残留：内容一样照原样登记，不一样先删掉。"""
    if path.exists():
        if path.read_bytes() == data:
            if store.oss_enabled(ctx):
                store.register(ctx, conn, path, data)
            return path
        path.unlink()
    return store.save(ctx, conn, path, data)


def _build(ctx: Ctx, item: dict[str, Any], data: bytes, meta: dict[str, Any]) -> str | None:
    """扩好的画布另建一张地毯素材 R，记进 rug_items（done）。这一刻已经不是地毯选中、不在 running（被撤掉）的不建，返回 None。"""
    source_id = item["asset_id"]
    source = ctx.db.q1("SELECT job_id, variant_id FROM assets WHERE asset_id = ?", (source_id,))
    if not source:
        raise CanvasError(f"原图 {source_id} 不见了")
    local = meta.get("local") or {}
    fmt = str(local.get("format") or "PNG")
    width, height = local.get("width"), local.get("height")
    sha = sha256_bytes(data)
    thumb = images.thumbnail_jpeg(data)
    folder = ctx.home / CANVAS_DIR / source_id
    model = str((meta.get("outpaint") or {}).get("model") or "mooya-outpaint")
    slot_id = f"{rug.SLOT_PREFIX}{source_id}"
    now = now_iso()
    with ctx.db.tx() as conn:
        current = conn.execute(
            "SELECT decision, canvas_state, rug_asset_id FROM rug_items WHERE asset_id = ?", (source_id,)
        ).fetchone()
        if current is None or current["decision"] != rug.DECISION_APPROVED or current["canvas_state"] != rug.CANVAS_RUNNING:
            trace.record(
                conn, source_id, TRACE_CANVAS, to="discarded", source="mooya",
                reason="扩完时地毯已经撤掉了，不建地毯素材",
            )
            return None
        if current["rug_asset_id"]:
            return str(current["rug_asset_id"])
        same = conn.execute("SELECT asset_id, slot_id FROM assets WHERE sha256 = ?", (sha,)).fetchone()
        if same and same["slot_id"] != slot_id:
            raise CanvasError(f"扩出来的图和 {same['asset_id']} 一模一样")
        if same:
            # 同一张原图扩过、记过素材（rug_items 没记上）：接着用那一张
            rug_id = str(same["asset_id"])
        else:
            rug_id = next_id(conn, "asset")
            ext = images.FORMAT_EXT.get(fmt, "png")
            path = _save_file(ctx, conn, folder / f"{rug_id}.{ext}", data)
            thumb_path = _save_file(ctx, conn, folder / f"{rug_id}.thumb.jpg", thumb)
            conn.execute(
                "INSERT INTO assets(asset_id, job_id, variant_id, slot_id, model, asset_version, parent_asset_id,"
                " repair_depth, call_id, path, thumb_path, sha256, width, height, bytes, format, status,"
                " human_decision, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, 1, NULL, 0, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    rug_id,
                    source["job_id"],
                    source["variant_id"],
                    slot_id,
                    model,
                    store.rel(ctx.home, path),
                    store.rel(ctx.home, thumb_path),
                    sha,
                    width,
                    height,
                    len(data),
                    fmt,
                    rug.RUG_STATUS,
                    rug.DECISION_APPROVED,
                    now,
                    now,
                ),
            )
            log_event(conn, rug_id, "asset_saved", {"source": source_id, "slot_id": slot_id, "model": model})
            trace.record(
                conn, rug_id, TRACE_SELECT, to=rug.DECISION_APPROVED, source="canvas", payload={"source": source_id}
            )
        conn.execute(
            "UPDATE rug_items SET rug_asset_id = ?, canvas_state = ?, canvas_error = NULL, canvas_next_at = NULL,"
            " canvas_meta_json = ?, updated_at = ? WHERE asset_id = ?",
            (rug_id, rug.CANVAS_DONE, dumps({k: v for k, v in meta.items() if k != "local"}), now, source_id),
        )
        log_event(conn, source_id, "rug_canvas_done", {"rug_asset_id": rug_id, "history_id": meta.get("historyId")})
        trace.record(
            conn, source_id, TRACE_CANVAS, frm=rug.CANVAS_RUNNING, to=rug.CANVAS_DONE, source="mooya",
            payload={"rug_asset_id": rug_id, "size": f"{width}x{height}", "cached": (meta.get("outpaint") or {}).get("cached")},
        )
    return rug_id


def _after_build(ctx: Ctx, source_id: str, rug_id: str) -> dict[str, Any]:
    """地毯素材建好：按这一刻勾着的地毯店定店（选中时刻 = 人第一次勾的时刻）、领号、出套图、上架。"""
    item = rug.item(ctx, source_id) or {}
    by = item.get("picked_by") or item.get("decided_by") or BY_SYSTEM
    return _apply(ctx, rug_id, rug.picked_keys(item), by=by, at=item.get("picked_at"))


# ---------------------------------------------------------------- 状态与待办


def alerts(ctx: Ctx) -> list[dict[str, Any]]:
    """扩图这一路要人看的（给「POD 待办」的「上架要你看」，同 temu.alerts 的形状）：没扩成的、排了 temu.alert_stuck_hours
    还没扩成的（连不上 / 5xx 一直不记次数）。[{asset_id（原图）, store（地毯店列名）, store_key, code, kind, text}]。"""
    if not rug.enabled(ctx):
        return []
    columns = {s.key: s.column for s in rug.rug_stores(ctx)}
    hours = float(ctx.setting("temu.alert_stuck_hours", 6) or 0)
    limit = utcnow() - dt.timedelta(hours=hours)
    out: list[dict[str, Any]] = []
    for row in ctx.db.q(
        "SELECT * FROM rug_items WHERE decision = ? AND rug_asset_id IS NULL AND canvas_state IN (?, ?, ?)"
        " ORDER BY asset_id",
        (rug.DECISION_APPROVED, rug.CANVAS_FAILED, rug.CANVAS_QUEUED, rug.CANVAS_RUNNING),
    ):
        item = dict(row)
        keys = rug.picked_keys(item)
        label = columns.get(keys[0], keys[0]) if keys else "地毯"
        error = item.get("canvas_error") or ""
        if item["canvas_state"] == rug.CANVAS_FAILED:
            text = f"地毯扩图没成：{error}（`podctl rug canvases --retry` 重扩）"
        else:
            since = parse_iso(item.get("decided_at") or item.get("created_at"))
            if hours <= 0 or not since or since > limit or not error:
                continue
            text = f"地毯扩图 {int((utcnow() - since).total_seconds() // 3600)} 小时还没成：{error}"
        out.append(
            {
                "asset_id": item["asset_id"],
                "store": label,
                "store_key": keys[0] if keys else None,
                "code": None,
                "kind": "rug_canvas",
                "text": text[:120],
            }
        )
    return out


def status(ctx: Ctx) -> dict[str, Any]:
    """开关与配置、扩图各状态几张、在途 / 没扩成的明细、mooya 配置错误、后台在不在跑。"""
    try:
        settings: dict[str, Any] | None = rug.outpaint_settings(ctx)
        config_error = None
    except ConfigError as exc:
        settings, config_error = None, str(exc)
    canvas = {
        str(r[0] or "none"): int(r[1])
        for r in ctx.db.q("SELECT canvas_state, COUNT(*) FROM rug_items GROUP BY canvas_state")
    }
    decisions = {
        str(r[0] or "pending"): int(r[1]) for r in ctx.db.q("SELECT decision, COUNT(*) FROM rug_items GROUP BY decision")
    }
    items = [
        {
            "source_id": r["asset_id"],
            "seed_id": r["seed_id"],
            "decision": r["decision"],
            "canvas_state": r["canvas_state"],
            "attempts": r["canvas_attempts"],
            "error": r["canvas_error"],
            "next_at": r["canvas_next_at"],
            "stores": rug.picked_keys(dict(r)),
        }
        for r in ctx.db.q(
            "SELECT * FROM rug_items WHERE canvas_state IN (?, ?, ?) ORDER BY decided_at, asset_id",
            (rug.CANVAS_QUEUED, rug.CANVAS_RUNNING, rug.CANVAS_FAILED),
        )
    ]
    return {
        "enabled": rug.enabled(ctx),
        "ready": rug.ready(ctx),
        "since": rug.since(ctx),
        "preset": rug.preset(ctx),
        "stores": [s.key for s in rug.rug_stores(ctx)],
        "outpaint": settings,
        "config_error": config_error,
        "canvas": canvas,
        "decisions": decisions,
        "rug_assets": int(ctx.db.scalar("SELECT COUNT(*) FROM assets WHERE status = ?", (rug.RUG_STATUS,)) or 0),
        "items": items,
        "service_error": _service_error(ctx).get("error"),
        "syncing": lease.active(ctx, LEASE_KEY),
    }
