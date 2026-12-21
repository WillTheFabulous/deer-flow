"""地毯候选表（2026-12-18，feature-plans/pod-rug）：每个要地毯表的任务除了毛毯候选表再有一张「… 地毯候选」，同一批裂变图，
各自勾店、各自「选款完成」；地毯结论记在 rug_items（毛毯的 reviews / assets.human_decision 一律不动）。

- 要不要建：rug_tables 有这一行（新任务开关打开后自动要，rug.auto_want；老任务「加地毯表」add_table）、毛毯候选表已经建了、
  任务归在每周选款表的某一天（只在 table.weekly 开着时建）。建在毛毯表那个家（同一天、同一上传人文件夹；那本写满了照毛毯表
  进续本）。表名「{前缀}S01 名字 地毯候选」，前缀照毛毯规则、已选张数按地毯结论算；这个任务的毛毯表后缀改成「毛毯候选」
  （candidates._renames）。
- 模板：周表格（和根目录模板表格）里第一次要用时补一张「地毯候选表模板」（books.RUG_TEMPLATE）：从同一本的「候选表模板」复制
  （画册的封面效果跟着走，接口改不了），再改列——去掉「2D 标签」、套图 / 交付包几列、下载链接两列（地毯表的行不续签链接）
  和毛毯店的列，加上地毯店的列（stores.column_stores(ctx, 地毯)）、「货号」、「毛毯已选」和隐藏公式列「店铺键」；视图
  「全部 / 全部画册 / 已选中 / 待选 / N店已选」照毛毯（「已选中」按「算已选」筛，它看地毯店的勾），不是地毯店的「N店已选」删掉。
  记在周表格的 templates.rug（模板表格的 tables.rug），列和视图 id 另记在 meta rug.tables（按表）。
- 行：毛毯表里有图的候选行（candidate_rows 有 record_id）各一行（rug_rows），表顶「▶ 选款完成」（candidate_actions kind
  rug_accept）和「【原图】」行（rug_original）；不放预留行、套图行、交付包行。「选款结果」写 rug_items.decision 的中文，
  「货号」写地毯素材的货号，店铺勾照地毯店记录写（rug_codes 记着上次写的，分清人改）。「选中」是人的输入，程序不写。
- 镜像（「N店已选」两边都显示另一品类已选的店）：毛毯表「地毯已选」= rug.rug_labels，地毯表「毛毯已选」= rug.blanket_labels，
  值 rug.mirror_text，变了才写（category_mirrors）。两张表都有隐藏公式列「店铺键」，「N店已选」按它筛（views.key_conditions）。
  毛毯表只给有地毯表的任务升级（meta rug.mirror 记已升级的表，地毯开着时「候选表模板」也升级、复制件直接算升级过）；没有
  地毯表的老任务的毛毯表一格都不改，candidates.VIEWS_VERSION 不动。
- 勾店（记录变更事件 control_event，巡检 poll_ticks 兜底）：还没定的行勾了地毯店或「选中」→ 犹豫期（store_tick_pending，按表，
  candidate_stores.grace_minutes）到点回读仍勾着 → rug_canvas.queue（keys 只含地毯店，at 是第一次看到勾的时刻）；地毯选中的行
  新勾的店当场 queue。取消勾：还没扩出地毯素材的从 rug_items.stores_json 去掉；已有的对地毯素材照毛毯规则去店
  （candidate_stores.release_store，建箱 / 上架了的勾写回去、写备注）；地毯店一家都不剩、「选中」也没勾 → rug_canvas.cancel。
- 选款完成（地毯表表顶那一行勾上）：当场做完（只读这一张表、改库，不转后台）：勾了「选中」或任一地毯店的 queue，进表
  （rug_rows.synced_at）满 candidates.FRESH_MINUTES 分钟没勾的记成地毯没选中（rug_items rejected，「没选原因」读回存 reason），
  rug_tables.accepted_at；毛毯结论不动。
- 归档：地毯表跟着 seed_shelf 一起挪（_sync_shelf，挪表状态在 rug_tables.folder_*）；犹豫期里的勾、在扩图的挡归档（shelf.py）。
- 和选款表同步共用租约：sync 在 candidates._sync_locked 里补完毛毯新行之后调。
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import time
import uuid
from collections import defaultdict
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import (
    books,
    candidate_stores,
    candidates,
    cells,
    feishu,
    feishu_table,
    label2d,
    lease,
    reasons,
    rug,
    rug_canvas,
    shelf,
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

TABLE_SUFFIX = " 地毯候选"
BLANKET_SUFFIX = " 毛毯候选"
KIND_ACCEPT = "rug_accept"
KIND_ORIGINAL = "rug_original"
KINDS = (KIND_ACCEPT, KIND_ORIGINAL)
# 镜像列：地毯表里写毛毯那边已选的店，毛毯表里写地毯那边已选的店
MIRROR_FIELD = "毛毯已选"
BLANKET_MIRROR_FIELD = "地毯已选"
KEY_FIELD = "店铺键"
CHECK_FIELD = candidates.CHECK_FIELD
STATE_FIELD = candidates.STATE_FIELD
NOTE_FIELD = candidates.NOTE_FIELD
ORDER_FIELD = candidates.ORDER_FIELD
THUMB_FIELD = candidates.THUMB_FIELD
CODE_FIELD = candidate_stores.CODE_FIELD
# 地毯表的列和视图 id：{"columns": {table_id: [列名…]}, "views": {table_id: {…}}, "repair": [table_id…],
# "attempts": {table_id: 次数}, "error": …}（地毯候选表和地毯候选表模板都记在这里）
TABLES_META_KEY = "rug.tables"
# 加了「地毯已选」「店铺键」的毛毯候选表（和候选表模板）：{"done": {table_id: 版本}, "attempts": {…}, "error": …}
MIRROR_META_KEY = "rug.mirror"
MIRROR_VERSION = 1
# 表顶两行写不成的地毯表：{"attempts": {table_id: 次数}, "error": …}
TOP_META_KEY = "rug.top"
TRACE_STAGE = "rug"
CONTROL_BY = "feishu:地毯候选表"
STATES = {
    None: candidates.STATE_PENDING,
    rug.DECISION_APPROVED: candidates.STATE_APPROVED,
    rug.DECISION_REJECTED: candidates.STATE_REJECTED,
}
# 从「候选表模板」复制过来后去掉的列（毛毯店的列另按勾选框认：不是「选中」也不是地毯店的勾选框都去掉）
_LINK_FIELDS = ("下载原图", "链接到期")
_DROP = (
    KEY_FIELD,
    BLANKET_MIRROR_FIELD,
    label2d.FIELD,
    *(f["field_name"] for f in candidates.SCENE_FIELDS),
    candidates.PACKAGE_FIELD,
    *_LINK_FIELDS,
)
STORE_HELP = (
    "要做这家店的地毯就在这一列打勾（可以勾几家）。勾上马上出现在画册「已选中」和「N店已选」里。还没选的款：勾了 5 分钟后"
    "定为地毯选中，扩成 2:3 的地毯图、出地毯套图、按勾的店上架（这 5 分钟里「待选」里也还在），5 分钟内取消勾算撤销。"
    "已经选中的款：勾了当场加这家店；取消勾就去掉这家店，已经建进妙手 / 上架了的去不掉、勾会写回去；"
    "全部店都去掉、「选中」也没勾的款改成地毯没选中。毛毯候选表的选款不受影响。"
)
MIRROR_HELP = "程序写，手改不算：这张图在毛毯候选表里已经选了哪几家店（如「1店 3店」）。画册「N店已选」也放这些款。"
BLANKET_MIRROR_HELP = "程序写，手改不算：这张图在地毯候选表里已经选了哪几家店（如「1店 3店」）。画册「N店已选」也放这些款。"
CONTROL_TEXT = "▶ 选款完成：看完这一批后在这一行的「选中」打勾，标记地毯选款完成"
CONTROL_HELP = (
    "随时能点：勾了「选中」或地毯店的定为地毯选中（接着扩成 2:3、出地毯套图、上架），进表满 "
    f"{candidates.FRESH_MINUTES} 分钟没勾的算地毯没选中（刚进表的留到下次）；毛毯候选表的选款不受影响"
)
ACCEPT_NOTE = "地毯候选表选款完成"
TICK_NOTE = "地毯候选表里勾了店铺"
WITHDRAW_NOTE = "地毯候选表里去掉了全部地毯店，改成地毯没选中"
_ROW_BATCH = 50
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)
_MAX = feishu_table.MAX_ATTEMPTS

# 默认视图里列的先后：照毛毯表（views.Layout），没有「2D 标签」和下载 / 套图几列；有地毯店的列时由
# candidate_stores.layout 把店铺列摆到前面、「选中」藏起来；「店铺键」藏起来，「N店已选」的卡片放「毛毯已选」
_BASE = views.Layout(
    front=("素材", THUMB_FIELD, CHECK_FIELD),
    known=frozenset(
        {*(f["field_name"] for f in candidates.FIELDS), candidates.PICK_FIELD, KEY_FIELD, MIRROR_FIELD, CODE_FIELD}
    ),
    hidden=(ORDER_FIELD, candidates.PICK_FIELD, KEY_FIELD),
    gallery=("素材", CHECK_FIELD, "改了什么", "类型", "出图方式"),
    cover=THUMB_FIELD,
    whole=("素材", CHECK_FIELD, STATE_FIELD, "改了什么", "类型", "出图方式"),
    pick_field=candidates.PICK_FIELD,
    picks=(CHECK_FIELD,),
)


# ---------------------------------------------------------------- 开关与查询


def enabled(ctx: Ctx) -> bool:
    """地毯候选表管不管：地毯开着、配了地毯店，而且开着每周选款表（地毯表只建在周表格里）。"""
    return rug.ready(ctx) and books.enabled(ctx)


def table_of(ctx: Ctx, seed_id: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT * FROM rug_tables WHERE seed_id = ?", (seed_id,))
    return dict(row) if row else None


def is_table(ctx: Ctx, table_id: str | None) -> bool:
    """这张表是不是地毯候选表（不看开关：关着时它的勾也不能交给毛毯那边）。"""
    return bool(table_id) and bool(ctx.db.scalar("SELECT 1 FROM rug_tables WHERE table_id = ?", (table_id,)))


def seeds_with_table(ctx: Ctx) -> set[str]:
    """已经建了地毯候选表的任务（毛毯表后缀改成「毛毯候选」）。"""
    return {r["seed_id"] for r in ctx.db.q("SELECT seed_id FROM rug_tables WHERE table_id IS NOT NULL")}


def table_name(seed_id: str, name: str | None, mark: str = "") -> str:
    """地毯候选表的表名：【已出完·已选2张】S01 森林三伙伴水彩 1020 地毯候选（还没起名时 S01 地毯候选）。"""
    return candidates.table_name(seed_id, name, mark, TABLE_SUFFIX)


def table_link(ctx: Ctx, seed_id: str) -> str | None:
    """这个任务地毯候选表的链接：建好了默认视图时打开「待选」。"""
    row = table_of(ctx, seed_id)
    if not row or not row.get("url"):
        return None
    pending = view_ids(ctx, row["table_id"]).get("pending")
    if pending and views.enabled(ctx):
        return views.link(row["url"], view_id=pending)
    return row["url"]


def can_add(ctx: Ctx, seed_id: str) -> bool:
    """任务列表上给不给「加地毯表」：地毯开着，这个任务还没要过地毯表、毛毯候选表已经在某本周表格里。"""
    return (
        enabled(ctx)
        and not rug.wanted(ctx, seed_id)
        and candidates.table_info(ctx, seed_id) is not None
        and books.place_of(ctx, seed_id) is not None
    )


def add_table(ctx: Ctx, seed_id: str, *, by: str) -> dict[str, Any]:
    """「加地毯表」（`podctl table rug-add --seed S…`、任务列表按钮）：记下这个任务要地毯表、拉起表格同步去建。
    之前建表失败满次数的清零再试。返回 {seed_id, added, table_id, url, sync_task, waiting}。"""
    if not rug.ready(ctx):
        raise StageError("地毯没有打开（rug.enabled），或还没配地毯店（temu.stores 里 category: rug 的店）")
    if not books.enabled(ctx):
        raise StageError("地毯候选表只建在每周选款表里：table.weekly 没开")
    if not ctx.db.q1("SELECT 1 FROM seeds WHERE seed_id = ?", (seed_id,)):
        raise StageError(f"没有任务 {seed_id}")
    blanket = candidates.table_info(ctx, seed_id)
    if blanket and books.place_of(ctx, seed_id) is None:
        raise StageError(f"{seed_id} 的候选表在旧表格里，地毯候选表只建在每周选款表里")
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
        "waiting": None
        if blanket
        else "这个任务还没有毛毯候选表：图进选款、毛毯表建好后跟着建地毯表",
    }


# ---------------------------------------------------------------- 地毯店的列


def columns(ctx: Ctx) -> dict[str, stores.Store]:
    """地毯店的列名 → 店铺（关着 Temu、没配地毯店时为空）。"""
    try:
        return stores.column_stores(ctx, stores.CATEGORY_RUG) if candidate_stores.enabled(ctx) else {}
    except ConfigError:
        return {}


def specs(ctx: Ctx) -> list[dict[str, Any]]:
    """地毯店的列和「货号」列（没配地毯店时为空）。"""
    cols = list(columns(ctx))
    if not cols:
        return []
    return [
        *(
            {"field_name": col, "type": 7, "description": {"disable_sync": True, "text": STORE_HELP}}
            for col in cols
        ),
        {
            "field_name": CODE_FIELD,
            "type": 1,
            "description": {"disable_sync": True, "text": candidate_stores.CODE_HELP},
        },
    ]


def _text_spec(name: str, text: str) -> dict[str, Any]:
    return {"field_name": name, "type": 1, "description": {"disable_sync": True, "text": text}}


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
    """这张地毯表里已经有的地毯店列（按店铺配置的先后）。每次都整份读元数据：逐表、逐行的循环在循环外用
    present_by_table 或先取好这张表的。"""
    have = _have(ctx, table_id)
    return [c for c in columns(ctx) if c in have]


def present_by_table(ctx: Ctx) -> dict[str, list[str]]:
    """各张地毯表已经有的地毯店列：{table_id: [列名…]}（同 present，一次读完给逐表判断用）。"""
    names = list(columns(ctx))
    return {
        table_id: candidate_stores._present(names, have)
        for table_id, have in (_meta(ctx).get("columns") or {}).items()
    }


def view_ids(ctx: Ctx, table_id: str) -> dict[str, str]:
    return dict((_meta(ctx).get("views") or {}).get(table_id) or {})


def _save_views(ctx: Ctx, table_id: str, ids: dict[str, str]) -> None:
    meta = _meta(ctx)
    meta.setdefault("views", {})[table_id] = ids
    _save_meta(ctx, meta)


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


def _tries(ctx: Ctx, key: str, table_id: str) -> int:
    return int((_meta(ctx, key).get("attempts") or {}).get(table_id, 0))


def layout(ctx: Ctx, table_id: str) -> views.Layout:
    """地毯表默认视图的列先后：同毛毯表（地毯店的列在前、「选中」藏起来、「算已选」看地毯店的勾），再带上「店铺键」和
    「毛毯已选」（「N店已选」按店铺键筛，卡片放毛毯已选）。"""
    cols = present(ctx, table_id)
    base = candidate_stores.layout(
        ctx,
        table_id,
        _BASE,
        check_field=CHECK_FIELD,
        columns=cols,
        code_column=CODE_FIELD in _have(ctx, table_id),
    )
    return dataclasses.replace(
        base, known=base.known | set(cols), key_field=KEY_FIELD, mirror=(MIRROR_FIELD,)
    )


def _picks(ctx: Ctx, table_id: str, values: dict[str, Any], *, cols: list[str] | None = None) -> set[str]:
    """一行勾了哪几家地毯店（店铺 key）。cols：逐行回读时在循环外用 present 取好的这张表的地毯店列。"""
    by_column = columns(ctx)
    names = present(ctx, table_id) if cols is None else cols
    return {by_column[c].key for c in names if _ticked(values.get(c))}


def _row_checked(ctx: Ctx, table_id: str, values: dict[str, Any]) -> bool:
    """按钮行勾没勾：「选中」或任意一家地毯店。"""
    return any(_ticked(values.get(name)) for name in (CHECK_FIELD, *present(ctx, table_id)))


def _cleared(ctx: Ctx, table_id: str) -> dict[str, bool]:
    return {name: False for name in (CHECK_FIELD, *present(ctx, table_id))}


def _state(item: dict[str, Any] | None) -> str:
    return STATES.get((item or {}).get("decision"), candidates.STATE_PENDING)


# ---------------------------------------------------------------- 毛毯表的镜像列与店铺键


def mirrored(ctx: Ctx, table_id: str) -> bool:
    """这张毛毯候选表（或候选表模板）已经有「地毯已选」「店铺键」。"""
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


def mirror_layout(
    ctx: Ctx, table_id: str, base: views.Layout, *, force: bool = False
) -> views.Layout:
    """毛毯候选表的 layout 带上镜像列和店铺键（只给升级过的表，force 时照样带上）；没升级的原样返回。"""
    if base.key_field or not (force or mirrored(ctx, table_id)):
        return base
    return dataclasses.replace(
        base,
        known=base.known | {BLANKET_MIRROR_FIELD, KEY_FIELD},
        hidden=(*base.hidden, KEY_FIELD),
        key_field=KEY_FIELD,
        mirror=(BLANKET_MIRROR_FIELD,),
    )


def upgrade_mirror(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, ids: dict[str, str]
) -> dict[str, str]:
    """一张毛毯候选表（或候选表模板）加上「地毯已选」和「店铺键」，「N店已选」改成按店铺键筛、卡片放上「地毯已选」，表格视图
    藏起店铺键。ids 是它现在的默认视图 id；返回新的视图 id（店铺画册按 layout 重记）。"""
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
    fields = views.list_fields(api, info, table_id)
    if BLANKET_MIRROR_FIELD not in {f.get("field_name") for f in fields}:
        api.call("POST", path, json=_text_spec(BLANKET_MIRROR_FIELD, BLANKET_MIRROR_HELP))
        fields = views.list_fields(api, info, table_id)
    lay = mirror_layout(ctx, table_id, candidates._layout_for(ctx, table_id), force=True)
    fields = candidates._pick_field(api, info, table_id, lay, fields)
    boards = views.ensure_store_boards(
        api,
        info,
        table_id,
        state_field=STATE_FIELD,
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
            **lay.store_galleries(boards),
        },
        fields=fields,
    )
    kept = {k: v for k, v in ids.items() if not k.startswith(views.STORE_KEY_PREFIX)}
    return {**kept, **boards}


def _mirror_pending(ctx: Ctx) -> list[dict[str, str]]:
    """有地毯表、毛毯表还没加镜像列的任务（毛毯表的默认视图要先跟上；失败满上限的不再试）：[{seed_id, table_id}]。"""
    if not views.enabled(ctx):
        return []
    meta = _meta(ctx, MIRROR_META_KEY)
    done, attempts = meta.get("done") or {}, meta.get("attempts") or {}
    views_meta = candidates._views_meta(ctx)
    return [
        {"seed_id": r["seed_id"], "table_id": r["table_id"]}
        for r in ctx.db.q(
            "SELECT c.seed_id, c.table_id FROM candidate_tables c JOIN rug_tables t ON t.seed_id = c.seed_id"
            " WHERE t.table_id IS NOT NULL ORDER BY c.seed_id"
        )
        if r["table_id"] not in done
        and int(attempts.get(r["table_id"], 0)) < _MAX
        and candidates._views_current(views_meta, r["table_id"])
    ]


def _sync_mirror_tables(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]
) -> int:
    """有地毯表的任务的毛毯表补上镜像列和店铺键（只改这些表）。返回改了几张。"""
    done = 0
    for item in _mirror_pending(ctx):
        table_id = item["table_id"]
        try:
            ids = upgrade_mirror(ctx, api, info, table_id, candidates.view_ids(ctx, table_id))
        except _FAILURES as exc:
            reason = f"{type(exc).__name__}: {exc}"[:300]
            errors.append({"seed_id": item["seed_id"], "error": f"毛毯表没加上镜像列：{reason}"})
            _failed(ctx, MIRROR_META_KEY, table_id, f"{item['seed_id']}：{reason}")
            continue
        version = candidates._views_version(candidates._views_meta(ctx), table_id)
        candidates._views_done(ctx, table_id, ids, version)
        mark_mirrored(ctx, table_id)
        with ctx.db.tx() as conn:
            log_event(conn, item["seed_id"], "rug_mirror_added", {"table_id": table_id})
        done += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return done


def _template_mirror_due(ctx: Ctx, meta: dict[str, Any] | None) -> bool:
    ids = (meta or {}).get("views") or {}
    return bool(
        meta
        and meta.get("table_id")
        and {"all", "all_gallery", "picked", "pending"} <= set(ids)
        and not meta.get("rug_mirror")
        and int(meta.get("views_version") or 0) >= candidates.VIEWS_VERSION
        and int(meta.get("rug_mirror_attempts") or 0) < _MAX
    )


def _mirror_template_targets(
    ctx: Ctx,
) -> list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]]:
    """地毯开着时还没带镜像列的「候选表模板」：模板表格的，和这一周起各本周表格的（过去几周不再有新任务）。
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
    """地毯开着时「候选表模板」加上镜像列和店铺键（books.prepare 里调）：之后从它复制的毛毯表直接带着，建地毯表时不用再
    一张张升级。失败记次数（rug_mirror_attempts），满上限不再试（复制出来的表在建地毯表时照样升级）。返回改了哪几张。"""
    done: list[str] = []
    for label, info, holder, meta in _mirror_template_targets(ctx):
        try:
            # 周表格里整本带过来的模板表没登记过店铺列：按模板记下的店铺列摆
            if meta.get("stores"):
                candidate_stores.mark_done(ctx, meta["table_id"], list(meta["stores"]))
            meta["views"] = upgrade_mirror(ctx, api, info, meta["table_id"], dict(meta["views"]))
            meta["rug_mirror"] = MIRROR_VERSION
            meta.pop("rug_mirror_attempts", None)
            meta.pop("rug_mirror_error", None)
            mark_mirrored(ctx, meta["table_id"])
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


