"""候选表上的地毯这一层（2026-12-18 建，2026-12-22 改成一张表，feature-plans/pod-rug）：要地毯的任务在它的候选表上
加地毯店的列、「地毯结果」「地毯货号」「毛毯已选」和地毯那套画册，表顶多一行「▶ 地毯选款完成」；同一批裂变图毛毯、地毯
各自勾店、各自选款完成，地毯结论记在 rug_items（毛毯的 reviews / assets.human_decision 一律不动）。

- 要不要：rug_tables 有这一行（新任务开关打开后自动要，rug.auto_want；老任务「加地毯列」add_table）、候选表已经建了、
  任务归在每周选款表的某一天（只在 table.weekly 开着时加）、默认视图跟上了。加好后 rug_tables.table_id 记这张候选表（合表后
  它等于 candidate_tables.table_id）；还指着别的表的是 12-19 起单独建的「… 地毯候选」，等 merge_legacy 迁过来，迁之前它们的
  事件、同步都先不管。
- 列（ensure_overlay）：地毯店的勾（stores.column_stores(ctx, 地毯)）、「地毯结果」「地毯货号」「毛毯已选」（程序写的标签），
  毛毯这边的「地毯已选」「店铺键」（upgrade_mirror）；公式「地毯算已选」「地毯店铺键」。毛毯那套视图藏起这些列
  （mirror_layout）。「候选表模板」在地毯开着时也加（mirror_templates），之后复制出来的表带着，只改公式里的表 id。
- 地毯那套画册（_ensure_views）：「地毯待选」（地毯结果是待选）、「地毯已选中」（地毯算已选是「是」）、每家地毯店一个
  「N店地毯已选」（地毯店铺键包含 N店：这一行这家地毯店勾着，或同店铺的毛毯勾着——毛毯一勾马上出现、地毯还没勾，上不上由人定，
  2026-12-29）；按「排序」排，只露地毯的列，「选中」藏起来；
  id 记在 meta rug.tables 的 views。已有的画册不重写筛选（人手改过的不改回）。
- 行：候选表上有图的候选行就是地毯的行（rug_rows.record_id 同 candidate_rows，只记在库里，_link_rows；表格同步还没记、人先
  勾了的当场记，_adopt_rows）。「地毯结果」写
  rug_items.decision 的中文，「地毯货号」写地毯素材的货号，地毯店的勾照地毯店记录写（rug_codes 记着上次写的，分清人改），
  两个标签照两边已选的店写（category_mirrors 按行记）。「选中」只给毛毯用，地毯不读也不写。
- 勾地毯店（记录变更事件由 candidates.control_event 按列分过来，巡检 poll_table 兜底）：还没定的、没选中又勾上的行 → 犹豫期
  （rug_tick_pending，candidate_stores.grace_minutes）到点回读仍勾着 → rug_canvas.queue（keys 只含地毯店，at 是第一次看到勾的
  时刻）；地毯选中的行新勾的店当场 queue。取消勾：还没扩出地毯素材的从 rug_items.stores_json 去掉；已有的对地毯素材照毛毯
  规则去店（candidate_stores.release_store，建箱 / 上架了的勾写回去、写备注）；地毯店一家都不剩 → rug_canvas.cancel。
- 「▶ 地毯选款完成」（表顶第二行，「排序」紧跟「▶ 毛毯选款完成」，在表格「全部」里；这一行勾任意一个勾选框都算，「全部」里
  地毯的列藏着）：当场做完（只读这一张表、改库，不转后台）：勾了地毯店的 queue，进表（rug_rows.synced_at）满
  candidates.FRESH_MINUTES 分钟没勾的记成地毯没选中（rug_items rejected，「没选原因」读回存 reason），rug_tables.accepted_at；
  毛毯结论不动。
- 和选款表同步共用租约：sync 在 candidates._sync_locked 里补完新行之后调。
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
from collections import defaultdict
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import (
    books,
    candidate_stores,
    candidates,
    cells,
    custom_marks,
    feishu,
    feishu_table,
    label2d,
    lease,
    reasons,
    rug,
    rug_canvas,
    store,
    stores,
    table_registry,
    trace,
    views,
)
from .config import ConfigError
from .context import Ctx
from .db import log_event
from .downloads import _ticked
from .stages.common import StageError
from .util import dumps, iso, loads, now_iso, utcnow

KIND_ACCEPT = "rug_accept"
# 12-19 起单独建的地毯表表顶的「【原图】」行：合表后不再建，迁移时清掉
KIND_ORIGINAL = "rug_original"
KINDS = (KIND_ACCEPT, KIND_ORIGINAL)
STATE_FIELD = "地毯结果"
CODE_FIELD = "地毯货号"
PICK_FIELD = "地毯算已选"
RUG_KEY_FIELD = "地毯店铺键"
# 程序写的标签：另一品类已选的店（两套「N店已选」的卡片上放，店铺键里也算）。「毛毯已选」给地毯画册，「地毯已选」给毛毯画册
MIRROR_FIELD = "毛毯已选"
BLANKET_MIRROR_FIELD = "地毯已选"
KEY_FIELD = "店铺键"
CHECK_FIELD = candidates.CHECK_FIELD
NOTE_FIELD = candidates.NOTE_FIELD
ORDER_FIELD = candidates.ORDER_FIELD
THUMB_FIELD = candidates.THUMB_FIELD
PENDING_VIEW = "地毯待选"
PICKED_VIEW = "地毯已选中"
# 地毯店的画册名「3店地毯已选」（「3店已选」是毛毯那一套的，两个品类的店都叫「N店」）
BOARD_SUFFIX = "地毯已选"
# 「▶ 地毯选款完成」紧跟「▶ 毛毯选款完成」（20），在原图案行（30）前面
ORDER_ACCEPT = candidates.ORDER_ACCEPT + 5
# 地毯这一层的列和视图 id：{"columns": {table_id: [列名…]}, "views": {table_id: {…}}, "keyed": {table_id: [毛毯店列…]},
# "attempts": {table_id: 次数}, "error": …}。keyed 是这张表的「地毯店铺键」按哪几家毛毯店算的：没有、或毛毯店列后来变了的重写公式
TABLES_META_KEY = "rug.tables"
# 加了地毯这一层的候选表（和候选表模板）：{"done": {table_id: 版本}, "attempts": {…}, "error": …}
MIRROR_META_KEY = "rug.mirror"
# 版本 2（2026-12-22）：整个地毯这一层；版本 1 只有「地毯已选」「店铺键」（12-19 起有地毯表的任务的毛毯表）
# 版本 3（2026-12-29）：「地毯店铺键」看毛毯店的勾，不等「毛毯已选」标签。模板按版本升；已有的候选表按 keyed 升（_keys_pending）
MIRROR_VERSION = 3
# 「▶ 地毯选款完成」写不成的表：{"attempts": {table_id: 次数}, "error": …}
TOP_META_KEY = "rug.top"
TRACE_STAGE = "rug"
CONTROL_BY = "feishu:候选表（地毯）"
STATES = {
    None: candidates.STATE_PENDING,
    rug.DECISION_APPROVED: candidates.STATE_APPROVED,
    rug.DECISION_REJECTED: candidates.STATE_REJECTED,
}
STORE_HELP = (
    "要做这家店的地毯就在这一列打勾（可以勾几家）。勾上马上出现在画册「地毯已选中」和「N店地毯已选」里。还没选的款：勾了 5 分钟后"
    "定为地毯选中，扩成 2:3 的地毯图、出地毯套图、按勾的店上架（这 5 分钟里「地毯待选」里也还在），5 分钟内取消勾算撤销。"
    "已经选中的款：勾了当场加这家店；取消勾就去掉这家店，已经建进妙手 / 上架了的去不掉、勾会写回去；"
    "全部地毯店都去掉的款改成地毯没选中。没选中的款再勾，也是 5 分钟后算选中。毛毯的选款不受影响。"
)
STATE_HELP = (
    "程序自动填，手改不算：这张图的地毯选款结果。待选 = 还没定；勾地毯店 5 分钟后、点「▶ 地毯选款完成」以后才会变。"
    "毛毯的选款看「选款结果」。"
)
CODE_HELP = "程序自动填：地毯款的货号（如「DTA0001」；还没领到写「1店领号中」）。"
MIRROR_HELP = (
    "程序写，手改不算：这张图毛毯已经选了哪几家店（如「1店 3店」），过几分钟才跟上。"
    "画册「N店地毯已选」不等它，毛毯勾上这家店马上就放进来。"
)
BLANKET_MIRROR_HELP = "程序写，手改不算：这张图地毯已经选了哪几家店（如「1店 3店」）。毛毯画册「N店已选」也放这些款。"
PICK_HELP = (
    "程序建的公式列，不用填也别删：地毯已选中的、或地毯待选里勾了地毯店的行是「是」，画册「地毯已选中」按它筛，"
    "所以勾上马上就出现在那里"
)
CONTROL_TEXT = "▶ 地毯选款完成：看完这一批的地毯后，在这一行勾任意一个勾选框，标记地毯选款完成"
CONTROL_HELP = (
    "随时能点：勾了地毯店的定为地毯选中（接着扩成 2:3、出地毯套图、上架），进表满 "
    f"{candidates.FRESH_MINUTES} 分钟没勾地毯店的算地毯没选中（刚进表的留到下次）；毛毯的选款不受影响"
)
ACCEPT_NOTE = "地毯选款完成"
TICK_NOTE = "候选表里勾了地毯店"
WITHDRAW_NOTE = "候选表里去掉了全部地毯店，改成地毯没选中"
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)
_MAX = feishu_table.MAX_ATTEMPTS
# 合过表的任务：rug_tables.table_id 就是它的候选表
_MERGED = "JOIN candidate_tables b ON b.seed_id = t.seed_id AND b.table_id = t.table_id"

# 地毯那套画册的列：主键、地毯店的勾（candidate_stores.layout 摆在主键后面）、「地毯货号」（只在「地毯已选中」）、
# 改了什么 / 类型 / 出图方式；店铺画册的卡片是主键、这家店的勾和「毛毯已选」
_BASE = views.Layout(
    front=("素材", THUMB_FIELD),
    known=frozenset(),
    gallery=("素材", "改了什么", "类型", "出图方式"),
    cover=THUMB_FIELD,
    picked=("素材", "改了什么", "类型", "出图方式"),
    pick_field=PICK_FIELD,
)


# ---------------------------------------------------------------- 开关与查询


def enabled(ctx: Ctx) -> bool:
    """地毯这一层管不管：地毯开着、配了地毯店，而且开着每周选款表（只加在周表格里的候选表上）。"""
    return rug.ready(ctx) and books.enabled(ctx)


def table_of(ctx: Ctx, seed_id: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT * FROM rug_tables WHERE seed_id = ?", (seed_id,))
    return dict(row) if row else None


def is_table(ctx: Ctx, table_id: str | None) -> bool:
    """这张候选表上有地毯这一层（合过表）。不看开关：关着时地毯店的勾也不能交给毛毯那边。"""
    return bool(table_id) and bool(
        ctx.db.scalar(f"SELECT 1 FROM rug_tables t {_MERGED} WHERE t.table_id = ?", (table_id,))
    )


def legacy_tables(ctx: Ctx) -> list[dict[str, Any]]:
    """还没迁过来的「… 地毯候选」（12-19 起单独建的）：[{seed_id, table_id, candidate_table_id}]。"""
    return [
        dict(r)
        for r in ctx.db.q(
            "SELECT t.seed_id, t.table_id, b.table_id AS candidate_table_id FROM rug_tables t"
            " LEFT JOIN candidate_tables b ON b.seed_id = t.seed_id"
            " WHERE t.table_id IS NOT NULL AND (b.table_id IS NULL OR b.table_id <> t.table_id) ORDER BY t.seed_id"
        )
    ]


def is_legacy_table(ctx: Ctx, table_id: str | None) -> bool:
    return bool(table_id) and any(t["table_id"] == table_id for t in legacy_tables(ctx))


def table_link(ctx: Ctx, seed_id: str) -> str | None:
    """这个任务候选表的地毯链接：打开「地毯待选」；还没加地毯这一层为 None。"""
    row = table_of(ctx, seed_id) or {}
    blanket = candidates.table_info(ctx, seed_id) or {}
    if not row.get("table_id") or row["table_id"] != blanket.get("table_id") or not blanket.get("url"):
        return None
    pending = view_ids(ctx, row["table_id"]).get("pending")
    if pending and views.enabled(ctx):
        return views.link(blanket["url"], view_id=pending)
    return blanket["url"]


def can_add(ctx: Ctx, seed_id: str) -> bool:
    """任务列表上给不给「加地毯列」：地毯开着，这个任务还没要过地毯、候选表已经在某本周表格里。"""
    return (
        enabled(ctx)
        and not rug.wanted(ctx, seed_id)
        and candidates.table_info(ctx, seed_id) is not None
        and books.place_of(ctx, seed_id) is not None
    )


def add_table(ctx: Ctx, seed_id: str, *, by: str) -> dict[str, Any]:
    """「加地毯列」（`podctl table rug-add --seed S…`、任务列表按钮）：记下这个任务要地毯、拉起表格同步去加。之前加失败满次数
    的清零再试。返回 {seed_id, added, table_id, url, sync_task, waiting}。"""
    if not rug.ready(ctx):
        raise StageError("地毯没有打开（rug.enabled），或还没配地毯店（temu.stores 里 category: rug 的店）")
    if not books.enabled(ctx):
        raise StageError("地毯列只加在每周选款表里的候选表上：table.weekly 没开")
    if not ctx.db.q1("SELECT 1 FROM seeds WHERE seed_id = ?", (seed_id,)):
        raise StageError(f"没有任务 {seed_id}")
    blanket = candidates.table_info(ctx, seed_id)
    if blanket and books.place_of(ctx, seed_id) is None:
        raise StageError(f"{seed_id} 的候选表在旧表格里，地毯列只加在每周选款表里的候选表上")
    added = rug.want(ctx, seed_id, by=by)
    with ctx.db.tx() as conn:
        if not added:
            conn.execute(
                "UPDATE rug_tables SET attempts = 0, last_error = NULL, updated_at = ?"
                " WHERE seed_id = ? AND table_id IS NULL",
                (now_iso(), seed_id),
            )
        log_event(conn, seed_id, "rug_table_wanted", {"by": by, "added": added})
    row = table_of(ctx, seed_id) or {}
    task = feishu_table.kick(ctx)
    return {
        "seed_id": seed_id,
        "added": added,
        "table_id": row.get("table_id"),
        "url": table_link(ctx, seed_id),
        "sync_task": (task or {}).get("task_id"),
        "waiting": None if blanket else "这个任务还没有候选表：图进选款、候选表建好后跟着加地毯列",
    }


# ---------------------------------------------------------------- 地毯这一层的列


def columns(ctx: Ctx) -> dict[str, stores.Store]:
    """地毯店的列名 → 店铺（关着 Temu、没配地毯店时为空）。"""
    try:
        return stores.column_stores(ctx, stores.CATEGORY_RUG) if candidate_stores.enabled(ctx) else {}
    except ConfigError:
        return {}


def _text_spec(name: str, text: str) -> dict[str, Any]:
    return {"field_name": name, "type": 1, "description": {"disable_sync": True, "text": text}}


def specs(ctx: Ctx) -> list[dict[str, Any]]:
    """候选表上地毯这一层要加的列：地毯店的勾、「地毯结果」（选项同「选款结果」的头三个）、「地毯货号」、「毛毯已选」
    （没配地毯店时为空）。公式列另外建（_ensure_views）。"""
    cols = list(columns(ctx))
    if not cols:
        return []
    states = (candidates.STATE_PENDING, candidates.STATE_APPROVED, candidates.STATE_REJECTED)
    return [
        *({"field_name": col, "type": 7, "description": {"disable_sync": True, "text": STORE_HELP}} for col in cols),
        {
            "field_name": STATE_FIELD,
            "type": 3,
            "property": {"options": [{"name": name} for name in states]},
            "description": {"disable_sync": True, "text": STATE_HELP},
        },
        _text_spec(CODE_FIELD, CODE_HELP),
        _text_spec(MIRROR_FIELD, MIRROR_HELP),
    ]


def program_fields(ctx: Ctx) -> set[str]:
    """候选表上地毯这一层程序管的列（人改格子的日志不记它们）：地毯店的勾、地毯结果、货号、两个公式、两个标签。"""
    return {*columns(ctx), STATE_FIELD, CODE_FIELD, PICK_FIELD, RUG_KEY_FIELD, MIRROR_FIELD, BLANKET_MIRROR_FIELD, KEY_FIELD}


def _meta(ctx: Ctx, key: str = TABLES_META_KEY) -> dict[str, Any]:
    return loads(ctx.db.get_meta(key), None) or {}


def _save_meta(ctx: Ctx, meta: dict[str, Any], key: str = TABLES_META_KEY) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, key, dumps(meta))


def _have(ctx: Ctx, table_id: str) -> set[str]:
    return set((_meta(ctx).get("columns") or {}).get(table_id) or [])


def _mark_columns(ctx: Ctx, table_id: str, names: list[str]) -> None:
    meta = _meta(ctx)
    have = meta.setdefault("columns", {})
    have[table_id] = sorted({*(have.get(table_id) or []), *names})
    _save_meta(ctx, meta)


def present(ctx: Ctx, table_id: str) -> list[str]:
    """这张候选表上已经有的地毯店列（按店铺配置的先后）。每次都整份读元数据：逐表、逐行的循环在循环外用
    present_by_table 或先取好这张表的。"""
    have = _have(ctx, table_id)
    return [c for c in columns(ctx) if c in have]


def present_by_table(ctx: Ctx) -> dict[str, list[str]]:
    """各张表已经有的地毯店列：{table_id: [列名…]}（同 present，一次读完给逐表判断用）。"""
    names = list(columns(ctx))
    return {
        table_id: candidate_stores._present(names, have)
        for table_id, have in (_meta(ctx).get("columns") or {}).items()
    }


def view_ids(ctx: Ctx, table_id: str) -> dict[str, str]:
    """这张表地毯那套画册的 id：{pending, picked, "store:<列名>"…}。"""
    return dict((_meta(ctx).get("views") or {}).get(table_id) or {})


def _save_views(ctx: Ctx, table_id: str, ids: dict[str, str]) -> None:
    meta = _meta(ctx)
    meta.setdefault("views", {})[table_id] = ids
    _save_meta(ctx, meta)


def board_name(column: str) -> str:
    """地毯店列「3店 地毯」的画册名「3店地毯已选」。"""
    return f"{views.store_label(column)}{BOARD_SUFFIX}"


def boards(ids: dict[str, str]) -> list[tuple[str, str | None]]:
    """地毯那套画册：[(画册名, 视图 id)]（给 table galleries 列封面效果要人设的画册）。"""
    out: list[tuple[str, str | None]] = [(PENDING_VIEW, ids.get("pending")), (PICKED_VIEW, ids.get("picked"))]
    out += [(board_name(column), view_id) for column, view_id in views.store_boards(ids).items()]
    return [(name, view_id) for name, view_id in out if view_id]


def _failed(ctx: Ctx, key: str, table_id: str, reason: str) -> None:
    meta = _meta(ctx, key)
    attempts = meta.setdefault("attempts", {})
    attempts[table_id] = int(attempts.get(table_id, 0)) + 1
    meta["error"] = reason[:300]
    _save_meta(ctx, meta, key)


def _ok(ctx: Ctx, key: str, table_id: str) -> None:
    meta = _meta(ctx, key)
    attempts = meta.get("attempts") or {}
    if table_id not in attempts:
        return
    attempts.pop(table_id)
    meta["attempts"] = attempts
    if not attempts:
        meta.pop("error", None)
    _save_meta(ctx, meta, key)


def layout(ctx: Ctx, table_id: str) -> views.Layout:
    """地毯那套画册的卡片：地毯店的勾在主键后面、「地毯已选中」再放「地毯货号」，「地毯算已选」看地毯店的勾，
    「N店地毯已选」按「地毯店铺键」筛（地毯店的勾 + 同一行上毛毯店的勾）、卡片放「毛毯已选」。"""
    base = candidate_stores.layout(
        ctx,
        table_id,
        _BASE,
        check_field=CHECK_FIELD,
        columns=present(ctx, table_id),
        code_column=CODE_FIELD in _have(ctx, table_id),
        code_field=CODE_FIELD,
    )
    # 程序管的列都算 known（毛毯那套的列、毛毯店的列也是）：不在卡片清单里的就不上地毯的卡片，人自己加的列照旧留着
    known = {
        *base.known,
        *candidates.LAYOUT.known,
        *(f["field_name"] for f in candidates.SCENE_FIELDS),
        label2d.FIELD,
        *custom_marks.FIELDS,
        candidate_stores.CODE_FIELD,
        KEY_FIELD,
        BLANKET_MIRROR_FIELD,
        *candidate_stores.present(ctx, table_id),
        *_overlay_names(ctx),
    }
    return dataclasses.replace(
        base,
        known=frozenset(known),
        key_field=RUG_KEY_FIELD,
        mirror=(MIRROR_FIELD,),
        mirror_stores=tuple(candidate_stores.present(ctx, table_id)),
        mirror_state=candidates.STATE_FIELD,
    )


def _picks(ctx: Ctx, table_id: str, values: dict[str, Any], *, cols: list[str] | None = None) -> set[str]:
    """一行勾了哪几家地毯店（店铺 key）。cols：逐行回读时在循环外用 present 取好的这张表的地毯店列。"""
    by_column = columns(ctx)
    names = present(ctx, table_id) if cols is None else cols
    return {by_column[c].key for c in names if _ticked(values.get(c))}


def _action_columns(ctx: Ctx, table_id: str) -> tuple[str, ...]:
    """「▶ 地毯选款完成」这一行上算「点了」的勾选框：任意一个（「全部」里地毯的列藏着，人勾的可能是毛毯店的列）。"""
    return (
        *candidate_stores.check_columns(ctx, table_id, CHECK_FIELD),
        *custom_marks.tick_columns(ctx, table_id),
        *present(ctx, table_id),
    )


def _row_checked(ctx: Ctx, table_id: str, values: dict[str, Any]) -> bool:
    return any(_ticked(values.get(name)) for name in _action_columns(ctx, table_id))


def _cleared(ctx: Ctx, table_id: str) -> dict[str, bool]:
    """地毯没选中的行取消的格子：只有地毯店的勾（「选中」和毛毯店的勾是毛毯的）。"""
    return {name: False for name in present(ctx, table_id)}


def _state(item: dict[str, Any] | None) -> str:
    return STATES.get((item or {}).get("decision"), candidates.STATE_PENDING)


# ---------------------------------------------------------------- 加地毯这一层


def mirrored(ctx: Ctx, table_id: str) -> bool:
    """这张候选表（或候选表模板）已经有「地毯已选」「店铺键」（版本 1 起）。"""
    return table_id in (_meta(ctx, MIRROR_META_KEY).get("done") or {})


def mark_mirrored(ctx: Ctx, table_id: str) -> None:
    meta = _meta(ctx, MIRROR_META_KEY)
    meta.setdefault("done", {})[table_id] = MIRROR_VERSION
    attempts = meta.get("attempts") or {}
    attempts.pop(table_id, None)
    meta["attempts"] = attempts
    if not attempts:
        meta.pop("error", None)
    _save_meta(ctx, meta, MIRROR_META_KEY)


def _overlay_names(ctx: Ctx) -> tuple[str, ...]:
    return (*columns(ctx), STATE_FIELD, CODE_FIELD, PICK_FIELD, RUG_KEY_FIELD, MIRROR_FIELD)


def mirror_layout(
    ctx: Ctx, table_id: str, base: views.Layout, *, force: bool = False
) -> views.Layout:
    """毛毯那套视图带上「地毯已选」和「店铺键」、藏起地毯这一层的列（只给加过的表，force 时照样带上）；没加过的原样返回。"""
    if base.key_field or not (force or mirrored(ctx, table_id)):
        return base
    rug_names = _overlay_names(ctx)
    return dataclasses.replace(
        base,
        known=base.known | {BLANKET_MIRROR_FIELD, KEY_FIELD, *rug_names},
        hidden=(*base.hidden, KEY_FIELD, *rug_names),
        key_field=KEY_FIELD,
        mirror=(BLANKET_MIRROR_FIELD,),
    )


def upgrade_mirror(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, ids: dict[str, str]
) -> dict[str, str]:
    """毛毯那套视图跟上地毯这一层：加上「地毯已选」和「店铺键」，「N店已选」按店铺键筛、卡片放上「地毯已选」，表格视图
    藏起店铺键和地毯的列。ids 是它现在毛毯那套视图的 id；返回新的视图 id（店铺画册按 layout 重记）。"""
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
    fields = views.list_fields(api, info, table_id)
    if BLANKET_MIRROR_FIELD not in {f.get("field_name") for f in fields}:
        api.call("POST", path, json=_text_spec(BLANKET_MIRROR_FIELD, BLANKET_MIRROR_HELP))
        fields = views.list_fields(api, info, table_id)
    lay = mirror_layout(ctx, table_id, candidates._layout_for(ctx, table_id), force=True)
    fields = candidates._pick_field(api, info, table_id, lay, fields)
    store_boards = views.ensure_store_boards(
        api,
        info,
        table_id,
        state_field=candidates.STATE_FIELD,
        layout=lay,
        order_field=ORDER_FIELD,
        fields=fields,
    )
    views.apply_layout(
        api,
        info,
        table_id,
        lay,
        grids=(ids["all"],),
        galleries={
            **dict(zip((ids["all_gallery"], ids["picked"], ids["pending"]), lay.boards())),
            **lay.store_galleries(store_boards),
        },
        fields=fields,
    )
    kept = {k: v for k, v in ids.items() if not k.startswith(views.STORE_KEY_PREFIX)}
    return {**kept, **store_boards}


def _add_fields(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> None:
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
    names = {f.get("field_name") for f in views.list_fields(api, info, table_id)}
    wanted = specs(ctx)
    for spec in wanted:
        if spec["field_name"] not in names:
            api.call("POST", path, json=spec)
    _mark_columns(ctx, table_id, [s["field_name"] for s in wanted])


def _ensure_formulas(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, lay: views.Layout | None = None
) -> list[dict[str, Any]]:
    """公式「地毯算已选」「地毯店铺键」建好 / 改对（复制来的表公式里还是模板的表 id；毛毯店的列变了要重写），记下店铺键按哪几家
    毛毯店算的。只动这两列，视图不碰。返回表里现在的列。"""
    lay = lay or layout(ctx, table_id)
    fields = views.ensure_pick_field(
        api,
        info,
        table_id,
        fields=views.list_fields(api, info, table_id),
        state_field=STATE_FIELD,
        picked_option=candidates.STATE_APPROVED,
        pending_option=candidates.STATE_PENDING,
        layout=lay,
        help_text=PICK_HELP,
    )
    meta = _meta(ctx)
    meta.setdefault("keyed", {})[table_id] = list(lay.mirror_stores)
    _save_meta(ctx, meta)
    return fields


def _ensure_views(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> dict[str, str]:
    """地毯那套画册：公式「地毯算已选」「地毯店铺键」先建好 / 改对（复制来的表公式里还是模板的表 id），按名字认画册、
    没有就在最后建（新建的写筛选、按「排序」排），再摆卡片和封面。返回 {pending, picked, "store:<列名>"…}。"""
    lay = layout(ctx, table_id)
    fields = _ensure_formulas(ctx, api, info, table_id, lay)
    state = views._field(fields, STATE_FIELD)
    wanted: list[tuple[str, str, dict[str, Any] | None, list[list[Any]] | None]] = [
        ("pending", PENDING_VIEW, views.is_option(state, candidates.STATE_PENDING), None),
        ("picked", PICKED_VIEW, None, views.picked_conditions(lay)),
        *(
            (views.store_key(column), board_name(column), None, views.key_conditions(RUG_KEY_FIELD, column))
            for column in lay.stores
        ),
    ]
    ids = views.ensure_galleries(api, info, table_id, wanted, order_field=ORDER_FIELD)
    galleries: dict[str, tuple[str, ...] | None] = {ids["pending"]: lay.gallery, ids["picked"]: lay.picked}
    galleries.update({ids[views.store_key(c)]: lay.store_cards(c) for c in lay.stores})
    views.apply_layout(api, info, table_id, lay, grids=(), galleries=galleries, fields=fields)
    _save_views(ctx, table_id, ids)
    return ids


def ensure_overlay(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, ids: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    """候选表（或候选表模板）加上地毯这一层（可以重复做）：地毯的列、毛毯那套视图跟上（upgrade_mirror）、地毯那套画册。
    ids 是它毛毯那套视图的 id（关着默认视图、还没建时为空：只加列）。返回（毛毯那套新的视图 id，地毯那套视图 id）。"""
    _add_fields(ctx, api, info, table_id)
    if not views.enabled(ctx) or not {"all", "all_gallery", "picked", "pending"} <= set(ids):
        mark_mirrored(ctx, table_id)
        return dict(ids), {}
    blanket = upgrade_mirror(ctx, api, info, table_id, ids)
    rug_ids = _ensure_views(ctx, api, info, table_id)
    mark_mirrored(ctx, table_id)
    return blanket, rug_ids


def _template_mirror_due(ctx: Ctx, meta: dict[str, Any] | None) -> bool:
    ids = (meta or {}).get("views") or {}
    return bool(
        meta
        and meta.get("table_id")
        and {"all", "all_gallery", "picked", "pending"} <= set(ids)
        and int(meta.get("rug_mirror") or 0) < MIRROR_VERSION
        and int(meta.get("views_version") or 0) >= candidates.VIEWS_VERSION
        and int(meta.get("rug_mirror_attempts") or 0) < _MAX
    )


def _mirror_template_targets(
    ctx: Ctx,
) -> list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """地毯开着时还没加地毯这一层的「候选表模板」：模板表格的，和这一周起各本周表格的（过去几周不再有新任务）。
    [(template / 周表格编号, 那本表格的 info, 那本表格的 meta, 模板的 meta)]。"""
    if not (enabled(ctx) and views.enabled(ctx)):
        return []
    out = []
    tpl = books.template(ctx) or {}
    meta = (tpl.get("tables") or {}).get("candidate")
    if tpl.get("app_token") and _template_mirror_due(ctx, meta):
        out.append(("template", {"app_token": tpl["app_token"], "url": tpl.get("url")}, tpl, meta))
    monday = books.week_start(books.local_day(ctx, now_iso()) or utcnow().date()).isoformat()
    for found in books.books(ctx):
        meta = (found.get("templates") or {}).get("candidate")
        if str(found.get("week_start") or "") < monday or not _template_mirror_due(ctx, meta):
            continue
        out.append((found["book_id"], {"app_token": found["app_token"], "url": found.get("url")}, found, meta))
    return out


def mirror_templates_pending(ctx: Ctx) -> bool:
    return bool(_mirror_template_targets(ctx))


def mirror_templates(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """地毯开着时「候选表模板」加上地毯这一层（books.prepare 里调）：之后从它复制的候选表直接带着，加地毯列时只改公式里的
    表 id。失败记次数（rug_mirror_attempts），满上限不再试（复制出来的表照样一张张加）。返回改了哪几张。"""
    done: list[str] = []
    for label, info, holder, meta in _mirror_template_targets(ctx):
        try:
            # 周表格里整本带过来的模板表没登记过店铺列：按模板记下的店铺列摆
            if meta.get("stores"):
                candidate_stores.mark_done(ctx, meta["table_id"], list(meta["stores"]))
            if int(meta.get("rug_mirror") or 0) >= 2:
                # 版本 3 只改公式：画册不重摆（人在模板里设过封面、调过卡片）。先对一遍列：整本复制过来的周表格里那张模板
                # 带着地毯的列、但没登记过，不登记公式里就没有地毯店
                _add_fields(ctx, api, info, meta["table_id"])
                _ensure_formulas(ctx, api, info, meta["table_id"])
            else:
                meta["views"], meta["rug_views"] = ensure_overlay(ctx, api, info, meta["table_id"], dict(meta["views"]))
            meta["rug_mirror"] = MIRROR_VERSION
            meta.pop("rug_mirror_attempts", None)
            meta.pop("rug_mirror_error", None)
            done.append(label)
        except _FAILURES as exc:
            meta["rug_mirror_attempts"] = int(meta.get("rug_mirror_attempts") or 0) + 1
            meta["rug_mirror_error"] = f"{type(exc).__name__}: {exc}"[:300]
            errors.append({"table": f"{label}·{books.CANDIDATE_TEMPLATE}", "error": meta["rug_mirror_error"]})
        if label == "template":
            books._save_template(ctx, holder)
        else:
            books.save_book(ctx, holder)
    if done:
        with ctx.db.tx() as conn:
            log_event(conn, "table", "rug_mirror_templates", {"tables": done})
    return done


def _overlays_pending(ctx: Ctx) -> list[str]:
    """要地毯、还没加地毯这一层的任务：rug_tables 还没记表（新任务）、候选表已经在某本周表格的某一天里、默认视图跟上了
    （失败满上限的不再试）。"""
    views_on = views.enabled(ctx)
    views_meta = candidates._views_meta(ctx) if views_on else {}
    return [
        r["seed_id"]
        for r in ctx.db.q(
            "SELECT r.seed_id, c.table_id FROM rug_tables r JOIN candidate_tables c ON c.seed_id = r.seed_id"
            " JOIN seed_places p ON p.seed_id = r.seed_id"
            " WHERE r.table_id IS NULL AND r.attempts < ? AND p.day IS NOT NULL ORDER BY r.seed_id",
            (_MAX,),
        )
        if not views_on or candidates._views_current(views_meta, r["table_id"])
    ]


def overlays_due(ctx: Ctx) -> bool:
    """开着地毯、有现在就能加地毯这一层的候选表：表格同步在预留行那一步建完候选表后，据此同一轮再做一遍。"""
    return enabled(ctx) and bool(_overlays_pending(ctx))


def _overlay_table(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> None:
    """这张候选表加上 / 补齐地毯这一层，毛毯那套视图的新 id 记回 candidates 的视图 meta。"""
    blanket, _ = ensure_overlay(ctx, api, info, table_id, candidates.view_ids(ctx, table_id))
    if blanket:
        version = candidates._views_version(candidates._views_meta(ctx), table_id)
        candidates._views_done(ctx, table_id, blanket, version)


def _point_at(conn: Any, seed_id: str, table_id: str, url: str | None) -> None:
    """rug_tables 这一行改指向候选表（合表）。"""
    conn.execute(
        "UPDATE rug_tables SET table_id = ?, url = ?, table_name = NULL, attempts = 0, last_error = NULL,"
        " folder_state = NULL, folder_attempts = 0, folder_error = NULL, updated_at = ? WHERE seed_id = ?",
        (table_id, url, now_iso(), seed_id),
    )


def _sync_overlays(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    made = 0
    for seed_id in _overlays_pending(ctx):
        table = candidates.table_info(ctx, seed_id) or {}
        try:
            _overlay_table(ctx, api, info, table["table_id"])
        except (*_FAILURES, StageError) as exc:
            reason = f"{type(exc).__name__}: {exc}"[:500]
            errors.append({"seed_id": seed_id, "error": f"候选表没加上地毯列：{reason}"})
            with ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE rug_tables SET attempts = attempts + 1, last_error = ?, updated_at = ? WHERE seed_id = ?",
                    (reason, now_iso(), seed_id),
                )
            continue
        with ctx.db.tx() as conn:
            _point_at(conn, seed_id, table["table_id"], table.get("url"))
            log_event(conn, seed_id, "rug_overlay_added", {"table_id": table["table_id"]})
        made += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return made


def _merged_tables(ctx: Ctx) -> list[dict[str, str]]:
    return [
        dict(r)
        for r in ctx.db.q(f"SELECT t.seed_id, t.table_id FROM rug_tables t {_MERGED} ORDER BY t.seed_id")
    ]


def _columns_pending(ctx: Ctx) -> list[dict[str, str]]:
    """店铺配置后加了地毯店、还没补上这几列的候选表（合过表的）：[{seed_id, table_id}]。"""
    wanted = {s["field_name"] for s in specs(ctx)}
    if not wanted:
        return []
    meta = _meta(ctx)
    have = meta.get("columns") or {}
    attempts = meta.get("attempts") or {}
    return [
        t
        for t in _merged_tables(ctx)
        if not wanted <= set(have.get(t["table_id"]) or []) and int(attempts.get(t["table_id"], 0)) < _MAX
    ]


def _sync_columns(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """给合过表的候选表补上后加的地毯店列（加在最后），再按新的店铺列重摆两套视图（店铺键、「地毯算已选」、两套店铺画册）。"""
    fixed = 0
    for item in _columns_pending(ctx):
        table_id = item["table_id"]
        try:
            _overlay_table(ctx, api, info, table_id)
        except _FAILURES as exc:
            errors.append({"seed_id": item["seed_id"], "error": f"地毯店列没补上：{type(exc).__name__}: {exc}"[:300]})
            _failed(ctx, TABLES_META_KEY, table_id, str(exc))
            continue
        _ok(ctx, TABLES_META_KEY, table_id)
        fixed += 1
    return fixed


def _keys_pending(ctx: Ctx) -> list[dict[str, str]]:
    """「地毯店铺键」要重写的候选表（合过表、有地毯那套画册的）：还没按毛毯店的勾算（12-29 以前加的），或毛毯店的列后来变了。
    日期新的在前：[{seed_id, table_id}]。"""
    if not views.enabled(ctx):
        return []
    have = candidate_stores.present_by_table(ctx)
    meta = _meta(ctx)
    keyed, boards_, attempts = (meta.get(part) or {} for part in ("keyed", "views", "attempts"))
    return [
        {"seed_id": r["seed_id"], "table_id": r["table_id"]}
        for r in ctx.db.q(
            f"SELECT t.seed_id, t.table_id FROM rug_tables t {_MERGED}"
            " LEFT JOIN seed_places p ON p.seed_id = t.seed_id ORDER BY p.day DESC, t.seed_id DESC"
        )
        if boards_.get(r["table_id"])
        and keyed.get(r["table_id"]) != (have.get(r["table_id"]) or [])
        and int(attempts.get(r["table_id"], 0)) < _MAX
    ]


def _sync_keys(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """已经加好地毯这一层的候选表：只重写「地毯店铺键」的公式，视图、筛选、卡片都不动。返回改了几张。"""
    fixed = 0
    for item in _keys_pending(ctx):
        table_id = item["table_id"]
        try:
            _ensure_formulas(ctx, api, info, table_id)
        except _FAILURES as exc:
            errors.append({"seed_id": item["seed_id"], "error": f"「{RUG_KEY_FIELD}」没改成：{type(exc).__name__}: {exc}"[:300]})
            _failed(ctx, TABLES_META_KEY, table_id, str(exc))
            continue
        _ok(ctx, TABLES_META_KEY, table_id)
        fixed += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return fixed


# ---------------------------------------------------------------- 行


def _rows_pending(ctx: Ctx, table_id: str | None = None) -> list[dict[str, Any]]:
    """合过表的任务里（给了 table_id 只看这一张），候选表上有图、地毯这边还没记（或行换了）的候选行：
    [{asset_id, seed_id, record_id}]。"""
    return [
        dict(r)
        for r in ctx.db.q(
            f"SELECT c.asset_id, c.seed_id, c.record_id FROM candidate_rows c JOIN rug_tables t ON t.seed_id = c.seed_id {_MERGED}"
            " LEFT JOIN rug_rows r ON r.asset_id = c.asset_id"
            " WHERE c.record_id IS NOT NULL AND (r.record_id IS NULL OR r.record_id <> c.record_id)"
            + (" AND t.table_id = ?" if table_id else "")
            + " ORDER BY c.seed_id, c.asset_id",
            (table_id,) if table_id else (),
        )
    ]


def _row_failed(ctx: Ctx, asset_id: str, seed_id: str, exc: BaseException) -> str:
    reason = f"{type(exc).__name__}: {exc}"[:500]
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO rug_rows(asset_id, seed_id, attempts, last_error, updated_at) VALUES(?, ?, 1, ?, ?)"
            " ON CONFLICT(asset_id) DO UPDATE SET attempts = rug_rows.attempts + 1, last_error = excluded.last_error,"
            " updated_at = excluded.updated_at",
            (asset_id, seed_id, reason, now_iso()),
        )
    return reason


def _link_rows(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """候选行记成地毯的行（只记在库里，同一行）：「地毯结果」交给 _sync_states 写。返回记了几行。"""
    todo = _rows_pending(ctx)
    _record_rows(ctx, todo)
    return len(todo)


def _adopt_rows(ctx: Ctx, table_id: str, record_ids: Any = None) -> list[dict[str, Any]]:
    """表格同步还没来得及记的新行（预留行补出图的要等下一轮），人已经看得见、勾得到了：当场记上。record_ids 给了只记这几条里的。
    返回记了哪几行：[{asset_id, seed_id, record_id}]。"""
    rows = [r for r in _rows_pending(ctx, table_id) if record_ids is None or r["record_id"] in record_ids]
    _record_rows(ctx, rows)
    return rows


def _record_rows(ctx: Ctx, rows: list[dict[str, Any]]) -> None:
    """记进 rug_rows：第一次记下的时刻算进表（FRESH_MINUTES），行换了（预留行补图、重建）照旧。"""
    if not rows:
        return
    now = now_iso()
    with ctx.db.tx() as conn:
        for r in rows:
            conn.execute(
                "INSERT INTO rug_rows(asset_id, seed_id, record_id, state, synced_at, attempts, last_error, updated_at)"
                " VALUES(?, ?, ?, NULL, ?, 0, NULL, ?) ON CONFLICT(asset_id) DO UPDATE SET seed_id = excluded.seed_id,"
                " record_id = excluded.record_id, state = NULL, synced_at = COALESCE(rug_rows.synced_at, excluded.synced_at),"
                " attempts = 0, last_error = NULL, updated_at = excluded.updated_at",
                (r["asset_id"], r["seed_id"], r["record_id"], now, now),
            )


# ---------------------------------------------------------------- 表顶：「▶ 地毯选款完成」


def _top_specs(ctx: Ctx, seed_id: str, table_id: str) -> list[dict[str, Any]]:
    """候选表表顶地毯那一行（开关同毛毯 table.control_row）：[{kind, fields, key}]。"""
    if not candidates.control_enabled(ctx):
        return []
    fields = {"素材": CONTROL_TEXT, "方向": CONTROL_HELP}
    return [{"kind": KIND_ACCEPT, "fields": fields, "key": dumps(fields)}]


def _top_rows(ctx: Ctx, seed_id: str) -> dict[str, dict[str, Any]]:
    return {
        r["kind"]: dict(r)
        for r in ctx.db.q(
            "SELECT * FROM candidate_actions WHERE seed_id = ? AND kind IN (?, ?)", (seed_id, *KINDS)
        )
    }


def _top_changes(ctx: Ctx, seed_id: str, table_id: str) -> dict[str, list[dict[str, Any]]]:
    have = _top_rows(ctx, seed_id)
    specs_ = _top_specs(ctx, seed_id, table_id)
    out: dict[str, list[dict[str, Any]]] = {
        "create": [],
        "update": [],
        "drop": [r for kind, r in have.items() if kind not in {s["kind"] for s in specs_}],
    }
    for spec in specs_:
        row = have.get(spec["kind"])
        if not row or not row["record_id"] or row["table_id"] != table_id:
            out["create"].append(spec)
        elif row["state_key"] != spec["key"]:
            out["update"].append({**spec, "record_id": row["record_id"]})
    return out


def _top_tables(ctx: Ctx) -> list[tuple[str, str]]:
    attempts = _meta(ctx, TOP_META_KEY).get("attempts") or {}
    return [
        (t["seed_id"], t["table_id"])
        for t in _merged_tables(ctx)
        if int(attempts.get(t["table_id"], 0)) < _MAX
    ]


def _apply_top(ctx: Ctx, api: feishu.Client, info: dict[str, Any], seed_id: str, table_id: str) -> int:
    change = _top_changes(ctx, seed_id, table_id)
    dropped = [r["record_id"] for r in change["drop"] if r["record_id"] and r["table_id"] == table_id]
    if dropped:
        candidates._delete_records(api, info, table_id, dropped)
    if change["drop"]:
        with ctx.db.tx() as conn:
            for r in change["drop"]:
                conn.execute(
                    "DELETE FROM candidate_actions WHERE seed_id = ? AND kind = ? AND batch_id = ''",
                    (seed_id, r["kind"]),
                )
    if change["update"]:
        candidates._batch_update(api, info, table_id, [(s["record_id"], s["fields"]) for s in change["update"]])
        for spec in change["update"]:
            candidates._save_action(ctx, seed_id, spec["kind"], "", table_id, state_key=spec["key"])
    if change["create"]:
        ordered = views.enabled(ctx)
        records = []
        for spec in change["create"]:
            fields = candidates._filled(spec["fields"])
            if ordered:
                fields[ORDER_FIELD] = ORDER_ACCEPT
            records.append(fields)
        ids = candidates._batch_create(api, info, table_id, records)
        for spec, record_id in zip(change["create"], ids):
            candidates._save_action(
                ctx,
                seed_id,
                spec["kind"],
                "",
                table_id,
                record_id=record_id,
                state_key=spec["key"],
                note=None,
                attempts=0,
                last_error=None,
            )
    return len(dropped) + len(change["update"]) + len(change["create"])


def _top_work(ctx: Ctx) -> bool:
    return any(any(_top_changes(ctx, s, t).values()) for s, t in _top_tables(ctx))


def _sync_top(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    written = 0
    for seed_id, table_id in _top_tables(ctx):
        try:
            written += _apply_top(ctx, api, info, seed_id, table_id)
        except _FAILURES as exc:
            reason = f"{type(exc).__name__}: {exc}"[:300]
            errors.append({"seed_id": seed_id, "error": f"「▶ 地毯选款完成」没写成：{reason}"})
            _failed(ctx, TOP_META_KEY, table_id, f"{seed_id}：{reason}")
            continue
        _ok(ctx, TOP_META_KEY, table_id)
    return written


# ---------------------------------------------------------------- 地毯结果、地毯店的勾与货号


def _state_changes(ctx: Ctx, table_id: str | None = None) -> list[dict[str, Any]]:
    """地毯结论和写进「地毯结果」的不一样的行（给了 table_id 只看这一张）：[{asset_id, seed_id, record_id, table_id, want}]。
    没选中、人又勾上了还在犹豫期里的先不算：写「没选中」会把那个勾清掉，等到点定了再写。"""
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT r.asset_id, r.seed_id, r.record_id, r.state, t.table_id FROM rug_rows r"
            f" JOIN rug_tables t ON t.seed_id = r.seed_id {_MERGED}"
            " JOIN candidate_rows c ON c.asset_id = r.asset_id AND c.record_id = r.record_id"
            " WHERE r.attempts < ?" + (" AND t.table_id = ?" if table_id else ""),
            (_MAX, table_id) if table_id else (_MAX,),
        )
    ]
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    waiting = {(r["table_id"], r["record_id"]) for r in ctx.db.q("SELECT table_id, record_id FROM rug_tick_pending")}
    out = []
    for row in rows:
        want = _state(found.get(row["asset_id"]))
        if row["state"] == want or (want == candidates.STATE_REJECTED and (row["table_id"], row["record_id"]) in waiting):
            continue
        out.append({**row, "want": want})
    return out


def _write_states(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, rows: list[dict[str, Any]]) -> None:
    """一张表上的「地毯结果」写成 rows 里的 want；没选中的连地毯店的勾一起取消（「选中」和毛毯店的勾是毛毯的，不碰）。"""
    cleared = _cleared(ctx, table_id)
    updates = [
        (
            r["record_id"],
            {STATE_FIELD: r["want"], **cleared} if r["want"] == candidates.STATE_REJECTED else {STATE_FIELD: r["want"]},
        )
        for r in rows
    ]
    candidates._batch_update(api, info, table_id, updates)
    now = now_iso()
    with ctx.db.tx() as conn:
        for r in rows:
            conn.execute("UPDATE rug_rows SET state = ?, updated_at = ? WHERE asset_id = ?", (r["want"], now, r["asset_id"]))
            if r["want"] != candidates.STATE_APPROVED:
                conn.execute("DELETE FROM rug_codes WHERE asset_id = ?", (r["asset_id"],))


def _sync_states(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """地毯结论变了的行：写「地毯结果」（_write_states）。返回写了几行。"""
    by_table: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in _state_changes(ctx):
        by_table[row["table_id"]].append(row)
    written = 0
    for table_id, rows in by_table.items():
        try:
            _write_states(ctx, api, info, table_id, rows)
        except _FAILURES as exc:
            for r in rows:
                errors.append({"asset_id": r["asset_id"], "error": _row_failed(ctx, r["asset_id"], r["seed_id"], exc)})
            continue
        written += len(rows)
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return written


def _current_keys(
    ctx: Ctx, found: dict[str, dict[str, Any]], listings: dict[str, list[dict[str, Any]]] | None = None
) -> dict[str, set[str]]:
    """每张原图现在定了的地毯店：扩出地毯素材后看它的店铺记录（没取消的），之前看 rug_items 里勾着的。
    listings：调用方已经查好的地毯素材店铺记录（stores.by_asset）。"""
    rugs = {item["rug_asset_id"]: src for src, item in found.items() if item.get("rug_asset_id")}
    if listings is None:
        listings = stores.by_asset(ctx, list(rugs)) if rugs else {}
    out: dict[str, set[str]] = {}
    for src, item in found.items():
        rug_id = item.get("rug_asset_id")
        if rug_id:
            out[src] = {r["store_key"] for r in listings.get(rug_id) or []}
        else:
            out[src] = set(rug.picked_keys(item))
    return out


def _cell_changes(ctx: Ctx) -> dict[str, list[dict[str, Any]]]:
    """地毯选中的行里，地毯店的勾 / 「地毯货号」和该有的不一样的：{table_id: [{asset_id, record_id, cells, value}]}。
    没定店铺、也没写过的行不碰（可能是人刚勾的）。元数据和店铺记录都在循环外读一次（同 candidate_stores._changes）。"""
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT r.asset_id, r.record_id, t.table_id FROM rug_rows r"
            f" JOIN rug_tables t ON t.seed_id = r.seed_id {_MERGED}"
            " JOIN candidate_rows c ON c.asset_id = r.asset_id AND c.record_id = r.record_id"
            " JOIN rug_items i ON i.asset_id = r.asset_id WHERE i.decision = ?",
            (rug.DECISION_APPROVED,),
        )
    ]
    if not rows:
        return {}
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    rugs = [item["rug_asset_id"] for item in found.values() if item.get("rug_asset_id")]
    listings = stores.by_asset(ctx, rugs) if rugs else {}
    keys = _current_keys(ctx, found, listings)
    by_column = columns(ctx)
    have_by_table = _meta(ctx).get("columns") or {}
    tables: dict[str, tuple[list[str], bool]] = {}
    cache = {r["asset_id"]: dict(r) for r in ctx.db.q("SELECT * FROM rug_codes")}
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        table_id = row["table_id"]
        if table_id not in tables:
            have = have_by_table.get(table_id)
            tables[table_id] = (candidate_stores._present(by_column, have), CODE_FIELD in set(have or []))
        cols, code_column = tables[table_id]
        if not cols:
            continue
        mine = keys.get(row["asset_id"]) or set()
        old = cache.get(row["asset_id"]) or {}
        same = old.get("record_id") == row["record_id"]
        if not mine and not same:
            continue
        cells_: dict[str, Any] = {c: by_column[c].key in mine for c in cols}
        if code_column:
            rug_id = found[row["asset_id"]].get("rug_asset_id")
            cells_[CODE_FIELD] = stores.codes_text_of(ctx, listings.get(rug_id) or []) if rug_id and mine else ""
        value = dumps(cells_)
        if same and old.get("value") == value:
            continue
        out.setdefault(row["table_id"], []).append({**row, "cells": cells_, "value": value})
    return out


def _write_rows(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    items: list[dict[str, Any]],
    errors: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """把几行的格子（items 里的 record_id / cells）写进表：整批写不成就逐行写。返回写成了的。"""
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records"
    done: list[dict[str, Any]] = []
    for i in range(0, len(items), 500):
        chunk = items[i : i + 500]
        try:
            candidates._batch_update(api, info, table_id, [(c["record_id"], c["cells"]) for c in chunk])
            done += chunk
        except _FAILURES:
            for change in chunk:
                try:
                    api.call(
                        "PUT",
                        f"{path}/{change['record_id']}",
                        params={"user_id_type": "open_id"},
                        json={"fields": change["cells"]},
                    )
                    done.append(change)
                except _FAILURES as exc:
                    errors.append({"record_id": change["record_id"], "error": f"{type(exc).__name__}: {exc}"[:300]})
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return done


def _sync_cells(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """地毯选中的行：地毯店的勾和「地毯货号」写成店铺记录的样子（只写变了的，rug_codes 记着上次写的）。"""
    written = 0
    for table_id, items in _cell_changes(ctx).items():
        done = _write_rows(ctx, api, info, table_id, items, errors)
        now = now_iso()
        with ctx.db.tx() as conn:
            for change in done:
                conn.execute(
                    "INSERT INTO rug_codes(asset_id, record_id, value, updated_at) VALUES(?, ?, ?, ?)"
                    " ON CONFLICT(asset_id) DO UPDATE SET record_id = excluded.record_id, value = excluded.value,"
                    " updated_at = excluded.updated_at",
                    (change["asset_id"], change["record_id"], change["value"], now),
                )
        written += len(done)
    return written


# ---------------------------------------------------------------- 「地毯已选」/「毛毯已选」


def _mirror_changes(ctx: Ctx) -> dict[str, list[dict[str, Any]]]:
    """合过表的候选行上两个标签和该有的不一样的：{table_id: [{record_id, cells, value}]}（没写过、也都没有值的不写）。"""
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT c.asset_id, c.record_id, t.table_id FROM candidate_rows c"
            f" JOIN rug_tables t ON t.seed_id = c.seed_id {_MERGED} WHERE c.record_id IS NOT NULL"
        )
    ]
    if not rows:
        return {}
    cache = {(r["table_id"], r["record_id"]): r["value"] for r in ctx.db.q("SELECT * FROM category_mirrors")}
    ids = [r["asset_id"] for r in rows]
    rug_side, blanket_side = rug.rug_labels(ctx, ids), rug.blanket_labels(ctx, ids)
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        cells_ = {
            BLANKET_MIRROR_FIELD: rug.mirror_text(rug_side.get(row["asset_id"]) or []),
            MIRROR_FIELD: rug.mirror_text(blanket_side.get(row["asset_id"]) or []),
        }
        value = dumps(cells_)
        old = cache.get((row["table_id"], row["record_id"]))
        if old == value or (old is None and not any(cells_.values())):
            continue
        out.setdefault(row["table_id"], []).append({**row, "cells": cells_, "value": value})
    return out


def sync_mirrors(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """两个标签跟上两边已选的店（调用方持有选款表的同步租约；勾店处理完、扩图落店后由表格同步刷新）。返回写了几行。"""
    if not enabled(ctx):
        return 0
    written = 0
    for table_id, items in _mirror_changes(ctx).items():
        done = _write_rows(ctx, api, info, table_id, items, errors)
        now = now_iso()
        with ctx.db.tx() as conn:
            for change in done:
                conn.execute(
                    "INSERT INTO category_mirrors(table_id, record_id, value, updated_at) VALUES(?, ?, ?, ?)"
                    " ON CONFLICT(table_id, record_id) DO UPDATE SET value = excluded.value,"
                    " updated_at = excluded.updated_at",
                    (table_id, change["record_id"], change["value"], now),
                )
        written += len(done)
    return written


# ---------------------------------------------------------------- 同步入口


def has_work(ctx: Ctx) -> bool:
    """地毯这一层要加、要补列、要记行、表顶、地毯结果、店铺勾与货号、标签的（只查库）。"""
    if not enabled(ctx):
        return False
    return bool(
        _overlays_pending(ctx)
        or _columns_pending(ctx)
        or _rows_pending(ctx)
        or _top_work(ctx)
        or _state_changes(ctx)
        or _cell_changes(ctx)
        or _mirror_changes(ctx)
        or _keys_pending(ctx)
    )


def sync(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> dict[str, int]:
    """表格同步里做一遍地毯这一层（candidates._sync_locked 持有租约时调）：开关打开以后的新任务要地毯 → 候选表加地毯这一层
    → 后加的地毯店列 → 记行 → 「▶ 地毯选款完成」→ 地毯结果 → 店铺勾与货号 → 标签 → 旧的「地毯店铺键」公式（一次性的放最后，
    不耽误当天的）。返回各做了几处（没事做的不出现）。
    还没迁过来的旧地毯表一概不碰（merge_legacy）。"""
    if not enabled(ctx):
        return {}
    out: dict[str, int] = {}
    wanted = rug.auto_want(ctx)
    if wanted:
        out["wanted"] = len(wanted)
    for key, step in (
        ("overlays", _sync_overlays),
        ("columns", _sync_columns),
        ("linked", _link_rows),
        ("top", _sync_top),
        ("updated", _sync_states),
        ("store_cells", _sync_cells),
        ("mirrors", sync_mirrors),
        ("keys", _sync_keys),
    ):
        done = step(ctx, api, info, errors)
        if done:
            out[key] = done
    return out


def reset_attempts(ctx: Ctx) -> None:
    """table sync --retry：加地毯列、行、表顶、补列、标签的失败次数清零。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_rows SET attempts = 0 WHERE attempts > 0")
        conn.execute("UPDATE rug_tables SET attempts = 0 WHERE attempts > 0")
    for key in (TABLES_META_KEY, MIRROR_META_KEY, TOP_META_KEY):
        meta = _meta(ctx, key)
        if meta.get("attempts"):
            meta["attempts"] = {}
            meta.pop("error", None)
            _save_meta(ctx, meta, key)


