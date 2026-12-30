"""定制款交给 mooya 以后的跟进（2026-12-24，feature-plans/pod-custom-listing 第 2 阶段，开关 temu.custom.follow）。

- 每天一张「定制款要你处理」（daily：listing_alerts 每轮调，过了 temu.custom.daily_at 发一次，没有要处理的不发，发到 POD 推送群）：
  1. 等你定是不是定制款：mooya 停在「定制待确认」的（程序猜的和写标题的模型不一致，或没有猜的而模型判是）；
  2. 等你在妙手打开「定制品」：按定制价建好箱、品牌都写好了，只差这一下，打开以后 mooya 约 10 分钟内自动发布
     （2026-12-30 起妙手接口认定制开关，建完箱直接发布，一般没有这一类；接口又写不了时才会出现）；
  3. 已发布、还要你在 Temu 填的：「已上架的款」里「定制进度」还是「待填定制信息」「待填库存」的。
- 「已上架的款」多一列「定制进度」（单选，人改）：按定制建的款第一次进表时程序填「待填定制信息」，之后只读（记在
  custom_progress）；人手工上掉、认领来的（title_meta.custom_manual）和老款不填。只给有定制款的那几张表补这一列。
- 按定制卖的款（底账快照 title_meta.is_custom）图上是示例名字：不自动出规格图包（size_packs）、新动销不推图案原图（digest）。
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

import httpx

from . import feishu, feishu_table, labels, lease, mooya_listing, notify, store, stores, views
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .util import loads, now_iso

F_PROGRESS = "定制进度"
TO_FILL, IN_REVIEW, TO_STOCK, DONE = "待填定制信息", "等生效", "待填库存", "完成"
STATES = (TO_FILL, IN_REVIEW, TO_STOCK, DONE)
# 要人处理的（「等生效」是等 Temu，不提醒）
NEED_PERSON = (TO_FILL, TO_STOCK)
PROGRESS_HELP = (
    "定制款发布以后走到哪一步，你来改：在 Temu 卖家后台填好定制信息模板 → 等生效 → 生效后填库存 → 完成。"
    "程序只在按定制建的款第一次进表时填「待填定制信息」；停在「待填…」的每天提醒一次。普通款空着。"
)
# 定制款图上是示例名字，不能照着印
PRINT_REASON = "定制款按订单出图，不做规格图"
PRINT_NOTE = "定制款：图上的名字是示例，别直接印；按订单在 POD 对话里发「定制 货号 尺寸 内容」出图"
DEFAULT_AT = "10:30"
SHOWN = 10
CODES_SHOWN = 12
_PAGE = 500
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("temu.enabled", False)) and bool(ctx.setting("temu.custom.follow", False))


# ---------------------------------------------------------------- 是不是按定制卖的


def _meta_of(item: dict[str, Any]) -> dict[str, Any]:
    meta = (item.get("snapshot") or {}).get("title_meta")
    return meta if isinstance(meta, dict) else {}


def is_custom(item: dict[str, Any]) -> bool:
    """已上架的这一条是按定制卖的（底账快照里的最终判定；认领来的按妙手里实际开没开）。"""
    return _meta_of(item).get("is_custom") is True


def code_is_custom(ctx: Ctx, code: str) -> bool:
    """这个货号是按定制卖的：看底账；还没进底账的看 mooya 那一单是不是按定制建的箱。"""
    from . import listed_table  # 已上架的款依赖本模块，用时再导入

    row = ctx.db.q1(f"SELECT snapshot_json FROM {listed_table._table(ctx)} WHERE code = ?", (code,))
    if row:
        return is_custom({"snapshot": loads(row["snapshot_json"], {}) or {}})
    listing = ctx.db.q1("SELECT asset_id, store_key FROM store_listings WHERE code = ? ORDER BY updated_at DESC", (code,))
    if not listing:
        return False
    found = mooya_listing.mapping(ctx, listing["asset_id"], listing["store_key"]) or {}
    return bool(((found.get("payload") or {}).get("custom") or {}).get("box"))


# ---------------------------------------------------------------- 「定制进度」


def progress_spec() -> dict[str, Any]:
    return {
        "field_name": F_PROGRESS,
        "type": 3,
        "property": {"options": [{"name": name} for name in STATES]},
        "description": {"disable_sync": True, "text": PROGRESS_HELP},
    }


def _to_write(ctx: Ctx) -> list[dict[str, Any]]:
    """该写「定制进度」的行：按定制建的款第一次进表（写「待填定制信息」）；表里那一行删了重建的（写回记着的进度）。"""
    from . import listed_table  # 同上

    table = listed_table._table(ctx)
    client = "client" if table == "listed_rows" else "NULL AS client"
    known = {r["code"]: dict(r) for r in ctx.db.q("SELECT * FROM custom_progress")}
    out = []
    for r in ctx.db.q(
        f"SELECT code, store_key, record_id, listed_at, snapshot_json, asset_id, {client} FROM {table}"
        " WHERE record_id IS NOT NULL AND (snapshot_json LIKE ? OR code IN (SELECT code FROM custom_progress))"
        " ORDER BY listed_at, code",
        ("%custom_box%",),
    ):
        item = dict(r)
        item["snapshot"] = loads(item.pop("snapshot_json"), {}) or {}
        meta = _meta_of(item)
        old = known.get(item["code"])
        if old is None and not (meta.get("custom_box") is True and is_custom(item)):
            continue
        if old is not None and (old["record_id"] == item["record_id"] or not old["state"]):
            continue
        out.append({**item, "progress": (old or {}).get("state") or TO_FILL})
    return out


def _writable(ctx: Ctx) -> list[tuple[str | None, dict[str, Any], dict[str, Any], list[dict[str, Any]]]]:
    """要写的行按所在的表分好（精作款的表不写；加列失败满上限的不再试）：[(哪一张, 表格信息, 表的记录, 行)]。"""
    from . import crafted, listed_table  # 同上

    items = _to_write(ctx)
    if not items:
        return []
    groups: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        groups[listed_table.place(ctx, item, freeze=False)].append(item)
    return [
        (bid, info, meta, groups[bid])
        for bid, info, meta in listed_table._places(ctx)
        if bid in groups
        and not crafted.is_key(bid)
        and int(meta.get("custom_attempts") or 0) < feishu_table.MAX_ATTEMPTS
    ]


def progress_due(ctx: Ctx) -> bool:
    return enabled(ctx) and bool(_writable(ctx))


def sync_progress(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> int:
    """表格同步写完「已上架的款」以后调（持有选款表的同步租约）：给有定制款的表补「定制进度」列、写上初始进度。返回写了几行。"""
    from . import listed_table  # 同上

    if not enabled(ctx):
        return 0
    written = 0
    for bid, info, meta, items in _writable(ctx):
        base = f"/bitable/v1/apps/{info['app_token']}/tables/{meta['table_id']}"
        try:
            if not meta.get("custom_field"):
                names = {f.get("field_name") for f in views.list_fields(api, info, meta["table_id"])}
                if F_PROGRESS not in names:
                    api.call("POST", f"{base}/fields", json=progress_spec())
                meta["custom_field"] = True
                listed_table._save_meta(ctx, meta, bid)
            for start in range(0, len(items), _PAGE):
                page = items[start : start + _PAGE]
                lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
                api.call(
                    "POST",
                    f"{base}/records/batch_update",
                    params={"user_id_type": "open_id"},
                    json={"records": [{"record_id": i["record_id"], "fields": {F_PROGRESS: i["progress"]}} for i in page]},
                )
                for item in page:
                    _save(ctx, item["code"], item["progress"], item["record_id"], by=None)
                written += len(page)
        except _FAILURES as exc:
            meta["custom_attempts"] = int(meta.get("custom_attempts") or 0) + 1
            meta["custom_error"] = f"{type(exc).__name__}: {exc}"[:300]
            listed_table._save_meta(ctx, meta, bid)
            errors.append({"table": listed_table._label(bid), "error": f"定制进度没写上：{meta['custom_error']}"})
            continue
        if meta.pop("custom_attempts", None) is not None or meta.pop("custom_error", None) is not None:
            listed_table._save_meta(ctx, meta, bid)
    if written:
        with ctx.db.tx() as conn:
            log_event(conn, "table", "custom_progress_written", {"rows": written})
    return written


def _save(ctx: Ctx, code: str, state: str | None, record_id: str | None, *, by: str | None) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO custom_progress(code, state, record_id, changed_by, changed_at, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?) ON CONFLICT(code) DO UPDATE SET state = excluded.state,"
            " record_id = excluded.record_id, changed_by = excluded.changed_by, changed_at = excluded.changed_at,"
            " updated_at = excluded.updated_at",
            (code, state, record_id, by, now, now, now),
        )


def read_progress(ctx: Ctx, items: list[dict[str, Any]], records: dict[str, dict[str, Any]]) -> list[str]:
    """回读「已上架的款」时调：人改了的「定制进度」记下（没填过、现在填了的款也记）。返回改了的货号。"""
    from .listing import _text

    known = {r["code"]: dict(r) for r in ctx.db.q("SELECT * FROM custom_progress")}
    changed = []
    for item in items:
        got = records.get(item.get("record_id") or "")
        if got is None:
            continue
        value = _text((got.get("fields") or {}).get(F_PROGRESS)) or None
        old = known.get(item["code"])
        if (old or {}).get("state") == value or (old is None and value is None):
            continue
        if old is not None and old["record_id"] != item["record_id"]:
            # 行刚重建、进度还没写回去：空着不是人清掉的
            continue
        _save(ctx, item["code"], value, item["record_id"], by=got.get("by"))
        changed.append(item["code"])
    return changed


# ---------------------------------------------------------------- 要人处理的


def _label(ctx: Ctx, key: str) -> str:
    try:
        return stores.get(ctx, key).label
    except StageError:
        return key


def todo(ctx: Ctx) -> dict[str, list[dict[str, Any]]]:
    """现在要人处理的定制款：{review: 等定是不是, switch: 等在妙手打开「定制品」, fill: 已发布还要在 Temu 填的}。"""
    review: list[dict[str, Any]] = []
    switch: list[dict[str, Any]] = []
    for found in mooya_listing.mappings(ctx):
        payload = found["payload"]
        item = {
            "asset_id": found["asset_id"],
            "store": found["store_key"],
            "code": str(payload.get("code") or found["asset_id"]),
            "detail_id": payload.get("detailId"),
        }
        if found.get("state") == "titled" and payload.get("errorKind") == mooya_listing.KIND_CUSTOM_REVIEW:
            review.append({**item, "reason": str(payload.get("lastError") or "")})
        elif found.get("state") == "in_box" and (payload.get("custom") or {}).get("waitingSwitch") and not payload.get("held"):
            switch.append(item)
    from . import listed_table  # 同上

    marks = ",".join("?" * len(NEED_PERSON))
    fill = [
        {"code": r["code"], "store": r["store_key"], "state": r["state"]}
        for r in ctx.db.q(
            f"SELECT p.code, p.state, l.store_key FROM custom_progress p JOIN {listed_table._table(ctx)} l ON l.code = p.code"
            f" WHERE p.state IN ({marks}) ORDER BY l.listed_at, p.code",
            NEED_PERSON,
        )
    ]
    return {"review": review, "switch": switch, "fill": fill}


def _by_store(ctx: Ctx, items: list[dict[str, Any]], *, prefix: str = "") -> list[str]:
    groups: dict[str, list[str]] = defaultdict(list)
    for item in items:
        groups[item["store"]].append(item["code"])
    lines = []
    for key in sorted(groups):
        codes = groups[key]
        more = f" 等 {len(codes)} 款" if len(codes) > CODES_SHOWN else ""
        lines.append(f"- {_label(ctx, key)}{prefix}：{'、'.join(codes[:CODES_SHOWN])}{more}")
    return lines


def _review_line(ctx: Ctx, item: dict[str, Any]) -> str:
    from . import candidates  # 候选表依赖表格模块，用时再导入

    seed_id = ctx.db.scalar("SELECT seed_id FROM candidate_rows WHERE asset_id = ?", (item["asset_id"],))
    url = candidates.table_link(ctx, seed_id) if seed_id else None
    name = labels.asset(ctx, item["asset_id"]) or item["asset_id"]
    why = item["reason"].split("：", 1)[-1][:60]
    return f"- {item['code']} {name}" + (f"（{why}）" if why else "") + (f" [候选表]({url})" if url else "")


def card(ctx: Ctx, found: dict[str, list[dict[str, Any]]] | None = None) -> dict[str, Any] | None:
    """「定制款要你处理」那张卡；没有要处理的为 None。"""
    found = todo(ctx) if found is None else found
    review, switch, fill = found["review"], found["switch"], found["fill"]
    count = len(review) + len(switch) + len(fill)
    if not count:
        return None
    lines: list[str] = []
    if review:
        lines.append(f"**等你定是不是定制款 {len(review)} 款**：在候选表这一行勾「定制款」或「不是定制」，定了接着上")
        lines += [_review_line(ctx, i) for i in review[:SHOWN]]
        if len(review) > SHOWN:
            lines.append(f"- …另有 {len(review) - SHOWN} 款")
    if switch:
        lines.append(
            f"**等你在妙手打开「定制品」 {len(switch)} 款**：妙手 ERP → 产品 → Temu半托管 → 采集箱 → 未发布，编辑这一款，"
            "「定制品」选「是」并保存（不用点发布，约 10 分钟内自动发）"
        )
        lines += _by_store(ctx, switch)
    if fill:
        lines.append(f"**已发布，等你在 Temu 填 {len(fill)} 款**：填完把「已上架的款」里的「{F_PROGRESS}」改成下一步")
        for state in NEED_PERSON:
            lines += _by_store(ctx, [i for i in fill if i["state"] == state], prefix=f" {state}")
    return notify.pod_card(f"定制款要你处理｜{count} 款", lines, level="normal")


def send(ctx: Ctx) -> dict[str, Any]:
    """现在发一张（没有要处理的不发）。"""
    found = todo(ctx)
    counts = {k: len(v) for k, v in found.items()}
    made = card(ctx, found)
    if made is None:
        return {"sent": False, "reason": "没有要处理的定制款", **counts}
    text = f"定制款要你处理：待定 {counts['review']}、待在妙手打开定制品 {counts['switch']}、待在 Temu 填 {counts['fill']}"
    try:
        return {**notify.send_pod_card(ctx, made, text), **counts}
    except notify.NotifyError as exc:
        return {"sent": False, "error": str(exc), **counts}


def _at(ctx: Ctx) -> dt.time:
    try:
        return dt.time.fromisoformat(str(ctx.setting("temu.custom.daily_at") or DEFAULT_AT))
    except ValueError:
        return dt.time.fromisoformat(DEFAULT_AT)


def daily(ctx: Ctx, state: dict[str, Any], now: dt.datetime) -> list[dict[str, Any]]:
    """每天过了 daily_at 发一次（state 是 listing_alerts 的去重状态，custom_day 记发过的那天；没有要处理的那天不记，
    当天晚些时候有了照样发；发不出下一轮再试）。"""
    if not enabled(ctx):
        return []
    from . import books  # 每周选款表依赖表格模块，用时再导入

    local = now.astimezone(books._tz(ctx))
    day = local.date().isoformat()
    if state.get("custom_day") == day or local.time() < _at(ctx):
        return []
    sent = send(ctx)
    if not sent.get("sent") and not sent.get("error"):
        return []
    if not sent.get("error"):
        state["custom_day"] = day
    return [{"kind": "custom", **sent}]