# ---------------------------------------------------------------- 地毯候选表模板


def _template_behind(ctx: Ctx, meta: dict[str, Any]) -> bool:
    """这张「地毯候选表模板」还没有店铺配置里后加的地毯店列。"""
    return not {s["field_name"] for s in specs(ctx)} <= set(meta.get("stores") or [])


def _template(ctx: Ctx, api: feishu.Client, where: dict[str, Any]) -> dict[str, Any]:
    """where（books.ready_day 给的家）所在那本周表格的「地毯候选表模板」：还没有就补一张（模板表格也顺带补一张，之后复制
    出来的周表格就带着），没跟上地毯店配置就改好。返回模板的 meta（table_id / views / stores）。"""
    bid = str(where.get("book_id"))
    found = books.book(ctx, bid) or {}
    source = (found.get("templates") or {}).get("candidate") or {}
    if not source.get("table_id"):
        raise KeyError(f"周表格 {bid} 里还没认到「{books.CANDIDATE_TEMPLATE}」")
    meta = dict((found.get("templates") or {}).get("rug") or {})
    if meta.get("ready") and not _template_behind(ctx, meta):
        return meta
    info = {"app_token": found["app_token"], "url": found.get("url")}

    def save(value: dict[str, Any]) -> None:
        current = books.book(ctx, bid) or found
        current.setdefault("templates", {})["rug"] = value
        books.save_book(ctx, current)

    meta = _build_template(ctx, api, info, meta, source=source, folder=found.get("template_folder_id"), save=save)
    with contextlib.suppress(*_FAILURES, StageError):
        _root_template(ctx, api)
    return meta