# ---------------------------------------------------------------- 犹豫期（rug_tick_pending）


def _remember_pending(ctx: Ctx, table_id: str, pending: dict[str, dict[str, Any]]) -> list[str]:
    """勾了地毯店、还在撤销窗口里的行记下来（再勾一次不延后到点时间，换了店照新的记）。返回这些款。"""
    now = utcnow()
    due = iso(now + dt.timedelta(minutes=candidate_stores.grace_minutes(ctx)))
    with ctx.db.tx() as conn:
        for asset_id, item in pending.items():
            for record_id in item["records"]:
                conn.execute(
                    "INSERT INTO rug_tick_pending(table_id, record_id, asset_id, keys_json, ticked_by, first_seen_at,"
                    " due_at, attempts) VALUES(?, ?, ?, ?, ?, ?, ?, 0) ON CONFLICT(table_id, record_id) DO UPDATE SET"
                    " keys_json = excluded.keys_json, ticked_by = excluded.ticked_by",
                    (table_id, record_id, asset_id, dumps(sorted(item["keys"])), item["by"], iso(now), due),
                )
            trace.record(
                conn,
                asset_id,
                "tick",
                to="pending",
                actor=item["by"],
                source="table",
                payload={"stores": sorted(item["keys"]), "due_at": due},
            )
    return sorted(pending)


