"""订单停单提醒与补发（2026-11-27，feature-plans/pod-orders-watch）。

妙手没从 Temu 拉到单、或 mooya 没从妙手拉单时，推送群里的每日销量、新动销、动销报告都会变成 0，看起来像没卖
（11-22 06:58 起那次就是这样，群里一连几天「六店 0 件」）。这里盯着订单是不是还在进来：

- 数据：每 CHECK_MINUTES 问一次 mooya 今天的按天销量，只看 ordersThrough（妙手里最新一单的下单时间）和 ordersSyncedAt
  （mooya 从妙手拉单拉到哪一刻）；单回来以后每次再问 /temu/stores 的 orders.seenAt（mooya 最近一次收进新单的时刻），
  看补单停没停。都是全局的数，问到一个客户端就够。
- 停单：妙手最新一单滞后 ≥ stall_hours（缺省 20：妙手每天只拉两批单，约 0–1 点、6:20–8:00，2026-11-09～11-22 实测
  正常最长 17 小时没有新单），或 mooya 拉单游标滞后 ≥ sync_hours（缺省 3，平时每 30 分钟一次），或一直读不到 mooya。
  每次停单在推送群发一张「POD 订单停了」。
- 恢复：mooya 拉单正常，且妙手进了比停单起点新的单（或滞后回到 stall_hours 以内）。发一张「POD 订单恢复了」。
- 补发：恢复后 mooya 连续 SETTLE_MINUTES 没收进新单（补单入完了），最多等 GIVE_UP_HOURS；停单起点那天到恢复时已经推过的
  那天（daily_sales 的 last_daily_sales_day）每天一张「POD 销量（更正）」，最后一张停单期间第一次出单的款的汇总（底账镜像里
  首单落在 [停单起点, 恢复) 的款；没有就不发）。
- 卡片都进 meta 里的发件队列，一分钟发一张；发不出去下一分钟接着发，满 SEND_TRIES 次丢掉。
- 停单期间的首单不逐款推（digest.fresh_first_sale 认 in_gap），规格图案包照样由 size_packs.reconcile 后台做。
- 手动：`podctl report orders` 看状态；`report orders --gap-from … [--gap-to …] [--send]` 给上线前就停过的那一段补发。
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from . import daily_sales, digest, lease, listed_table, mooya, notify
from .config import ConfigError
from .context import Ctx
from .stages.common import StageError
from .util import clip, dumps, iso, loads, utcnow

SETTING = "notify.orders_watch"
CHECK = "订单停单提醒（notify.orders_watch）"
META = "orders_watch"
LEASE = "orders_watch.run"
LEASE_SECONDS = 300
DEFAULT_STALL_HOURS = 20.0
DEFAULT_SYNC_HOURS = 3.0
CHECK_MINUTES = 10
SETTLE_MINUTES = 60
GIVE_UP_HOURS = 6
# 每分钟的定时器里问 mooya，一个请求最多等这么久（网关给 tick --auto 的时间有限）
FETCH_TIMEOUT_SECONDS = 15.0
SEND_TRIES = 10
# 更正卡最多补几天（妙手订单按时间查的窗口是 15 天）
MAX_CORRECTION_DAYS = 15
SUMMARY_SHOWN = 50
# 发不出去丢掉的卡留几条记录（doctor / report orders 里看）
_DROPPED_KEPT = 5

STATE_OK = "ok"
STATE_STALLED = "stalled"
STATE_RECOVERING = "recovering"
KIND_MIAOSHOU = "miaoshou"
KIND_MOOYA = "mooya"
KIND_UNREAD = "unread"
ITEM_STALLED = "stalled"
ITEM_RECOVERED = "recovered"
ITEM_CORRECTION = "correction"
ITEM_SUMMARY = "summary"


def _tz(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))


def _t(value: Any) -> dt.datetime | None:
    return digest._parse_time(value)


def _iso(value: dt.datetime | None) -> str | None:
    return iso(value) if value else None


def _clock(ctx: Ctx, value: Any) -> str:
    when = value if isinstance(value, dt.datetime) else _t(value)
    return digest._clock(ctx, when) if when else "（不知道）"


def _local_day(ctx: Ctx, when: dt.datetime) -> str:
    return when.astimezone(_tz(ctx)).date().isoformat()


def _short_day(day: str) -> str:
    return day[5:]


def duration_text(delta: dt.timedelta) -> str:
    minutes = max(0, int(delta.total_seconds() // 60))
    days, rest = divmod(minutes, 24 * 60)
    hours, minutes = divmod(rest, 60)
    if days:
        return f"{days} 天 {hours} 小时" if hours else f"{days} 天"
    if hours:
        return f"{hours} 小时"
    return f"{minutes} 分钟"


# ---------------------------------------------------------------- 配置


def settings(ctx: Ctx) -> dict[str, Any]:
    """notify.orders_watch：{enabled（缺省 False）, stall_hours（20）, sync_hours（3）}。"""
    conf = ctx.setting(SETTING, {}) or {}
    if not isinstance(conf, dict):
        raise ConfigError(f"{SETTING} 要写成一组设置：{conf!r}")

    def hours(name: str, default: float) -> float:
        raw = conf.get(name)
        try:
            value = default if raw in (None, "") else float(raw)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{SETTING}.{name} 要写小时数：{raw!r}") from exc
        if value <= 0:
            raise ConfigError(f"{SETTING}.{name} 要大于 0：{value:g}")
        return value

    return {
        "enabled": bool(conf.get("enabled", False)),
        "stall_hours": hours("stall_hours", DEFAULT_STALL_HOURS),
        "sync_hours": hours("sync_hours", DEFAULT_SYNC_HOURS),
    }


def enabled(ctx: Ctx) -> bool:
    try:
        return settings(ctx)["enabled"]
    except ConfigError:
        return False


def lagging(ctx: Ctx, reached: dt.datetime, now: dt.datetime) -> bool:
    """妙手最新一单滞后到算停单了（每日销量卡判断「今天」是不是一单都没进来也用它）。写错配置时用缺省。"""
    try:
        hours = settings(ctx)["stall_hours"]
    except ConfigError:
        hours = DEFAULT_STALL_HOURS
    return now - reached >= dt.timedelta(hours=hours)


def rule_text(conf: dict[str, Any]) -> str:
    return f"妙手 {conf['stall_hours']:g} 小时没进新单、或 mooya {conf['sync_hours']:g} 小时没从妙手拉单，就在推送群提醒"


# ---------------------------------------------------------------- 状态


def load(ctx: Ctx) -> dict[str, Any]:
    data = loads(ctx.db.get_meta(META), {}) or {}
    return data if isinstance(data, dict) else {}


def _save(ctx: Ctx, st: dict[str, Any]) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, META, dumps(st))


def in_gap(ctx: Ctx, when: dt.datetime | None) -> bool:
    """首单时间落在停单区间里（正在停 / 正在补的这一段 [起点, 恢复)，或上一次补发完的那一段）：这款不逐款推，进汇总卡。
    没开时一律为假（停单时关掉也不会一直压着新动销）。"""
    if when is None or not enabled(ctx):
        return False
    st = load(ctx)
    gap = (
        st.get("gap") if st.get("state") in (STATE_STALLED, STATE_RECOVERING) else None
    )
    if isinstance(gap, dict):
        start, end = _t(gap.get("from")), _t(gap.get("resumed_at"))
        if start and when >= start and (end is None or when < end):
            return True
    last = st.get("last_gap") or {}
    start, end = _t(last.get("from")), _t(last.get("to"))
    return bool(start and end and start <= when < end)


# ---------------------------------------------------------------- 问 mooya


def read_status(ctx: Ctx, now: dt.datetime) -> dict[str, Any]:
    """{ok, enabled, through, synced} 或 {ok: False, error}：今天的按天销量里妙手最新一单、mooya 拉单拉到哪。"""
    day = now.astimezone(_tz(ctx)).date().isoformat()
    errors: list[str] = []
    with mooya.Pool(ctx) as pool:
        for client in listed_table.ledger_clients(ctx):
            try:
                data = pool.get(client).temu_sales_daily(
                    day, timeout=FETCH_TIMEOUT_SECONDS
                )
            except mooya.MooyaError as exc:
                errors.append(f"{client}：{exc}")
                continue
            return {
                "ok": True,
                "enabled": data.get("ordersEnabled") is not False,
                "through": _t(data.get("ordersThrough")),
                "synced": _t(data.get("ordersSyncedAt")),
            }
    return {
        "ok": False,
        "error": clip("；".join(errors) or "没有可用的 mooya 客户端", 300),
    }


def read_seen(ctx: Ctx) -> tuple[dt.datetime | None, bool]:
    """mooya 最近一次收进新单的时刻（各客户端各店 orders.seenAt 取最晚）与读没读到。"""
    best: dt.datetime | None = None
    got = False
    with mooya.Pool(ctx) as pool:
        for client in listed_table.ledger_clients(ctx):
            try:
                data = pool.get(client).temu_stores(timeout=FETCH_TIMEOUT_SECONDS)
            except mooya.MooyaError:
                continue
            got = True
            for store in data.get("stores") or []:
                seen = _t((store.get("orders") or {}).get("seenAt"))
                if seen and (best is None or seen > best):
                    best = seen
    return best, got


def _stall(
    conf: dict[str, Any], status: dict[str, Any], st: dict[str, Any], now: dt.datetime
) -> tuple[str, dt.datetime | None] | None:
    """停了：(哪一段断了, 停单起点 = 妙手最新一单)；没停为 None。"""
    if not status["ok"]:
        since = _t(st.get("unread_since")) or now
        if now - since >= dt.timedelta(hours=conf["sync_hours"]):
            return KIND_UNREAD, _t(st.get("through"))
        return None
    synced, through = status["synced"], status["through"]
    if synced is not None and now - synced >= dt.timedelta(hours=conf["sync_hours"]):
        return KIND_MOOYA, through
    if through is not None and now - through >= dt.timedelta(hours=conf["stall_hours"]):
        return KIND_MIAOSHOU, through
    return None


def _recovered(
    conf: dict[str, Any], status: dict[str, Any], gap: dict[str, Any], now: dt.datetime
) -> bool:
    if not status["ok"]:
        return False
    synced, through = status["synced"], status["through"]
    if synced is None or now - synced >= dt.timedelta(hours=conf["sync_hours"]):
        return False
    if through is None:
        # 老 mooya 没有 ordersThrough：只能看拉单
        return gap.get("kind") != KIND_MIAOSHOU
    start = _t(gap.get("from"))
    return (
        start is None
        or through > start
        or now - through < dt.timedelta(hours=conf["stall_hours"])
    )


# ---------------------------------------------------------------- 定时


def run_schedule(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any]:
    """每分钟调一次（digest.run_schedule）：发件队列里有卡就发一张；否则满 CHECK_MINUTES 问一次 mooya、按状态往下走。
    没开、底账不在 mooya、没动静时返回空 dict。"""
    conf = settings(ctx)
    if not conf["enabled"] or not listed_table.source_mooya(ctx):
        return {}
    now = now or utcnow()
    if not lease.take(ctx, LEASE, LEASE_SECONDS):
        return {}
    try:
        return _run(ctx, conf, now)
    finally:
        lease.drop(ctx, LEASE)


def _run(ctx: Ctx, conf: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    st = load(ctx)
    if st.get("outbox"):
        return {"orders_watch": {"sent": _send_next(ctx, st, now)}}
    checked = _t(st.get("checked_at"))
    if checked and now - checked < dt.timedelta(minutes=CHECK_MINUTES, seconds=-30):
        return {}
    status = read_status(ctx, now)
    st["checked_at"] = iso(now)
    if status["ok"]:
        st.pop("unread_since", None)
        st.pop("read_error", None)
        if not status["enabled"]:
            # mooya 没开订单同步：没有可盯的
            _save(ctx, st)
            return {}
        if status["through"]:
            st["through"] = iso(status["through"])
        if status["synced"]:
            st["synced"] = iso(status["synced"])
    else:
        st.setdefault("unread_since", iso(now))
        st["read_error"] = status["error"]
    state = st.get("state") or STATE_OK
    result: dict[str, Any] = {}
    if state == STATE_OK:
        found = _stall(conf, status, st, now)
        if found:
            kind, start = found
            gap = {
                "kind": kind,
                "from": _iso(start) or iso(now),
                "detected_at": iso(now),
            }
            st.update(state=STATE_STALLED, gap=gap)
            st.setdefault("outbox", []).append(
                {
                    "kind": ITEM_STALLED,
                    "gap": dict(gap),
                    "synced": st.get("synced"),
                    "unread_since": st.get("unread_since"),
                    "error": st.get("read_error"),
                }
            )
            result = {"state": STATE_STALLED, "kind": kind, "from": gap["from"]}
    elif state == STATE_STALLED:
        gap = dict(st.get("gap") or {})
        if _recovered(conf, status, gap, now):
            seen, _got = read_seen(ctx)
            gap.update(
                resumed_at=iso(now),
                resumed_through=st.get("through"),
                sent_through=ctx.db.get_meta(daily_sales.META_DAY),
                seen=_iso(seen),
                stable_since=iso(now),
            )
            st.update(state=STATE_RECOVERING, gap=gap)
            st.setdefault("outbox", []).append(
                {"kind": ITEM_RECOVERED, "gap": dict(gap), "synced": st.get("synced")}
            )
            result = {"state": STATE_RECOVERING, "through": gap["resumed_through"]}
    elif state == STATE_RECOVERING:
        gap = dict(st.get("gap") or {})
        seen, got = read_seen(ctx)
        if got and _iso(seen) != gap.get("seen"):
            gap.update(seen=_iso(seen), stable_since=iso(now))
        stable = now - (_t(gap.get("stable_since")) or now) >= dt.timedelta(
            minutes=SETTLE_MINUTES
        )
        late = now - (_t(gap.get("resumed_at")) or now) >= dt.timedelta(
            hours=GIVE_UP_HOURS
        )
        st["gap"] = gap
        if stable or late:
            start, end = _t(gap.get("from")) or now, _t(gap.get("resumed_at")) or now
            st["outbox"] = st.get("outbox", []) + settle_items(
                ctx, start, end, gap.get("sent_through"), gave_up=not stable
            )
            st["last_gap"] = {"from": iso(start), "to": iso(end)}
            st["state"] = STATE_OK
            st.pop("gap", None)
            result = {"state": STATE_OK, "settled": True, "gave_up": not stable}
    _save(ctx, st)
    if st.get("outbox"):
        result["sent"] = _send_next(ctx, st, now)
    if not status["ok"]:
        result["error"] = status["error"]
    return {"orders_watch": result} if result else {}


# ---------------------------------------------------------------- 补发


def correction_days(
    ctx: Ctx, start: dt.datetime, sent_through: str | None
) -> list[str]:
    """要补更正卡的日子：停单起点那天到 sent_through（那时已经推过的最后一天），最多 MAX_CORRECTION_DAYS 天。"""
    first = _local_day(ctx, start)
    if not sent_through or sent_through < first:
        return []
    days: list[str] = []
    day = dt.date.fromisoformat(first)
    last = dt.date.fromisoformat(sent_through)
    while day <= last:
        days.append(day.isoformat())
        day += dt.timedelta(days=1)
    return days[-MAX_CORRECTION_DAYS:]


def settle_items(
    ctx: Ctx,
    start: dt.datetime,
    end: dt.datetime,
    sent_through: str | None,
    *,
    gave_up: bool = False,
) -> list[dict[str, Any]]:
    """补单入完账后要发的卡：每天一张更正卡，最后一张新动销汇总。"""
    items: list[dict[str, Any]] = [
        {"kind": ITEM_CORRECTION, "day": day}
        for day in correction_days(ctx, start, sent_through)
    ]
    items.append(
        {"kind": ITEM_SUMMARY, "from": iso(start), "to": iso(end), "gave_up": gave_up}
    )
    return items


def summary_view(
    ctx: Ctx, start: dt.datetime, end: dt.datetime, *, gave_up: bool = False
) -> dict[str, Any]:
    """停单期间（[start, end)）第一次出单的款：底账镜像里的 monitor.firstOrderAt，按首单先后。"""
    found: list[tuple[dt.datetime, dict[str, Any], dict[str, Any]]] = []
    for row in listed_table.rows(ctx):
        monitor = listed_table.monitor_of(row)
        first = _t(monitor.get("firstOrderAt"))
        if first is not None and start <= first < end:
            found.append((first, row, monitor))
    found.sort(key=lambda f: (f[0], str(f[1].get("code") or "")))
    lines = [
        f"停单期间（{_clock(ctx, start)} ～ {_clock(ctx, end)}）第一次出单的款共 **{len(found)}** 款；"
        "这段时间的单是补进来的，没有逐款推"
    ]
    for rank, (first, row, monitor) in enumerate(found[:SUMMARY_SHOWN], 1):
        code = str(row.get("code") or "")
        try:
            link = listed_table.table_link(ctx, row, share=False)
        except Exception:  # noqa: BLE001 - 链接拿不到就只写货号，不挡汇总
            link = None
        who = f"[{code}]({link[1]})" if link else code
        bits = [f"首单 {_clock(ctx, first)}"]
        if monitor.get("unitsTotal") is not None:
            bits.append(f"累计 {int(monitor['unitsTotal'])} 件")
        lines.append(f"{rank}. {who} {digest._store_name(row)}：" + " · ".join(bits))
    if len(found) > SUMMARY_SHOWN:
        lines.append(f"- 另 {len(found) - SUMMARY_SHOWN} 款")
    lines += [
        "",
        "规格图案包在后台照常做：要哪一款在单聊里发「规格图 货号」；查一款在单聊里发货号",
    ]
    if gave_up:
        lines.append(
            f"单回来 {GIVE_UP_HOURS} 小时了 mooya 还在收补进来的单，这张汇总可能还不全"
        )
    return {
        "title": f"POD 新动销汇总｜停单期间 {_short_day(_local_day(ctx, start))}～{_short_day(_local_day(ctx, end))}",
        "lines": lines,
        "count": len(found),
        "codes": [str(row.get("code") or "") for _first, row, _monitor in found],
    }


def _stalled_card(ctx: Ctx, item: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    gap = item.get("gap") or {}
    kind = gap.get("kind")
    start = _t(gap.get("from"))
    synced = _t(item.get("synced"))
    lines: list[str] = []
    if kind == KIND_MIAOSHOU:
        lines.append(
            f"**妙手 {_clock(ctx, start)} 之后没有新单进来**，已经 {duration_text(now - start) if start else '很久'}"
            f"（{daily_sales.MIAOSHOU_BATCHES}，平时最多隔十七八个小时）"
        )
        lines.append(
            f"mooya 从妙手拉单正常（最近一次 {_clock(ctx, synced)}），是妙手没从 Temu 拉到单"
            if synced
            else "是妙手没从 Temu 拉到单"
        )
        lines.append(f"**要做**：{daily_sales.MIAOSHOU_FIX}")
    elif kind == KIND_MOOYA:
        lines.append(
            f"**mooya 从 {_clock(ctx, synced)} 起没再从妙手拉单**（平时每 30 分钟一次）"
        )
        if start:
            lines.append(f"妙手最新一单 {_clock(ctx, start)}")
        lines.append(
            "**要做**：看 mooya 后端的订单同步（日志里的妙手接口报错、TEMU_ORDERS_ENABLED）"
        )
    else:
        lines.append(
            f"**读不到 mooya 的订单数据**（从 {_clock(ctx, item.get('unread_since'))} 起）：{clip(item.get('error') or '', 120)}"
        )
        lines.append("**要做**：看 mooya 后端是不是在跑、服务令牌是不是还有效")
    lines += [
        "",
        "单回来之前，推送群里的销量、新动销、动销报告都不准：显示 0 件是没进单，不是没卖",
        "单回来会再发一条；补进来的单入完账后，补发每天的销量更正卡和这段时间的新动销汇总",
    ]
    return notify.pod_card(
        "POD 订单停了",
        lines,
        level="alert",
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
    )


def _recovered_card(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any]:
    gap = item.get("gap") or {}
    start, resumed = _t(gap.get("from")), _t(gap.get("resumed_at"))
    through = _t(gap.get("resumed_through"))
    if gap.get("kind") == KIND_MIAOSHOU:
        head = f"**妙手又进单了**：最新一单 {_clock(ctx, through)}"
    else:
        head = "**mooya 又在从妙手拉单了**" + (
            f"：妙手最新一单 {_clock(ctx, through)}" if through else ""
        )
    lines = [head]
    if start and resumed:
        lines.append(
            f"停单从 {_clock(ctx, start)} 起，到 {_clock(ctx, resumed)} 共 {duration_text(resumed - start)}"
        )
    days = correction_days(ctx, start, gap.get("sent_through")) if start else []
    todo = []
    if len(days) > 1:
        todo.append(f"{_short_day(days[0])}～{_short_day(days[-1])} 每天一张销量更正卡")
    elif days:
        todo.append(f"{_short_day(days[0])} 的销量更正卡")
    todo.append("停单期间第一次出单的款有的话再发一张汇总")
    lines.append(
        f"补进来的单入完账（mooya {SETTLE_MINUTES} 分钟没再收进新单）后补发："
        + "；".join(todo)
    )
    return notify.pod_card(
        "POD 订单恢复了",
        lines,
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
    )


def _summary_card(view: dict[str, Any]) -> dict[str, Any]:
    return notify.pod_card(
        view["title"],
        view["lines"],
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
    )


def _item_card(
    ctx: Ctx, item: dict[str, Any], now: dt.datetime
) -> dict[str, Any] | None:
    """发件队列里这一项的卡片；汇总里一款都没有时为 None（不发）。读不到 mooya 抛 StageError（下一分钟再试）。"""
    kind = item.get("kind")
    if kind == ITEM_STALLED:
        return _stalled_card(ctx, item, now)
    if kind == ITEM_RECOVERED:
        return _recovered_card(ctx, item)
    if kind == ITEM_CORRECTION:
        data = daily_sales.fetch(ctx, item["day"])
        if not data["ok"]:
            raise StageError(
                "这一天的销量没读到："
                + "；".join(e["error"] for e in data.get("errors") or [])[:200]
            )
        return daily_sales.card(
            daily_sales.view(ctx, item["day"], data, now, correction=True)
        )
    if kind == ITEM_SUMMARY:
        start, end = _t(item.get("from")), _t(item.get("to"))
        if not start or not end:
            return None
        view = summary_view(ctx, start, end, gave_up=bool(item.get("gave_up")))
        return _summary_card(view) if view["count"] else None
    return None


def _send_next(ctx: Ctx, st: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    """发队列里的第一张：发出去了出队；没发出去记次数，满 SEND_TRIES 次丢掉（记进 dropped）。先存再返回。"""
    item = st["outbox"][0]
    label = {
        "kind": item.get("kind"),
        **({"day": item["day"]} if item.get("day") else {}),
    }
    try:
        card = _item_card(ctx, item, now)
    except (StageError, mooya.MooyaError, ConfigError) as exc:
        result: dict[str, Any] = {"sent": False, "error": clip(str(exc), 200)}
    else:
        if card is None:
            st["outbox"].pop(0)
            _save(ctx, st)
            return {**label, "sent": False, "reason": "没有要发的"}
        result = digest._send_all(ctx, card)
    if result.get("sent"):
        st["outbox"].pop(0)
    else:
        item["tries"] = int(item.get("tries") or 0) + 1
        item["error"] = clip(
            str(
                result.get("error")
                or (result.get("errors") or [{}])[0].get("error")
                or result.get("reason")
                or "没发出去"
            ),
            200,
        )
        if item["tries"] >= SEND_TRIES:
            st["outbox"].pop(0)
            dropped = [
                *(st.get("dropped") or []),
                {**label, "error": item["error"], "at": iso(now)},
            ]
            st["dropped"] = dropped[-_DROPPED_KEPT:]
    _save(ctx, st)
    return {**label, **result}


# ---------------------------------------------------------------- 手动补发与查看


def manual_gap(
    ctx: Ctx,
    start: dt.datetime,
    end: dt.datetime | None = None,
    *,
    send: bool = False,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """上线前就停过的一段（或自动那一路没认出来的）：[start, end) 的更正卡（start 那天到 end 前一天里已经推过的）和新动销汇总。
    不带 send 只列出会发什么；带 send 记下这一段（之后这段里的首单不逐款推）、当场一张张发，没发出去的留给定时器接着发。"""
    now = now or utcnow()
    end = end or now
    if end <= start:
        raise StageError(f"--gap-to 要晚于 --gap-from：{iso(start)} ～ {iso(end)}")
    if not lease.take(ctx, LEASE, LEASE_SECONDS):
        raise StageError("另一个进程正在发停单提醒，稍后再试")
    try:
        st = load(ctx)
        if st.get("state") in (STATE_STALLED, STATE_RECOVERING) or st.get("outbox"):
            raise StageError(
                "自动的停单提醒正在处理一段停单（report orders 看状态），等它发完再手动补"
            )
        last = ctx.db.get_meta(daily_sales.META_DAY)
        limit = (end.astimezone(_tz(ctx)).date() - dt.timedelta(days=1)).isoformat()
        items = settle_items(ctx, start, end, min(last, limit) if last else None)
        view = summary_view(ctx, start, end)
        out: dict[str, Any] = {
            "from": iso(start),
            "to": iso(end),
            "corrections": [i["day"] for i in items if i["kind"] == ITEM_CORRECTION],
            "summary": {
                "title": view["title"],
                "count": view["count"],
                "codes": view["codes"],
            },
        }
        if not send:
            return {**out, "dry_run": True}
        st["last_gap"] = {"from": iso(start), "to": iso(end)}
        st["outbox"] = items
        _save(ctx, st)
        sent: list[dict[str, Any]] = []
        while st.get("outbox"):
            before = len(st["outbox"])
            lease.take(ctx, LEASE, LEASE_SECONDS)
            sent.append(_send_next(ctx, st, now))
            if len(st["outbox"]) == before:
                break
    finally:
        lease.drop(ctx, LEASE)
    return {**out, "sent": sent, "left": len(st.get("outbox") or [])}


def status(
    ctx: Ctx, now: dt.datetime | None = None, *, live: bool = True
) -> dict[str, Any]:
    """`podctl report orders`：设置、记下的状态（停单区间、发件队列），live 时再现问一次 mooya。"""
    now = now or utcnow()
    try:
        conf = settings(ctx)
    except ConfigError as exc:
        raise StageError(f"{SETTING} 写错了：{exc}") from exc
    st = load(ctx)
    out: dict[str, Any] = {
        **conf,
        "state": st.get("state") or STATE_OK,
        "checked_at": st.get("checked_at"),
        "through": st.get("through"),
        "synced": st.get("synced"),
        "gap": st.get("gap"),
        "last_gap": st.get("last_gap"),
        "outbox": [
            {k: v for k, v in i.items() if k in ("kind", "day", "tries", "error")}
            for i in st.get("outbox") or []
        ],
        "dropped": st.get("dropped") or [],
    }
    if live and listed_table.source_mooya(ctx):
        found = read_status(ctx, now)
        if found["ok"]:
            through, synced = found["through"], found["synced"]
            out["live"] = {
                "through": _iso(through),
                "synced": _iso(synced),
                "through_lag_hours": round((now - through).total_seconds() / 3600, 1)
                if through
                else None,
                "synced_lag_minutes": round((now - synced).total_seconds() / 60)
                if synced
                else None,
                "stalled": bool(_stall(conf, found, st, now)),
            }
        else:
            out["live"] = {"error": found["error"]}
    out["text"] = describe(ctx, conf, st)
    return out


def describe(ctx: Ctx, conf: dict[str, Any], st: dict[str, Any]) -> str:
    """一句话（doctor、report orders）。"""
    if not conf["enabled"]:
        return "关着：订单停了不在推送群提醒（每日销量卡照样分得清「订单没进来」）"
    state = st.get("state") or STATE_OK
    gap = st.get("gap") or {}
    if state == STATE_STALLED:
        what = {
            KIND_MIAOSHOU: "妙手没进新单",
            KIND_MOOYA: "mooya 没从妙手拉单",
            KIND_UNREAD: "读不到 mooya",
        }.get(gap.get("kind"), "订单停了")
        text = f"订单停了（{what}，妙手最新一单 {_clock(ctx, gap.get('from'))}；{_clock(ctx, gap.get('detected_at'))} 发现）"
    elif state == STATE_RECOVERING:
        text = f"单回来了（{_clock(ctx, gap.get('resumed_at'))}），等补单入完账后补发更正卡和新动销汇总"
    else:
        text = (
            f"开着：{rule_text(conf)}；上次看 {_clock(ctx, st.get('checked_at'))}：妙手最新一单 {_clock(ctx, st.get('through'))}、"
            f"mooya 拉单到 {_clock(ctx, st.get('synced'))}"
            if st.get("checked_at")
            else f"开着：{rule_text(conf)}；还没看过"
        )
    if st.get("outbox"):
        text += f"；还有 {len(st['outbox'])} 张卡排着发"
    if st.get("dropped"):
        text += (
            f"；{len(st['dropped'])} 张发了 {SEND_TRIES} 次没发出去（report orders 看）"
        )
    return text


def doctor_checks(ctx: Ctx) -> list[dict[str, Any]]:
    """doctor 里的一项：开没开、现在是不是停着、有没有排着 / 丢掉的卡。"""
    try:
        conf = settings(ctx)
    except ConfigError as exc:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "error",
                "detail": f"{SETTING} 写错了：{exc}",
            }
        ]
    st = load(ctx)
    bad = conf["enabled"] and (
        (st.get("state") or STATE_OK) == STATE_STALLED or bool(st.get("dropped"))
    )
    return [
        {
            "check": CHECK,
            "ok": not bad,
            "level": "warn" if bad else "ok",
            "detail": describe(ctx, conf, st),
        }
    ]
