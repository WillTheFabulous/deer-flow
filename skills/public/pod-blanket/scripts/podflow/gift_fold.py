"""1店礼品折叠主图（2026-12-10 用户定，mooya feature-plans/blanket-fold-lead）：勾了 `mooya.fold_stores` 里那几家店的款，
套图交 mooya 的折叠预设：出图同原预设，多一张礼品折叠绳结（方案 `blanket_10_gift_fold`），一套 10 张场景图 + 尺码图。
mooya 上架时按店铺规则排图：1店这张放第 1 张、去掉 02 单人沙发独座垂搭，其他店不上它（mooya `assets.arrange`）。

- 以入队出套图那一刻为准（scenes.enqueue）：这款在 store_listings 里没取消的店和 `mooya.fold_stores` 有交集，就用
  `mooya.preset_fold`（缺省 pod_blanket_fold）；同时勾了「2D 标签」用 `mooya.preset_2d_fold`（缺省 pod_blanket_2d_fold）。
  预设记在 scene_sets.preset，自愈重出、手动重出沿用。套图出完以后才补勾 1店的款没有折叠图，mooya 照原顺序上。
- `mooya.fold_stores` 缺省为空 = 不出折叠图（开关）。
- 图位校验（temu_assets.slot_problems）不把折叠图算进标准 10 张；用折叠预设出的套图缺这张时，自愈照缺图处理
  （scenes._heal_plan）。本机引擎（temu.engine: local）不上折叠图。
"""

from __future__ import annotations

from typing import Any, Iterable

from .context import Ctx

PLAN_ID = "blanket_10_gift_fold"
TITLE = "礼品折叠绳结"
DEFAULT_PRESET = "pod_blanket_fold"
DEFAULT_PRESET_2D = "pod_blanket_2d_fold"


def stores(ctx: Ctx) -> set[str]:
    """要出折叠图的店铺 key（`mooya.fold_stores`，写成一个字符串也认）；空 = 开关关着。"""
    raw = ctx.setting("mooya.fold_stores") or []
    if isinstance(raw, str):
        raw = [raw]
    return {str(key).strip() for key in raw if str(key or "").strip()}


def preset(ctx: Ctx, *, label_2d: bool) -> str:
    """折叠预设：勾了「2D 标签」的款用 2D 版。"""
    if label_2d:
        return str(ctx.setting("mooya.preset_2d_fold") or DEFAULT_PRESET_2D)
    return str(ctx.setting("mooya.preset_fold") or DEFAULT_PRESET)


def presets(ctx: Ctx) -> set[str]:
    return {preset(ctx, label_2d=False), preset(ctx, label_2d=True)}


def is_fold_set(ctx: Ctx, row: dict[str, Any] | None) -> bool:
    """这一套是不是按折叠预设交的（scene_sets.preset）。"""
    return bool(row) and (row.get("preset") or "") in presets(ctx)


def wanted(ctx: Ctx, asset_ids: Iterable[str]) -> set[str]:
    """这些款里勾了 `mooya.fold_stores` 里的店的（store_listings 没取消的行）。开关关着为空。"""
    from . import stores as store_rows  # 店铺模块依赖面广，用时再导入

    keys = stores(ctx)
    ids = list(dict.fromkeys(asset_ids))
    if not keys or not ids:
        return set()
    return {row["asset_id"] for row in store_rows.rows(ctx, asset_ids=ids) if row["store_key"] in keys}


def is_fold_file(item: dict[str, Any]) -> bool:
    return (item.get("plan_id") or "") == PLAN_ID


def without_fold(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """交付清单去掉折叠图：剩下的是标准 10 张（图位校验、本机引擎都按它）。"""
    return [f for f in files if not is_fold_file(f)]