def _root_template(ctx: Ctx, api: feishu.Client) -> None:
    """根目录模板表格里的「地毯候选表模板」（之后整本复制出来的周表格带着它，人在那里设的封面效果一路跟着走）。失败记在它
    身上，一小时后再试。"""
    tpl = books.template(ctx) or {}
    source = (tpl.get("tables") or {}).get("candidate") or {}
    meta = dict((tpl.get("tables") or {}).get("rug") or {})
    if not (tpl.get("app_token") and source.get("table_id")):
        return
    if (meta.get("ready") and not _template_behind(ctx, meta)) or books.failed_recently(meta):
        return
    info = {"app_token": tpl["app_token"], "url": tpl.get("url")}

    def save(value: dict[str, Any]) -> None:
        current = books.template(ctx) or tpl
        current.setdefault("tables", {})["rug"] = value
        books._save_template(ctx, current)

    try:
        _build_template(ctx, api, info, meta, source=source, folder=None, save=save)
    except _FAILURES as exc:
        current = dict(((books.template(ctx) or {}).get("tables") or {}).get("rug") or meta)
        current.update(error=f"{type(exc).__name__}: {exc}"[:300], failed_at=now_iso())
        save(current)
        raise


def _build_template(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    meta: dict[str, Any],
    *,
    source: dict[str, Any],
    folder: str | None,
    save: Any,
) -> dict[str, Any]:
    """建 / 认回 / 改好一张「地毯候选表模板」：这本里已经有同名的（整本复制带过来的、上一次建到一半的）就认回来，没有就从
    「候选表模板」复制；先记下 table_id 再改列，做到一半失败的下一次接着改。编辑者对它只读，放进「模板」文件夹。"""
    app = info["app_token"]
    if not meta.get("table_id"):
        names = books._tables(api, app)
        if books.RUG_TEMPLATE in names:
            meta = {"table_id": names[books.RUG_TEMPLATE], "adopted": True}
        else:
            table_id, _ = books._copy_table(api, app, source["table_id"], books.RUG_TEMPLATE)
            meta = {"table_id": table_id, "copied_from": source["table_id"]}
        meta["created_at"] = now_iso()
        save(meta)
        with contextlib.suppress(*_FAILURES):
            books.lock_extra_template(api, app, books.RUG_TEMPLATE)
        if folder:
            feishu_table.move_table(api, info, meta["table_id"], folder)
    shaped = _reshape(ctx, api, info, meta["table_id"])
    meta.update(
        views=shaped["views"],
        stores=shaped["stores"],
        views_version=candidates.VIEWS_VERSION,
        ready=True,
    )
    meta.pop("error", None)
    meta.pop("failed_at", None)
    save(meta)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "rug_template_ready", {"app_token": app, "table_id": meta["table_id"]})
    return meta