def has_pending(ctx: Ctx) -> bool:
    return bool(ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending"))


def pending_due(ctx: Ctx) -> bool:
    return bool(ctx.db.scalar("SELECT COUNT(*) FROM rug_tick_pending WHERE due_at <= ?", (now_iso(),)))


def forget_pending(ctx: Ctx, asset_ids: list[str], *, table_id: str) -> int:
    """这几款的地毯已经定了（犹豫期里点了「▶ 地毯选款完成」）：撤销窗口里的地毯勾删掉，到点不再处理；毛毯的犹豫期勾不动。"""
    ids = sorted(set(asset_ids))
    removed = 0
    with ctx.db.tx() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            cur = conn.execute(
                f"DELETE FROM rug_tick_pending WHERE table_id = ? AND asset_id IN ({','.join('?' * len(chunk))})",
                (table_id, *chunk),
            )
            removed += max(0, int(getattr(cur, "rowcount", 0) or 0))
    return removed


def _bump_pending(ctx: Ctx, items: list[dict[str, Any]], error: str) -> None:
    """回读失败：一会儿再试；试了好几次还不行就丢掉（巡检整张表读时还会认出来）。"""
    with ctx.db.tx() as conn:
        for r in items:
            if int(r.get("attempts") or 0) + 1 >= feishu_table.MAX_ATTEMPTS:
                conn.execute(
                    "DELETE FROM rug_tick_pending WHERE table_id = ? AND record_id = ?", (r["table_id"], r["record_id"])
                )
                continue
            conn.execute(
                "UPDATE rug_tick_pending SET attempts = attempts + 1, last_error = ?, due_at = ?"
                " WHERE table_id = ? AND record_id = ?",
                (error[:300], iso(utcnow() + dt.timedelta(minutes=1)), r["table_id"], r["record_id"]),
            )


def process_pending(ctx: Ctx) -> dict[str, Any]:
    """到点的地毯勾（candidate_stores.process_pending 里接着毛毯的做）：回读仍勾着地毯店的交扩图，取消了的丢掉。"""
    rows = [dict(r) for r in ctx.db.q("SELECT * FROM rug_tick_pending WHERE due_at <= ? ORDER BY due_at", (now_iso(),))]
    out: dict[str, Any] = {"due": len(rows), "selected": [], "withdrawn": [], "errors": []}
    info = feishu_table.base(ctx) or {}
    if not rows or not info:
        return out
    by_table: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_table[row["table_id"]].append(row)
    with feishu.Client(ctx) as api:
        for table_id, items in by_table.items():
            try:
                seen = candidate_stores._read_rows(api, info, table_id, [r["record_id"] for r in items])
            except _FAILURES as exc:
                out["errors"].append({"table_id": table_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
                _bump_pending(ctx, items, str(exc))
                continue
            part = settle_pending(ctx, api, info, table_id, items, seen)
            for key in ("selected", "withdrawn", "errors"):
                out[key] += part[key]
    return out


# ---------------------------------------------------------------- 勾地毯店


def _mirrored_ticks(ctx: Ctx) -> dict[str, set[str]]:
    """各行程序上次照店铺记录写成勾着的地毯店：{record_id: {店铺 key}}（回读到这些勾不算人新勾的）。"""
    by_column = columns(ctx)
    out: dict[str, set[str]] = {}
    for r in ctx.db.q("SELECT record_id, value FROM rug_codes"):
        values = loads(r["value"], {}) or {}
        out[r["record_id"]] = {by_column[c].key for c, v in values.items() if v is True and c in by_column}
    return out


def _new_keys(decision: str | None, keys: set[str], mirrored_: set[str] | None) -> set[str]:
    """这一行勾着的地毯店里算人勾的：判了没选中的行，程序以前照店铺记录写上去、还没来得及清的（rug_codes 记着）不算；
    还没定的行程序没写过，都算。"""
    return keys - (mirrored_ or set()) if decision == rug.DECISION_REJECTED else keys


def _queue(ctx: Ctx, source_id: str, keys: set[str], *, by: str, at: str | None = None, note: str | None = None) -> dict[str, Any]:
    return rug_canvas.queue(ctx, source_id, keys=sorted(keys), by=by, at=at, note=note)


def _handle(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    rows: list[dict[str, Any]],
    seen: dict[str, dict[str, Any]],
    *,
    by: str,
    missed: bool = False,
) -> dict[str, Any]:
    """回读到的候选行（rows：{asset_id, record_id}）按地毯结论处理。还没定的、没选中又勾上的（2026-12-29）勾了地毯店：开着
    犹豫期记下等到点（rug_tick_pending），missed（巡检补漏掉的事件）或没有犹豫期当场 queue；地毯选中的行：先认取消的勾
    （_unticks），再把新勾的店当场 queue。程序照店铺记录写在这一行的勾不算新勾；「选中」是毛毯的，不看。"""
    errors: list[dict[str, str]] = []
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    current = _current_keys(ctx, found)
    mirrored_ = _mirrored_ticks(ctx)
    waiting = {
        r["record_id"]
        for r in ctx.db.q("SELECT record_id FROM rug_tick_pending WHERE table_id = ?", (table_id,))
    }
    pending: dict[str, dict[str, Any]] = {}
    picked: dict[str, dict[str, Any]] = {}
    approved_rows: list[dict[str, Any]] = []
    cols = present(ctx, table_id)
    for row in rows:
        got = seen.get(row["record_id"])
        if not got:
            continue
        values = got.get("fields") or {}
        keys = _picks(ctx, table_id, values, cols=cols)
        decision = (found.get(row["asset_id"]) or {}).get("decision")
        who = got.get("by") or by
        if decision != rug.DECISION_APPROVED:
            keys = _new_keys(decision, keys, mirrored_.get(row["record_id"]))
            if keys and not (missed and row["record_id"] in waiting):
                item = pending.setdefault(row["asset_id"], {"keys": set(), "records": [], "by": who})
                item["keys"] |= keys
                item["records"].append(row["record_id"])
                if missed and got.get("at"):
                    item["at"] = candidate_stores._earliest(item.get("at"), got["at"])
        else:
            approved_rows.append(row)
            new = keys - current.get(row["asset_id"], set()) - mirrored_.get(row["record_id"], set())
            if new:
                item = picked.setdefault(row["asset_id"], {"keys": set(), "by": who})
                item["keys"] |= new
                if missed and got.get("at"):
                    item["at"] = got["at"]
    gone = _unticks(ctx, api, info, table_id, approved_rows, seen, found=found, errors=errors, keep=set(picked))
    out: dict[str, Any] = {}
    for source_id, item in picked.items():
        try:
            _queue(ctx, source_id, item["keys"], by=item["by"], at=item.get("at"), note=TICK_NOTE)
            out.setdefault("added", []).append(source_id)
        except StageError as exc:
            errors.append({"asset_id": source_id, "error": str(exc)[:300]})
    if pending:
        if not missed and candidate_stores.grace_minutes(ctx) > 0:
            out["pending"] = _remember_pending(ctx, table_id, pending)
            task = candidate_stores.kick_ticks(ctx)
            if task:
                out["ticks_task"] = task["task_id"]
        else:
            for source_id, item in pending.items():
                try:
                    _queue(ctx, source_id, item["keys"], by=item["by"], at=item.get("at"), note=TICK_NOTE)
                    out.setdefault("selected", []).append(source_id)
                except StageError as exc:
                    errors.append({"asset_id": source_id, "error": str(exc)[:300]})
    if gone["removed"] or gone["reticked"] or gone["healed"]:
        out["unticked"] = gone
    if errors:
        out["errors"] = errors
    if not out:
        return {"ignored": "地毯店没有新勾或取消的勾"}
    # 地毯结果、店铺勾和货号、标签交给表格同步写
    feishu_table.kick(ctx)
    return out


def apply_ticks(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, rows: list[dict[str, Any]], *, by: str
) -> dict[str, Any]:
    """记录变更事件里改了的候选行：回读，按地毯结论处理（_handle）。"""
    seen = candidate_stores._read_rows(api, info, table_id, [r["record_id"] for r in rows])
    return _handle(ctx, api, info, table_id, rows, seen, by=by)


def _drop_picked(ctx: Ctx, source_id: str, key: str, *, by: str) -> list[str]:
    """还没扩出地毯素材的：这家地毯店从勾着的店里去掉（rug_items.stores_json）。返回去掉了的店铺 key。"""
    with ctx.db.tx() as conn:
        row = conn.execute("SELECT stores_json FROM rug_items WHERE asset_id = ?", (source_id,)).fetchone()
        keys = rug.picked_keys(dict(row) if row else None)
        if key not in keys:
            return []
        conn.execute(
            "UPDATE rug_items SET stores_json = ?, updated_at = ? WHERE asset_id = ?",
            (dumps([k for k in keys if k != key]), now_iso(), source_id),
        )
        trace.record(
            conn,
            source_id,
            TRACE_STAGE,
            frm="picked",
            to=stores.STATE_CANCELLED,
            store=key,
            actor=by,
            source="table",
            reason="候选表里取消了地毯店的勾",
        )
    return [key]


def _unticks(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    rows: list[dict[str, Any]],
    seen: dict[str, dict[str, Any]],
    *,
    found: dict[str, dict[str, Any]],
    errors: list[dict[str, str]],
    keep: set[str],
) -> dict[str, Any]:
    """地毯选中的行上人取消了地毯店的勾（程序上次写的是勾着、最后修改人是人）：还没扩出地毯素材的从勾着的店里去掉；
    已经有的对地毯素材照毛毯规则去店（candidate_stores.release_store：还没开始建箱的去掉，建箱 / 上了的勾写回去、写备注）。
    去掉以后一家地毯店都不剩的改成地毯没选中（rug_canvas.cancel）；keep 里的这一次还勾了新店（换店）不撤。
    最后是程序写的（by 为空）不当成人取消：删掉写过的记录，下次同步把勾写回去。
    返回 {removed: {原图: [店]}, reticked: [原图], withdrawn: [原图], healed: [原图]}。"""
    by_column = columns(ctx)
    cached = {
        r["record_id"]: {"asset_id": r["asset_id"], "cells": loads(r["value"], {}) or {}}
        for r in ctx.db.q("SELECT asset_id, record_id, value FROM rug_codes")
    }
    rug_ids = {src: item["rug_asset_id"] for src, item in found.items() if item.get("rug_asset_id")}
    groups = stores.by_asset(ctx, sorted(rug_ids.values())) if rug_ids else {}
    out: dict[str, Any] = {"removed": {}, "reticked": [], "withdrawn": [], "healed": []}
    notes: dict[str, str] = {}
    by_asset: dict[str, str] = {}
    unticked: dict[str, set[str]] = {}
    heal: set[str] = set()
    store_cols = present(ctx, table_id)
    for row in rows:
        got = seen.get(row["record_id"])
        mine = cached.get(row["record_id"])
        if not got or not mine:
            continue
        values = got.get("fields") or {}
        ticked = _picks(ctx, table_id, values, cols=store_cols)
        source_id = row["asset_id"]
        rug_id = rug_ids.get(source_id)
        for column, value in mine["cells"].items():
            store_ = by_column.get(column)
            if store_ is None or value is not True or store_.key in ticked:
                continue
            if not got.get("by"):
                heal.add(row["record_id"])
                continue
            if rug_id:
                listing = next((r for r in groups.get(rug_id) or [] if r["store_key"] == store_.key), None)
                if listing is None:
                    continue
                removed = candidate_stores.release_store(ctx, rug_id, listing, by=got["by"])
                if removed is None:
                    with ctx.db.tx() as conn:
                        conn.execute("DELETE FROM rug_codes WHERE record_id = ?", (row["record_id"],))
                        trace.record(
                            conn,
                            rug_id,
                            "tick",
                            to="reticked",
                            store=store_.key,
                            code=listing.get("code"),
                            actor=got["by"],
                            source="table",
                            reason="这家店已经建进妙手 / 上架了，取消不了，勾写回去",
                        )
                    out["reticked"].append(source_id)
                    notes[row["record_id"]] = candidate_stores._append_note(
                        {NOTE_FIELD: notes.get(row["record_id"], values.get(NOTE_FIELD))},
                        candidate_stores.RETICK_NOTE.format(label=f"{store_.label}地毯"),
                    )
                    continue
            else:
                removed = _drop_picked(ctx, source_id, store_.key, by=got["by"])
            if removed:
                out["removed"].setdefault(source_id, []).extend(removed)
                by_asset[source_id] = got["by"]
                unticked.setdefault(row["record_id"], set()).add(column)
    if notes:
        candidate_stores._write_notes(ctx, api, info, table_id, notes, errors)
    if heal or unticked:
        now = now_iso()
        with ctx.db.tx() as conn:
            for record_id in sorted(heal):
                conn.execute("DELETE FROM rug_codes WHERE record_id = ?", (record_id,))
            for record_id, cols in unticked.items():
                if record_id in heal:
                    continue
                # 人取消的勾记成这一行上次写的值：紧接着又勾上算人新勾的
                values = {**cached[record_id]["cells"], **dict.fromkeys(cols, False)}
                conn.execute(
                    "UPDATE rug_codes SET value = ?, updated_at = ? WHERE record_id = ?", (dumps(values), now, record_id)
                )
        out["healed"] = sorted({cached[r]["asset_id"] for r in heal})
    if out["removed"]:
        left = _current_keys(ctx, rug.items(ctx, list(out["removed"])))
        for source_id in sorted(out["removed"]):
            if left.get(source_id) or source_id in keep:
                continue
            try:
                rug_canvas.cancel(ctx, source_id, by=by_asset[source_id], reason=WITHDRAW_NOTE)
            except StageError as exc:
                errors.append({"asset_id": source_id, "error": str(exc)[:300]})
                continue
            out["withdrawn"].append(source_id)
    return out


def settle_pending(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    items: list[dict[str, Any]],
    seen: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """犹豫期到点的地毯勾（process_pending 回读好了交过来）：仍勾着地毯店的 queue（keys 是这时勾着的地毯店，at 是第一次看到勾的
    时刻，确认人是勾的人），取消了的丢掉（记一条轨迹）。这些犹豫期记录都删掉。犹豫期里地毯关掉了（rug.enabled）的都丢掉。"""
    out: dict[str, Any] = {"selected": [], "withdrawn": [], "errors": []}
    found = rug.items(ctx, [r["asset_id"] for r in items])
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in items:
        groups[r["asset_id"]].append(r)
    on = enabled(ctx)
    cols = present(ctx, table_id)
    mirrored_ = _mirrored_ticks(ctx)
    for source_id, group in groups.items():
        if not on:
            out["withdrawn"].append(source_id)
            continue
        keys: set[str] = set()
        decision = (found.get(source_id) or {}).get("decision")
        for r in group:
            ticked = _picks(ctx, table_id, (seen.get(r["record_id"]) or {}).get("fields") or {}, cols=cols)
            keys |= _new_keys(decision, ticked, mirrored_.get(r["record_id"]))
        if keys:
            at = candidate_stores._earliest(*(r["first_seen_at"] for r in group))
            who = next((r["ticked_by"] for r in group if r.get("ticked_by")), None) or CONTROL_BY
            try:
                _queue(ctx, source_id, keys, by=who, at=at, note=TICK_NOTE)
            except StageError as exc:
                out["errors"].append({"asset_id": source_id, "error": str(exc)[:300]})
                continue
            out["selected"].append(source_id)
        else:
            out["withdrawn"].append(source_id)
    with ctx.db.tx() as conn:
        for r in items:
            conn.execute(
                "DELETE FROM rug_tick_pending WHERE table_id = ? AND record_id = ?", (r["table_id"], r["record_id"])
            )
        for source_id in out["withdrawn"]:
            trace.record(conn, source_id, "tick", to="withdrawn", source="table", reason="撤销窗口里取消了地毯店的勾")
    if out["selected"]:
        feishu_table.kick(ctx)
    return out


def poll_table(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    seed_id: str,
    table_id: str,
    records: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """巡检兜底（candidate_stores.poll 整张读了这张候选表后调，records 就是读回来的）：漏掉的地毯勾、取消的勾照样处理
    （还在犹豫期里的不提前定）。没事做为 None。"""
    if not enabled(ctx):
        return None
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT asset_id, record_id FROM rug_rows WHERE seed_id = ? AND record_id IS NOT NULL", (seed_id,)
        )
        if r["record_id"] in records
    ]
    rows += _adopt_rows(ctx, table_id, records)
    if not rows:
        return None
    part = _handle(ctx, api, info, table_id, rows, records, by=CONTROL_BY, missed=True)
    return None if "ignored" in part else part


# ---------------------------------------------------------------- 选款完成


def _reject(ctx: Ctx, source_id: str, seed_id: str, *, by: str, reason: str | None) -> None:
    """进表满 FRESH_MINUTES 分钟没勾地毯店的：地毯没选中（只改 rug_items，毛毯结论不动）。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        if not conn.execute("SELECT 1 FROM rug_items WHERE asset_id = ?", (source_id,)).fetchone():
            conn.execute(
                "INSERT INTO rug_items(asset_id, seed_id, created_at, updated_at) VALUES(?, ?, ?, ?)",
                (source_id, seed_id, now, now),
            )
        changed = conn.execute(
            "UPDATE rug_items SET decision = ?, decided_by = ?, decided_at = ?, note = ?, reason = ?, updated_at = ?"
            " WHERE asset_id = ? AND decision IS NULL",
            (rug.DECISION_REJECTED, by, now, ACCEPT_NOTE, reason, now, source_id),
        ).rowcount
        if changed:
            trace.record(
                conn, source_id, TRACE_STAGE, frm=None, to=rug.DECISION_REJECTED, actor=by, source="table", reason=ACCEPT_NOTE
            )


def _reason_text(cell: Any) -> str | None:
    return "、".join(reasons.normalize(cell)) or None


def accept(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], seed_id: str, *, by: str, source: str | None = None
) -> dict[str, Any]:
    """「▶ 地毯选款完成」：回读这张候选表的地毯店的勾，还没定的、没选中又勾上的勾了地毯店的 queue（犹豫期里的也这时定，
    撤销窗口里的记录删掉），还没定、进表满 FRESH_MINUTES 分钟没勾地毯店的记成地毯没选中（「没选原因」存 rug_items.reason），刚进表的留到下次；地毯选中
    的行新勾的店当场加上。只改地毯结论（rug_items），记 rug_tables.accepted_at。"""
    table = table_of(ctx, seed_id) or {}
    blanket = candidates.table_info(ctx, seed_id) or {}
    if not table.get("table_id") or table["table_id"] != blanket.get("table_id"):
        raise StageError(f"{seed_id} 的候选表还没有地毯列")
    table_id = table["table_id"]
    _adopt_rows(ctx, table_id)
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT asset_id, record_id, synced_at FROM rug_rows WHERE seed_id = ? AND record_id IS NOT NULL"
            " ORDER BY asset_id",
            (seed_id,),
        )
    ]
    seen = candidate_stores._read_rows(api, info, table_id, [r["record_id"] for r in rows]) if rows else {}
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    current = _current_keys(ctx, found)
    fresh_after = iso(utcnow() - dt.timedelta(minutes=candidates.FRESH_MINUTES))
    out: dict[str, Any] = {
        "seed_id": seed_id,
        "approved": [],
        "rejected": [],
        "fresh": [],
        "added": [],
        "already_decided": [],
        "not_in_table": [],
        "errors": [],
    }
    cols = present(ctx, table_id)
    mirrored_ = _mirrored_ticks(ctx)
    for row in rows:
        got = seen.get(row["record_id"])
        source_id = row["asset_id"]
        if got is None:
            out["not_in_table"].append(source_id)
            continue
        values = got.get("fields") or {}
        keys = _picks(ctx, table_id, values, cols=cols)
        item = found.get(source_id) or {}
        decision = item.get("decision")
        try:
            picked = _new_keys(decision, keys, mirrored_.get(row["record_id"]))
            if decision != rug.DECISION_APPROVED and picked:
                _queue(ctx, source_id, picked, by=by, note=ACCEPT_NOTE)
                out["approved"].append(source_id)
                continue
            if decision is None:
                if (row["synced_at"] or "") <= fresh_after:
                    _reject(ctx, source_id, seed_id, by=by, reason=_reason_text(values.get(candidates.REASON_FIELD)))
                    out["rejected"].append(source_id)
                else:
                    out["fresh"].append(source_id)
                continue
            if decision == rug.DECISION_APPROVED:
                new = keys - current.get(source_id, set())
                if new:
                    _queue(ctx, source_id, new, by=by, note=ACCEPT_NOTE)
                    out["added"].append(source_id)
                continue
        except StageError as exc:
            out["errors"].append({"asset_id": source_id, "error": str(exc)[:300]})
            continue
        out["already_decided"].append(source_id)
        # 之前判了没选中的：选完以后才补填的「没选原因」这次读到
        text = _reason_text(values.get(candidates.REASON_FIELD))
        if decision == rug.DECISION_REJECTED and text and text != item.get("reason"):
            with ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE rug_items SET reason = ?, updated_at = ? WHERE asset_id = ?", (text, now_iso(), source_id)
                )
    forget_pending(ctx, out["approved"] + out["rejected"], table_id=table_id)
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_tables SET accepted_at = ?, updated_at = ? WHERE seed_id = ?", (now, now, seed_id))
        log_event(
            conn,
            seed_id,
            "rug_selection_accepted",
            {
                "by": by,
                "source": source,
                "approved": len(out["approved"]),
                "rejected": len(out["rejected"]),
                "fresh": len(out["fresh"]),
                "added": len(out["added"]),
            },
        )
    feishu_table.kick(ctx)
    return {**out, "table_url": table_link(ctx, seed_id)}


def _local_time(ctx: Ctx) -> str:
    tz = ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))
    return f"{utcnow().astimezone(tz):%m-%d %H:%M}"


def _result_note(ctx: Ctx, result: dict[str, Any]) -> str:
    parts = [f"地毯选中 {len(result['approved'])}", f"没选 {len(result['rejected'])}"]
    if result["fresh"]:
        parts.append(f"留到下次 {len(result['fresh'])}")
    if result["added"]:
        parts.append(f"加店 {len(result['added'])}")
    return f"上次地毯选款完成 {_local_time(ctx)}：" + " · ".join(parts)


def _write_action(ctx: Ctx, api: feishu.Client, info: dict[str, Any], action: dict[str, Any], note: str) -> None:
    """「▶ 地毯选款完成」这一行取消勾（这一行上全部勾选框）、备注写成 note（库里也记下）。"""
    table_id = action["table_id"]
    api.call(
        "PUT",
        f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records/{action['record_id']}",
        params={"user_id_type": "open_id"},
        json={"fields": {**{name: False for name in _action_columns(ctx, table_id)}, NOTE_FIELD: note}},
    )
    candidates._save_action(ctx, action["seed_id"], action["kind"], "", table_id, note=note)


def trigger(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], action: dict[str, Any], *, by: str, source: str
) -> dict[str, Any]:
    """「▶ 地毯选款完成」勾上了：当场做完（accept），取消勾、结果写进备注。"""
    seed_id = action["seed_id"]
    try:
        result = accept(ctx, api, info, seed_id, by=by, source=source)
    except (StageError, *_FAILURES) as exc:
        with contextlib.suppress(*_FAILURES):
            _write_action(ctx, api, info, action, f"地毯选款完成没成功（{_local_time(ctx)}）：{exc}"[:200])
        return {"refused": str(exc)[:300], "seed_id": seed_id, "kind": KIND_ACCEPT}
    _write_action(ctx, api, info, action, _result_note(ctx, result))
    candidates._save_action(ctx, seed_id, KIND_ACCEPT, "", action["table_id"], triggered_at=now_iso(), triggered_by=by)
    return {
        "accepted": seed_id,
        "by": by,
        "kind": KIND_ACCEPT,
        "approved": result["approved"],
        "rejected": result["rejected"],
        "fresh": result["fresh"],
        "added": result["added"],
    }


def control_event(
    ctx: Ctx, *, info: dict[str, Any], table_id: str, record_ids: list[str], by: str, program: Any
) -> dict[str, Any]:
    """候选表的记录变更事件里地毯那一份（candidates.control_event 处理完毛毯那一份后交过来）：候选行的地毯店的勾交给
    apply_ticks，「▶ 地毯选款完成」勾着就当场做；program() 认出是应用机器人自己写的整批不处理。表格同步还没登记的新行当场
    登记，「地毯结果」也当场写上（「地毯待选」「地毯已选中」按它筛，等下一轮同步要几十分钟）。"""
    if not enabled(ctx):
        return {"ignored": "地毯关着（rug.enabled）：地毯店的勾先不处理"}
    ids = sorted({r for r in record_ids if r})
    if not ids:
        return {"ignored": "没有记录"}
    marks = ",".join("?" * len(ids))
    rows = [
        dict(r)
        for r in ctx.db.q(
            f"SELECT r.asset_id, r.record_id FROM rug_rows r JOIN rug_tables t ON t.seed_id = r.seed_id {_MERGED}"
            f" WHERE t.table_id = ? AND r.record_id IN ({marks})",
            (table_id, *ids),
        )
    ]
    actions = (
        [
            dict(r)
            for r in ctx.db.q(
                f"SELECT * FROM candidate_actions WHERE table_id = ? AND kind = ? AND record_id IN ({marks})",
                (table_id, KIND_ACCEPT, *ids),
            )
        ]
        if candidates.control_enabled(ctx)
        else []
    )
    unlinked = {r["record_id"] for r in _rows_pending(ctx, table_id)} & set(ids)
    if not rows and not unlinked and not actions:
        return {"ignored": "改的不是候选行，也不是「▶ 地毯选款完成」"}
    bot = program()
    if bot:
        return bot
    out: dict[str, Any] = {}
    with feishu.Client(ctx) as api:
        adopted = _adopt_rows(ctx, table_id, unlinked) if unlinked else []
        rows += adopted
        if rows:
            ticks = apply_ticks(ctx, api, info, table_id, rows, by=by)
            if "ignored" not in ticks:
                out["stores"] = ticks
        if adopted:
            ours = {r["asset_id"] for r in adopted}
            changes = [r for r in _state_changes(ctx, table_id) if r["asset_id"] in ours]
            try:
                if changes:
                    _write_states(ctx, api, info, table_id, changes)
            except _FAILURES as exc:
                # 没写上不挡勾店：下一轮表格同步照样写（_sync_states）
                out["errors"] = [f"「地毯结果」没写上：{type(exc).__name__}: {exc}"[:300]]
        if actions:
            seen = candidate_stores._read_rows(api, info, table_id, [a["record_id"] for a in actions])
            for action in actions:
                got = seen.get(action["record_id"])
                if got and _row_checked(ctx, table_id, got.get("fields") or {}):
                    out["accept"] = trigger(ctx, api, info, action, by=got.get("by") or by, source="event")
    return out or {"ignored": "地毯店没有新勾或取消的勾，「▶ 地毯选款完成」也没勾"}


def controls(ctx: Ctx) -> list[dict[str, Any]]:
    """巡检要回读的「▶ 地毯选款完成」行（合过表的）。"""
    if not (enabled(ctx) and candidates.control_enabled(ctx)):
        return []
    return [
        dict(r)
        for r in ctx.db.q(
            f"SELECT a.* FROM candidate_actions a JOIN rug_tables t ON t.seed_id = a.seed_id AND t.table_id = a.table_id {_MERGED}"
            " WHERE a.kind = ? AND a.record_id IS NOT NULL ORDER BY a.seed_id",
            (KIND_ACCEPT,),
        )
    ]


def poll_controls(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """巡检兜底（candidates.poll_controls 里调）：回读「▶ 地毯选款完成」，勾着的（事件漏掉的）照样做。"""
    out: dict[str, Any] = {"checked": 0, "accepted": [], "refused": [], "errors": []}
    by_table: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_table[row["table_id"]].append(row)
    for table_id, items in by_table.items():
        try:
            seen = candidate_stores._read_rows(api, info, table_id, [r["record_id"] for r in items])
        except _FAILURES as exc:
            out["errors"].append({"table_id": table_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        out["checked"] += len(items)
        for row in items:
            got = seen.get(row["record_id"])
            if not got or not _row_checked(ctx, table_id, got.get("fields") or {}):
                continue
            result = trigger(ctx, api, info, row, by=got.get("by") or CONTROL_BY, source="poll")
            if result.get("accepted"):
                out["accepted"].append(result["accepted"])
            if result.get("refused"):
                out["refused"].append(result["refused"])
    return out


# ---------------------------------------------------------------- 迁移 12-19 起单独建的地毯表


def _backup_dir(ctx: Ctx) -> Path:
    return Path(ctx.home) / "backups" / f"rug-merge-{utcnow():%Y%m%d-%H%M%S}"


def _merge_plan(ctx: Ctx, api: feishu.Client, info: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """只读：旧地毯表现在的记录（备份用）、上面地毯店的勾按款对到候选表同一行 {候选表行: {列: True}}、犹豫期里的勾（改到
    候选表那一行）、勾了地毯店却没进犹豫期也还没定的（漏掉的事件，missed：迁过去时补一条已到点的犹豫期，勾的人和时刻照旧表
    那一行）、只勾了「选中」的行数（地毯不看「选中」，不搬）、候选表上找不到同一款的。旧表已经删掉了 gone 为真。"""
    seed_id, legacy, table_id = item["seed_id"], item["table_id"], item["candidate_table_id"]
    gone = legacy not in set(books._tables(api, table_registry.app_for(info, legacy)).values())
    records = {} if gone else cells.read_table(api, info, legacy)
    blanket = {
        r["asset_id"]: r["record_id"]
        for r in ctx.db.q(
            "SELECT asset_id, record_id FROM candidate_rows WHERE seed_id = ? AND record_id IS NOT NULL", (seed_id,)
        )
    }
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT asset_id, record_id FROM rug_rows WHERE seed_id = ? AND record_id IS NOT NULL", (seed_id,)
        )
    ]
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    by_column = columns(ctx)
    ticks: dict[str, dict[str, bool]] = {}
    unmapped: set[str] = set()
    undecided: dict[str, dict[str, Any]] = {}
    check_only = 0
    for row in rows:
        got = records.get(row["record_id"]) or {}
        values = got.get("fields") or {}
        ticked = [c for c in by_column if _ticked(values.get(c))]
        if not ticked:
            check_only += bool(_ticked(values.get(CHECK_FIELD)))
            continue
        target = blanket.get(row["asset_id"])
        if not target:
            unmapped.add(row["asset_id"])
            continue
        ticks[target] = dict.fromkeys(ticked, True)
        if (found.get(row["asset_id"]) or {}).get("decision") is None:
            undecided[row["asset_id"]] = {
                "record_id": target,
                "keys": sorted(by_column[c].key for c in ticked),
                "by": got.get("by"),
                "at": got.get("at"),
            }
    pending = []
    for r in ctx.db.q("SELECT * FROM store_tick_pending WHERE table_id = ?", (legacy,)):
        target = blanket.get(r["asset_id"])
        if target:
            pending.append({**dict(r), "table_id": table_id, "record_id": target})
        else:
            unmapped.add(r["asset_id"])
    now = now_iso()
    waiting = {p["asset_id"] for p in pending}
    missed = [
        {
            "table_id": table_id,
            "record_id": m["record_id"],
            "asset_id": asset_id,
            "keys_json": dumps(m["keys"]),
            "ticked_by": m["by"],
            "first_seen_at": m["at"] or now,
            "due_at": now,
        }
        for asset_id, m in undecided.items()
        if asset_id not in waiting
    ]
    return {
        "gone": gone,
        "records": records,
        "ticks": ticks,
        "pending": pending,
        "missed": missed,
        "check_only": check_only,
        "unmapped": sorted(unmapped),
    }


def _merge_one(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], item: dict[str, Any], plan: dict[str, Any], backup: Path
) -> None:
    """迁一个任务：备份旧表 → 候选表加地毯这一层 → 勾写到候选表同一行 → 删旧表 → 库里改指向候选表。删旧表之前失败的，
    库里还指着旧表，重跑从头再来（前几步都能重复做）。"""
    seed_id, legacy, table_id = item["seed_id"], item["table_id"], item["candidate_table_id"]
    if not plan["gone"]:
        backup.mkdir(parents=True, exist_ok=True)
        (backup / f"{seed_id}-{legacy}.json").write_text(
            json.dumps({"seed_id": seed_id, "table_id": legacy, "records": plan["records"]}, ensure_ascii=False),
            encoding="utf-8",
        )
    _overlay_table(ctx, api, info, table_id)
    if plan["ticks"]:
        candidates._batch_update(api, info, table_id, list(plan["ticks"].items()))
    if not plan["gone"]:
        api.call("DELETE", f"/bitable/v1/apps/{table_registry.app_for(info, legacy)}/tables/{legacy}")
    table = candidates.table_info(ctx, seed_id) or {}
    with ctx.db.tx() as conn:
        for p in (*plan["pending"], *plan["missed"]):
            conn.execute(
                "INSERT INTO rug_tick_pending(table_id, record_id, asset_id, keys_json, ticked_by, first_seen_at, due_at,"
                " attempts) VALUES(?, ?, ?, ?, ?, ?, ?, 0) ON CONFLICT(table_id, record_id) DO NOTHING",
                (p["table_id"], p["record_id"], p["asset_id"], p["keys_json"], p["ticked_by"], p["first_seen_at"], p["due_at"]),
            )
        conn.execute("DELETE FROM store_tick_pending WHERE table_id = ?", (legacy,))
        conn.execute(
            "DELETE FROM rug_codes WHERE asset_id IN (SELECT asset_id FROM rug_rows WHERE seed_id = ?)", (seed_id,)
        )
        conn.execute("DELETE FROM category_mirrors WHERE table_id = ?", (legacy,))
        conn.execute(
            f"DELETE FROM candidate_actions WHERE seed_id = ? AND kind IN ({','.join('?' for _ in KINDS)})",
            (seed_id, *KINDS),
        )
        _point_at(conn, seed_id, table_id, table.get("url"))
        log_event(
            conn,
            seed_id,
            "rug_table_merged",
            {
                "from": legacy,
                "to": table_id,
                "ticks": len(plan["ticks"]),
                "pending": len(plan["pending"]),
                "missed": len(plan["missed"]),
            },
        )
    books.unregister(ctx, legacy)
    for key in (TABLES_META_KEY, TOP_META_KEY):
        meta = _meta(ctx, key)
        for part in ("columns", "views", "attempts"):
            (meta.get(part) or {}).pop(legacy, None)
        _save_meta(ctx, meta, key)


def merge_legacy(
    ctx: Ctx, *, apply: bool = False, seeds: list[str] | None = None, backup: Path | None = None
) -> dict[str, Any]:
    """把 12-19 起单独建的「… 地毯候选」迁到候选表上（`podctl table rug-merge`）。apply 为假只读旧表、报要做什么；为真时逐个
    任务迁（_merge_one），一个任务失败只记下来、它的旧表不删，重跑接着做。不拿表格同步的租约（一张表一两分钟，几十张要一两个
    小时）：表格同步只碰合过表的任务，这一个任务切过去之前不会动它。旧表整张记录备份在 backup（缺省数据目录下
    backups/rug-merge-时间/）。"""
    info = feishu_table.base(ctx) or {}
    if not info:
        raise StageError("还没有选款表")
    folder = backup or _backup_dir(ctx)
    out: dict[str, Any] = {
        "apply": apply,
        "tasks": 0,
        "ticks": 0,
        "pending": 0,
        "missed": 0,
        "check_only": 0,
        "unmapped": 0,
        "tables_to_delete": 0,
        "merged": [],
        "deleted": 0,
        "failed": [],
        "skipped": [],
    }
    with feishu.Client(ctx) as api:
        for item in legacy_tables(ctx):
            seed_id = item["seed_id"]
            if seeds and seed_id not in seeds:
                continue
            if not item["candidate_table_id"]:
                out["skipped"].append({"seed_id": seed_id, "reason": "这个任务没有候选表"})
                continue
            try:
                plan = _merge_plan(ctx, api, info, item)
            except _FAILURES as exc:
                out["failed"].append({"seed_id": seed_id, "error": f"读旧地毯表：{type(exc).__name__}: {exc}"[:300]})
                continue
            out["tasks"] += 1
            out["ticks"] += len(plan["ticks"])
            out["pending"] += len(plan["pending"])
            out["missed"] += len(plan["missed"])
            out["check_only"] += plan["check_only"]
            out["unmapped"] += len(plan["unmapped"])
            out["tables_to_delete"] += 0 if plan["gone"] else 1
            if not apply:
                continue
            try:
                _merge_one(ctx, api, info, item, plan, folder)
            except (*_FAILURES, StageError) as exc:
                out["failed"].append({"seed_id": seed_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            out["merged"].append(seed_id)
            out["deleted"] += 0 if plan["gone"] else 1
    if apply:
        out["backup"] = str(folder)
        if out["merged"]:
            candidate_stores.kick_ticks(ctx)
            feishu_table.kick(ctx)
    return out


# ---------------------------------------------------------------- 任务视图与状态


def seed_counts(ctx: Ctx) -> dict[str, dict[str, Any]]:
    """要地毯的任务：{seed_id: {table（候选表加好地毯列没有）, legacy（还在等迁移的旧地毯表）, error（还没加成时上次的原因）,
    pending（地毯待选）, approved / rejected（地毯结论）, canvas_active（在扩图）, ticks（犹豫期里的地毯勾，按图计）}}。"""
    out: dict[str, dict[str, Any]] = {}
    for r in ctx.db.q(
        "SELECT t.seed_id, t.table_id, t.last_error, b.table_id AS candidate_table_id FROM rug_tables t"
        " LEFT JOIN candidate_tables b ON b.seed_id = t.seed_id"
    ):
        merged = bool(r["table_id"]) and r["table_id"] == r["candidate_table_id"]
        out[r["seed_id"]] = {
            "table": merged,
            "legacy": bool(r["table_id"]) and not merged,
            "error": None if r["table_id"] else r["last_error"],
            "pending": 0,
            "approved": 0,
            "rejected": 0,
            "canvas_active": 0,
            "ticks": 0,
        }
    if not out:
        return out
    for r in ctx.db.q(
        "SELECT r.seed_id, COUNT(*) FROM rug_rows r LEFT JOIN rug_items i ON i.asset_id = r.asset_id"
        " WHERE r.record_id IS NOT NULL AND i.decision IS NULL GROUP BY r.seed_id"
    ):
        if r[0] in out:
            out[r[0]]["pending"] = int(r[1])
    for r in ctx.db.q("SELECT seed_id, decision, COUNT(*) FROM rug_items GROUP BY seed_id, decision"):
        if r[0] in out and r[1] in (rug.DECISION_APPROVED, rug.DECISION_REJECTED):
            out[r[0]]["approved" if r[1] == rug.DECISION_APPROVED else "rejected"] = int(r[2])
    for r in ctx.db.q(
        f"SELECT seed_id, COUNT(*) FROM rug_items WHERE canvas_state IN ({','.join('?' for _ in rug.CANVAS_ACTIVE)})"
        " GROUP BY seed_id",
        rug.CANVAS_ACTIVE,
    ):
        if r[0] in out:
            out[r[0]]["canvas_active"] = int(r[1])
    ticks: dict[str, set[str]] = defaultdict(set)
    for r in ctx.db.q(
        "SELECT t.seed_id, p.asset_id FROM rug_tick_pending p JOIN rug_tables t ON t.table_id = p.table_id"
    ):
        ticks[r["seed_id"]].add(r["asset_id"])
    legacy = {t["table_id"]: t["seed_id"] for t in legacy_tables(ctx)}
    if legacy:
        for r in ctx.db.q("SELECT table_id, asset_id FROM store_tick_pending"):
            if r["table_id"] in legacy:
                ticks[legacy[r["table_id"]]].add(r["asset_id"])
    for seed_id, assets in ticks.items():
        if seed_id in out:
            out[seed_id]["ticks"] = len(assets)
    return out


def status(ctx: Ctx) -> dict[str, Any]:
    """给 table status：开没开，各个要地毯的任务（候选表、地毯链接、加地毯列失败的原因、合没合表），还有几件事没跟上。"""
    meta = _meta(ctx)
    counts = seed_counts(ctx)
    return {
        "enabled": enabled(ctx),
        "columns": list(columns(ctx)),
        "tables": [
            {
                "seed_id": r["seed_id"],
                "table_id": r["table_id"],
                "merged": counts.get(r["seed_id"], {}).get("table", False),
                "link": table_link(ctx, r["seed_id"]),
                "accepted_at": r["accepted_at"],
                "wanted_by": r["wanted_by"],
                **({"error": r["last_error"]} if r["last_error"] else {}),
            }
            for r in ctx.db.q("SELECT * FROM rug_tables ORDER BY seed_id")
        ],
        "overlays_pending": len(_overlays_pending(ctx)) if enabled(ctx) else 0,
        "rows_pending": len(_rows_pending(ctx)),
        "keys_pending": len(_keys_pending(ctx)) if enabled(ctx) else 0,
        "legacy": len(legacy_tables(ctx)),
        "error": meta.get("error") or _meta(ctx, MIRROR_META_KEY).get("error") or _meta(ctx, TOP_META_KEY).get("error"),
    }


# ---------------------------------------------------------------- 清理


def rows_to_delete(ctx: Ctx, asset_ids: list[str], seeds: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """清理旧数据时（candidates.delete_rows）地毯这边跟着删的：这些图地毯的行、整个任务删掉时它的地毯记录、标签的记录。
    合过表的行和表就是候选表的，只删库里的记录；还没迁的旧地毯表连飞书里的行 / 表一起删。没有为 {}。"""
    ids = sorted(set(asset_ids))
    rows: list[dict[str, Any]] = []
    mirrors: list[str] = []
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        marks = ",".join("?" for _ in chunk)
        rows += [
            {**dict(r), "merged": bool(r["table_id"]) and r["table_id"] == r["candidate_table_id"]}
            for r in ctx.db.q(
                "SELECT r.asset_id, r.seed_id, r.record_id, t.table_id, b.table_id AS candidate_table_id FROM rug_rows r"
                " LEFT JOIN rug_tables t ON t.seed_id = r.seed_id LEFT JOIN candidate_tables b ON b.seed_id = r.seed_id"
                f" WHERE r.asset_id IN ({marks})",
                tuple(chunk),
            )
        ]
        mirrors += [
            r["record_id"]
            for r in ctx.db.q(
                "SELECT m.record_id FROM category_mirrors m JOIN candidate_rows c ON c.record_id = m.record_id"
                f" WHERE c.asset_id IN ({marks})",
                tuple(chunk),
            )
        ]
    tables = []
    for seed_id in seeds:
        table = table_of(ctx, seed_id)
        if table:
            blanket = candidates.table_info(ctx, seed_id) or {}
            tables.append({**table, "merged": bool(table.get("table_id")) and table["table_id"] == blanket.get("table_id")})
    if not rows and not tables and not mirrors:
        return {}
    return {"rows": rows, "tables": tables, "assets": ids, "mirrors": mirrors}


def delete_rows(ctx: Ctx, plan: dict[str, Any], errors: list[dict[str, str]]) -> dict[str, int]:
    """删掉 rows_to_delete 列出的地毯记录（调用方持有选款表的同步租约）：旧地毯表里的行 / 表在飞书里一起删，合过表的只删库。"""
    whole = {t["seed_id"] for t in plan["tables"]}
    deleted = dropped = 0
    info = feishu_table.base(ctx)
    if info:
        with feishu.Client(ctx) as api:
            for row in plan["rows"]:
                if row.get("merged") or not row["record_id"] or not row["table_id"] or row["seed_id"] in whole:
                    continue
                path = f"/bitable/v1/apps/{table_registry.app_for(info, row['table_id'])}/tables/{row['table_id']}"
                try:
                    api.call("DELETE", f"{path}/records/{row['record_id']}")
                    deleted += 1
                except _FAILURES as exc:
                    errors.append({"asset_id": row["asset_id"], "error": f"{type(exc).__name__}: {exc}"[:300]})
            for table in plan["tables"]:
                if table.get("merged") or not table.get("table_id"):
                    continue
                try:
                    api.call(
                        "DELETE",
                        f"/bitable/v1/apps/{table_registry.app_for(info, table['table_id'])}/tables/{table['table_id']}",
                    )
                    dropped += 1
                except _FAILURES as exc:
                    errors.append({"seed_id": table["seed_id"], "error": f"{type(exc).__name__}: {exc}"[:300]})
    records = [r["record_id"] for r in plan["rows"] if r["record_id"]] + list(plan["mirrors"])
    with ctx.db.tx() as conn:
        for asset_id in plan["assets"]:
            conn.execute("DELETE FROM rug_rows WHERE asset_id = ?", (asset_id,))
            conn.execute("DELETE FROM rug_codes WHERE asset_id = ?", (asset_id,))
            conn.execute("DELETE FROM rug_tick_pending WHERE asset_id = ?", (asset_id,))
        for record_id in records:
            conn.execute("DELETE FROM category_mirrors WHERE record_id = ?", (record_id,))
        for table in plan["tables"]:
            conn.execute(
                "DELETE FROM rug_codes WHERE asset_id IN (SELECT asset_id FROM rug_rows WHERE seed_id = ?)",
                (table["seed_id"],),
            )
            conn.execute("DELETE FROM rug_rows WHERE seed_id = ?", (table["seed_id"],))
            if table.get("table_id"):
                conn.execute("DELETE FROM category_mirrors WHERE table_id = ?", (table["table_id"],))
                conn.execute("DELETE FROM rug_tick_pending WHERE table_id = ?", (table["table_id"],))
            conn.execute(
                f"DELETE FROM candidate_actions WHERE seed_id = ? AND kind IN ({','.join('?' for _ in KINDS)})",
                (table["seed_id"], *KINDS),
            )
            conn.execute("DELETE FROM rug_tables WHERE seed_id = ?", (table["seed_id"],))
    return {"deleted": deleted, "tables": dropped}
