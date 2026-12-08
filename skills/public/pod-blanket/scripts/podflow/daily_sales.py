"""每日销量总结（2026-11-13，feature-plans/pod-daily-sales）：昨天的单在妙手里到齐后推一张「昨日销量」卡，平时也能随时查某一天。

- 数据：mooya `GET /temu/sales/daily`（`monitor.daily_sales`，只读订单明细），`temu.listed.clients` 每个客户端各查一次
  （deerflow = 流水线款、ai_temu = 1店 / 2店的精作款），按妙手店铺合并成一家店。口径同底账：没取消的件数，单数按订单号去重，
  按下单时间归北京日；动销款 = 当天有单的款，首单就在当天的算新动销。认不出货号的件数算进这家店和合计，不进排名；同一个妙手店铺
  两个客户端都会报，按 shopId 只算一次。
- 妙手每天只从 Temu 拉两批单（约 0 点后、早上 7 点前后），mooya 每半小时再从妙手拉。卡片写「妙手订单进到几点下的单」
  （mooya 的 ordersThrough，2026-11-17；老 mooya 没有这个字段时写「订单同步到几点」）。
- 卡片：合计（件、单、动销款、新动销）→ 各店 → 销量排名（前 `top` 款，其余一行）→ 妙手订单进到几点。
- 定时（`notify.daily_sales`，digest.run_schedule 每分钟调）：本地时间过了 `at`、昨天还没发时去拉。这一天的单还没到齐
  （complete 为假：mooya 要拉单游标过了零点、妙手里也进来过今天下的单）且没到 `wait_until`（缺省 10:00），下一分钟再看；
  过了 `wait_until` 照发，卡片上写明不全。通常早上 7–8 点发。先记再发，发给 `notify.sales.receivers` 每个人。
  mooya 读不到时一直重试到 `wait_until` 后 `_GIVE_UP`，之后放弃这一天。第一次打开只记下，从下一天开始发。
- 随时查：`podctl report sales --date …`（人设 `--to-me`）、`podctl ui sales --date …`（网关单聊「销量」和工作台按钮）。
- 这一天的数到哪一步（`day_state`，2026-11-27，feature-plans/pod-orders-watch）：到齐 / 还不全（零点之后的单进来过、
  次日的单还没进来过，标题写「（还不全）」）/ 没进单（妙手最新一单早于这一天零点：一单都没进来，不是卖了 0 件；红色卡片、
  不列各店的 0 件，写明怎么处理）。今天只在停单时（orders_watch 的 stall_hours）算没进单。补发的更正卡标题写「（更正）」。
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

from . import digest, lease, listed_table, mooya, notify
from .config import ConfigError
from .context import Ctx
from .stages.common import StageError
from .util import iso, utcnow

DEFAULT_AT = "00:00"
# 妙手早上那批单约 6:30–8:00 进来（2026-11-09～11-16 实测），这之后前一天的单才齐
DEFAULT_WAIT_UNTIL = "10:00"
DEFAULT_TOP = 10
# 妙手从 Temu 拉单的节奏（卡片上告诉人数为什么还不全、什么时候会补上）
MIAOSHOU_BATCHES = "妙手每天约 0 点后、早上 7 点前后各从 Temu 拉一次单"
# 单停了要人做的（妙手开放接口不能替妙手去 Temu 拉单；2026-11-17 是重授后点同步补回来的）
MIAOSHOU_FIX = "妙手 ERP → 订单，各店点「同步订单」；还不来就到妙手「授权 → Temu 半托管」重新授权订单，再点一次同步"
# 这一天的数到哪一步了（day_state）
STATE_COMPLETE = "complete"
STATE_PARTIAL = "partial"
STATE_MISSING = "missing"
STATE_TODAY = "today"
STATE_UNREAD = "unread"
META_DAY = "last_daily_sales_day"
SEND_LEASE = "daily_sales.send"
SEND_LEASE_SECONDS = 300
# 每个客户端一次请求最多等几秒：定时器每分钟调，网关给 tick --auto 的时间有限
FETCH_TIMEOUT_SECONDS = 15.0
# 过了 wait_until 还读不到 mooya，再试这么久就放弃这一天（不补发）
_GIVE_UP = dt.timedelta(hours=2)
_WEEKDAYS = "一二三四五六日"
_RELATIVE = {
    "": -1,
    "yesterday": -1,
    "昨天": -1,
    "昨日": -1,
    "today": 0,
    "今天": 0,
    "今日": 0,
    "前天": -2,
}
_FULL_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_SHORT_DATE = re.compile(r"(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?")
# 周一 / 星期三 / 礼拜天 / 上周五（「日」「天」都是周日）
_WEEKDAY = re.compile(r"(上)?(?:周|星期|礼拜)([一二三四五六日天])")


def _tz(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))


def _local(ctx: Ctx, now: dt.datetime) -> dt.datetime:
    return now.astimezone(_tz(ctx))


# ---------------------------------------------------------------- 配置


def settings(ctx: Ctx) -> dict[str, Any]:
    """notify.daily_sales：{enabled, at, wait_until, top}。没写 = 不定时发（随时查照样能用）。"""
    conf = ctx.setting("notify.daily_sales", {}) or {}
    if not isinstance(conf, dict):
        raise ConfigError(f"notify.daily_sales 要写成一组设置：{conf!r}")
    at = digest._hhmm(conf.get("at") or DEFAULT_AT)
    wait_until = digest._hhmm(conf.get("wait_until") or DEFAULT_WAIT_UNTIL)
    if wait_until < at:
        raise ConfigError(f"notify.daily_sales.wait_until 不能早于 at：{conf.get('wait_until')!r} < {conf.get('at')!r}")
    raw_top = conf.get("top")
    try:
        top = DEFAULT_TOP if raw_top in (None, "") else int(raw_top)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"notify.daily_sales.top 要写整数：{conf.get('top')!r}") from exc
    if top < 1:
        raise ConfigError(f"notify.daily_sales.top 至少是 1：{top}")
    return {"enabled": bool(conf.get("enabled", False)), "at": at, "wait_until": wait_until, "top": top}


def settings_text(ctx: Ctx) -> str:
    """doctor 里的一句话。"""
    conf = settings(ctx)
    if not conf["enabled"]:
        return "不定时发每日销量（随时查照样能用）"
    (ah, am), (wh, wm) = conf["at"], conf["wait_until"]
    return f"每日销量 {ah:02d}:{am:02d} 起等昨天的单在妙手里到齐、最晚 {wh:02d}:{wm:02d} 发，排名前 {conf['top']} 款"


# ---------------------------------------------------------------- 哪一天


def resolve_day(ctx: Ctx, text: str | None, now: dt.datetime | None = None) -> str:
    """「昨天 / 今天 / 前天 / 周一 / 上周一 / 2026-11-12 / 11-12 / 11月12日」→ YYYY-MM-DD（按 timezone）；不写是昨天。
    「周X」是今天或之前最近的那个周 X，「上周X」是上一个自然周（周一起算）的周 X；
    只写月日时取不晚于今天的那一年；写到将来的日期、认不出的报错。"""
    today = _local(ctx, now or utcnow()).date()
    raw = str(text or "").strip().lower()
    if raw in _RELATIVE:
        return (today + dt.timedelta(days=_RELATIVE[raw])).isoformat()
    try:
        if m := _FULL_DATE.fullmatch(raw):
            day = dt.date(int(m[1]), int(m[2]), int(m[3]))
        elif m := _SHORT_DATE.fullmatch(raw):
            day = dt.date(today.year, int(m[1]), int(m[2]))
            if day > today:
                day = day.replace(year=today.year - 1)
        elif m := _WEEKDAY.fullmatch(raw):
            want = _WEEKDAYS.index("日" if m[2] == "天" else m[2])
            back = today.weekday() + 7 - want if m[1] else (today.weekday() - want) % 7
            day = today - dt.timedelta(days=back)
        else:
            raise StageError(f"认不出哪一天：{text}（写昨天 / 今天 / 周一 / 上周一 / 11-12 / 2026-11-12）")
    except ValueError as exc:
        raise StageError(f"没有这一天：{text}") from exc
    if day > today:
        raise StageError(f"{day.isoformat()} 还没到")
    return day.isoformat()


# ---------------------------------------------------------------- 取数与合并


def _label_order(label: str) -> tuple[int, str]:
    m = re.match(r"\s*(\d+)", label or "")
    return (int(m[1]) if m else 999, label or "")


def fetch(ctx: Ctx, day: str) -> dict[str, Any]:
    """各客户端的 mooya 按天销量合成一份：{date, stores, codes, totals, ordersSyncedAt, ordersThrough, complete, errors}。
    哪个客户端读不到写进 errors（mooya 还没上这个接口也是）；一个都没读到时 stores 为空、ok 为假。
    ordersThrough 取各客户端里最早的那个；有一个读到的客户端没给（老 mooya）就为空。"""
    if not listed_table.source_mooya(ctx):
        raise StageError("「已上架的款」没接 mooya 底账（temu.listed.source 不是 mooya），没有订单数据")
    stores: dict[str, dict[str, Any]] = {}
    unmatched: dict[str, dict[str, int]] = {}
    codes: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    synced: list[dt.datetime | None] = []
    through: list[dt.datetime | None] = []
    complete = True
    got = 0
    with mooya.Pool(ctx) as pool:
        for client in listed_table.ledger_clients(ctx):
            try:
                data = pool.get(client).temu_sales_daily(day, timeout=FETCH_TIMEOUT_SECONDS)
            except mooya.MooyaError as exc:
                text = "mooya 还没上按天销量接口（/temu/sales/daily）" if mooya.unsupported(exc) else str(exc)
                errors.append({"client": client, "error": text[:200]})
                complete = False
                continue
            got += 1
            complete = complete and bool(data.get("complete"))
            synced.append(digest._parse_time(data.get("ordersSyncedAt")))
            through.append(digest._parse_time(data.get("ordersThrough")))
            for item in data.get("stores") or []:
                shop = str(item.get("shopId") or "")
                key = shop or f"{client}:{item.get('key')}"
                row = stores.setdefault(
                    key,
                    {
                        "shopId": shop or None,
                        "label": str(item.get("label") or item.get("key") or ""),
                        "name": str(item.get("column") or item.get("label") or item.get("key") or ""),
                        "units": 0,
                        "orders": 0,
                        "activeCodes": 0,
                        "newCodes": 0,
                    },
                )
                for name in ("units", "orders", "activeCodes", "newCodes"):
                    row[name] += int(item.get(name) or 0)
                if shop:
                    # 同一个妙手店铺两个客户端各报一次认不出货号的，取一份
                    seen = unmatched.setdefault(shop, {"units": 0, "orders": 0})
                    seen["units"] = max(seen["units"], int(item.get("unmatchedUnits") or 0))
                    seen["orders"] = max(seen["orders"], int(item.get("unmatchedOrders") or 0))
            for item in data.get("codes") or []:
                codes.append(
                    {
                        "code": str(item.get("code") or ""),
                        "store": str(item.get("label") or item.get("store") or ""),
                        "units": int(item.get("units") or 0),
                        "orders": int(item.get("orders") or 0),
                        "isNew": bool(item.get("isNew")),
                        "unitsTotal": item.get("unitsTotal"),
                    }
                )
    for key, row in stores.items():
        lost = unmatched.get(row["shopId"] or "") or {"units": 0, "orders": 0}
        row["unmatchedUnits"] = lost["units"]
        row["unmatchedOrders"] = lost["orders"]
    ordered = sorted(stores.values(), key=lambda s: _label_order(s["label"]))
    codes.sort(key=lambda c: (-c["units"], -c["orders"], c["code"]))
    known = [s for s in synced if s is not None]
    reached = [t for t in through if t is not None]
    totals = {
        "units": sum(s["units"] + s["unmatchedUnits"] for s in ordered),
        "orders": sum(s["orders"] + s["unmatchedOrders"] for s in ordered),
        "activeCodes": len(codes),
        "newCodes": sum(1 for c in codes if c["isNew"]),
        "unmatchedUnits": sum(s["unmatchedUnits"] for s in ordered),
    }
    return {
        "date": day,
        "ok": bool(got),
        "stores": ordered,
        "codes": codes,
        "totals": totals,
        "ordersSyncedAt": iso(min(known)) if len(known) == len(synced) and known else None,
        "ordersThrough": iso(min(reached)) if len(reached) == len(through) and reached else None,
        "complete": bool(got) and complete,
        "errors": errors,
    }


# ---------------------------------------------------------------- 卡片


def _clock(ctx: Ctx, value: str | None) -> str:
    when = digest._parse_time(value)
    return _local(ctx, when).strftime("%m-%d %H:%M") if when else ""


def _sync_note(ctx: Ctx, data: dict[str, Any], today: bool) -> str:
    """卡片尾行：这一天的数覆盖到哪一单。老 mooya 没有 ordersThrough，只能写拉单游标。"""
    reached = _clock(ctx, data.get("ordersThrough"))
    if reached:
        if today:
            return f"妙手订单进到 {reached} 下的单；{MIAOSHOU_BATCHES}"
        if data["complete"]:
            return f"妙手订单进到 {reached} 下的单，这一天的单已到齐"
        return f"妙手订单只进到 {reached} 下的单，这一天的数还不全；{MIAOSHOU_BATCHES}"
    synced = _clock(ctx, data.get("ordersSyncedAt"))
    if not synced:
        return "订单同步时间读不到，这一天的数可能不全"
    if today or data["complete"]:
        return f"订单同步到 {synced}"
    return f"订单同步到 {synced}，这一天的数可能还不全"


def _store_line(store: dict[str, Any]) -> str:
    if not store["units"] and not store["unmatchedUnits"]:
        return f"- {store['name']}：0 件"
    bits = [f"{store['units']} 件", f"{store['orders']} 单", f"动销 {store['activeCodes']} 款"]
    if store["newCodes"]:
        bits[-1] += f"（新 {store['newCodes']}）"
    line = f"- {store['name']}：" + " · ".join(bits)
    if store["unmatchedUnits"]:
        line += f"；另 {store['unmatchedUnits']} 件对不上货号"
    return line


def _code_line(rank: int, item: dict[str, Any]) -> str:
    who = f"{item['code']} {item['store']}".strip()
    bits = [f"{item['units']} 件"]
    if item["orders"] != item["units"]:
        bits.append(f"{item['orders']} 单")
    if item["isNew"]:
        bits.append("新动销")
    elif item.get("unitsTotal"):
        bits.append(f"累计 {int(item['unitsTotal'])} 件")
    return f"{rank}. {who}：" + " · ".join(bits)


def day_bounds(ctx: Ctx, day: str) -> tuple[dt.datetime, dt.datetime]:
    """本地自然日 day 的 [零点, 次日零点)（带时区的 UTC 时刻）。"""
    date = dt.date.fromisoformat(day)
    start = dt.datetime(date.year, date.month, date.day, tzinfo=_tz(ctx))
    return start.astimezone(dt.UTC), (start + dt.timedelta(days=1)).astimezone(dt.UTC)


def day_state(
    ctx: Ctx, day: str, data: dict[str, Any], now: dt.datetime | None = None
) -> str:
    """这一天的数到哪一步：complete 到齐 / partial 还不全 / missing 一单都没进来（妙手最新一单早于这一天零点）/
    today 今天还没过完 / unread 读不到。今天只在妙手停单（orders_watch.lagging）时算 missing：凌晨等妙手那一批是常态。
    老 mooya 没给 ordersThrough 时只分到齐与还不全。"""
    from . import orders_watch  # 停单判断依赖本模块，用时再导入

    if not data["ok"]:
        return STATE_UNREAD
    now = now or utcnow()
    reached = digest._parse_time(data.get("ordersThrough"))
    if dt.date.fromisoformat(day) == _local(ctx, now).date():
        return (
            STATE_MISSING
            if reached is not None and orders_watch.lagging(ctx, reached, now)
            else STATE_TODAY
        )
    if data["complete"]:
        return STATE_COMPLETE
    if reached is not None and reached < day_bounds(ctx, day)[0]:
        return STATE_MISSING
    return STATE_PARTIAL


def _missing_lines(
    ctx: Ctx, data: dict[str, Any], now: dt.datetime, today: bool
) -> list[str]:
    """一单都没进来：不列各店的 0 件，写明是缺数、怎么处理、单回来会怎样。"""
    from . import orders_watch  # 同 day_state

    reached = digest._parse_time(data.get("ordersThrough"))
    lines = [
        f"**{'今天' if today else '这一天'}的单一单都没进来，不是卖了 0 件**",
        f"妙手最新一单停在 {_clock(ctx, data.get('ordersThrough'))}，"
        f"已经 {orders_watch.duration_text(now - reached) if reached else '很久'}没进新单",
        f"**要做**：{MIAOSHOU_FIX}",
    ]
    if orders_watch.enabled(ctx):
        lines.append("单补进来以后会补发更正卡")
    return lines


def view(
    ctx: Ctx,
    day: str,
    data: dict[str, Any],
    now: dt.datetime | None = None,
    *,
    top: int | None = None,
    correction: bool = False,
) -> dict[str, Any]:
    """卡片的标题与行（随时查、定时推、停单后补发的更正卡共用）。"""
    now = now or utcnow()
    local = _local(ctx, now)
    date = dt.date.fromisoformat(day)
    today = date == local.date()
    state = day_state(ctx, day, data, now)
    reached = digest._parse_time(data.get("ordersThrough"))
    if not today:
        head = f"{date:%m-%d} 周{_WEEKDAYS[date.weekday()]}"
    elif state == STATE_MISSING:
        head = f"今天 {date:%m-%d}"
    elif reached is None:
        head = f"今天 {date:%m-%d}（截至 {local:%H:%M}）"
    else:
        mark = _local(ctx, reached)
        upto = f"{mark:%H:%M}" if mark.date() == date else f"{mark:%m-%d %H:%M}"
        head = f"今天 {date:%m-%d}（妙手订单进到 {upto}）"
    marks = (["更正"] if correction else []) + (
        ["订单没进来"]
        if state == STATE_MISSING
        else ["还不全"]
        if state == STATE_PARTIAL
        else []
    )
    if marks:
        head += f"（{'·'.join(marks)}）"
    top = top or settings(ctx)["top"]
    totals = data["totals"]
    lines: list[str] = []
    if state == STATE_MISSING:
        lines += _missing_lines(ctx, data, now, today)
    elif data["ok"]:
        summary = f"**合计** {totals['units']} 件 · {totals['orders']} 单 · 动销 {totals['activeCodes']} 款"
        if totals["newCodes"]:
            summary += f"（新动销 {totals['newCodes']} 款）"
        lines += [summary, "", "**各店**", *(_store_line(s) for s in data["stores"])]
        if data["codes"]:
            lines += ["", "**销量排名**", *(_code_line(i, c) for i, c in enumerate(data["codes"][:top], 1))]
            rest = data["codes"][top:]
            if rest:
                lines.append(f"- 另 {len(rest)} 款共 {sum(c['units'] for c in rest)} 件")
        else:
            lines += ["", "这一天没有动销"]
    else:
        lines.append("这一天的销量没读到")
    notes = (
        [_sync_note(ctx, data, today)] if data["ok"] and state != STATE_MISSING else []
    )
    for err in data.get("errors") or []:
        notes.append(f"{err['client']} 那边没读到：{err['error']}")
    if notes:
        lines += ["", *notes]
    return {
        "title": f"POD 销量｜{head}",
        "lines": lines,
        "date": day,
        "state": state,
        "ok": data["ok"],
        "complete": data["complete"],
        "totals": totals,
        "stores": data["stores"],
        "codes": data["codes"][:top],
        "more_codes": max(0, len(data["codes"]) - top),
        "ordersSyncedAt": data.get("ordersSyncedAt"),
        "ordersThrough": data.get("ordersThrough"),
        "errors": data.get("errors") or [],
        "dashboard_url": digest._dashboard_url(ctx),
    }


def card(sales_view: dict[str, Any]) -> dict[str, Any]:
    if sales_view.get("state") == STATE_MISSING:
        level = "alert"
    else:
        level = "normal" if sales_view["ok"] else "attention"
    return notify.pod_card(
        sales_view["title"],
        sales_view["lines"],
        level=level,
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
        links=[("今日仪表盘", sales_view["dashboard_url"], "default")] if sales_view.get("dashboard_url") else None,
    )


def build(ctx: Ctx, text: str | None = None, now: dt.datetime | None = None) -> dict[str, Any]:
    """随时查：认出哪一天、拉数、出视图。"""
    now = now or utcnow()
    day = resolve_day(ctx, text, now)
    return view(ctx, day, fetch(ctx, day), now)


def _fallback(sales_view: dict[str, Any]) -> str:
    return "\n".join([sales_view["title"], *(line.replace("**", "") for line in sales_view["lines"])])


def send_to(ctx: Ctx, sales_view: dict[str, Any], open_id: str) -> dict[str, Any]:
    """发到这个人和机器人的单聊（人设 --to-me / 运维 --send-to）。"""
    return notify.send_pod_card(ctx, card(sales_view), _fallback(sales_view), to=("open_id", open_id))


def send_all(ctx: Ctx, sales_view: dict[str, Any]) -> dict[str, Any]:
    """发给动销接收人（notify.sales.receivers）每人一份。"""
    return digest._send_all(ctx, card(sales_view))


# ---------------------------------------------------------------- 定时


def _at(local: dt.datetime, hhmm: tuple[int, int]) -> dt.datetime:
    return local.replace(hour=hhmm[0], minute=hhmm[1], second=0, microsecond=0)


def run_schedule(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any]:
    """每分钟调一次（digest.run_schedule）：到了 at、昨天还没发就拉数；订单同步还没过零点就等到 wait_until；先记再发。
    没到点、已发过时返回空 dict。"""
    conf = settings(ctx)
    if not conf["enabled"] or not listed_table.source_mooya(ctx):
        return {}
    now = now or utcnow()
    local = _local(ctx, now)
    if local < _at(local, conf["at"]):
        return {}
    day = (local.date() - dt.timedelta(days=1)).isoformat()
    recorded = ctx.db.get_meta(META_DAY)
    if recorded == day:
        return {}
    if recorded is None:
        # 第一次打开：只记下，从下一天开始发（不补发打开之前那一天）
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, META_DAY, day)
        return {}
    if not lease.take(ctx, SEND_LEASE, SEND_LEASE_SECONDS):
        return {}
    try:
        return _run_due(ctx, conf, day, local, now)
    finally:
        lease.drop(ctx, SEND_LEASE)


def _run_due(ctx: Ctx, conf: dict[str, Any], day: str, local: dt.datetime, now: dt.datetime) -> dict[str, Any]:
    if ctx.db.get_meta(META_DAY) == day:
        return {}
    deadline = _at(local, conf["wait_until"])
    data = fetch(ctx, day)
    if not data["ok"]:
        if local < deadline + _GIVE_UP:
            return {"daily_sales": {"day": day, "waiting": "mooya 读不到", "errors": data["errors"]}}
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, META_DAY, day)
        return {"daily_sales": {"day": day, "sent": False, "reason": "mooya 一直读不到，这一天不发", "errors": data["errors"]}}
    if not data["complete"] and local < deadline:
        return {
            "daily_sales": {
                "day": day,
                "waiting": "这一天的单还没到齐",
                "ordersSyncedAt": data["ordersSyncedAt"],
                "ordersThrough": data["ordersThrough"],
            }
        }
    # 先记再发：发不出去也不在之后每分钟重试刷屏
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, META_DAY, day)
    sales_view = view(ctx, day, data, now, top=conf["top"])
    return {"daily_sales": {"day": day, "complete": data["complete"], **send_all(ctx, sales_view)}}