def _reshape(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> dict[str, Any]:
    """从「候选表模板」复制来的表改成地毯表的列和视图（可以重复做）：「算已选」先只看「选中」（下面要删的列不再被公式引用），
    去掉 _DROP 和毛毯店的列（不是「选中」也不是地毯店的勾选框），补上地毯店的列、「货号」、「毛毯已选」，再建 / 改默认视图
    （_ensure_views）。返回 {views, stores}。"""
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
    keep = {CHECK_FIELD, *columns(ctx)}
    fields = views.ensure_pick_field(
        api,
        info,
        table_id,
        fields=views.list_fields(api, info, table_id),
        state_field=STATE_FIELD,
        picked_option=candidates.STATE_APPROVED,
        pending_option=candidates.STATE_PENDING,
        layout=views.Layout(front=(), known=frozenset(), pick_field=candidates.PICK_FIELD, picks=(CHECK_FIELD,)),
        help_text=candidates.PICK_HELP,
    )
    drop = [
        f["field_name"]
        for f in fields
        if f.get("field_name") in _DROP or (f.get("type") == 7 and f.get("field_name") not in keep)
    ]
    # 店铺键先删（它引用毛毯店的列）
    drop.sort(key=lambda name: name != KEY_FIELD)
    for name in drop:
        # 删一列后别的列的 id 可能变：每次按名字重新找
        found = next((f for f in views.list_fields(api, info, table_id) if f.get("field_name") == name), None)
        if found:
            api.call("DELETE", f"{path}/{found['field_id']}")
    names = {f.get("field_name") for f in views.list_fields(api, info, table_id)}
    for spec in (*specs(ctx), _text_spec(MIRROR_FIELD, MIRROR_HELP)):
        if spec["field_name"] not in names:
            api.call("POST", path, json=spec)
    stored = [s["field_name"] for s in specs(ctx)]
    _mark_columns(ctx, table_id, stored)
    ids = _ensure_views(ctx, api, info, table_id) if views.enabled(ctx) else {}
    return {"views": ids, "stores": stored}


def _ensure_views(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> dict[str, str]:
    """地毯表（或模板）的默认视图照毛毯（views.ensure_candidate_views，layout 是地毯这一套）；不是地毯店的「N店已选」删掉。"""
    ids = views.ensure_candidate_views(
        api,
        info,
        table_id,
        state_field=STATE_FIELD,
        all_options=candidates.ALL_GALLERY_OPTIONS,
        picked_option=candidates.STATE_APPROVED,
        pending_option=candidates.STATE_PENDING,
        layout=layout(ctx, table_id),
        order_field=ORDER_FIELD,
        resort=False,
        original=candidates.ORIGINAL_PICK,
        pick_help=candidates.PICK_HELP,
    )
    wanted = set(views.store_boards(ids).values())
    for view in views.list_views(api, info, table_id):
        if (
            view.get("view_type") == "gallery"
            and str(view.get("view_name") or "").endswith(views.STORE_BOARD_SUFFIX)
            and view["view_id"] not in wanted
        ):
            views._delete(api, info, table_id, view["view_id"])
    _save_views(ctx, table_id, ids)
    return ids


def _repair(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> None:
    """从模板复制来的地毯表：「算已选」「店铺键」公式里写死的表 id 还是模板的，按这张表重写（已经对的不写）。"""
    views.ensure_pick_field(
        api,
        info,
        table_id,
        fields=views.list_fields(api, info, table_id),
        state_field=STATE_FIELD,
        picked_option=candidates.STATE_APPROVED,
        pending_option=candidates.STATE_PENDING,
        layout=layout(ctx, table_id),
        help_text=candidates.PICK_HELP,
    )


def _repairs_pending(ctx: Ctx) -> list[str]:
    meta = _meta(ctx)
    attempts = meta.get("attempts") or {}
    return [t for t in meta.get("repair") or [] if int(attempts.get(t, 0)) < _MAX]


def _sync_repairs(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    fixed = 0
    for table_id in _repairs_pending(ctx):
        try:
            _repair(ctx, api, info, table_id)
        except _FAILURES as exc:
            errors.append({"table_id": table_id, "error": f"地毯表公式没改成：{type(exc).__name__}: {exc}"[:300]})
            _failed(ctx, TABLES_META_KEY, table_id, str(exc))
            continue
        meta = _meta(ctx)
        meta["repair"] = [t for t in meta.get("repair") or [] if t != table_id]
        _save_meta(ctx, meta)
        _ok(ctx, TABLES_META_KEY, table_id)
        fixed += 1
    return fixed


def _columns_pending(ctx: Ctx) -> list[dict[str, str]]:
    """店铺配置后加了地毯店、还没补上这几列的地毯表：[{seed_id, table_id}]。"""
    wanted = {s["field_name"] for s in specs(ctx)}
    if not wanted:
        return []
    meta = _meta(ctx)
    have = meta.get("columns") or {}
    attempts = meta.get("attempts") or {}
    return [
        {"seed_id": r["seed_id"], "table_id": r["table_id"]}
        for r in ctx.db.q("SELECT seed_id, table_id FROM rug_tables WHERE table_id IS NOT NULL ORDER BY seed_id")
        if not wanted <= set(have.get(r["table_id"]) or []) and int(attempts.get(r["table_id"], 0)) < _MAX
    ]


def _sync_columns(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """给之前建的地毯表补上后加的地毯店列（加在最后），再按新的店铺列重摆默认视图（店铺键、「算已选」、「N店已选」）。"""
    fixed = 0
    for item in _columns_pending(ctx):
        table_id = item["table_id"]
        path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
        try:
            names = {f.get("field_name") for f in views.list_fields(api, info, table_id)}
            for spec in specs(ctx):
                if spec["field_name"] not in names:
                    api.call("POST", path, json=spec)
            _mark_columns(ctx, table_id, [s["field_name"] for s in specs(ctx)])
            if views.enabled(ctx):
                _ensure_views(ctx, api, info, table_id)
        except _FAILURES as exc:
            errors.append({"seed_id": item["seed_id"], "error": f"地毯店列没补上：{type(exc).__name__}: {exc}"[:300]})
            _failed(ctx, TABLES_META_KEY, table_id, str(exc))
            continue
        _ok(ctx, TABLES_META_KEY, table_id)
        fixed += 1
    return fixed


# ---------------------------------------------------------------- 建表


def _creates_pending(ctx: Ctx) -> list[str]:
    """要建地毯表的任务：要过、还没建、毛毯候选表已经在某本周表格的某一天里（失败满上限的不再试）。"""
    return [
        r["seed_id"]
        for r in ctx.db.q(
            "SELECT r.seed_id FROM rug_tables r JOIN candidate_tables c ON c.seed_id = r.seed_id"
            " JOIN seed_places p ON p.seed_id = r.seed_id"
            " WHERE r.table_id IS NULL AND r.attempts < ? AND p.day IS NOT NULL ORDER BY r.seed_id",
            (_MAX,),
        )
    ]


def creates_due(ctx: Ctx) -> bool:
    """开着地毯、有现在就能建的地毯表（条件同 _creates_pending）：表格同步在预留行那一步建完毛毯表后，据此同一轮再做一遍。"""
    return enabled(ctx) and bool(_creates_pending(ctx))


def _ensure_table(ctx: Ctx, api: feishu.Client, info: dict[str, Any], seed_id: str) -> dict[str, Any]:
    """建这个任务的地毯候选表：从那本周表格的「地毯候选表模板」复制到毛毯表那个家（同一天、同一上传人文件夹），那本写满了
    就标满、进续本（同 candidates._ensure_table）；复制件的列、视图 id 和模板一样，公式里的表 id 改成这张表的。"""
    from .stages.common import seed_name  # 阶段模块依赖表格同步，放到用时再导入

    day = books.place_of(ctx, seed_id)
    if not day:
        raise KeyError(f"{seed_id} 不在每周选款表里，不建地毯表")
    name = table_name(seed_id, seed_name(ctx, seed_id))
    where = books.ready_day(ctx, api, day)
    try:
        # 那本里第一次要用时还得先补「地毯候选表模板」：它和地毯表都占块数
        tpl = _template(ctx, api, where)
        table_id, name = books.copy_candidate(ctx, api, where, tpl, name, seed_id, kind="rug")
    except feishu.FeishuError as exc:
        if exc.code != books.BLOCK_LIMIT:
            raise
        books.mark_full(ctx, where["book_id"], f"{type(exc).__name__}: {exc}")
        where = books.ready_day(ctx, api, day)
        tpl = _template(ctx, api, where)
        table_id, name = books.copy_candidate(ctx, api, where, tpl, name, seed_id, kind="rug")
    url = f"{where['url']}?table={table_id}" if where.get("url") else None
    _mark_columns(ctx, table_id, list(tpl.get("stores") or []))
    _save_views(ctx, table_id, dict(tpl.get("views") or {}))
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE rug_tables SET table_id = ?, url = ?, table_name = ?, attempts = 0, last_error = NULL,"
            " folder_state = NULL, folder_attempts = 0, folder_error = NULL, updated_at = ? WHERE seed_id = ?",
            (table_id, url, name, now, seed_id),
        )
        log_event(conn, seed_id, "rug_table_created", {"table_id": table_id, "url": url, "day": day})
    try:
        _repair(ctx, api, info, table_id)
    except _FAILURES:
        # 表已经能用，公式下一次同步再改
        meta = _meta(ctx)
        meta["repair"] = sorted({*(meta.get("repair") or []), table_id})
        _save_meta(ctx, meta)
    return table_of(ctx, seed_id) or {}


def _sync_creates(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    made = 0
    for seed_id in _creates_pending(ctx):
        try:
            _ensure_table(ctx, api, info, seed_id)
        except (*_FAILURES, StageError) as exc:
            reason = f"{type(exc).__name__}: {exc}"[:500]
            errors.append({"seed_id": seed_id, "error": f"地毯表没建成：{reason}"})
            with ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE rug_tables SET attempts = attempts + 1, last_error = ?, updated_at = ? WHERE seed_id = ?",
                    (reason, now_iso(), seed_id),
                )
            continue
        made += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return made


# ---------------------------------------------------------------- 行


def _rows_pending(ctx: Ctx) -> list[dict[str, Any]]:
    """毛毯表里有图、地毯表里还没有的行（失败满上限的不再试）：[{asset_id, seed_id, table_id}]。"""
    return [
        dict(r)
        for r in ctx.db.q(
            "SELECT c.asset_id, c.seed_id, t.table_id FROM candidate_rows c JOIN rug_tables t ON t.seed_id = c.seed_id"
            " LEFT JOIN rug_rows r ON r.asset_id = c.asset_id"
            " WHERE c.record_id IS NOT NULL AND t.table_id IS NOT NULL AND r.record_id IS NULL"
            " AND COALESCE(r.attempts, 0) < ? ORDER BY c.seed_id, c.asset_id",
            (_MAX,),
        )
    ]


def _save_row(ctx: Ctx, asset_id: str, seed_id: str, **values: Any) -> None:
    values = {"seed_id": seed_id, "updated_at": now_iso(), **values}
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    sets = ", ".join(f"{c} = excluded.{c}" for c in values)
    with ctx.db.tx() as conn:
        conn.execute(
            f"INSERT INTO rug_rows(asset_id, {cols}) VALUES(?, {marks}) ON CONFLICT(asset_id) DO UPDATE SET {sets}",
            (asset_id, *values.values()),
        )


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


def _create(api: feishu.Client, info: dict[str, Any], table_id: str, records: list[dict[str, Any]]) -> list[str]:
    """成批建行；飞书偶发报错时等两秒带同一个 client_token 再试一次（同 candidates._create_batch）。"""
    token = str(uuid.uuid4())
    try:
        return candidates._batch_create(api, info, table_id, records, token=token)
    except feishu.FeishuError:
        time.sleep(2)
        return candidates._batch_create(api, info, table_id, records, token=token)


def _add_rows(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """毛毯表里有图的候选行各进地毯表一行（缩略图传到地毯表那本，选款结果按地毯结论，「排序」同毛毯表）。返回加了几行。"""
    todo = _rows_pending(ctx)
    if not todo:
        return 0
    where = candidates._asset_orders(ctx, [t["asset_id"] for t in todo])
    found = rug.items(ctx, [t["asset_id"] for t in todo])
    ordered = views.enabled(ctx)
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for item in todo:
        groups[(item["seed_id"], item["table_id"])].append(item["asset_id"])
    added = 0
    for (seed_id, table_id), assets in groups.items():
        batch: list[tuple[str, dict[str, Any], str]] = []
        for asset_id in assets:
            try:
                fields, _ = candidates._row_fields(
                    ctx,
                    api,
                    info,
                    feishu_table.asset_info(ctx, asset_id),
                    STATE_FIELD,
                    table_id=table_id,
                    links=False,
                )
            except _FAILURES as exc:
                errors.append({"asset_id": asset_id, "error": _row_failed(ctx, asset_id, seed_id, exc)})
                continue
            state = _state(found.get(asset_id))
            fields[STATE_FIELD] = state
            order = (where.get(asset_id) or {}).get("order")
            if ordered and order is not None:
                fields[ORDER_FIELD] = order
            batch.append((asset_id, fields, state))
            lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
        for i in range(0, len(batch), _ROW_BATCH):
            chunk = batch[i : i + _ROW_BATCH]
            try:
                ids = _create(api, info, table_id, [f for _, f, _ in chunk])
            except _FAILURES as exc:
                for asset_id, _, _ in chunk:
                    errors.append({"asset_id": asset_id, "error": _row_failed(ctx, asset_id, seed_id, exc)})
                continue
            now = now_iso()
            for (asset_id, _, state), record_id in zip(chunk, ids):
                _save_row(
                    ctx, asset_id, seed_id, record_id=record_id, state=state, synced_at=now, attempts=0, last_error=None
                )
            added += len(ids)
    return added


# ---------------------------------------------------------------- 表顶：「▶ 选款完成」和原图案行


def _top_specs(ctx: Ctx, seed_id: str, table_id: str) -> list[dict[str, Any]]:
    """地毯表表顶该有的行（开关同毛毯表 table.control_row / table.original_row）：[{kind, fields, key}]，原图案行带 image。"""
    if not candidates.control_enabled(ctx):
        return []
    text = CONTROL_TEXT.replace("「选中」", candidate_stores.ANY_CHECK) if present(ctx, table_id) else CONTROL_TEXT
    specs_: list[dict[str, Any]] = [{"kind": KIND_ACCEPT, "fields": {"素材": text, "方向": CONTROL_HELP}}]
    original = candidates._original_spec(ctx, seed_id) if candidates.original_enabled(ctx) else None
    if original:
        specs_.append({**original, "kind": KIND_ORIGINAL})
    for spec in specs_:
        spec["key"] = dumps({**spec["fields"], THUMB_FIELD: spec["image"]} if "image" in spec else spec["fields"])
    return specs_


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
        (r["seed_id"], r["table_id"])
        for r in ctx.db.q("SELECT seed_id, table_id FROM rug_tables WHERE table_id IS NOT NULL ORDER BY seed_id")
        if int(attempts.get(r["table_id"], 0)) < _MAX
    ]


def _top_fields(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, seed_id: str, spec: dict[str, Any]
) -> dict[str, Any]:
    """表顶一行要写的格子：原图案行这时才传缩略图（传到地毯表那本）。"""
    if "image" not in spec:
        return spec["fields"]
    token = feishu_table.upload_image(
        api,
        table_registry.app_for(info, table_id),
        f"{seed_id}_原图.jpg",
        feishu_table.thumb_bytes(ctx, None, spec["image"]),
    )
    return {**spec["fields"], THUMB_FIELD: [{"file_token": token}]}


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
        candidates._batch_update(
            api,
            info,
            table_id,
            [(s["record_id"], _top_fields(ctx, api, info, table_id, seed_id, s)) for s in change["update"]],
        )
        for spec in change["update"]:
            candidates._save_action(ctx, seed_id, spec["kind"], "", table_id, state_key=spec["key"])
    if change["create"]:
        ordered = views.enabled(ctx)
        records = []
        for spec in change["create"]:
            fields = candidates._filled(_top_fields(ctx, api, info, table_id, seed_id, spec))
            if ordered:
                fields[ORDER_FIELD] = candidates.order_action(
                    candidates.KIND_ACCEPT if spec["kind"] == KIND_ACCEPT else candidates.KIND_ORIGINAL
                )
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
            errors.append({"seed_id": seed_id, "error": f"地毯表表顶没写成：{reason}"})
            _failed(ctx, TOP_META_KEY, table_id, f"{seed_id}：{reason}")
            continue
        _ok(ctx, TOP_META_KEY, table_id)
    return written


# ---------------------------------------------------------------- 选款结果、店铺勾与货号


def _state_changes(ctx: Ctx) -> list[dict[str, Any]]:
    """地毯结论和写进表的不一样的行：[{asset_id, seed_id, record_id, table_id, want}]。"""
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT r.asset_id, r.seed_id, r.record_id, r.state, t.table_id FROM rug_rows r"
            " JOIN rug_tables t ON t.seed_id = r.seed_id"
            " WHERE r.record_id IS NOT NULL AND t.table_id IS NOT NULL AND r.attempts < ?",
            (_MAX,),
        )
    ]
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    out = []
    for row in rows:
        want = _state(found.get(row["asset_id"]))
        if row["state"] != want:
            out.append({**row, "want": want})
    return out


def _sync_states(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """地毯结论变了的行：写选款结果；没选中的连「选中」和地毯店的勾一起取消（地毯选中的「选中」不写，那是人勾的）。"""
    by_table: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in _state_changes(ctx):
        by_table[row["table_id"]].append(row)
    written = 0
    for table_id, rows in by_table.items():
        cleared = _cleared(ctx, table_id)
        updates = [
            (
                r["record_id"],
                {STATE_FIELD: r["want"], **cleared}
                if r["want"] == candidates.STATE_REJECTED
                else {STATE_FIELD: r["want"]},
            )
            for r in rows
        ]
        try:
            candidates._batch_update(api, info, table_id, updates)
        except _FAILURES as exc:
            for r in rows:
                errors.append({"asset_id": r["asset_id"], "error": _row_failed(ctx, r["asset_id"], r["seed_id"], exc)})
            continue
        now = now_iso()
        with ctx.db.tx() as conn:
            for r in rows:
                conn.execute(
                    "UPDATE rug_rows SET state = ?, updated_at = ? WHERE asset_id = ?", (r["want"], now, r["asset_id"])
                )
                if r["want"] != candidates.STATE_APPROVED:
                    conn.execute("DELETE FROM rug_codes WHERE asset_id = ?", (r["asset_id"],))
        written += len(rows)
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
    """地毯选中的行里，地毯店的勾 / 货号和该有的不一样的：{table_id: [{asset_id, record_id, cells, value}]}。
    没定店铺、也没写过的行不碰（可能是人刚勾的）。元数据和店铺记录都在循环外读一次（同 candidate_stores._changes）。"""
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT r.asset_id, r.record_id, t.table_id FROM rug_rows r JOIN rug_tables t ON t.seed_id = r.seed_id"
            " JOIN rug_items i ON i.asset_id = r.asset_id"
            " WHERE r.record_id IS NOT NULL AND t.table_id IS NOT NULL AND i.decision = ?",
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
    """地毯选中的行：地毯店的勾和「货号」写成店铺记录的样子（只写变了的，rug_codes 记着上次写的）。"""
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


# ---------------------------------------------------------------- 「毛毯已选」/「地毯已选」


def _mirror_changes(ctx: Ctx) -> dict[str, list[dict[str, Any]]]:
    """两张表的镜像列和该有的不一样的行：{table_id: [{record_id, cells, value}]}（没写过、也没有值的不写）。"""
    cache = {(r["table_id"], r["record_id"]): r["value"] for r in ctx.db.q("SELECT * FROM category_mirrors")}
    done = _meta(ctx, MIRROR_META_KEY).get("done") or {}
    blanket = [
        dict(r)
        for r in ctx.db.q(
            "SELECT c.asset_id, c.record_id, b.table_id FROM candidate_rows c"
            " JOIN candidate_tables b ON b.seed_id = c.seed_id JOIN rug_tables t ON t.seed_id = c.seed_id"
            " WHERE c.record_id IS NOT NULL AND t.table_id IS NOT NULL"
        )
        if r["table_id"] in done
    ]
    rugs = [
        dict(r)
        for r in ctx.db.q(
            "SELECT r.asset_id, r.record_id, t.table_id FROM rug_rows r JOIN rug_tables t ON t.seed_id = r.seed_id"
            " WHERE r.record_id IS NOT NULL AND t.table_id IS NOT NULL"
        )
    ]
    out: dict[str, list[dict[str, Any]]] = {}
    for rows, field, labels_of in (
        (blanket, BLANKET_MIRROR_FIELD, rug.rug_labels),
        (rugs, MIRROR_FIELD, rug.blanket_labels),
    ):
        if not rows:
            continue
        found = labels_of(ctx, [r["asset_id"] for r in rows])
        for row in rows:
            value = rug.mirror_text(found.get(row["asset_id"]) or [])
            old = cache.get((row["table_id"], row["record_id"]))
            if old == value or (old is None and not value):
                continue
            out.setdefault(row["table_id"], []).append({**row, "cells": {field: value}, "value": value})
    return out


def sync_mirrors(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """镜像列跟上另一品类的已选店（调用方持有选款表的同步租约；勾店处理完、扩图落店后由表格同步刷新）。返回写了几格。"""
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


# ---------------------------------------------------------------- 表名


def name_marks(ctx: Ctx) -> dict[str, str]:
    """各张地毯表表名前面的标记：出图进度同毛毯表，已选几张、选款完成、有新图按地毯结论算（candidates.mark_for）。"""
    if not views.enabled(ctx):
        return {}
    accepted = {
        r["seed_id"]: r["accepted_at"]
        for r in ctx.db.q("SELECT seed_id, accepted_at FROM rug_tables WHERE table_id IS NOT NULL")
    }
    if not accepted:
        return {}
    unfinished = {
        r[0]: r[1]
        for r in ctx.db.q(
            "SELECT f.seed_id, COUNT(*) FROM jobs j JOIN variants v ON v.variant_id = j.variant_id"
            " JOIN families f ON f.family_id = v.family_id AND f.family_version = v.family_version"
            f" WHERE j.status NOT IN ({','.join('?' for _ in candidates.JOB_DONE)}) GROUP BY f.seed_id",
            candidates.JOB_DONE,
        )
    }
    picked = {
        r[0]: r[1]
        for r in ctx.db.q(
            "SELECT seed_id, COUNT(*) FROM rug_items WHERE decision = ? GROUP BY seed_id", (rug.DECISION_APPROVED,)
        )
    }
    pending = {
        r[0]: r[1]
        for r in ctx.db.q(
            "SELECT r.seed_id, COUNT(*) FROM rug_rows r LEFT JOIN rug_items i ON i.asset_id = r.asset_id"
            " WHERE r.record_id IS NOT NULL AND i.decision IS NULL GROUP BY r.seed_id"
        )
    }
    return {
        seed_id: candidates.mark_for(
            finished=not unfinished.get(seed_id),
            picked=int(picked.get(seed_id) or 0),
            accepted=bool(at),
            pending=int(pending.get(seed_id) or 0),
        )
        for seed_id, at in accepted.items()
    }


def _renames(ctx: Ctx) -> list[dict[str, str]]:
    marks = name_marks(ctx)
    out = []
    for r in ctx.db.q(
        "SELECT t.seed_id, t.table_id, t.table_name, n.name FROM rug_tables t"
        " LEFT JOIN seed_names n ON n.seed_id = t.seed_id"
        " WHERE t.table_id IS NOT NULL AND t.attempts < ? ORDER BY t.seed_id",
        (_MAX,),
    ):
        want = table_name(r["seed_id"], r["name"], marks.get(r["seed_id"], ""))
        if r["table_name"] != want:
            out.append({"seed_id": r["seed_id"], "table_id": r["table_id"], "name": want})
    return out


def _sync_names(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """地毯表跟着任务名字和地毯选款状态改表名；失败记次数，满上限不再试。"""
    renamed = 0
    for item in _renames(ctx):
        app = table_registry.app_for(info, item["table_id"])
        try:
            api.call("PATCH", f"/bitable/v1/apps/{app}/tables/{item['table_id']}", json={"name": item["name"]})
        except _FAILURES as exc:
            reason = f"{type(exc).__name__}: {exc}"[:500]
            errors.append({"seed_id": item["seed_id"], "error": f"地毯表没改成名字：{reason}"})
            with ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE rug_tables SET attempts = attempts + 1, last_error = ?, updated_at = ? WHERE seed_id = ?",
                    (reason, now_iso(), item["seed_id"]),
                )
            continue
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE rug_tables SET table_name = ?, last_error = NULL, updated_at = ? WHERE seed_id = ?",
                (item["name"], now_iso(), item["seed_id"]),
            )
        # 周表格的编辑者权限按表名记，改名后给新表名补可编辑
        books.grant_editor_edit(ctx, api, app, item["name"])
        renamed += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return renamed


# ---------------------------------------------------------------- 归档后挪表


def pending_moves(ctx: Ctx) -> list[dict[str, Any]]:
    """地毯表要挪的：任务归档了还在家里的、调出了还在归档文件夹里的（失败满上限的不再试）。"""
    if not shelf.enabled(ctx):
        return []
    out = []
    for r in ctx.db.q(
        "SELECT s.seed_id, s.state, t.table_id, t.folder_state, t.folder_attempts FROM seed_shelf s"
        " JOIN rug_tables t ON t.seed_id = s.seed_id WHERE t.table_id IS NOT NULL ORDER BY s.seed_id"
    ):
        want = shelf.FOLDER_IN if r["state"] == shelf.STATE_ARCHIVED else shelf.FOLDER_ROOT
        if want != (r["folder_state"] or shelf.FOLDER_ROOT) and int(r["folder_attempts"] or 0) < _MAX:
            out.append({"seed_id": r["seed_id"], "table_id": r["table_id"], "want": want})
    return out


def _mark_folder(ctx: Ctx, seed_id: str, *, state: str | None = None, error: str | None = None) -> None:
    with ctx.db.tx() as conn:
        if state:
            conn.execute(
                "UPDATE rug_tables SET folder_state = ?, folder_attempts = 0, folder_error = NULL, updated_at = ?"
                " WHERE seed_id = ?",
                (state, now_iso(), seed_id),
            )
            log_event(conn, seed_id, "rug_table_moved", {"to": state})
        else:
            conn.execute(
                "UPDATE rug_tables SET folder_attempts = folder_attempts + 1, folder_error = ?, updated_at = ?"
                " WHERE seed_id = ?",
                ((error or "")[:300], now_iso(), seed_id),
            )


def _sync_shelf(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> int:
    """归档了的任务把地毯表挪进上传人的「张三 10-26 已归档」（同毛毯表，books.move_archive），调出了挪回它的家。"""
    moved = 0
    for item in pending_moves(ctx):
        try:
            day = books.table_day(ctx, item["table_id"])
            if not day:
                raise KeyError("地毯表不在每周选款表里")
            if item["want"] == shelf.FOLDER_IN:
                books.move_archive(ctx, api, day["day"], item["table_id"], item["seed_id"])
            else:
                books.move_home(ctx, api, day["day"], item["table_id"], item["seed_id"])
        except _FAILURES as exc:
            reason = f"{type(exc).__name__}: {exc}"[:300]
            _mark_folder(ctx, item["seed_id"], error=reason)
            errors.append({"seed_id": item["seed_id"], "error": f"地毯表没挪成：{reason}"})
            continue
        _mark_folder(ctx, item["seed_id"], state=item["want"])
        moved += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return moved


# ---------------------------------------------------------------- 同步入口


def has_work(ctx: Ctx) -> bool:
    """地毯表要建、要补行 / 列 / 公式、表顶、选款结果、店铺勾与货号、镜像列、表名、挪表的（只查库）。"""
    if not enabled(ctx):
        return False
    return bool(
        _creates_pending(ctx)
        or _mirror_pending(ctx)
        or _columns_pending(ctx)
        or _repairs_pending(ctx)
        or _rows_pending(ctx)
        or _top_work(ctx)
        or _state_changes(ctx)
        or _cell_changes(ctx)
        or _mirror_changes(ctx)
        or _renames(ctx)
        or pending_moves(ctx)
    )


def sync(ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]) -> dict[str, int]:
    """表格同步里做一遍地毯表（candidates._sync_locked 持有租约时调）：开关打开以后的新任务要地毯表 → 建表 → 毛毯表补镜像列
    → 后加的地毯店列、公式里的表 id → 补行 → 表顶 → 选款结果 → 店铺勾与货号 → 镜像列 → 表名 → 挪表。返回各做了几处
    （没事做的不出现）。"""
    if not enabled(ctx):
        return {}
    out: dict[str, int] = {}
    wanted = rug.auto_want(ctx)
    if wanted:
        out["wanted"] = len(wanted)
    for key, step in (
        ("tables_created", _sync_creates),
        ("mirrored", _sync_mirror_tables),
        ("columns", _sync_columns),
        ("repaired", _sync_repairs),
        ("added", _add_rows),
        ("top", _sync_top),
        ("updated", _sync_states),
        ("store_cells", _sync_cells),
        ("mirrors", sync_mirrors),
        ("renamed", _sync_names),
        ("moved", _sync_shelf),
    ):
        done = step(ctx, api, info, errors)
        if done:
            out[key] = done
    return out


def reset_attempts(ctx: Ctx) -> None:
    """table sync --retry：地毯表建表 / 改名、行、表顶、公式、镜像列的失败次数清零（挪表的由 shelf.reset_folder_attempts 清）。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE rug_rows SET attempts = 0 WHERE attempts > 0")
        conn.execute("UPDATE rug_tables SET attempts = 0 WHERE attempts > 0")
    for key in (TABLES_META_KEY, MIRROR_META_KEY, TOP_META_KEY):
        meta = _meta(ctx, key)
        if meta.get("attempts"):
            meta["attempts"] = {}
            meta.pop("error", None)
            _save_meta(ctx, meta, key)


# ---------------------------------------------------------------- 勾地毯店


def _mirrored_ticks(ctx: Ctx) -> dict[str, set[str]]:
    """各行程序上次照店铺记录写成勾着的地毯店：{record_id: {店铺 key}}（回读到这些勾不算人新勾的）。"""
    by_column = columns(ctx)
    out: dict[str, set[str]] = {}
    for r in ctx.db.q("SELECT record_id, value FROM rug_codes"):
        values = loads(r["value"], {}) or {}
        out[r["record_id"]] = {by_column[c].key for c, v in values.items() if v is True and c in by_column}
    return out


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
    """回读到的地毯表候选行（rows：{asset_id, record_id}）按地毯结论处理。还没定的勾了地毯店或「选中」：开着犹豫期记下等到点
    （store_tick_pending），missed（巡检补漏掉的事件）或没有犹豫期当场 queue；地毯选中的行：先认取消的勾（_unticks），再把
    新勾的店当场 queue。程序照店铺记录写在这一行的勾不算新勾。"""
    errors: list[dict[str, str]] = []
    found = rug.items(ctx, [r["asset_id"] for r in rows])
    current = _current_keys(ctx, found)
    mirrored_ = _mirrored_ticks(ctx)
    waiting = {
        r["record_id"]
        for r in ctx.db.q("SELECT record_id FROM store_tick_pending WHERE table_id = ?", (table_id,))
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
        check = _ticked(values.get(CHECK_FIELD))
        decision = (found.get(row["asset_id"]) or {}).get("decision")
        who = got.get("by") or by
        if decision is None:
            if (keys or check) and not (missed and row["record_id"] in waiting):
                item = pending.setdefault(row["asset_id"], {"keys": set(), "records": [], "by": who})
                item["keys"] |= keys
                item["records"].append(row["record_id"])
                if missed and got.get("at"):
                    item["at"] = candidate_stores._earliest(item.get("at"), got["at"])
        elif decision == rug.DECISION_APPROVED:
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
            out["pending"] = candidate_stores._remember_pending(ctx, table_id, pending)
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
    # 选款结果、店铺勾和货号、镜像列交给表格同步写
    feishu_table.kick(ctx)
    return out


def apply_ticks(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, rows: list[dict[str, Any]], *, by: str
) -> dict[str, Any]:
    """记录变更事件里改了的地毯表候选行：回读，按地毯结论处理（_handle）。"""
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
            reason="地毯候选表里取消了地毯店的勾",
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
    去掉以后一家地毯店都不剩、「选中」也没勾的改成地毯没选中（rug_canvas.cancel）；keep 里的这一次还勾了新店（换店）不撤。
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
                        candidate_stores.RETICK_NOTE.format(label=store_.label),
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
            records = [r["record_id"] for r in rows if r["asset_id"] == source_id]
            if any(_ticked(((seen.get(r) or {}).get("fields") or {}).get(CHECK_FIELD)) for r in records):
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
    """犹豫期到点的地毯表勾（candidate_stores.process_pending 回读好了交过来）：仍勾着地毯店或「选中」的 queue（keys 是这时
    勾着的地毯店，at 是第一次看到勾的时刻，确认人是勾的人），取消了的丢掉（记一条轨迹）。这些犹豫期记录都删掉。
    犹豫期里地毯关掉了（rug.enabled）的都丢掉、不交扩图。"""
    out: dict[str, Any] = {"selected": [], "withdrawn": [], "errors": []}
    found = rug.items(ctx, [r["asset_id"] for r in items])
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in items:
        groups[r["asset_id"]].append(r)
    on = enabled(ctx)
    cols = present(ctx, table_id)
    for source_id, group in groups.items():
        if not on:
            out["withdrawn"].append(source_id)
            continue
        keys: set[str] = set()
        check = False
        for r in group:
            values = (seen.get(r["record_id"]) or {}).get("fields") or {}
            keys |= _picks(ctx, table_id, values, cols=cols)
            check = check or _ticked(values.get(CHECK_FIELD))
        decision = (found.get(source_id) or {}).get("decision")
        if decision in (None, rug.DECISION_APPROVED) and (keys or check):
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
                "DELETE FROM store_tick_pending WHERE table_id = ? AND record_id = ?", (r["table_id"], r["record_id"])
            )
        for source_id in out["withdrawn"]:
            trace.record(conn, source_id, "tick", to="withdrawn", source="table", reason="撤销窗口里取消了地毯店的勾")
    if out["selected"]:
        feishu_table.kick(ctx)
    return out


def poll_ticks(ctx: Ctx, api: feishu.Client, info: dict[str, Any], out: dict[str, Any]) -> None:
    """巡检兜底（candidate_stores.poll 里调）：整张读开着的地毯表（任务没归档、有地毯店列），漏掉的勾、取消的勾照样处理
    （还在犹豫期里的不提前定）。结果放进 out["rug"]。"""
    if not enabled(ctx):
        return
    archived = shelf.archived_seeds(ctx)
    have = present_by_table(ctx)
    found: dict[str, Any] = {}
    for table in ctx.db.q("SELECT seed_id, table_id FROM rug_tables WHERE table_id IS NOT NULL ORDER BY seed_id"):
        table_id = table["table_id"]
        if table["seed_id"] in archived or not have.get(table_id):
            continue
        try:
            records = cells.read_table(api, info, table_id)
        except _FAILURES as exc:
            out.setdefault("errors", []).append({"table_id": table_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        rows = [
            dict(r)
            for r in ctx.db.q(
                "SELECT asset_id, record_id FROM rug_rows WHERE seed_id = ? AND record_id IS NOT NULL",
                (table["seed_id"],),
            )
            if r["record_id"] in records
        ]
        part = _handle(ctx, api, info, table_id, rows, records, by=CONTROL_BY, missed=True)
        if "ignored" not in part:
            found[table["seed_id"]] = part
    if found:
        out["rug"] = found


# ---------------------------------------------------------------- 选款完成


def _reject(ctx: Ctx, source_id: str, seed_id: str, *, by: str, reason: str | None) -> None:
    """进表满 FRESH_MINUTES 分钟没勾的：地毯没选中（只改 rug_items，毛毯结论不动）。"""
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
    """地毯表「选款完成」：回读这张表的勾，还没定的勾了「选中」或任一地毯店的 queue（犹豫期里的也这时定，撤销窗口里的记录
    删掉），进表满 FRESH_MINUTES 分钟没勾的记成地毯没选中（「没选原因」存 rug_items.reason），刚进表的留到下次；地毯选中的行
    新勾的店当场加上。只改地毯结论（rug_items），记 rug_tables.accepted_at。"""
    table = table_of(ctx, seed_id)
    if not table or not table.get("table_id"):
        raise StageError(f"{seed_id} 还没有地毯候选表")
    table_id = table["table_id"]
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
    for row in rows:
        got = seen.get(row["record_id"])
        source_id = row["asset_id"]
        if got is None:
            out["not_in_table"].append(source_id)
            continue
        values = got.get("fields") or {}
        keys = _picks(ctx, table_id, values, cols=cols)
        check = _ticked(values.get(CHECK_FIELD))
        item = found.get(source_id) or {}
        decision = item.get("decision")
        try:
            if decision is None:
                if keys or check:
                    _queue(ctx, source_id, keys, by=by, note=ACCEPT_NOTE)
                    out["approved"].append(source_id)
                elif (row["synced_at"] or "") <= fresh_after:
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
    candidate_stores.forget_pending(ctx, out["approved"] + out["rejected"], table_id=table_id)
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
    return {**out, "table_url": table.get("url")}


def _local_time(ctx: Ctx) -> str:
    tz = ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))
    return f"{utcnow().astimezone(tz):%m-%d %H:%M}"


def _result_note(ctx: Ctx, result: dict[str, Any]) -> str:
    parts = [f"选中 {len(result['approved'])}", f"没选 {len(result['rejected'])}"]
    if result["fresh"]:
        parts.append(f"留到下次 {len(result['fresh'])}")
    if result["added"]:
        parts.append(f"加店 {len(result['added'])}")
    return f"上次选款完成 {_local_time(ctx)}：" + " · ".join(parts)


def _write_action(ctx: Ctx, api: feishu.Client, info: dict[str, Any], action: dict[str, Any], note: str) -> None:
    """按钮行取消勾（「选中」和地毯店的列）、备注写成 note（库里也记下）。"""
    table_id = action["table_id"]
    api.call(
        "PUT",
        f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records/{action['record_id']}",
        params={"user_id_type": "open_id"},
        json={"fields": {**_cleared(ctx, table_id), NOTE_FIELD: note}},
    )
    candidates._save_action(ctx, action["seed_id"], action["kind"], "", table_id, note=note)


def trigger(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], action: dict[str, Any], *, by: str, source: str
) -> dict[str, Any]:
    """地毯表「▶ 选款完成」勾上了：当场做完（accept），取消勾、结果写进备注。"""
    seed_id = action["seed_id"]
    try:
        result = accept(ctx, api, info, seed_id, by=by, source=source)
    except (StageError, *_FAILURES) as exc:
        with contextlib.suppress(*_FAILURES):
            _write_action(ctx, api, info, action, f"选款完成没成功（{_local_time(ctx)}）：{exc}"[:200])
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
    """地毯候选表的记录变更事件（candidates.control_event 按 table_id 认出来交过来）：候选行的勾交给 apply_ticks，
    「▶ 选款完成」勾着就当场做；program() 认出是应用机器人自己写的整批不处理。"""
    if not enabled(ctx):
        return {"ignored": "地毯关着（rug.enabled）：地毯候选表的勾先不处理"}
    ids = sorted({r for r in record_ids if r})
    if not ids:
        return {"ignored": "没有记录"}
    marks = ",".join("?" * len(ids))
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT r.asset_id, r.record_id FROM rug_rows r JOIN rug_tables t ON t.seed_id = r.seed_id"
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
    if not rows and not actions:
        return {"ignored": "改的不是地毯候选表的候选行或按钮行"}
    bot = program()
    if bot:
        return bot
    out: dict[str, Any] = {}
    with feishu.Client(ctx) as api:
        if rows:
            ticks = apply_ticks(ctx, api, info, table_id, rows, by=by)
            if "ignored" not in ticks:
                out["stores"] = ticks
        if actions:
            seen = candidate_stores._read_rows(api, info, table_id, [a["record_id"] for a in actions])
            for action in actions:
                got = seen.get(action["record_id"])
                if got and _row_checked(ctx, table_id, got.get("fields") or {}):
                    out["accept"] = trigger(ctx, api, info, action, by=got.get("by") or by, source="event")
    return out or {"ignored": "地毯店没有新勾或取消的勾，按钮行也没勾"}


def controls(ctx: Ctx) -> list[dict[str, Any]]:
    """巡检要回读的地毯表「▶ 选款完成」行。"""
    if not (enabled(ctx) and candidates.control_enabled(ctx)):
        return []
    return [
        dict(r)
        for r in ctx.db.q(
            "SELECT a.* FROM candidate_actions a JOIN rug_tables t ON t.seed_id = a.seed_id AND t.table_id = a.table_id"
            " WHERE a.kind = ? AND a.record_id IS NOT NULL ORDER BY a.seed_id",
            (KIND_ACCEPT,),
        )
    ]


def poll_controls(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """巡检兜底（candidates.poll_controls 里调）：回读地毯表的「▶ 选款完成」，勾着的（事件漏掉的）照样做。"""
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


# ---------------------------------------------------------------- 任务视图与状态


def seed_counts(ctx: Ctx) -> dict[str, dict[str, Any]]:
    """要地毯表的任务：{seed_id: {table（建好了没有）, error（还没建成时上次的原因）, pending（地毯表里待选）,
    approved / rejected（地毯结论）, canvas_active（在扩图）, ticks（地毯表犹豫期里的勾，按图计）}}。"""
    out: dict[str, dict[str, Any]] = {
        r["seed_id"]: {
            "table": bool(r["table_id"]),
            "error": None if r["table_id"] else r["last_error"],
            "pending": 0,
            "approved": 0,
            "rejected": 0,
            "canvas_active": 0,
            "ticks": 0,
        }
        for r in ctx.db.q("SELECT seed_id, table_id, last_error FROM rug_tables")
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
    for r in ctx.db.q(
        "SELECT t.seed_id, COUNT(DISTINCT p.asset_id) FROM store_tick_pending p"
        " JOIN rug_tables t ON t.table_id = p.table_id GROUP BY t.seed_id"
    ):
        if r[0] in out:
            out[r[0]]["ticks"] = int(r[1])
    return out


def status(ctx: Ctx) -> dict[str, Any]:
    """给 table status：开没开，各张地毯表（名字、链接、建表失败的原因），还有几件事没跟上。"""
    meta = _meta(ctx)
    return {
        "enabled": enabled(ctx),
        "columns": list(columns(ctx)),
        "tables": [
            {
                "seed_id": r["seed_id"],
                "table_id": r["table_id"],
                "name": r["table_name"],
                "link": table_link(ctx, r["seed_id"]),
                "accepted_at": r["accepted_at"],
                "wanted_by": r["wanted_by"],
                **({"error": r["last_error"]} if r["last_error"] else {}),
                **({"folder_error": r["folder_error"]} if r["folder_error"] else {}),
            }
            for r in ctx.db.q("SELECT * FROM rug_tables ORDER BY seed_id")
        ],
        "creates_pending": len(_creates_pending(ctx)) if enabled(ctx) else 0,
        "rows_pending": len(_rows_pending(ctx)),
        "mirror_pending": len(_mirror_pending(ctx)),
        "moves_pending": len(pending_moves(ctx)),
        "error": meta.get("error") or _meta(ctx, MIRROR_META_KEY).get("error") or _meta(ctx, TOP_META_KEY).get("error"),
    }


# ---------------------------------------------------------------- 清理


def rows_to_delete(ctx: Ctx, asset_ids: list[str], seeds: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """清理旧数据时（candidates.delete_rows）地毯这边跟着删的：这些图在地毯表里的行、整个任务删掉时的地毯表、两张表镜像列的
    记录。没有为 {}。"""
    ids = sorted(set(asset_ids))
    rows: list[dict[str, Any]] = []
    mirrors: list[str] = []
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        marks = ",".join("?" for _ in chunk)
        rows += [
            dict(r)
            for r in ctx.db.q(
                "SELECT r.asset_id, r.seed_id, r.record_id, t.table_id FROM rug_rows r"
                f" LEFT JOIN rug_tables t ON t.seed_id = r.seed_id WHERE r.asset_id IN ({marks})",
                tuple(chunk),
            )
        ]
        # 毛毯表这些行写过的「地毯已选」
        mirrors += [
            r["record_id"]
            for r in ctx.db.q(
                "SELECT m.record_id FROM category_mirrors m JOIN candidate_rows c ON c.record_id = m.record_id"
                f" WHERE c.asset_id IN ({marks})",
                tuple(chunk),
            )
        ]
    tables = [t for t in (table_of(ctx, s) for s in seeds) if t]
    if not rows and not tables and not mirrors:
        return {}
    return {"rows": rows, "tables": tables, "assets": ids, "mirrors": mirrors}


def delete_rows(ctx: Ctx, plan: dict[str, Any], errors: list[dict[str, str]]) -> dict[str, int]:
    """删掉 rows_to_delete 列出的地毯表行和地毯表（调用方持有选款表的同步租约），库里的记录照样删。"""
    whole = {t["seed_id"] for t in plan["tables"]}
    deleted = dropped = 0
    info = feishu_table.base(ctx)
    if info:
        with feishu.Client(ctx) as api:
            for row in plan["rows"]:
                if not row["record_id"] or not row["table_id"] or row["seed_id"] in whole:
                    continue
                path = f"/bitable/v1/apps/{table_registry.app_for(info, row['table_id'])}/tables/{row['table_id']}"
                try:
                    api.call("DELETE", f"{path}/records/{row['record_id']}")
                    deleted += 1
                except _FAILURES as exc:
                    errors.append({"asset_id": row["asset_id"], "error": f"{type(exc).__name__}: {exc}"[:300]})
            for table in plan["tables"]:
                if not table.get("table_id"):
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
            conn.execute(
                f"DELETE FROM candidate_actions WHERE seed_id = ? AND kind IN ({','.join('?' for _ in KINDS)})",
                (table["seed_id"], *KINDS),
            )
            conn.execute("DELETE FROM rug_tables WHERE seed_id = ?", (table["seed_id"],))
    return {"deleted": deleted, "tables": dropped}
