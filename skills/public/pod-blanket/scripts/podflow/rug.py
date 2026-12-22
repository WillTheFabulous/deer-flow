"""POD 地毯（2026-12-18，feature-plans/pod-rug；12-22 并进候选表）：毛毯 / 地毯在同一张候选表上选款的公共口径。

- 同一张裂变图（原图 S）在候选表上一行，毛毯店、地毯店两组勾（地毯那一层见 rug_tables）。毛毯的选款结论照旧在
  reviews / assets.human_decision；地毯的在 `rug_items`（按 S 一行），两边互不影响。
- 地毯款 = mooya `/outpaint` 扩出来的 2:3 画布，另建一张素材 R（`assets.status = 'rug'`，`slot_id = rug@S`，
  不设 parent_asset_id —— 那一列是修图版本链），领号、套图（`mooya.preset_rug`）、上架、暂停、标题、「选中的款」
  那一行都挂在 R 上；store_listings 里 R 只有地毯店。
- 裂变侧（出图、质检、拆解、策划底图、毛毯候选表、毛毯计数）一律不碰 R：按素材状态筛的查询天然不含 'rug'，
  其余查询带 `NOT_RUG`。
- 地毯列：只给开关打开之后上传的任务自动加（`since`），老任务按需「加地毯列」（`want`）。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from . import labels, stores
from .config import ConfigError
from .context import Ctx
from .util import now_iso

RUG_STATUS = "rug"
SLOT_PREFIX = "rug@"
#: SQL 片段：素材表别名为 a 时排除地毯素材（地毯款不是裂变图）
NOT_RUG = "a.status <> 'rug'"
LABEL_SUFFIX = "（地毯）"

DECISION_APPROVED = "approved"
DECISION_REJECTED = "rejected"

CANVAS_QUEUED = "queued"
CANVAS_RUNNING = "running"
CANVAS_DONE = "done"
CANVAS_FAILED = "failed"
CANVAS_CANCELLED = "cancelled"
CANVAS_ACTIVE = (CANVAS_QUEUED, CANVAS_RUNNING)

DEFAULT_PRESET = "pod_rug"
SINCE_META_KEY = "rug.since"
#: `rug.outpaint` 的缺省；摆法由 mooya test-run 20261218-rug-outpaint-probe 定
OUTPAINT_DEFAULTS: dict[str, Any] = {
    "aspect": "2:3",
    "rules": "rug",
    "placement": "fit",
    "max_in_flight": 3,
    "max_attempts": 3,
    "timeout_seconds": 900,
}
OUTPAINT_ASPECTS = ("2:3",)
OUTPAINT_RULES = ("rug",)
PLACEMENT_FIT = "fit"


# ---------------------------------------------------------------- 开关与配置


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("rug.enabled", False))


def rug_stores(ctx: Ctx) -> list[stores.Store]:
    """配着的地毯店（`temu.enabled` 关着时为空），按配置顺序。"""
    try:
        return stores.of_category(stores.stores(ctx), stores.CATEGORY_RUG)
    except ConfigError:
        return []


def ready(ctx: Ctx) -> bool:
    """开着地毯、且配了地毯店：这时新任务才建地毯表、地毯勾店才生效。"""
    return enabled(ctx) and bool(rug_stores(ctx))


def since(ctx: Ctx) -> str | None:
    """自动建地毯表从哪一刻上传的任务起：配置 `rug.since`，没配用第一次打开开关时记下的时刻。"""
    configured = str(ctx.setting("rug.since") or "").strip()
    return configured or ctx.db.get_meta(SINCE_META_KEY)


def mark_since(ctx: Ctx) -> str:
    """开着开关、还没记过起点时记下现在（只记一次）。"""
    current = since(ctx)
    if current:
        return current
    now = now_iso()
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, SINCE_META_KEY, now)
    return now


def preset(ctx: Ctx) -> str:
    return str(ctx.setting("mooya.preset_rug") or DEFAULT_PRESET)


def outpaint_settings(ctx: Ctx) -> dict[str, Any]:
    """`rug.outpaint`（缺省见 OUTPAINT_DEFAULTS），写错了抛 ConfigError（doctor 报出来）。"""
    raw = ctx.setting("rug.outpaint") or {}
    if not isinstance(raw, dict):
        raise ConfigError("rug.outpaint 要是一个对象")
    out = {**OUTPAINT_DEFAULTS, **raw}
    if out["aspect"] not in OUTPAINT_ASPECTS:
        raise ConfigError(f"rug.outpaint.aspect 只能是 {' / '.join(OUTPAINT_ASPECTS)}：{out['aspect']!r}")
    if out["rules"] not in OUTPAINT_RULES:
        raise ConfigError(f"rug.outpaint.rules 只能是 {' / '.join(OUTPAINT_RULES)}：{out['rules']!r}")
    placement = out["placement"]
    if placement != PLACEMENT_FIT:
        try:
            value = float(placement)
        except (TypeError, ValueError):
            raise ConfigError(f"rug.outpaint.placement 要是 fit 或 0.6–1.0 的数：{placement!r}") from None
        if not 0.6 <= value <= 1.0:
            raise ConfigError(f"rug.outpaint.placement 要在 0.6–1.0 之间：{value}")
        out["placement"] = value
    for key in ("max_in_flight", "max_attempts", "timeout_seconds"):
        try:
            out[key] = int(out[key])
        except (TypeError, ValueError):
            raise ConfigError(f"rug.outpaint.{key} 要是正整数：{out[key]!r}") from None
        if out[key] < 1:
            raise ConfigError(f"rug.outpaint.{key} 要是正整数：{out[key]}")
    return out


# ---------------------------------------------------------------- 地毯素材


def is_rug_asset(ctx: Ctx, asset_id: str) -> bool:
    return ctx.db.scalar("SELECT status FROM assets WHERE asset_id = ?", (asset_id,)) == RUG_STATUS


def rug_assets(ctx: Ctx, asset_ids: Iterable[str]) -> set[str]:
    """这些素材里哪些是地毯素材。"""
    ids = sorted(set(asset_ids))
    out: set[str] = set()
    for i in range(0, len(ids), labels.BATCH):
        chunk = ids[i : i + labels.BATCH]
        out |= {
            r["asset_id"]
            for r in ctx.db.q(
                f"SELECT asset_id FROM assets WHERE status = ? AND asset_id IN ({','.join('?' for _ in chunk)})",
                (RUG_STATUS, *chunk),
            )
        }
    return out


def category_of_asset(ctx: Ctx, asset_id: str) -> str:
    return stores.CATEGORY_RUG if is_rug_asset(ctx, asset_id) else stores.CATEGORY_BLANKET


def source_of(ctx: Ctx, rug_asset_id: str) -> str | None:
    """地毯素材是哪张原图扩出来的。"""
    return ctx.db.scalar("SELECT asset_id FROM rug_items WHERE rug_asset_id = ?", (rug_asset_id,))


def rug_asset_of(ctx: Ctx, source_id: str) -> str | None:
    return ctx.db.scalar("SELECT rug_asset_id FROM rug_items WHERE asset_id = ?", (source_id,))


# ---------------------------------------------------------------- 地毯选款


def item(ctx: Ctx, source_id: str) -> dict[str, Any] | None:
    rows = ctx.db.q("SELECT * FROM rug_items WHERE asset_id = ?", (source_id,))
    return dict(rows[0]) if rows else None


def items(ctx: Ctx, source_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    ids = sorted(set(source_ids))
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ids), labels.BATCH):
        chunk = ids[i : i + labels.BATCH]
        for r in ctx.db.q(
            f"SELECT * FROM rug_items WHERE asset_id IN ({','.join('?' for _ in chunk)})", tuple(chunk)
        ):
            out[r["asset_id"]] = dict(r)
    return out


def picked_keys(row: dict[str, Any] | None) -> list[str]:
    """地毯素材建好之前勾着的地毯店 key（rug_items.stores_json）。"""
    if not row or not row.get("stores_json"):
        return []
    value = json.loads(row["stores_json"])
    return [str(k) for k in value] if isinstance(value, list) else []


# ---------------------------------------------------------------- 「毛毯已选」/「地毯已选」


def _store_order(ctx: Ctx) -> dict[str, int]:
    try:
        return {s.key: i for i, s in enumerate(stores.all_stores(ctx))}
    except ConfigError:
        return {}


def _labels_of(ctx: Ctx, keys: Iterable[str]) -> list[str]:
    """店铺 key → label（「1店」），按配置顺序、去重；配置里没有的 key 原样放最后。"""
    order = _store_order(ctx)
    by_key: dict[str, str] = {}
    try:
        by_key = {s.key: s.label for s in stores.all_stores(ctx)}
    except ConfigError:
        pass
    out: list[str] = []
    for key in sorted(set(keys), key=lambda k: (order.get(k, 99), k)):
        label = by_key.get(key, key)
        if label not in out:
            out.append(label)
    return out


def mirror_text(store_labels: Iterable[str]) -> str:
    """镜像列的值：「1店 3店」（空 = 没选）。"""
    return " ".join(store_labels)


def blanket_labels(ctx: Ctx, source_ids: Iterable[str]) -> dict[str, list[str]]:
    """每张原图在毛毯侧定了哪些店（store_listings 里没取消的毛毯店），给地毯候选表的「毛毯已选」。"""
    try:
        blanket_keys = {s.key for s in stores.of_category(stores.all_stores(ctx), stores.CATEGORY_BLANKET)}
    except ConfigError:
        return {}
    keys: dict[str, list[str]] = {}
    for row in stores.rows(ctx, asset_ids=list(source_ids)):
        if row["store_key"] in blanket_keys:
            keys.setdefault(row["asset_id"], []).append(row["store_key"])
    return {asset: _labels_of(ctx, ks) for asset, ks in keys.items()}


def rug_labels(ctx: Ctx, source_ids: Iterable[str]) -> dict[str, list[str]]:
    """每张原图在地毯侧选了哪些店，给毛毯候选表的「地毯已选」：地毯素材建好了看它的 store_listings（没取消的），
    还在扩图的看 rug_items 里勾着的店。地毯没选中的不算。"""
    found = items(ctx, source_ids)
    rug_ids = {row["rug_asset_id"]: src for src, row in found.items()
               if row.get("decision") == DECISION_APPROVED and row.get("rug_asset_id")}
    keys: dict[str, list[str]] = {}
    for src, row in found.items():
        if row.get("decision") == DECISION_APPROVED and not row.get("rug_asset_id"):
            keys[src] = picked_keys(row)
    for listing in stores.rows(ctx, asset_ids=list(rug_ids)):
        keys.setdefault(rug_ids[listing["asset_id"]], []).append(listing["store_key"])
    return {src: _labels_of(ctx, ks) for src, ks in keys.items() if ks}


# ---------------------------------------------------------------- 地毯候选表要不要建


def wanted(ctx: Ctx, seed_id: str) -> bool:
    return bool(ctx.db.scalar("SELECT 1 FROM rug_tables WHERE seed_id = ?", (seed_id,)))


def want(ctx: Ctx, seed_id: str, *, by: str) -> bool:
    """这个任务要一张地毯候选表（「加地毯表」/ 新任务自动）。已经要过返回 False。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        if conn.execute("SELECT 1 FROM rug_tables WHERE seed_id = ?", (seed_id,)).fetchone():
            return False
        conn.execute(
            "INSERT INTO rug_tables(seed_id, wanted_by, wanted_at, created_at, updated_at) VALUES(?, ?, ?, ?, ?)",
            (seed_id, by, now, now, now),
        )
    return True


def auto_want(ctx: Ctx) -> list[str]:
    """开关打开以后上传的任务（seeds.created_at ≥ since）都要地毯表；返回这次新加的任务。没开或没配地毯店不动。"""
    if not ready(ctx):
        return []
    start = mark_since(ctx)
    seeds = [
        r["seed_id"]
        for r in ctx.db.q(
            "SELECT s.seed_id FROM seeds s WHERE s.created_at >= ?"
            " AND NOT EXISTS (SELECT 1 FROM rug_tables t WHERE t.seed_id = s.seed_id)"
            " ORDER BY s.created_at",
            (start,),
        )
    ]
    return [seed for seed in seeds if want(ctx, seed, by="system:rug")]
