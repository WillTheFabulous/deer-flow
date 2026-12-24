"""候选表的店铺列（2026-10-28，开着 temu.enabled 时）：每家店一列勾选框，勾哪列就上哪家店，勾了任意一列就算选中；
旁边的「货号」由程序写（选完店铺就向 mooya 领号）。

- 列名是店铺的「label name」（如「3店 CozWeave H」）。新建的候选表建表时就带着（放在「选中」后面），之前建的表在同步时补上
  （加在最后，默认视图里按 layout() 摆到前面），补好的记在 meta candidates.stores：{"done": {table_id: [列名…]},
  "layout": {table_id: [列名…]}, "attempts": {table_id: 次数}, "error": …}。
- 「选中」列照旧在（聊天卡片里定的、不上这几家店的款还用得上），开着店铺列时默认视图里藏起来；按钮行勾任意一个勾选框都算点了按钮。
- 验收 / 提前出套图回读勾选时一起读店铺列：勾了任意一列的行算勾上；定为选中后记下勾的店铺（stores.choose，只加不减），
  当场领货号。
- 已经选中的款（2026-10-29）：在它的原图行或表顶的「套图 · IMG…」行勾店铺列，记录变更事件一到就记店铺、领货号、
  拉起上架准备（apply_ticks，不用再点按钮；巡检每 POLL_MINUTES 分钟回读一次兜底）。最近一套套图出完了、图位校验却过不了
  （10-26 前的老格式）的不收：取消这一行的店铺勾、备注写原因。
- 选中的行和它的套图行：店铺列和「货号」照店铺记录写（只写变了的，candidate_codes / candidate_scene_codes 记着上次写的）；
  没定店铺、也没写过的行不碰（可能是人刚勾的）。没选中的行在 candidates._sync_states 里连「选中」一起取消。
- 全自动（2026-10-30，`temu.auto.enabled`）：还没选的行勾了开着全自动的店，不用点按钮——等 `temu.auto.tick_grace_minutes`
  （缺省 5 分钟，犹豫期；记在 store_tick_pending）回读仍勾着，就定为选中（确认人是勾的人）、记店铺、领货号、交 mooya 出套图、
  由程序确认上架；勾的只有没开全自动的店时等「选款完成」。已经选中的款勾店铺同上（当场处理，没出过套图的也交出去）。
  犹豫期里点了「选款完成」的，按点的那一刻勾没勾定下来，撤销窗口里的记录跟着删掉（forget_pending）。
  定下来的选中时刻（store_listings.chosen_at）记人勾的那一刻（2026-11-10 起，事件到的时候；巡检补的按记录最后修改时间）。
  处理完以后人取消店铺勾（最后修改人是人）：这家店还没开始建箱就去掉（货号不回收），已经建箱 / 上了的把勾写回去。
  同一次里取消一家、勾了另一家（换店）：先认新勾，去掉旧店后不改成没选中，接着记新店。
- 程序自己写的格子（2026-11-10）：应用机器人的 open_id 也是 ou_ 开头，回读时最后修改人是它的按程序算（by 为空），
  事件操作人是它的整批不处理（candidates.control_event）。原图行和套图行上程序照店铺记录写的勾不算人新勾的（_mirrored）；
  程序写的行上勾没了、这家店还在的，删掉写过的记录，下次同步把勾写回去。
- 巡检（每 POLL_MINUTES 分钟）整张读开着的候选表：补漏掉的勾、处理到点的撤销窗口、认出取消的勾，人改的格子记日志（cells.py）。
- 「定制款」「不是定制」（custom_marks.py，2026-12-24）：按钮行上勾它也算点了按钮；巡检 poll 读回一张表后顺带交给它补漏掉的勾。
- 「2D 标签」（label2d.py，2026-11-10）：定为选中、给已选中的款新勾店铺时，_apply 在交套图之前回读原图行那一格记下
  （_label_choices → label2d.remember）；套图行上的勾不算。它不算店铺勾：只勾它不选中，但按钮行上勾它算点了按钮，
  cleared 也一起清掉。
- 地毯（2026-12-18 建，12-22 并进候选表，rug_tables.py）：这里只管毛毯店的列；同一张表上地毯店的列、「地毯结果」等归
  rug_tables。地毯的犹豫期另记在 rug_tick_pending，到点时 process_pending 接着毛毯的做（rug_tables.process_pending）；
  按钮行上勾任意一个勾选框都算，含地毯店的列（action_columns）；取消勾去店的规则（release_store）两边共用；巡检 poll 读回
  一张表后顺带交给地毯（rug_tables.poll_table）。12-19 起单独建的旧地毯表上的勾不处理（_NOT_LEGACY），等迁移搬走。
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

import httpx

from . import bg, custom_marks, feishu, feishu_table, label2d, lease, store, stores, table_registry, trace
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .util import dumps, iso, loads, now_iso, parse_iso, utcnow

META_KEY = "candidates.stores"
CODE_FIELD = "货号"
STORE_HELP = (
    "要上这家店就在这一列打勾（可以勾几家）。勾上马上出现在画册「已选中」和「N店已选」里。还没选的款：勾了 5 分钟后"
    "自动定为选中，按勾的店铺领货号、出套图、上架（这 5 分钟里「待选」里也还在），5 分钟内取消勾算撤销"
    "（没开全自动的店要等点「选款完成」）。已经选中的款（这一行或表顶它的「套图」行）：勾了当场领货号、"
    "上这家店；取消勾（在「N店已选」画册里最顺手）就去掉这家店，已经建进妙手 / 上架了的去不掉、勾会写回去；"
    "全部店都去掉的款改成没选中（没出完的套图停掉，「选中的款」删掉这一行），之后再勾不算。"
    "10-26 前的老格式套图不能自动上架，勾了会被取消。"
)
# 已经建箱 / 上了的店取消不了：勾写回去，备注里写一句（label 是店铺的 label）
RETICK_NOTE = "{label}已经建进妙手 / 上架了，去不掉，勾写回去了"
# 店铺全去掉的款改成没选中（review.withdraw 的 note，也写进备注）
WITHDRAW_NOTE = "候选表里去掉了全部店铺，改成没选中"
# `review restore` 恢复被程序误改的选中时，候选表备注里换上的话（{day} 是恢复那天的本地 MM-DD）
RESTORE_NOTE = "程序误改成没选中，{day} 已恢复"
# 已经选中的款勾店铺：巡检多久回读一次兜底（事件漏掉的勾）
POLL_MINUTES = 30
TICKS_META = "candidates.store_ticks"
# 全自动时勾店铺定为选中写的备注（review 的 note）
AUTO_TICK_NOTE = "候选表里勾了店铺（全自动上架）"
# 撤销窗口里的勾：后台 `table ticks` 最多守这么久（窗口一般 5 分钟）
TICKS_WATCH_MINUTES = 20
OLD_FORMAT_NOTE = "这套套图是 10-26 前的老格式（没有交付清单，不是点缀版 10 张），不能自动上架"
CODE_HELP = "程序写：选完店铺后 mooya 按店铺前缀续的货号（如 FLow0006 / Deer0006），也是套图交付包的名字。"
# 按钮行的说明里「选中」换成这个（开着店铺列时「选中」藏起来了）
ANY_CHECK = "任意一个勾选框"
_PAGE = 500
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)


def enabled(ctx: Ctx) -> bool:
    return stores.enabled(ctx)


def column_map(ctx: Ctx) -> dict[str, stores.Store]:
    """列名 → 店铺（关着时为空）。"""
    return stores.column_stores(ctx) if enabled(ctx) else {}


def specs(ctx: Ctx) -> list[dict[str, Any]]:
    """店铺列和「货号」列（关着时为空）。"""
    cols = list(column_map(ctx))
    if not cols:
        return []
    return [
        *(
            {"field_name": col, "type": 7, "description": {"disable_sync": True, "text": STORE_HELP}}
            for col in cols
        ),
        {"field_name": CODE_FIELD, "type": 1, "description": {"disable_sync": True, "text": CODE_HELP}},
    ]


def _meta(ctx: Ctx) -> dict[str, Any]:
    return loads(ctx.db.get_meta(META_KEY), None) or {}


def _save_meta(ctx: Ctx, meta: dict[str, Any]) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, META_KEY, dumps(meta))


def mark_done(ctx: Ctx, table_id: str, names: list[str]) -> None:
    """这张候选表已经有这几列（建表时带着，或补上了）。"""
    meta = _meta(ctx)
    done = meta.setdefault("done", {})
    done[table_id] = sorted({*(done.get(table_id) or []), *names})
    attempts = meta.get("attempts") or {}
    attempts.pop(table_id, None)
    meta["attempts"] = attempts
    if not attempts:
        meta.pop("error", None)
    _save_meta(ctx, meta)


def _present(columns: Iterable[str], have: Iterable[str] | None) -> list[str]:
    """columns 里这张表已经有的（照 columns 的先后）。"""
    got = set(have or [])
    return [c for c in columns if c in got]


def present(ctx: Ctx, table_id: str) -> list[str]:
    """这张表里已经有的店铺列（按店铺配置的先后）；关着时为空。每次都整份读元数据（上千张表一份 JSON）：
    逐表、逐行的循环在循环外用 present_by_table 或先取好这张表的。"""
    return _present(column_map(ctx), (_meta(ctx).get("done") or {}).get(table_id))


def present_by_table(ctx: Ctx) -> dict[str, list[str]]:
    """各张表已经有的店铺列：{table_id: [列名…]}（同 present，一次读完给逐表判断用）；关着时为空。"""
    columns = list(column_map(ctx))
    if not columns:
        return {}
    return {table_id: _present(columns, have) for table_id, have in (_meta(ctx).get("done") or {}).items()}


def has_code_column(ctx: Ctx, table_id: str) -> bool:
    return enabled(ctx) and CODE_FIELD in set((_meta(ctx).get("done") or {}).get(table_id) or [])


def pending_tables(ctx: Ctx) -> list[dict[str, str]]:
    """开着店铺列时还缺店铺列 / 货号列的候选表（失败满上限的不再试）：[{seed_id, table_id}]。"""
    names = {s["field_name"] for s in specs(ctx)}
    if not names:
        return []
    meta = _meta(ctx)
    done = meta.get("done") or {}
    attempts = meta.get("attempts") or {}
    return [
        {"seed_id": r["seed_id"], "table_id": r["table_id"]}
        for r in ctx.db.q("SELECT seed_id, table_id FROM candidate_tables ORDER BY seed_id")
        if not names <= set(done.get(r["table_id"]) or [])
        and int(attempts.get(r["table_id"], 0)) < feishu_table.MAX_ATTEMPTS
    ]


def sync_columns(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]
) -> int:
    """给之前建的候选表补上店铺列和「货号」（加在最后）；失败记次数，满上限不再试。返回补了几张。"""
    from . import views  # 视图模块依赖表格模块，放到用时再导入

    fixed = 0
    wanted = specs(ctx)
    for item in pending_tables(ctx):
        table_id = item["table_id"]
        path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
        try:
            names = {f.get("field_name") for f in views.list_fields(api, info, table_id)}
            added = [s["field_name"] for s in wanted if s["field_name"] not in names]
            for spec in wanted:
                if spec["field_name"] in added:
                    api.call("POST", path, json=spec)
        except _FAILURES as exc:
            reason = f"{type(exc).__name__}: {exc}"[:300]
            errors.append({"seed_id": item["seed_id"], "error": reason})
            meta = _meta(ctx)
            attempts = meta.setdefault("attempts", {})
            attempts[table_id] = int(attempts.get(table_id, 0)) + 1
            meta["error"] = f"{item['seed_id']}：{reason}"
            _save_meta(ctx, meta)
            continue
        mark_done(ctx, table_id, [s["field_name"] for s in wanted])
        with ctx.db.tx() as conn:
            log_event(conn, item["seed_id"], "candidate_store_columns_added", {"table_id": table_id, "added": added})
        fixed += 1
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    return fixed


# ---------------------------------------------------------------- 视图与按钮行


def layout(
    ctx: Ctx,
    table_id: str,
    base: Any,
    *,
    check_field: str,
    beside: tuple[str, ...] = (),
    columns: list[str] | None = None,
    code_column: bool | None = None,
    code_field: str = CODE_FIELD,
) -> Any:
    """这张表默认视图的列先后：有店铺列时店铺列和「货号」排在缩略图后面，「选中」藏起来；三个画册的卡片放店铺列
    （画册「全部画册」「已选中」再放「货号」）；每家店一个画册「N店已选」（stores，卡片是这家店的勾和 beside）；公式列
    「算已选」也看店铺列的勾（picks）。beside 是紧跟店铺列的列（「2D 标签」：和店铺一起勾），每个画册的卡片上都放，
    不进 picks。columns / code_column / code_field：地毯那套画册（rug_tables）给地毯店的列、有没有货号列和它的列名
    （「地毯货号」），缺省看这张表的毛毯店。"""
    from . import views  # 同上

    cols = present(ctx, table_id) if columns is None else list(columns)
    if not cols:
        return base
    has_code = has_code_column(ctx, table_id) if code_column is None else code_column
    code = (code_field,) if has_code else ()
    front = tuple(n for n in base.front if n != check_field and n not in beside)

    def cards(names: tuple[str, ...] | None) -> tuple[str, ...]:
        return tuple(
            n for n in names or base.gallery or () if n != check_field and n not in beside
        )

    gallery, picked, whole = cards(base.gallery), cards(base.picked), cards(base.whole)
    return views.Layout(
        front=(*front[:2], *cols, *beside, *code, *front[2:]),
        known=frozenset({*base.known, *cols, code_field}),
        hidden=(*base.hidden, check_field),
        gallery=(*gallery[:1], *cols, *beside, *gallery[1:]),
        cover=base.cover,
        picked=(*picked[:1], *cols, *beside, *code, *picked[1:]),
        whole=(*whole[:1], *cols, *beside, *code, *whole[1:]),
        stores=tuple(cols),
        beside=tuple(beside),
        pick_field=base.pick_field,
        picks=(*base.picks, *cols),
    )


def layout_pending(ctx: Ctx, table_id: str) -> bool:
    """有店铺列、默认视图还没按店铺列摆过（或店铺变了）。"""
    return table_id in layouts_pending(ctx, [table_id])


def layouts_pending(ctx: Ctx, table_ids: Iterable[str] | None = None) -> set[str]:
    """同 layout_pending，一次读完元数据给逐表判断用：table_ids 里（缺省为记下有列的全部表）要重摆的表。"""
    columns = list(column_map(ctx))
    if not columns:
        return set()
    meta = _meta(ctx)
    done = meta.get("done") or {}
    laid = meta.get("layout") or {}
    out: set[str] = set()
    for table_id in done if table_ids is None else table_ids:
        cols = _present(columns, done.get(table_id))
        if cols and laid.get(table_id) != cols:
            out.add(table_id)
    return out


def layout_done(ctx: Ctx, table_id: str) -> None:
    meta = _meta(ctx)
    meta.setdefault("layout", {})[table_id] = present(ctx, table_id)
    _save_meta(ctx, meta)


def control_text(ctx: Ctx, text: str) -> str:
    """按钮行 / 交付包行的文字：开着店铺列时「选中」藏起来了，改成勾任意一个勾选框。"""
    if not column_map(ctx):
        return text
    return text.replace("「选中」", ANY_CHECK)


def check_columns(ctx: Ctx, table_id: str, check_field: str) -> tuple[str, ...]:
    """「选中」、这张表的毛毯店列和「2D 标签」（表里有这一列时）：毛毯的勾选框（没选中时一起取消）。"""
    return (check_field, *present(ctx, table_id), *label2d.columns(ctx, table_id))


def action_columns(ctx: Ctx, table_id: str, check_field: str) -> tuple[str, ...]:
    """按钮行 / 交付包行上算「点了按钮」的勾选框：毛毯的（check_columns），表里有定制那三列时再加「定制款」「不是定制」，
    表上有地毯这一层时再加地毯店的列（「全部」里地毯的列藏着，但人也可能在别处勾到）。取消按钮行的勾也按这一份。"""
    from . import rug_tables  # 地毯这一层依赖本模块，用时再导入

    return (
        *check_columns(ctx, table_id, check_field),
        *custom_marks.tick_columns(ctx, table_id),
        *rug_tables.present(ctx, table_id),
    )


def checked(
    ctx: Ctx,
    table_id: str,
    values: dict[str, Any],
    check_field: str,
    *,
    names: tuple[str, ...] | None = None,
) -> bool:
    """按钮行 / 交付包行勾没勾：「选中」、任意一个店铺列或「2D 标签」勾着（「任意一个勾选框」都算点了按钮）。
    原图行算不算选中看 picks（不含「2D 标签」）。names：逐行回读时在循环外用 check_columns 取好。"""
    from .downloads import _ticked

    names = check_columns(ctx, table_id, check_field) if names is None else names
    return any(_ticked(values.get(name)) for name in names)


def cleared(ctx: Ctx, table_id: str, check_field: str) -> dict[str, bool]:
    """把「选中」、这张表的店铺列和「2D 标签」（表里有这一列时）都取消的格子。"""
    return {name: False for name in check_columns(ctx, table_id, check_field)}


def picks(ctx: Ctx, table_id: str, values: dict[str, Any], *, columns: list[str] | None = None) -> list[str]:
    """一行勾了哪几家店（店铺 key，按配置先后）。columns：逐行回读时在循环外用 present 取好的这张表的店铺列。"""
    from .downloads import _ticked

    by_column = column_map(ctx)
    names = present(ctx, table_id) if columns is None else columns
    return [by_column[name].key for name in names if _ticked(values.get(name))]


# ---------------------------------------------------------------- 选店铺、领货号


def apply(ctx: Ctx, seed_id: str, picked: dict[str, list[str]], *, by: str) -> dict[str, Any]:
    """验收 / 提前出套图之后：这个任务里选中的行勾了哪几家店就记下（只加不减），再领货号。
    picked = {record_id: [店铺 key]}。返回 {chosen: {asset_id: [新加的店铺]}, codes}。"""
    if not enabled(ctx) or not picked:
        return {}
    rows = ctx.db.q(
        "SELECT c.asset_id, c.record_id FROM candidate_rows c JOIN assets a ON a.asset_id = c.asset_id"
        " WHERE c.seed_id = ? AND c.record_id IS NOT NULL AND a.human_decision = 'approved'",
        (seed_id,),
    )
    chosen: dict[str, list[str]] = {}
    for row in rows:
        keys = picked.get(row["record_id"]) or []
        if not keys:
            continue
        added = stores.choose(ctx, row["asset_id"], keys, by=by, source="table")
        if added:
            chosen[row["asset_id"]] = added
    out: dict[str, Any] = {"chosen": chosen}
    if chosen:
        out["codes"] = stores.allocate_codes(ctx, asset_ids=list(chosen))
    return out


# ---------------------------------------------------------------- 选中行的店铺列与货号


def _cells(
    ctx: Ctx,
    by_column: dict[str, stores.Store],
    columns: list[str],
    code_column: bool,
    listings: list[dict[str, Any]],
) -> dict[str, Any]:
    """一行该有的店铺列和「货号」：columns / code_column 是这张表有的列，listings 是这一款的店铺记录（by_asset 的一组）。"""
    keys = {r["store_key"] for r in listings}
    cells: dict[str, Any] = {name: by_column[name].key in keys for name in columns}
    if code_column:
        cells[CODE_FIELD] = stores.codes_text_of(ctx, listings) if keys else ""
    return cells


# 店铺列 / 货号照店铺记录写的两种行：原图行和表顶的「套图 · IMG…」行，各自记着上次写的值
_MIRRORS = (("candidate_rows", "candidate_codes"), ("candidate_scene_rows", "candidate_scene_codes"))


def _changes(ctx: Ctx) -> dict[str, list[dict[str, Any]]]:
    """选中的款的原图行和套图行里，店铺列 / 货号和该有的不一样的：
    {table_id: [{asset_id, seed_id, record_id, cells, value, cache}]}（cache 是记上次写的那张表）。
    has_work 也调它：元数据和店铺记录都在循环外读一次（线上三万多行，逐行读一轮要半个多小时，2026-12-21）。"""
    if not enabled(ctx):
        return {}
    by_column = column_map(ctx)
    done = _meta(ctx).get("done") or {}
    tables: dict[str, tuple[list[str], bool]] = {}
    out: dict[str, list[dict[str, Any]]] = {}
    for source, cache_table in _MIRRORS:
        rows = ctx.db.q(
            f"SELECT c.asset_id, c.seed_id, c.record_id, t.table_id FROM {source} c"
            " JOIN candidate_tables t ON t.seed_id = c.seed_id"
            " JOIN assets a ON a.asset_id = c.asset_id"
            " WHERE c.record_id IS NOT NULL AND a.human_decision = 'approved'"
        )
        groups = stores.by_asset(ctx, [r["asset_id"] for r in rows])
        cache = {r["asset_id"]: dict(r) for r in ctx.db.q(f"SELECT * FROM {cache_table}")}
        for row in rows:
            table_id = row["table_id"]
            if table_id not in tables:
                have = done.get(table_id)
                tables[table_id] = (_present(by_column, have), CODE_FIELD in set(have or []))
            columns, code_column = tables[table_id]
            if not columns:
                continue
            listings = groups.get(row["asset_id"]) or []
            keys = {r["store_key"] for r in listings}
            old = cache.get(row["asset_id"]) or {}
            same = old.get("record_id") == row["record_id"]
            if not keys and not same:
                # 没定店铺、也没写过：不碰（可能是人刚勾的，事件或下次点按钮时读）
                continue
            cells = _cells(ctx, by_column, columns, code_column, listings)
            value = dumps(cells)
            if same and old.get("value") == value:
                continue
            out.setdefault(row["table_id"], []).append(
                {**dict(row), "cells": cells, "value": value, "cache": cache_table}
            )
    return out


def _mirrored(ctx: Ctx) -> dict[str, set[str]]:
    """各行程序上次照店铺记录写成勾着的店：{record_id: {店铺 key}}。回读到这些勾不算人新勾的——原图行和套图行是同一款的
    两份镜像，人在其中一行取消了一家店，另一行还勾着，不能当成又勾上。"""
    by_column = column_map(ctx)
    out: dict[str, set[str]] = {}
    for _, cache_table in _MIRRORS:
        for r in ctx.db.q(f"SELECT record_id, value FROM {cache_table}"):
            cells = loads(r["value"], {}) or {}
            out[r["record_id"]] = {by_column[c].key for c, v in cells.items() if v is True and c in by_column}
    return out


def has_work(ctx: Ctx) -> bool:
    return bool(pending_tables(ctx)) or bool(_changes(ctx))


def sync_cells(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], errors: list[dict[str, str]]
) -> int:
    """选中的款的原图行和套图行：店铺列和「货号」写成店铺记录的样子（调用方持有选款表的同步租约）。返回写了几行。"""
    written = 0
    for table_id, items in _changes(ctx).items():
        path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records"
        done: list[dict[str, Any]] = []
        for i in range(0, len(items), _PAGE):
            chunk = items[i : i + _PAGE]
            try:
                api.call(
                    "POST",
                    f"{path}/batch_update",
                    params={"user_id_type": "open_id"},
                    json={"records": [{"record_id": c["record_id"], "fields": c["cells"]} for c in chunk]},
                )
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
                        errors.append({"asset_id": change["asset_id"], "error": f"{type(exc).__name__}: {exc}"[:300]})
            lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
        now = now_iso()
        with ctx.db.tx() as conn:
            for change in done:
                conn.execute(
                    f"INSERT INTO {change['cache']}(asset_id, record_id, value, updated_at) VALUES(?, ?, ?, ?)"
                    " ON CONFLICT(asset_id) DO UPDATE SET record_id = excluded.record_id, value = excluded.value,"
                    " updated_at = excluded.updated_at",
                    (change["asset_id"], change["record_id"], change["value"], now),
                )
        written += len(done)
    return written


# ---------------------------------------------------------------- 已经选中的款：表里勾店铺当场生效

_BATCH_GET = 100


def auto_on(ctx: Ctx) -> bool:
    """开着全自动（至少一家店）：还没选的行勾店铺也当场生效。"""
    from . import temu  # 上架模块依赖本模块，用时再导入

    return temu.auto_on(ctx)


def grace_minutes(ctx: Ctx) -> float:
    try:
        return max(0.0, float(ctx.setting("temu.auto.tick_grace_minutes", 5) or 0))
    except (TypeError, ValueError):
        return 5.0


def tick_targets(ctx: Ctx, table_id: str, record_ids: list[str]) -> list[dict[str, str]]:
    """这几条记录里，哪些是这张候选表上已经选中的款的原图行或套图行，以及（开着全自动时）还没选、在选款里的原图行：
    [{asset_id, record_id, row}]（row 是 design / scene / pending）。关着店铺列、这张表还没有店铺列时为空。"""
    ids = list(dict.fromkeys(r for r in record_ids if r))
    if not ids or not present(ctx, table_id):
        return []
    marks = ",".join("?" * len(ids))
    out: list[dict[str, str]] = []
    for source, kind in (("candidate_rows", "design"), ("candidate_scene_rows", "scene")):
        for r in ctx.db.q(
            f"SELECT c.asset_id, c.record_id FROM {source} c"
            " JOIN candidate_tables t ON t.seed_id = c.seed_id"
            " JOIN assets a ON a.asset_id = c.asset_id"
            f" WHERE t.table_id = ? AND a.human_decision = 'approved' AND c.record_id IN ({marks})",
            (table_id, *ids),
        ):
            out.append({"asset_id": r["asset_id"], "record_id": r["record_id"], "row": kind})
    if auto_on(ctx):
        for r in ctx.db.q(
            "SELECT c.asset_id, c.record_id FROM candidate_rows c"
            " JOIN candidate_tables t ON t.seed_id = c.seed_id"
            " JOIN reviews v ON v.subject_type = 'asset_selection' AND v.subject_id = c.asset_id AND v.status = 'open'"
            f" WHERE t.table_id = ? AND c.record_id IN ({marks})",
            (table_id, *ids),
        ):
            out.append({"asset_id": r["asset_id"], "record_id": r["record_id"], "row": "pending"})
    return out


def _read_rows(
    api: feishu.Client, info: dict[str, Any], table_id: str, record_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """回读几行：{record_id: {"fields", "by"}}（by 是最后修改人 feishu:ou_…，最后是程序写的为空）；表里已经没有的行不在结果里。"""
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records/batch_get"
    program = api.program_ids()
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(record_ids), _BATCH_GET):
        data = api.call(
            "POST",
            path,
            json={
                "record_ids": record_ids[i : i + _BATCH_GET],
                "user_id_type": "open_id",
                "automatic_fields": True,
            },
        )
        for item in data.get("records") or []:
            modifier = (item.get("last_modified_by") or {}).get("id")
            out[item["record_id"]] = {
                "fields": item.get("fields") or {},
                "by": f"feishu:{modifier}"
                if isinstance(modifier, str) and modifier.startswith("ou_") and modifier not in program
                else None,
            }
    return out


def _refusal(ctx: Ctx, asset_id: str) -> str | None:
    """这一款为什么不能在表里勾店铺：最近一套套图出完了，图位却对不上（老格式）；能勾为 None。
    套图还没出完、在等人工、没出成的照样收（记店铺、领号，上架备注写在等什么）。"""
    from . import scenes, temu_assets  # 都依赖本模块之外的表，用时再导入

    row = scenes.latest_sets(ctx, [asset_id]).get(asset_id)
    if row is None or row["status"] not in scenes.OK_FINAL:
        return None
    problems = temu_assets.slot_check(ctx, row["set_id"])
    if not problems:
        return None
    if any("交付清单是 0 张" in p for p in problems):
        return OLD_FORMAT_NOTE
    return f"套图图位对不上（{problems[0]}），不能自动上架"


def _enqueue_scenes(ctx: Ctx, asset_ids: list[str], *, by: str, retry_failed: bool = False) -> dict[str, Any]:
    """定了店铺的款里还没出过套图的交给 mooya（出过、在出的跳过；没出成的缺省不在这里重出，交给套图自愈；
    retry_failed 时停掉 / 没出成的也重出，`review restore` 恢复的款用）。"""
    from . import scenes  # 套图模块依赖本模块之外的很多表，用时再导入

    if not scenes.enabled(ctx) or not asset_ids:
        return {"enabled": scenes.enabled(ctx), "queued": 0}
    try:
        got = scenes.enqueue(ctx, by=by, asset_ids=asset_ids, retry_failed=retry_failed)
    except StageError as exc:
        return {"error": str(exc)[:300]}
    task = scenes.kick(ctx) if got["queued"] else None
    return {
        "queued": len(got["queued"]),
        "skipped": len(got["skipped"]),
        "sync_task": (task or {}).get("task_id"),
    }


def _label_choices(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    asset_ids: list[str],
    *,
    errors: list[dict[str, str]],
) -> dict[str, bool]:
    """这几款原图行此刻「2D 标签」勾没勾：{asset_id: 勾没勾}（套图行上的勾不算）。表里还没有这一列、或这几款最近一套
    在出 / 出完了（记下的不再改）时不读表；回读失败记进 errors、这几款不记（交套图时按没勾）。"""
    from . import scenes  # 套图模块依赖本模块之外的很多表，用时再导入

    if not label2d.columns(ctx, table_id) or not asset_ids:
        return {}
    latest = scenes.latest_sets(ctx, asset_ids)
    open_ids = [
        a for a in asset_ids if (latest.get(a) or {}).get("status") not in (*scenes.ACTIVE, *scenes.OK_FINAL)
    ]
    if not open_ids:
        return {}
    marks = ",".join("?" * len(open_ids))
    rows = {
        r["record_id"]: r["asset_id"]
        for r in ctx.db.q(
            f"SELECT asset_id, record_id FROM candidate_rows WHERE record_id IS NOT NULL AND asset_id IN ({marks})",
            tuple(open_ids),
        )
    }
    try:
        seen = _read_rows(api, info, table_id, list(rows))
    except _FAILURES as exc:
        errors.append({"asset_ids": ",".join(open_ids), "error": f"2D 标签没读到：{type(exc).__name__}: {exc}"[:300]})
        return {}
    return {asset_id: label2d.ticked((seen.get(rid) or {}).get("fields")) for rid, asset_id in rows.items() if rid in seen}


def _apply(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    picked: dict[str, dict[str, Any]],
    *,
    errors: list[dict[str, str]],
) -> dict[str, Any]:
    """picked = {asset_id: {"keys": {店铺 key}, "records": [record_id], "by": 人}}：不能上的取消勾写备注，
    能上的记店铺（只加不减）、领货号、记下原图行的「2D 标签」（_label_choices，没在出 / 出完套图的才记）、
    还没出过套图的交给 mooya、拉起上架准备（全自动的店由程序确认上架），再把两行和「选中的款」写成店铺记录的样子。"""
    from . import temu  # 上架模块依赖本模块，用时再导入
    from .candidates import NOTE_FIELD

    out: dict[str, Any] = {"chosen": {}, "refused": {}}
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records"
    approved = _approved(ctx, list(picked))
    for asset_id, item in picked.items():
        if asset_id not in approved:
            # 已经不是选中的款（如这一次刚因为店铺全去掉改成没选中）：勾店铺不算，不写店铺记录
            continue
        reason = _refusal(ctx, asset_id)
        if reason:
            for record_id in item["records"]:
                try:
                    api.call(
                        "PUT",
                        f"{path}/{record_id}",
                        params={"user_id_type": "open_id"},
                        json={"fields": {**{c: False for c in present(ctx, table_id)}, NOTE_FIELD: reason}},
                    )
                except _FAILURES as exc:
                    errors.append({"asset_id": asset_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
            out["refused"][asset_id] = reason
            with ctx.db.tx() as conn:
                log_event(conn, asset_id, "store_tick_refused", {"by": item["by"], "reason": reason})
                trace.record(conn, asset_id, "tick", to="refused", actor=item["by"], source="table", reason=reason)
            continue
        added = stores.choose(ctx, asset_id, sorted(item["keys"]), by=item["by"], source="table", at=item.get("at"))
        if added:
            out["chosen"][asset_id] = added
    if out["chosen"]:
        ids = list(out["chosen"])
        out["codes"] = stores.allocate_codes(ctx, asset_ids=ids)
        by = next(iter(picked.values()))["by"]
        # 选中这一刻原图行的「2D 标签」：交套图时按它选预设（先记再入队）
        out["label_2d"] = label2d.remember(
            ctx, _label_choices(ctx, api, info, table_id, ids, errors=errors), by=by, source="table"
        )
        out["scenes"] = _enqueue_scenes(ctx, ids, by=by)
        confirmed = temu.auto_confirm(ctx, ids)
        if confirmed.get("queued"):
            out["confirmed"] = confirmed["queued"]
        # 「选中的款」先写上店铺和货号；上架图和标题由后台 temu sync 准备，好了再写上架标题
        out["selected"] = temu.write_now(ctx, ids)
        out["prepare"] = bool(temu.kick(ctx))
    # 两行的店铺列和货号：拿得到选款表同步租约当场写，拿不到交给下一次表格同步
    if lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS):
        try:
            out["cells"] = sync_cells(ctx, api, info, errors)
            # 有地毯列的候选表：「毛毯已选」标签跟着刷新（没有地毯列时什么都不写）
            from . import rug_tables  # 地毯这一层依赖本模块，用时再导入

            rug_tables.sync_mirrors(ctx, api, info, errors)
        finally:
            lease.drop(ctx, feishu_table.LEASE_KEY)
    else:
        feishu_table.kick(ctx)
        out["cells"] = "等下一次表格同步"
    return out


def _approved(ctx: Ctx, asset_ids: list[str]) -> set[str]:
    """这几款里现在是选中的（assets.human_decision = approved）。"""
    out: set[str] = set()
    for i in range(0, len(asset_ids), 500):
        chunk = asset_ids[i : i + 500]
        out |= {
            r["asset_id"]
            for r in ctx.db.q(
                f"SELECT asset_id FROM assets WHERE human_decision = 'approved' AND asset_id IN ({','.join('?' * len(chunk))})",
                tuple(chunk),
            )
        }
    return out


def _select(ctx: Ctx, picked: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """还没选的行勾了店铺（全自动）：定为选中，确认人是勾的人。返回（定下来的那些，没定成的 [{asset_id, reason}]）。
    已经被别处定成选中的照样往下走；已经定了不要 / 正在修改的不动。"""
    from . import review  # 审核模块依赖表格模块，用时再导入

    done: dict[str, dict[str, Any]] = {}
    failed: list[dict[str, str]] = []
    for asset_id, item in picked.items():
        review_id = ctx.db.scalar(
            "SELECT review_id FROM reviews WHERE subject_type = 'asset_selection' AND subject_id = ? AND status = 'open'",
            (asset_id,),
        )
        if not review_id:
            if ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)) == "approved":
                done[asset_id] = item
            else:
                failed.append({"asset_id": asset_id, "reason": "这张已经定了（不要 / 在修改），勾店铺不算"})
            continue
        try:
            review.decide(ctx, review_id, "approved", by=item["by"], note=AUTO_TICK_NOTE)
        except review.ReviewError as exc:
            failed.append({"asset_id": asset_id, "reason": str(exc)[:200]})
            continue
        done[asset_id] = item
    return done, failed


def _pending_picks(
    ctx: Ctx, table_id: str, targets: list[dict[str, str]], seen: dict[str, dict[str, Any]], by: str
) -> dict[str, dict[str, Any]]:
    """还没选的行里勾了开着全自动的店的：{asset_id: {keys, records, by, at}}（keys 是勾的全部店，没开全自动的也一起记；
    at 是回读到的最后修改时间，巡检补漏掉的勾时当作勾的时刻，没有就不带）。"""
    from . import temu  # 上架模块依赖本模块，用时再导入

    auto_keys = temu.auto_stores(ctx)
    columns = present(ctx, table_id)
    out: dict[str, dict[str, Any]] = {}
    for target in targets:
        if target["row"] != "pending":
            continue
        got = seen.get(target["record_id"]) or {}
        ticked = set(picks(ctx, table_id, got.get("fields") or {}, columns=columns))
        if not ticked & auto_keys:
            continue
        item = out.setdefault(target["asset_id"], {"keys": set(), "records": [], "by": got.get("by") or by})
        item["keys"].update(ticked)
        item["records"].append(target["record_id"])
        if got.get("at"):
            item["at"] = _earliest(item.get("at"), got["at"])
    return out


def _earliest(*stamps: str | None) -> str | None:
    """几个时间戳里最早的那个（写法不同的也按时刻比）；都空为 None。"""
    moments = [(when, s) for s in stamps if s and (when := parse_iso(s)) is not None and when.tzinfo is not None]
    return min(moments)[1] if moments else None


def _select_and_apply(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    pending: dict[str, dict[str, Any]],
    *,
    errors: list[dict[str, str]],
) -> dict[str, Any]:
    selected, failed = _select(ctx, pending)
    out = _apply(ctx, api, info, table_id, selected, errors=errors) if selected else {"chosen": {}, "refused": {}}
    out["selected_rows"] = sorted(selected)
    if failed:
        out["not_selected"] = failed
    return out


def apply_ticks(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    targets: list[dict[str, str]],
    *,
    by: str,
) -> dict[str, Any]:
    """记录变更事件里改了勾选框的行（tick_targets 认出来的）：回读，按款处理。已经选中的款：先认出新勾的店（程序照店铺记录
    写在这一行的勾不算新勾），再把取消了的店按 _unticks 去掉（开着全自动时；全去掉、又没勾新店的改成没选中，换店不撤回），
    最后把新勾的店当场记下（_apply）；还没选的款（全自动）：撤销窗口开着时记下等到点（store_tick_pending + 后台
    `table ticks`），没开就当场定为选中再处理。已经记下的店铺不再处理（程序自己写这两行的勾也会发事件）。"""
    seen = _read_rows(api, info, table_id, [t["record_id"] for t in targets])
    errors: list[dict[str, str]] = []
    have = {
        a: {r["store_key"] for r in items}
        for a, items in stores.by_asset(ctx, [t["asset_id"] for t in targets]).items()
    }
    mirrored = _mirrored(ctx)
    columns = present(ctx, table_id)
    picked: dict[str, dict[str, Any]] = {}
    for target in targets:
        if target["row"] == "pending":
            continue
        got = seen.get(target["record_id"]) or {}
        keys = (
            set(picks(ctx, table_id, got.get("fields") or {}, columns=columns))
            - have.get(target["asset_id"], set())
            - mirrored.get(target["record_id"], set())
        )
        if not keys:
            continue
        item = picked.setdefault(target["asset_id"], {"keys": set(), "records": [], "by": got.get("by") or by})
        item["keys"].update(keys)
        item["records"].append(target["record_id"])
    gone: dict[str, Any] = {"removed": {}, "reticked": [], "withdrawn": [], "healed": []}
    if auto_on(ctx):
        gone = _unticks(
            ctx,
            api,
            info,
            table_id,
            [t for t in targets if t["row"] != "pending"],
            seen,
            errors=errors,
            keep=set(picked),
        )
    pending = _pending_picks(ctx, table_id, targets, seen, by)
    untick = bool(gone["removed"] or gone["reticked"] or gone["healed"])
    if not picked and not pending and not untick:
        return {"ignored": "店铺列没有新勾或取消的店", **({"errors": errors} if errors else {})}
    out = _apply(ctx, api, info, table_id, picked, errors=errors) if picked else {"chosen": {}, "refused": {}}
    if untick:
        out["unticked"] = gone
        _after_unticks(ctx, [gone])
    if pending:
        if grace_minutes(ctx) > 0:
            out["pending"] = _remember_pending(ctx, table_id, pending)
            task = kick_ticks(ctx)
            if task:
                out["ticks_task"] = task["task_id"]
        else:
            part = _select_and_apply(ctx, api, info, table_id, pending, errors=errors)
            out["chosen"].update(part["chosen"])
            out["refused"].update(part["refused"])
            out["selected_rows"] = part["selected_rows"]
            if part.get("not_selected"):
                out["not_selected"] = part["not_selected"]
    if errors:
        out["errors"] = errors
    return out


# ---------------------------------------------------------------- 撤销窗口（store_tick_pending）


def _remember_pending(ctx: Ctx, table_id: str, pending: dict[str, dict[str, Any]]) -> list[str]:
    """勾了店铺、还在撤销窗口里的行记下来（再勾一次不延后到点时间，换了店铺照新的记）。返回这些款。"""
    now = utcnow()
    due = iso(now + dt.timedelta(minutes=grace_minutes(ctx)))
    with ctx.db.tx() as conn:
        for asset_id, item in pending.items():
            for record_id in item["records"]:
                conn.execute(
                    "INSERT INTO store_tick_pending(table_id, record_id, asset_id, keys_json, ticked_by, first_seen_at,"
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


# 还没迁过来的旧地毯表（12-19 起单独建的）上的勾：等 rug_tables.merge_legacy 搬走，这里不处理
_NOT_LEGACY = (
    " AND table_id NOT IN (SELECT t.table_id FROM rug_tables t LEFT JOIN candidate_tables b ON b.seed_id = t.seed_id"
    " WHERE t.table_id IS NOT NULL AND (b.table_id IS NULL OR b.table_id <> t.table_id))"
)


def has_pending(ctx: Ctx) -> bool:
    """有撤销窗口里的勾（毛毯的 store_tick_pending，地毯的 rug_tick_pending）。"""
    from . import rug_tables  # 地毯这一层依赖本模块，用时再导入

    return bool(ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending WHERE 1 = 1" + _NOT_LEGACY)) or (
        rug_tables.has_pending(ctx)
    )


def forget_pending(ctx: Ctx, asset_ids: list[str], *, table_id: str) -> int:
    """这几款的毛毯在这张表上已经定了（犹豫期里点了「选款完成」）：毛毯撤销窗口里的记录删掉，到点不再处理；地毯的犹豫期勾
    （rug_tick_pending）不动。返回删了几条。"""
    ids = sorted(set(asset_ids))
    if not ids:
        return 0
    removed = 0
    with ctx.db.tx() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            cur = conn.execute(
                f"DELETE FROM store_tick_pending WHERE table_id = ? AND asset_id IN ({','.join('?' * len(chunk))})",
                (table_id, *chunk),
            )
            removed += max(0, int(getattr(cur, "rowcount", 0) or 0))
    return removed


def pending_due(ctx: Ctx) -> bool:
    from . import rug_tables  # 地毯这一层依赖本模块，用时再导入

    return bool(
        ctx.db.scalar("SELECT COUNT(*) FROM store_tick_pending WHERE due_at <= ?" + _NOT_LEGACY, (now_iso(),))
    ) or rug_tables.pending_due(ctx)


def kick_ticks(ctx: Ctx) -> dict[str, Any] | None:
    """有撤销窗口里的勾、又没有守着的后台进程时，拉起 `podctl table ticks`（到点回读、处理）。"""
    if not has_pending(ctx) or any(t["kind"] == "ticks" for t in bg.running(ctx)):
        return None
    return bg.spawn(ctx, ["table", "ticks"], kind="ticks")


def process_pending(ctx: Ctx) -> dict[str, Any]:
    """到点的勾：回读仍勾着（还勾着开着全自动的店）就定为选中、处理；取消了的丢掉（记一条轨迹）。接着做地毯的
    （rug_tables.process_pending，仍勾着地毯店的交扩图，结果在 rug 里）。"""
    from . import rug_tables  # 地毯这一层依赖本模块，用时再导入

    out = _process_blanket(ctx)
    rug_out = rug_tables.process_pending(ctx)
    if rug_out["due"]:
        out["rug"] = rug_out
    return out


def _process_blanket(ctx: Ctx) -> dict[str, Any]:
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT * FROM store_tick_pending WHERE due_at <= ?" + _NOT_LEGACY + " ORDER BY due_at", (now_iso(),)
        )
    ]
    out: dict[str, Any] = {"due": len(rows), "selected": [], "withdrawn": [], "errors": []}
    if not rows:
        return out
    info = feishu_table.base(ctx) or {}
    if not info:
        return out
    by_table: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_table.setdefault(row["table_id"], []).append(row)
    with feishu.Client(ctx) as api:
        for table_id, items in by_table.items():
            try:
                seen = _read_rows(api, info, table_id, [r["record_id"] for r in items])
            except _FAILURES as exc:
                out["errors"].append({"table_id": table_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
                _bump_pending(ctx, items, str(exc))
                continue
            targets = [{"asset_id": r["asset_id"], "record_id": r["record_id"], "row": "pending"} for r in items]
            by = {r["asset_id"]: r.get("ticked_by") or "feishu:选款表" for r in items}
            # 选中时刻记人勾的那一刻（事件到的时候），不是犹豫期满的时候：23:55 以后勾的不算到第二天
            ticked_at: dict[str, str | None] = {}
            for r in items:
                ticked_at[r["asset_id"]] = _earliest(ticked_at.get(r["asset_id"]), r["first_seen_at"])
            pending = {
                a: {**item, "by": by.get(a) or item["by"], "at": ticked_at.get(a) or item.get("at")}
                for a, item in _pending_picks(ctx, table_id, targets, seen, "feishu:选款表").items()
            }
            withdrawn = sorted({r["asset_id"] for r in items} - set(pending))
            errors: list[dict[str, str]] = []
            if pending:
                part = _select_and_apply(ctx, api, info, table_id, pending, errors=errors)
                out["selected"] += part["selected_rows"]
                out["errors"] += errors
                out.setdefault("chosen", {}).update(part["chosen"])
            with ctx.db.tx() as conn:
                for r in items:
                    conn.execute(
                        "DELETE FROM store_tick_pending WHERE table_id = ? AND record_id = ?",
                        (r["table_id"], r["record_id"]),
                    )
                for asset_id in withdrawn:
                    trace.record(conn, asset_id, "tick", to="withdrawn", source="table", reason="撤销窗口里取消了店铺勾")
            out["withdrawn"] += withdrawn
    return out


def _bump_pending(ctx: Ctx, items: list[dict[str, Any]], error: str) -> None:
    """回读失败：一会儿再试；试了好几次还不行就丢掉（巡检整张表读时还会认出来）。"""
    with ctx.db.tx() as conn:
        for r in items:
            if int(r.get("attempts") or 0) + 1 >= feishu_table.MAX_ATTEMPTS:
                conn.execute(
                    "DELETE FROM store_tick_pending WHERE table_id = ? AND record_id = ?",
                    (r["table_id"], r["record_id"]),
                )
                continue
            conn.execute(
                "UPDATE store_tick_pending SET attempts = attempts + 1, last_error = ?, due_at = ?"
                " WHERE table_id = ? AND record_id = ?",
                (error[:300], iso(utcnow() + dt.timedelta(minutes=1)), r["table_id"], r["record_id"]),
            )


def watch_pending(ctx: Ctx, *, max_minutes: float = TICKS_WATCH_MINUTES) -> dict[str, Any]:
    """后台 `table ticks`：守着撤销窗口，到点处理，没有了就退出（最多守 max_minutes）。"""
    import time

    deadline = time.monotonic() + max_minutes * 60
    total: dict[str, Any] = {"selected": [], "withdrawn": [], "errors": [], "rounds": 0}
    while time.monotonic() < deadline:
        part = process_pending(ctx)
        total["rounds"] += 1
        for key in ("selected", "withdrawn", "errors"):
            total[key] += part.get(key) or []
        for key in ("selected", "withdrawn", "errors"):
            if (part.get("rug") or {}).get(key):
                total.setdefault("rug", {}).setdefault(key, []).extend(part["rug"][key])
        if not has_pending(ctx):
            break
        bg.step(ctx, "等撤销窗口到点")
        nxt = min(
            (
                when
                for when in (
                    parse_iso(ctx.db.scalar("SELECT MIN(due_at) FROM store_tick_pending WHERE 1 = 1" + _NOT_LEGACY)),
                    parse_iso(ctx.db.scalar("SELECT MIN(due_at) FROM rug_tick_pending")),
                )
                if when is not None
            ),
            default=None,
        )
        wait = 5.0 if nxt is None else max(1.0, min(30.0, (nxt - utcnow()).total_seconds() + 1))
        _sleep(wait)
    return total


def _sleep(seconds: float) -> None:
    import time

    time.sleep(seconds)


# ---------------------------------------------------------------- 巡检兜底


def poll_due(ctx: Ctx) -> bool:
    """到了回读候选表店铺列的时候（事件漏掉的勾、取消的勾、人改的格子），或有到点的撤销窗口。"""
    if not enabled(ctx):
        return False
    if pending_due(ctx):
        return True
    at = parse_iso((loads(ctx.db.get_meta(TICKS_META), None) or {}).get("polled_at"))
    return at is None or utcnow() - at >= dt.timedelta(minutes=POLL_MINUTES)


def _open_tables(ctx: Ctx) -> list[dict[str, str]]:
    """开着的候选表（任务没归档、表里有店铺列）：[{seed_id, table_id}]。"""
    archived = {
        r["seed_id"] for r in ctx.db.q("SELECT seed_id FROM seed_shelf WHERE state = 'archived'")
    }
    columns = present_by_table(ctx)
    return [
        {"seed_id": r["seed_id"], "table_id": r["table_id"]}
        for r in ctx.db.q("SELECT seed_id, table_id FROM candidate_tables ORDER BY seed_id")
        if r["seed_id"] not in archived and columns.get(r["table_id"])
    ]


def _candidate_ignore() -> set[str]:
    """候选表里程序写的列（不看人改）：选中、店铺列、2D 标签、「定制款」「不是定制」、没选原因、备注和人加的列以外的。"""
    from . import candidates  # 候选表模块依赖本模块，用时再导入

    names = {f["field_name"] for f in candidates.FIELDS}
    names -= {candidates.CHECK_FIELD, label2d.FIELD, candidates.REASON_FIELD, candidates.NOTE_FIELD}
    return names | {candidates.PACKAGE_FIELD, CODE_FIELD, candidates.PICK_FIELD, custom_marks.HINT_FIELD}


def _candidate_program(ctx: Ctx, table_id: str) -> Any:
    """候选表里程序上次写进各格的值：「选中」按选款结果，店铺列按 candidate_codes / candidate_scene_codes。"""
    from . import candidates, cells  # 都依赖本模块，用时再导入

    states = {
        r["record_id"]: r["state"]
        for r in ctx.db.q(
            "SELECT c.record_id, c.state FROM candidate_rows c JOIN candidate_tables t ON t.seed_id = c.seed_id"
            " WHERE t.table_id = ? AND c.record_id IS NOT NULL",
            (table_id,),
        )
    }
    written: dict[str, dict[str, Any]] = {}
    for cache in ("candidate_codes", "candidate_scene_codes"):
        for r in ctx.db.q(f"SELECT record_id, value FROM {cache}"):
            written[r["record_id"]] = loads(r["value"], {}) or {}

    def program(record_id: str, name: str) -> Any:
        if name == candidates.CHECK_FIELD and record_id in states:
            state = states[record_id]
            if state == candidates.STATE_APPROVED:
                return True
            if state in (candidates.STATE_REJECTED,):
                return None
            return cells.MISSING
        cached = written.get(record_id) or {}
        if name in cached:
            return cached[name]
        return cells.MISSING

    return program


def _cancel_remote(ctx: Ctx, listing: dict[str, Any], *, by: str) -> bool:
    """排队中、已经交给 mooya 的（temu.engine: mooya）先在 mooya 取消；取消不了（mooya 那边已经建箱）返回 False。"""
    from . import mooya_listing, temu  # 上架模块依赖本模块，用时再导入

    if listing["state"] != "queued" or not temu._mooya_engine(ctx):
        return True
    return mooya_listing.cancel(ctx, listing, by=by)


def release_store(ctx: Ctx, asset_id: str, listing: dict[str, Any], *, by: str) -> list[str] | None:
    """人在候选表取消了这一款（asset_id，地毯款是地毯素材）这家店的勾：还没开始建箱就去掉（排队中、已经交给 mooya 的
    先在 mooya 取消），返回去掉了的店铺 key（货号不回收）；已经建箱 / 上了、或 mooya 那边取消不了，返回 None（调用方把勾
    写回去、写备注）。毛毯候选表和地毯候选表共用这一条规则。"""
    if listing["state"] in stores.UNSTARTED and _cancel_remote(ctx, listing, by=by):
        return stores.remove(
            ctx,
            asset_id,
            [listing["store_key"]],
            by=by,
            source="table",
            reason="候选表里取消了店铺勾",
            allow_queued=True,
        )
    return None


def _append_note(fields: dict[str, Any], text: str) -> str:
    """备注原来的内容后面接上这一句（已经写过就不再接）。"""
    from .candidates import NOTE_FIELD
    from .listing import _text

    old = _text(fields.get(NOTE_FIELD)) or ""
    if text in old:
        return old
    return f"{old}；{text}" if old else text


def _unticks(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    rows: list[dict[str, Any]],
    seen: dict[str, dict[str, Any]],
    *,
    errors: list[dict[str, str]],
    keep: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """全自动时人在候选表取消了店铺勾（程序上次写的是勾着、最后修改人是人）：这家店还没开始建箱就去掉（排队中、已经交给
    mooya 的先在 mooya 取消），已经建箱 / 上了的勾写回去（删掉写过的记录，下次同步重写）、备注写一句；去掉以后一家店都
    不剩的款改成没选中（_withdraw）。keep 里的款这一次还勾了新店（换店），去掉旧店后不改成没选中、由调用方记新店。
    最后是程序写的行（by 为空，应用机器人改的）不当成人取消：这家店还在，就删掉那一行写过的记录，下次同步把勾写回去。
    返回 {removed: {asset: [店]}, reticked: [asset], withdrawn: [asset], healed: [asset]}。"""
    from .candidates import NOTE_FIELD

    by_column = column_map(ctx)
    cached: dict[str, dict[str, Any]] = {}
    for cache in ("candidate_codes", "candidate_scene_codes"):
        for r in ctx.db.q(f"SELECT asset_id, record_id, value FROM {cache}"):
            cached[r["record_id"]] = {"asset_id": r["asset_id"], "cache": cache, "cells": loads(r["value"], {}) or {}}
    groups = stores.by_asset(ctx, sorted({r["asset_id"] for r in rows}))
    out: dict[str, Any] = {"removed": {}, "reticked": [], "withdrawn": [], "healed": []}
    notes: dict[str, str] = {}
    by_asset: dict[str, str] = {}
    unticked: dict[str, set[str]] = {}
    heal: set[str] = set()
    store_columns = present(ctx, table_id)
    for row in rows:
        got = seen.get(row["record_id"])
        mine = cached.get(row["record_id"])
        if not got or not mine:
            continue
        ticked = set(picks(ctx, table_id, got.get("fields") or {}, columns=store_columns))
        for column, value in mine["cells"].items():
            store_ = by_column.get(column)
            if store_ is None or value is not True or store_.key in ticked:
                continue
            listing = next((r for r in groups.get(row["asset_id"]) or [] if r["store_key"] == store_.key), None)
            if listing is None:
                continue
            if not got.get("by"):
                heal.add(row["record_id"])
                continue
            removed = release_store(ctx, row["asset_id"], listing, by=got["by"])
            if removed is not None:
                if removed:
                    out["removed"].setdefault(row["asset_id"], []).extend(removed)
                    by_asset[row["asset_id"]] = got["by"]
                    unticked.setdefault(row["record_id"], set()).add(column)
            else:
                with ctx.db.tx() as conn:
                    conn.execute(f"DELETE FROM {mine['cache']} WHERE record_id = ?", (row["record_id"],))
                    trace.record(
                        conn,
                        row["asset_id"],
                        "tick",
                        to="reticked",
                        store=store_.key,
                        code=listing.get("code"),
                        actor=got["by"],
                        source="table",
                        reason="这家店已经建进妙手 / 上架了，取消不了，勾写回去",
                    )
                out["reticked"].append(row["asset_id"])
                notes[row["record_id"]] = _append_note(
                    {NOTE_FIELD: notes.get(row["record_id"], (got.get("fields") or {}).get(NOTE_FIELD))},
                    RETICK_NOTE.format(label=store_.label),
                )
    if notes:
        _write_notes(ctx, api, info, table_id, notes, errors)
    if heal or unticked:
        now = now_iso()
        with ctx.db.tx() as conn:
            for record_id in sorted(heal):
                conn.execute(f"DELETE FROM {cached[record_id]['cache']} WHERE record_id = ?", (record_id,))
            for record_id, columns in unticked.items():
                if record_id in heal:
                    continue
                # 人取消的勾记成这一行上次写的值：紧接着又勾上算人新勾的，不当成程序写的镜像
                cells = {**cached[record_id]["cells"], **dict.fromkeys(columns, False)}
                conn.execute(
                    f"UPDATE {cached[record_id]['cache']} SET value = ?, updated_at = ? WHERE record_id = ?",
                    (dumps(cells), now, record_id),
                )
        out["healed"] = sorted({cached[r]["asset_id"] for r in heal})
    left = stores.by_asset(ctx, sorted(out["removed"]))
    for asset_id in sorted(out["removed"]):
        if left.get(asset_id) or asset_id in keep:
            continue
        if _withdraw(ctx, api, info, table_id, asset_id, by=by_asset[asset_id], seen=seen, errors=errors):
            out["withdrawn"].append(asset_id)
    return out


def _write_notes(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    notes: dict[str, str],
    errors: list[dict[str, str]],
) -> None:
    from .candidates import NOTE_FIELD

    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records"
    for record_id, text in notes.items():
        try:
            api.call("PUT", f"{path}/{record_id}", params={"user_id_type": "open_id"}, json={"fields": {NOTE_FIELD: text}})
        except _FAILURES as exc:
            errors.append({"record_id": record_id, "error": f"{type(exc).__name__}: {exc}"[:300]})


def _withdraw(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    asset_id: str,
    *,
    by: str,
    seen: dict[str, dict[str, Any]],
    errors: list[dict[str, str]],
) -> bool:
    """这一款的店铺全去掉了：改成没选中（review.withdraw），还没出完的套图停掉；候选表里它的原图行当场改成「没选中」、
    取消勾、备注写一句，表顶的「套图」行取消店铺勾（写不成的原图行交给下一次表格同步的 _sync_states）；「选中的款」那一行
    由下一次表格同步删掉（feishu_table._remove_stale）。不是选中的款返回 False。"""
    from . import candidates, review, scenes  # 都依赖本模块，用时再导入

    if review.withdraw(ctx, asset_id, by=by, note=WITHDRAW_NOTE) is None:
        return False
    latest = scenes.latest_sets(ctx, [asset_id]).get(asset_id)
    if latest and latest["status"] not in scenes.FINAL:
        try:
            scenes.cancel(ctx, latest["set_id"], by=by)
        except StageError as exc:
            errors.append({"asset_id": asset_id, "error": f"套图没停掉：{exc}"[:300]})
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records"
    blank = {CODE_FIELD: ""} if has_code_column(ctx, table_id) else {}
    design = ctx.db.q1("SELECT seed_id, record_id FROM candidate_rows WHERE asset_id = ?", (asset_id,))
    scene = ctx.db.q1("SELECT record_id FROM candidate_scene_rows WHERE asset_id = ?", (asset_id,))
    if design and design["record_id"]:
        cells = {
            candidates.state_field(ctx, table_id): candidates.STATE_REJECTED,
            **cleared(ctx, table_id, candidates.CHECK_FIELD),
            **blank,
            candidates.NOTE_FIELD: _append_note((seen.get(design["record_id"]) or {}).get("fields") or {}, WITHDRAW_NOTE),
        }
        try:
            api.call("PUT", f"{path}/{design['record_id']}", params={"user_id_type": "open_id"}, json={"fields": cells})
            state = candidates.STATE_REJECTED
        except _FAILURES as exc:
            errors.append({"asset_id": asset_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
            # 记成待选：下一次表格同步按选款结果（已经是没选中）重写这一行
            state = candidates.STATE_PENDING
        candidates._mark(ctx, asset_id, design["seed_id"], state=state, synced_at=now_iso())
    if scene and scene["record_id"]:
        try:
            api.call(
                "PUT",
                f"{path}/{scene['record_id']}",
                params={"user_id_type": "open_id"},
                json={"fields": {**{c: False for c in present(ctx, table_id)}, **blank}},
            )
        except _FAILURES as exc:
            errors.append({"asset_id": asset_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
    with ctx.db.tx() as conn:
        for cache in ("candidate_codes", "candidate_scene_codes"):
            conn.execute(f"DELETE FROM {cache} WHERE asset_id = ?", (asset_id,))
    return True


# ---------------------------------------------------------------- 被程序误改的选中恢复（2026-11-10，`review restore`）


def _human(actor: Any, bot_by: str | None) -> bool:
    """轨迹里的操作人是不是人（飞书里点的 feishu:ou_…，不是应用机器人自己）。"""
    text = str(actor or "")
    return text.startswith("feishu:ou_") and text != bot_by


def _restore_plan(ctx: Ctx, asset_id: str, bot_by: str | None) -> dict[str, Any]:
    """一款怎么恢复（只读）：action 是 restore（被误撤回成没选中的改回选中）、fix_chosen_by（还选中着，选中人却记在
    机器人名下）或 skip（reason 说为什么不动）。都按轨迹认：当初人勾的店、勾的人和时刻，撤回是谁做的、撤回后又写上了哪家店。"""
    asset = ctx.db.q1("SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,))
    if not asset:
        return {"asset_id": asset_id, "action": "skip", "reason": "没有这款"}
    traces = [dict(r) for r in ctx.db.q("SELECT * FROM trace_events WHERE asset_id = ? ORDER BY trace_id", (asset_id,))]
    rows = [dict(r) for r in ctx.db.q("SELECT * FROM store_listings WHERE asset_id = ? ORDER BY store_key", (asset_id,))]
    first_pick: dict[str, dict[str, Any]] = {}
    for t in traces:
        if t["stage"] == "store" and t["to_state"] == stores.STATE_CHOSEN and _human(t["actor"], bot_by):
            first_pick.setdefault(t["store_key"], t)
    approvals = [t for t in traces if t["stage"] == "select" and t["to_state"] == "approved" and _human(t["actor"], bot_by)]

    def change(row: dict[str, Any], state: str, chosen_by: str, chosen_at: str) -> dict[str, Any]:
        return {
            "store": row["store_key"],
            "code": row.get("code"),
            "state": [row["state"], state],
            "chosen_by": [row["chosen_by"], chosen_by],
            "chosen_at": [row["chosen_at"], chosen_at],
        }

    if asset["human_decision"] == "approved":
        fallback = approvals[-1]["actor"] if approvals else None
        changes = []
        for row in rows:
            if row["state"] == stores.STATE_CANCELLED or not bot_by or row["chosen_by"] != bot_by:
                continue
            pick = first_pick.get(row["store_key"])
            human_by = pick["actor"] if pick else fallback
            if human_by:
                changes.append(change(row, row["state"], human_by, row["chosen_at"]))
        if not changes:
            return {"asset_id": asset_id, "action": "skip", "reason": "还选中着，选中人也不是机器人"}
        return {"asset_id": asset_id, "action": "fix_chosen_by", "stores": changes}
    if asset["human_decision"] != "rejected":
        return {"asset_id": asset_id, "action": "skip", "reason": f"现在是 {asset['human_decision'] or '待选'}，不是被撤回的选中"}
    withdrawals = [
        t
        for t in traces
        if t["stage"] == "select" and t["from_state"] == "approved" and t["to_state"] == "rejected" and t["reason"] == WITHDRAW_NOTE
    ]
    if not withdrawals:
        return {"asset_id": asset_id, "action": "skip", "reason": "不是「候选表里店铺全去掉」撤回的没选中"}
    withdrawal = withdrawals[-1]
    approval = next((t for t in reversed(approvals) if t["trace_id"] < withdrawal["trace_id"]), None)
    if approval is None:
        return {"asset_id": asset_id, "action": "skip", "reason": "撤回前没有人选中它的记录"}
    rechosen = any(
        t["stage"] == "store" and t["to_state"] == stores.STATE_CHOSEN and t["trace_id"] > withdrawal["trace_id"] for t in traces
    )
    if not (bot_by and withdrawal["actor"] == bot_by) and not rechosen:
        return {"asset_id": asset_id, "action": "skip", "reason": "人自己去掉了全部店铺、之后没再勾：确实是没选中"}
    changes = []
    live = 0
    for row in rows:
        pick = first_pick.get(row["store_key"])
        human_by = pick["actor"] if pick else approval["actor"]
        picked_at = pick["ts"] if pick else row["chosen_at"]
        if row["state"] != stores.STATE_CANCELLED:
            live += 1
            if not _human(row["chosen_by"], bot_by):
                changes.append(change(row, row["state"], human_by, picked_at))
            continue
        cancels = [
            t
            for t in traces
            if t["stage"] == "store" and t["store_key"] == row["store_key"] and t["to_state"] == stores.STATE_CANCELLED
        ]
        # 只复活机器人取消的店；人自己取消的（换店时去掉的旧店）不动
        if cancels and bot_by and cancels[-1]["actor"] == bot_by:
            live += 1
            changes.append(change(row, stores.STATE_CHOSEN, human_by, picked_at))
    if not live:
        return {"asset_id": asset_id, "action": "skip", "reason": "没有能恢复的店铺"}
    payload = loads(withdrawal.get("payload_json"), {}) or {}
    return {
        "asset_id": asset_id,
        "action": "restore",
        "withdrawn": {"by": withdrawal["actor"], "at": withdrawal["ts"]},
        "review": {
            "review_id": payload.get("review_id") or "",
            "decided_by": approval["actor"],
            "decided_at": approval["ts"],
            "note": approval.get("reason") or AUTO_TICK_NOTE,
        },
        "stores": changes,
    }


def restore(ctx: Ctx, asset_ids: list[str], *, by: str, dry_run: bool = False) -> dict[str, Any]:
    """`podctl review restore IMG… [--dry-run]`：被程序误改的选中按轨迹恢复（2026-11-10：11-06 程序把自己写的格子当成人取消
    店铺勾撤回了 9 款，换店的款被撤回后又写成排队上架）。restore：选款待审改回选中（确认人、时间用当初的），机器人取消的店复活、
    选中人和选中时刻改回当初勾的人和那一刻，候选表那一行改回已选中、备注写一句，套图重出、自动确认上架，「选中的款」由表格同步
    补回；fix_chosen_by：只把记在机器人名下的选中人改回勾的人。dry_run 只给计划。"""
    from . import candidates, review, temu  # 都依赖本模块，用时再导入

    bot = feishu.bot_open_id(ctx, fetch=True)
    bot_by = f"feishu:{bot}" if bot else None
    plans = [_restore_plan(ctx, a, bot_by) for a in dict.fromkeys(asset_ids)]
    out: dict[str, Any] = {"dry_run": dry_run, "bot": bot, "plans": plans}
    if dry_run:
        return out
    from zoneinfo import ZoneInfo

    day = utcnow().astimezone(ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))).strftime("%m-%d")
    note = RESTORE_NOTE.format(day=day)
    restored: list[str] = []
    fixed: list[str] = []
    for plan in plans:
        asset_id = plan["asset_id"]
        if plan["action"] == "skip":
            continue
        if plan["action"] == "restore":
            rv = plan["review"]
            if not review.reinstate(
                ctx,
                asset_id,
                review_id=rv["review_id"],
                decided_by=rv["decided_by"],
                decided_at=rv["decided_at"],
                note=rv["note"],
                by=by,
                reason=note,
            ):
                plan["error"] = "已经不是没选中了，没改"
                continue
        now = now_iso()
        with ctx.db.tx() as conn:
            for item in plan["stores"]:
                conn.execute(
                    "UPDATE store_listings SET state = ?, chosen_by = ?, chosen_at = ?, updated_at = ?"
                    " WHERE asset_id = ? AND store_key = ? AND state = ?",
                    (item["state"][1], item["chosen_by"][1], item["chosen_at"][1], now, asset_id, item["store"], item["state"][0]),
                )
                trace.record(
                    conn,
                    asset_id,
                    "store",
                    frm=item["state"][0],
                    to=item["state"][1],
                    store=item["store"],
                    code=item.get("code"),
                    actor=by,
                    source="repair",
                    reason=note if plan["action"] == "restore" else "选中人记在机器人名下，改回勾的人",
                    payload={"chosen_by": item["chosen_by"], "chosen_at": item["chosen_at"]},
                )
            if plan["action"] == "restore":
                for _, cache_table in _MIRRORS:
                    conn.execute(f"DELETE FROM {cache_table} WHERE asset_id = ?", (asset_id,))
        (restored if plan["action"] == "restore" else fixed).append(asset_id)
    if restored:
        for asset_id in restored:
            seed_id = ctx.db.scalar("SELECT seed_id FROM candidate_rows WHERE asset_id = ?", (asset_id,))
            if seed_id:
                # 记成待选：下一次表格同步按选款结果（已经改回选中）重写这一行，店铺列和货号照店铺记录写
                candidates._mark(ctx, asset_id, seed_id, state=candidates.STATE_PENDING, attempts=0)
        out["notes"] = _restore_notes(ctx, restored, note)
        out["codes"] = stores.allocate_codes(ctx, asset_ids=restored)
        out["scenes"] = _enqueue_scenes(ctx, restored, by=by, retry_failed=True)
        out["confirmed"] = temu.auto_confirm(ctx, restored).get("queued") or []
    if restored or fixed:
        out["selected"] = temu.write_now(ctx, restored + fixed)
        feishu_table.kick(ctx)
        temu.kick(ctx)
    out["restored"] = restored
    out["fixed"] = fixed
    return out


def _restore_notes(ctx: Ctx, asset_ids: list[str], note: str) -> dict[str, Any]:
    """恢复的款在候选表原图行的备注：撤回时写的那句换成「程序误改成没选中，MM-DD 已恢复」，人写的留着。"""
    from .candidates import NOTE_FIELD
    from .listing import _text

    marks = ",".join("?" * len(asset_ids))
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT c.asset_id, c.record_id, t.table_id FROM candidate_rows c JOIN candidate_tables t ON t.seed_id = c.seed_id"
            f" WHERE c.record_id IS NOT NULL AND c.asset_id IN ({marks})",
            tuple(asset_ids),
        )
    ]
    info = feishu_table.base(ctx) or {}
    out: dict[str, Any] = {"written": 0, "errors": []}
    if not rows or not info:
        return out
    by_table: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_table.setdefault(row["table_id"], []).append(row)
    try:
        with feishu.Client(ctx) as api:
            for table_id, items in by_table.items():
                seen = _read_rows(api, info, table_id, [r["record_id"] for r in items])
                texts: dict[str, str] = {}
                for row in items:
                    old = _text(((seen.get(row["record_id"]) or {}).get("fields") or {}).get(NOTE_FIELD)) or ""
                    new = old.replace(WITHDRAW_NOTE, note) if WITHDRAW_NOTE in old else _append_note({NOTE_FIELD: old}, note)
                    if new != old:
                        texts[row["record_id"]] = new
                if texts:
                    _write_notes(ctx, api, info, table_id, texts, out["errors"])
                    out["written"] += len(texts)
    except _FAILURES as exc:
        out["errors"].append({"error": f"{type(exc).__name__}: {exc}"[:300]})
    return out


def poll(ctx: Ctx) -> dict[str, Any] | None:
    """巡检兜底（到了 POLL_MINUTES 或有到点的撤销窗口才读）：整张读开着的候选表，
    已经选中的款勾着、却还没记成店铺的照样处理；全自动时还没选的行勾了店铺的定为选中（漏掉的事件），取消的勾按环节去店 / 写回；
    人改的格子记日志（cells.observe）。返回做了什么；没到时候为 None。"""
    from . import cells  # 人改格子的日志依赖本模块之外的表，用时再导入

    if not poll_due(ctx):
        return None
    out: dict[str, Any] = {"checked": 0, "chosen": {}, "refused": {}, "errors": []}
    if pending_due(ctx):
        out["pending"] = process_pending(ctx)
    at = parse_iso((loads(ctx.db.get_meta(TICKS_META), None) or {}).get("polled_at"))
    if at is not None and utcnow() - at < dt.timedelta(minutes=POLL_MINUTES):
        return out
    info = feishu_table.base(ctx) or {}
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, TICKS_META, dumps({"polled_at": now_iso()}))
    if not info:
        return out
    from . import rug_tables  # 地毯这一层依赖本模块，用时再导入

    auto = auto_on(ctx)
    ignore = _candidate_ignore() | rug_tables.program_fields(ctx)
    with feishu.Client(ctx) as api:
        for table in _open_tables(ctx):
            table_id = table["table_id"]
            try:
                records = cells.read_table(api, info, table_id)
            except _FAILURES as exc:
                out["errors"].append({"table_id": table_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            approved = [
                dict(r)
                for source in ("candidate_rows", "candidate_scene_rows")
                for r in ctx.db.q(
                    f"SELECT c.asset_id, c.record_id FROM {source} c"
                    " JOIN assets a ON a.asset_id = c.asset_id"
                    " WHERE c.seed_id = ? AND c.record_id IS NOT NULL AND a.human_decision = 'approved'",
                    (table["seed_id"],),
                )
                if r["record_id"] in records
            ]
            out["checked"] += len(records)
            have = {
                a: {r["store_key"] for r in items}
                for a, items in stores.by_asset(ctx, [r["asset_id"] for r in approved]).items()
            }
            mirrored = _mirrored(ctx)
            columns = present(ctx, table_id)
            picked: dict[str, dict[str, Any]] = {}
            for row in approved:
                got = records.get(row["record_id"]) or {}
                keys = (
                    set(picks(ctx, table_id, got.get("fields") or {}, columns=columns))
                    - have.get(row["asset_id"], set())
                    - mirrored.get(row["record_id"], set())
                )
                if not keys:
                    continue
                item = picked.setdefault(
                    row["asset_id"], {"keys": set(), "records": [], "by": got.get("by") or "feishu:选款表"}
                )
                item["keys"].update(keys)
                item["records"].append(row["record_id"])
            if auto:
                # 先认取消的勾，再记新勾的店：换店的款不撤回，新店的勾写回表里时旧店已经去掉
                gone = _unticks(ctx, api, info, table_id, approved, records, errors=out["errors"], keep=set(picked))
                if gone["removed"] or gone["reticked"] or gone["healed"]:
                    out.setdefault("unticked", []).append(gone)
            if picked:
                done = _apply(ctx, api, info, table_id, picked, errors=out["errors"])
                out["chosen"].update(done["chosen"])
                out["refused"].update(done["refused"])
            if auto:
                pending_rows = [
                    {"asset_id": r["asset_id"], "record_id": r["record_id"], "row": "pending"}
                    for r in ctx.db.q(
                        "SELECT c.asset_id, c.record_id FROM candidate_rows c"
                        " JOIN reviews v ON v.subject_type = 'asset_selection' AND v.subject_id = c.asset_id"
                        " AND v.status = 'open' WHERE c.seed_id = ? AND c.record_id IS NOT NULL",
                        (table["seed_id"],),
                    )
                    if r["record_id"] in records
                ]
                pending = _pending_picks(ctx, table_id, pending_rows, records, "feishu:选款表")
                if pending:
                    part = _select_and_apply(ctx, api, info, table_id, pending, errors=out["errors"])
                    out["chosen"].update(part["chosen"])
                    out.setdefault("selected_rows", []).extend(part["selected_rows"])
            refs = {
                r["record_id"]: {"asset_id": r["asset_id"]}
                for source in ("candidate_rows", "candidate_scene_rows")
                for r in ctx.db.q(
                    f"SELECT asset_id, record_id FROM {source} WHERE seed_id = ? AND record_id IS NOT NULL",
                    (table["seed_id"],),
                )
            }
            edits = cells.observe(
                ctx,
                kind=cells.KIND_CANDIDATE,
                table_id=table_id,
                records=records,
                refs=refs,
                ignore=ignore,
                program=_candidate_program(ctx, table_id),
                full=True,
            )
            if edits:
                out["edits"] = out.get("edits", 0) + len(edits)
            # 有定制那三列的表：漏掉的「定制款」「不是定制」的勾、取消的勾照样记
            custom_part = custom_marks.poll_table(ctx, api, info, table_id, records)
            if custom_part:
                out.setdefault("custom", {})[table["seed_id"]] = custom_part
            # 有地毯列的表：读回来的同一份记录里，地毯店漏掉的勾、取消的勾照样补上
            if rug_tables.is_table(ctx, table_id):
                rug_part = rug_tables.poll_table(ctx, api, info, table["seed_id"], table_id, records)
                if rug_part:
                    out.setdefault("rug", {})[table["seed_id"]] = rug_part
    if out.get("unticked"):
        _after_unticks(ctx, out["unticked"])
    return out


def _after_unticks(ctx: Ctx, groups: list[dict[str, Any]]) -> None:
    """取消勾处理完：「选中的款」先按店铺记录写（还选中的款），再拉起表格同步（写回勾、删掉改成没选中的行）。"""
    from . import temu  # 上架模块依赖本模块，用时再导入

    withdrawn = {a for g in groups for a in g.get("withdrawn") or []}
    removed = sorted({a for g in groups for a in g["removed"]} - withdrawn)
    if removed:
        temu.write_now(ctx, removed)
    feishu_table.kick(ctx)


def status(ctx: Ctx) -> dict[str, Any]:
    meta = _meta(ctx)
    return {
        "enabled": enabled(ctx),
        "columns": list(column_map(ctx)),
        "tables_done": len(meta.get("done") or {}),
        "tables_pending": len(pending_tables(ctx)),
        "cells_pending": sum(len(v) for v in _changes(ctx).values()),
        "ticks_polled_at": (loads(ctx.db.get_meta(TICKS_META), None) or {}).get("polled_at"),
        "auto": auto_on(ctx),
        "tick_grace_minutes": grace_minutes(ctx),
        "ticks_pending": [
            dict(r)
            for r in ctx.db.q(
                "SELECT asset_id, keys_json, ticked_by, first_seen_at, due_at, attempts FROM store_tick_pending ORDER BY due_at"
            )
        ],
        "error": meta.get("error"),
    }
