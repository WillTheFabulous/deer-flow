"""「上架卡住」提醒（2026-11-27，mooya 模式，见 feature-plans/pod-listing-autopilot）：每轮 `mooya_listing.sync`
结尾汇总，发到 POD 推送群；`notify.style: brief` 下也照发。发这几类：

- 样板卡住：mooya 建箱撞上样板缺必填属性（Temu 类目新加了必填项，errorKind template_attr），这家店的单都在等，
  mooya 每个窗口只试一单，样板补好后自动接着建。按店发：缺哪个属性、几款在等、下次什么时候试；还卡着的
  最多每 temu.alerts.repeat_hours 小时再发一次（缺的属性换了马上发），不卡了发一行「已恢复」。
- 最终失败：mooya 重试用尽判了没上成、这一轮本机刚记成 failed 的（款, 店），按「店铺 + 原因」汇总成一张卡，
  每单只发一次（上架单号 + mooya 的 updatedAt 记在 meta）。temu.alert_failures 关着时不发这一类。
- 没交出去（2026-11-30）：确认了、套图出完超过 temu.alerts.stuck_hours 小时，还没交给 mooya 的（款, 店），
  按「店铺 + 还在等什么」汇总一张卡；同一组最多每 temu.alerts.stuck_repeat_hours 小时再发一次，每 30 分钟算一次。
  这一段以前只记在本轮的 waiting 里、不提醒，11-11 起 2D 标签的款被本机图位核对挡了半个多月没人发现。
- 定制款要你处理（2026-12-24，custom_follow.daily，开着 temu.custom.follow）：每天一张，等定是不是定制款的、等在妙手打开
  「定制品」的、已发布还要在 Temu 填的；没有就不发。

去重状态记在 meta（META_KEY）。发不出时：样板卡住、没交出去下一轮再发，最终失败不补发（和 temu.notify_failed 一样）。
temu.alerts.enabled: false 时 sync 退回 temu.notify_failed 的红卡（精简通知下不发）。
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any
from zoneinfo import ZoneInfo

from . import custom_follow, mooya_listing, notify, stores
from .context import Ctx
from .stages.common import StageError
from .util import dumps, loads, parse_iso, utcnow

META_KEY = "listing_alerts.state"
TEMPLATE_KIND = "template_attr"
ATTR_RE = re.compile(r"样板缺必填属性「([^」]+)」")
FAILED_KEEP = 500
SHOW_CODES = 5
REASON_CHARS = 80
STUCK_CHECK = dt.timedelta(minutes=30)
STUCK_GROUPS = 20
SIBLING_NOTE = "等同一款另一家店的标题"


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("temu.alerts.enabled", True))


def _repeat(ctx: Ctx) -> dt.timedelta:
    return dt.timedelta(hours=float(ctx.setting("temu.alerts.repeat_hours", 6)))


def _state(ctx: Ctx) -> dict[str, Any]:
    state = loads(ctx.db.get_meta(META_KEY), {}) or {}
    return {
        "blocks": dict(state.get("blocks") or {}),
        "failed": list(state.get("failed") or []),
        "stuck": dict(state.get("stuck") or {}),
        "stuck_checked_at": state.get("stuck_checked_at"),
        "custom_day": state.get("custom_day"),
    }


def _store_label(ctx: Ctx, key: str) -> str:
    try:
        return stores.get(ctx, key).label
    except StageError:
        return key


def _clock(ctx: Ctx, value: Any) -> str:
    try:
        at = parse_iso(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return ""
    if at is None:
        return ""
    if at.tzinfo is None:
        at = at.replace(tzinfo=dt.UTC)
    zone = ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))
    return at.astimezone(zone).strftime("%m-%d %H:%M")


def _codes(codes: list[str]) -> str:
    shown = "、".join(codes[:SHOW_CODES])
    return shown + (f" 等 {len(codes)} 款" if len(codes) > SHOW_CODES else "")


def _send(ctx: Ctx, card: dict[str, Any], text: str) -> dict[str, Any]:
    try:
        return notify.send_pod_card(ctx, card, text)
    except notify.NotifyError as exc:
        return {"sent": False, "error": str(exc)}


def _blocked(ctx: Ctx) -> dict[str, dict[str, Any]]:
    """mooya 里因样板缺必填属性在等建箱的单，按店：{店铺 key: {attr, reason, codes, next}}。"""
    out: dict[str, dict[str, Any]] = {}
    for found in mooya_listing.mappings(ctx):
        payload = found["payload"]
        if found.get("state") != "titled" or payload.get("errorKind") != TEMPLATE_KIND:
            continue
        reason = str(payload.get("waitReason") or payload.get("lastError") or "")
        match = ATTR_RE.search(reason)
        entry = out.setdefault(
            found["store_key"],
            {
                "attr": match.group(1) if match else "",
                "reason": reason,
                "codes": [],
                "next": None,
            },
        )
        entry["codes"].append(str(payload.get("code") or found["asset_id"]))
        at = payload.get("nextAttemptAt")
        if at and (entry["next"] is None or str(at) > entry["next"]):
            entry["next"] = str(at)
    return out


def _template_alerts(
    ctx: Ctx, state: dict[str, Any], now: dt.datetime
) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    known = state["blocks"]
    blocks = _blocked(ctx)
    for key, entry in sorted(blocks.items()):
        prev = known.get(key) or {}
        last = parse_iso(prev.get("sent_at"))
        if (
            prev.get("attr") == entry["attr"]
            and last is not None
            and now - last < _repeat(ctx)
        ):
            continue
        label = _store_label(ctx, key)
        what = (
            f"样板缺必填属性「{entry['attr']}」"
            if entry["attr"]
            else (entry["reason"][:REASON_CHARS] or "样板缺必填属性")
        )
        count = len(entry["codes"])
        clock = _clock(ctx, entry["next"])
        headline = f"{label}建箱卡住：{what}，{count} 款在等，补好后自动接着建"
        card = notify.pod_card(
            f"{label}建箱卡住｜样板缺属性",
            [
                headline,
                f"在等的：{_codes(entry['codes'])}",
                "去妙手这家店的「店铺模式」给样板补上这个属性（Temu 类目新加的必填项）"
                + (f"；mooya {clock} 再试一单" if clock else ""),
            ],
            level="alert",
        )
        result = _send(ctx, card, headline)
        item = {
            "kind": "template",
            "store": key,
            "attr": entry["attr"],
            "count": count,
            **result,
        }
        if prev:
            item["repeat"] = True
        sent.append(item)
        if not result.get("error"):
            known[key] = {
                "attr": entry["attr"],
                "sent_at": now.isoformat(),
                "count": count,
            }
    for key in sorted(set(known) - set(blocks)):
        prev = known[key]
        label = _store_label(ctx, key)
        what = f"样板「{prev['attr']}」" if prev.get("attr") else "样板"
        text = f"{label}建箱已恢复：{what}不再卡，之前等着的款接着建"
        try:
            result = notify.send_text(ctx, text)
        except notify.NotifyError as exc:
            result = {"sent": False, "error": str(exc)}
        sent.append(
            {
                "kind": "recovered",
                "store": key,
                "attr": prev.get("attr") or "",
                **result,
            }
        )
        if not result.get("error"):
            known.pop(key)
    return sent


def _failure_alerts(
    ctx: Ctx, out: dict[str, Any], state: dict[str, Any]
) -> list[dict[str, Any]]:
    pairs = out.get("failed_stores") or []
    if not pairs or not ctx.setting("temu.alert_failures", True):
        return []
    seen = set(state["failed"])
    keys: list[str] = []
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for asset_id, store_key in dict.fromkeys(
        (p["asset_id"], p["store_key"]) for p in pairs
    ):
        found = mooya_listing.mapping(ctx, asset_id, store_key)
        if not found or found.get("state") != "failed":
            continue
        payload = found["payload"]
        key = f"{found['listing_id']}@{payload.get('updatedAt') or ''}"
        if key in seen or key in keys:
            continue
        keys.append(key)
        reason = str(
            payload.get("lastError") or payload.get("errorKind") or "没说原因"
        )[:REASON_CHARS]
        groups[(store_key, reason)].append(str(payload.get("code") or asset_id))
    if not groups:
        return []
    lines = [
        f"{_store_label(ctx, store_key)}｜{reason}：{_codes(codes)}"
        for (store_key, reason), codes in sorted(groups.items())
    ]
    card = notify.pod_card(
        f"上架没成｜{len(keys)} 单",
        [
            *lines,
            "mooya 已经自动重试过；原因也在「选中的款」的上架备注。改好在「选中的款」再勾「确认上架」，"
            "或在 POD 对话说「IMG… 重新上架」",
        ],
        level="alert",
    )
    result = _send(ctx, card, f"上架没成 {len(keys)} 单：" + "；".join(lines)[:600])
    if not result.get("error"):
        state["failed"] = (state["failed"] + keys)[-FAILED_KEEP:]
    return [{"kind": "failed", "count": len(keys), "groups": len(groups), **result}]


def _stuck(ctx: Ctx, now: dt.datetime) -> dict[tuple[str, str], list[str]]:
    """确认了、套图出完超过 stuck_hours 小时、还没交给 mooya 的（款, 店）：{(店铺 key, 还在等什么): [货号]}。
    交出去之后（mooya 排队、建箱、没上成）的不算，那几段 mooya 自己有提醒。"""
    from . import scenes, temu  # 都依赖本模块之外的表，用时再导入

    floor = now - dt.timedelta(hours=float(ctx.setting("temu.alerts.stuck_hours", 24)))
    rows = temu._rows(ctx, (temu.STATE_QUEUED,))
    sets = scenes.latest_sets(ctx, [r["asset_id"] for r in rows]) if rows else {}
    out: dict[tuple[str, str], list[str]] = defaultdict(list)
    for row in rows:
        found = mooya_listing.mapping(ctx, row["asset_id"], row["store_key"])
        if found and found.get("state") != "cancelled":
            continue
        current = sets.get(row["asset_id"])
        if not current or current["status"] not in scenes.OK_FINAL:
            continue
        finished = parse_iso(current.get("finished_at") or current.get("updated_at"))
        if finished is None:
            continue
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=dt.UTC)
        if finished > floor:
            continue
        reason = mooya_listing.blocker(ctx, row)
        if not reason and mooya_listing._sibling_pending(ctx, row):
            reason = SIBLING_NOTE
        if not reason:
            continue
        out[(row["store_key"], reason[:REASON_CHARS])].append(
            str(row.get("code") or row["asset_id"])
        )
    return out


def _stuck_alerts(
    ctx: Ctx, state: dict[str, Any], now: dt.datetime
) -> list[dict[str, Any]]:
    hours = float(ctx.setting("temu.alerts.stuck_hours", 24))
    if hours <= 0:
        return []
    last = parse_iso(state.get("stuck_checked_at"))
    if last is not None and now - last < STUCK_CHECK:
        return []
    state["stuck_checked_at"] = now.isoformat()
    groups = _stuck(ctx, now)
    known = state["stuck"]
    keys = {f"{store}|{reason}": (store, reason) for store, reason in groups}
    for key in set(known) - set(keys):
        known.pop(key)
    repeat = dt.timedelta(
        hours=float(ctx.setting("temu.alerts.stuck_repeat_hours", 24))
    )
    due = sorted(
        key
        for key in keys
        if (sent := parse_iso(known.get(key))) is None or now - sent >= repeat
    )
    if not due:
        return []
    count = sum(len(groups[keys[key]]) for key in due)
    lines = [
        f"{_store_label(ctx, keys[key][0])}｜{keys[key][1]}：{_codes(groups[keys[key]])}"
        for key in due[:STUCK_GROUPS]
    ]
    if len(due) > STUCK_GROUPS:
        lines.append(f"…另有 {len(due) - STUCK_GROUPS} 组")
    card = notify.pod_card(
        f"上架没交出去｜{count} 款",
        [
            *lines,
            f"这些款确认了、套图出完超过 {hours:g} 小时还没交给 mooya 上架；原因也在「选中的款」的上架备注",
        ],
        level="alert",
    )
    result = _send(ctx, card, f"上架没交出去 {count} 款：" + "；".join(lines)[:600])
    if not result.get("error"):
        for key in due:
            known[key] = now.isoformat()
    return [{"kind": "stuck", "count": count, "groups": len(due), **result}]


def run(ctx: Ctx, out: dict[str, Any]) -> list[dict[str, Any]]:
    """这一轮该发的上架提醒（样板卡住按店、最终失败汇总、没交出去汇总、每天一张定制款要你处理），返回发了什么（发不出的带 error）。"""
    state = _state(ctx)
    before = dumps(state)
    now = utcnow()
    sent = (
        _template_alerts(ctx, state, now)
        + _failure_alerts(ctx, out, state)
        + _stuck_alerts(ctx, state, now)
        + custom_follow.daily(ctx, state, now)
    )
    if dumps(state) != before:
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, META_KEY, dumps(state))
    return sent
