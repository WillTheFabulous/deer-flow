"""停单提醒与补发（orders_watch.py，2026-11-27，feature-plans/pod-orders-watch）：妙手 20 小时没进新单 / mooya 3 小时没从妙手拉单 /
一直读不到 mooya 时在推送群发「POD 订单停了」，单回来发「POD 订单恢复了」，mooya 一小时没再收进新单后补发停单期间每天的
「POD 销量（更正）」和一张新动销汇总；停单期间的首单不逐款推。假 mooya 的 /temu/sales/daily、/temu/stores 在 conftest。"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import card_text, reopen, set_config
from podflow import daily_sales, digest, doctor, orders_watch
from podflow.config import ConfigError
from podflow.util import iso
from test_brief_notify import _put_sale
from test_daily_sales import _bj, _payload, _setup
from test_ui import run

TENANTS = ("ai_temu_deerflow", "ai_temu")
FROM = _bj("2026-11-22", 6, 58)


def _watch(home, fake, **conf) -> None:
    _setup(home, fake, enabled=True)
    set_config(home, "notify.orders_watch", {"enabled": True, **conf})


def _status(
    fake,
    day: str,
    *,
    through: dt.datetime | None,
    synced: dt.datetime | None,
    complete: bool = False,
) -> None:
    """mooya 这一天的按天销量（停单提醒只看 ordersThrough / ordersSyncedAt）。"""
    for tenant in TENANTS:
        payload = _payload(
            day,
            synced=iso(synced) if synced else None,
            complete=complete,
            tenant="deerflow" if tenant == "ai_temu_deerflow" else "ai_temu",
            through=iso(through) if through else None,
        )
        fake.temu_sales[(tenant, day)] = payload


def _seen(fake, when: dt.datetime | None) -> None:
    """mooya /temu/stores 里各店最近一次收进新单的时刻。"""
    for tenant in TENANTS:
        fake.temu_stores[tenant] = [
            {
                "key": "s1",
                "label": "1店",
                "column": "1店 毛毯pod",
                "orders": {"enabled": True, "seenAt": iso(when) if when else None},
            }
        ]


def _cards(fake, prefix: str) -> list[dict]:
    return [
        c
        for c in fake.feishu_cards
        if c["header"]["title"]["content"].startswith(prefix)
    ]


def _daily_calls(fake) -> int:
    return len([c for c in fake.temu_calls if c[1] == "/temu/sales/daily"])


def _stall(home, fake):
    """11-23 03:00 发现停单（妙手最新一单 11-22 06:58，mooya 02:34 刚拉过）。"""
    _watch(home, fake)
    ctx = reopen(home)
    _status(fake, "2026-11-23", through=FROM, synced=_bj("2026-11-23", 2, 34))
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 3, 0))
    assert out["orders_watch"]["state"] == orders_watch.STATE_STALLED
    return ctx


# ---------------------------------------------------------------- 停单


def test_miaoshou_stall_alerts_once_after_twenty_hours(home, fake) -> None:
    _watch(home, fake)
    ctx = reopen(home)
    _status(fake, "2026-11-23", through=FROM, synced=_bj("2026-11-23", 2, 34))
    # 19 小时 52 分：妙手平时最多隔 17 小时左右，还不算停
    assert orders_watch.run_schedule(ctx, _bj("2026-11-23", 2, 50)) == {}
    assert _daily_calls(fake) == 1 and fake.feishu_cards == []
    # 10 分钟问一次 mooya
    assert orders_watch.run_schedule(ctx, _bj("2026-11-23", 2, 55)) == {}
    assert _daily_calls(fake) == 1
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 3, 0))
    assert (
        out["orders_watch"]["state"] == "stalled"
        and out["orders_watch"]["kind"] == "miaoshou"
    )
    assert (
        out["orders_watch"]["sent"]["sent"] is True
        and out["orders_watch"]["sent"]["receivers"] == 2
    )
    cards = _cards(fake, "POD 订单停了")
    assert len(cards) == 2 and cards[0]["header"]["template"] == "red"
    text = card_text(cards[0])
    assert "**妙手 11-22 06:58 之后没有新单进来**，已经 20 小时" in text
    assert (
        "mooya 从妙手拉单正常（最近一次 11-23 02:34），是妙手没从 Temu 拉到单" in text
    )
    assert daily_sales.MIAOSHOU_FIX in text and "显示 0 件是没进单，不是没卖" in text
    st = orders_watch.load(ctx)
    assert (
        st["state"] == "stalled"
        and st["gap"]["from"] == iso(FROM)
        and st["gap"]["kind"] == "miaoshou"
    )
    assert st.get("outbox") == []
    # 停着：之后每次看都不再提醒
    for minute in (11, 21, 31):
        orders_watch.run_schedule(ctx, _bj("2026-11-23", 3, minute))
    assert len(_cards(fake, "POD 订单停了")) == 2
    # doctor 一直报 warn，直到单回来
    check = next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"] == orders_watch.CHECK
    )
    assert not check["ok"] and check["level"] == "warn"
    assert check["detail"] == (
        "订单停了（妙手没进新单，妙手最新一单 11-22 06:58；11-23 03:00 发现）"
    )


def test_mooya_sync_stall_and_unreadable_mooya(home, fake) -> None:
    _watch(home, fake)
    ctx = reopen(home)
    # 妙手单是新的，mooya 3 小时没从妙手拉单
    _status(
        fake,
        "2026-11-23",
        through=_bj("2026-11-23", 7, 2),
        synced=_bj("2026-11-23", 7, 34),
    )
    assert orders_watch.run_schedule(ctx, _bj("2026-11-23", 10, 30)) == {}
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 10, 40))
    assert out["orders_watch"]["kind"] == "mooya"
    text = card_text(_cards(fake, "POD 订单停了")[0])
    assert (
        "**mooya 从 11-23 07:34 起没再从妙手拉单**" in text
        and "妙手最新一单 11-23 07:02" in text
    )
    # mooya 还没恢复拉单：妙手最新一单不算老，也不算回来
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 10, 51))
    assert out == {} and orders_watch.load(ctx)["state"] == "stalled"
    assert _cards(fake, "POD 订单恢复了") == []
    # 拉单好了（妙手那边没有新单也算回来）：恢复
    _status(
        fake,
        "2026-11-23",
        through=_bj("2026-11-23", 7, 2),
        synced=_bj("2026-11-23", 10, 45),
    )
    _seen(fake, _bj("2026-11-23", 10, 45))
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 11, 1))
    assert out["orders_watch"]["state"] == "recovering"
    assert "**mooya 又在从妙手拉单了**" in card_text(_cards(fake, "POD 订单恢复了")[0])

    # 另一回：一直读不到 mooya，满 3 小时提醒
    fake.temu_sales_fail.update({"ai_temu_deerflow": 503, "ai_temu": 503})
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, orders_watch.META)
    out = orders_watch.run_schedule(ctx, _bj("2026-11-24", 9, 0))
    assert "error" in out["orders_watch"] and "state" not in out["orders_watch"]
    assert orders_watch.load(ctx)["unread_since"] == iso(_bj("2026-11-24", 9, 0))
    out = orders_watch.run_schedule(ctx, _bj("2026-11-24", 12, 0))
    assert out["orders_watch"]["kind"] == "unread"
    assert "**读不到 mooya 的订单数据**（从 11-24 09:00 起）" in card_text(
        _cards(fake, "POD 订单停了")[-1]
    )


def test_mooya_without_order_sync_is_not_watched(home, fake) -> None:
    _watch(home, fake)
    ctx = reopen(home)
    _status(fake, "2026-11-23", through=FROM, synced=None)
    for tenant in TENANTS:
        fake.temu_sales[(tenant, "2026-11-23")]["ordersEnabled"] = False
    assert orders_watch.run_schedule(ctx, _bj("2026-11-23", 12)) == {}
    assert fake.feishu_cards == [] and orders_watch.load(ctx).get("state") is None


# ---------------------------------------------------------------- 恢复与补发


def test_recovery_then_corrections_and_summary_after_mooya_settles(home, fake) -> None:
    ctx = _stall(home, fake)
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, daily_sales.META_DAY, "2026-11-26")
    # 底账镜像：停单前 / 停单期间两款 / 恢复以后的首单
    _put_sale(
        ctx,
        "FLR0001",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_bj("2026-11-21", 10)),
            "unitsTotal": 9,
        },
        listed_at=iso(_bj("2026-11-01", 8)),
    )
    _put_sale(
        ctx,
        "JUHP0002",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_bj("2026-11-23", 10, 12)),
            "unitsTotal": 3,
        },
        listed_at=iso(_bj("2026-11-10", 8)),
        store="2店",
    )
    _put_sale(
        ctx,
        "WMT0003",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_bj("2026-11-26", 20)),
            "unitsTotal": 1,
        },
        listed_at=iso(_bj("2026-11-15", 8)),
        store="5店",
    )
    _put_sale(
        ctx,
        "LMT0004",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_bj("2026-11-27", 16)),
            "unitsTotal": 1,
        },
        listed_at=iso(_bj("2026-11-15", 8)),
        store="6店",
    )
    for day in ("2026-11-22", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"):
        _status(
            fake,
            day,
            through=_bj("2026-11-27", 14, 5),
            synced=_bj("2026-11-27", 15, 4),
            complete=True,
        )
    # 15:30 妙手又进单了
    _status(
        fake,
        "2026-11-27",
        through=_bj("2026-11-27", 14, 5),
        synced=_bj("2026-11-27", 15, 4),
    )
    _seen(fake, _bj("2026-11-27", 15, 4))
    resumed = _bj("2026-11-27", 15, 30)
    out = orders_watch.run_schedule(ctx, resumed)
    assert (
        out["orders_watch"]["state"] == "recovering"
        and out["orders_watch"]["sent"]["sent"] is True
    )
    text = card_text(_cards(fake, "POD 订单恢复了")[0])
    assert "**妙手又进单了**：最新一单 11-27 14:05" in text
    assert "停单从 11-22 06:58 起，到 11-27 15:30 共 5 天 8 小时" in text
    assert "11-22～11-26 每天一张销量更正卡" in text
    # 恢复了还在补单：停单期间的首单照样不逐款推
    assert orders_watch.in_gap(ctx, _bj("2026-11-27", 14, 0))
    assert not orders_watch.in_gap(ctx, resumed + dt.timedelta(minutes=1))
    # 15:40 mooya 又收进一批：重新等满 60 分钟
    _seen(fake, _bj("2026-11-27", 15, 34))
    assert orders_watch.run_schedule(ctx, _bj("2026-11-27", 15, 40)) == {}
    assert orders_watch.load(ctx)["gap"]["stable_since"] == iso(
        _bj("2026-11-27", 15, 40)
    )
    for minute in (50, 60, 70, 80, 90):
        assert (
            orders_watch.run_schedule(ctx, resumed + dt.timedelta(minutes=minute - 30))
            == {}
        )
    assert _cards(fake, "POD 销量") == []
    # 16:40：60 分钟没再收进新单，排好 5 张更正卡 + 汇总，这一分钟先发 11-22
    out = orders_watch.run_schedule(ctx, _bj("2026-11-27", 16, 40))
    assert (
        out["orders_watch"]["settled"] is True
        and out["orders_watch"]["gave_up"] is False
    )
    assert out["orders_watch"]["sent"] == {
        "kind": "correction",
        "day": "2026-11-22",
        "sent": True,
        "receivers": 2,
    }
    st = orders_watch.load(ctx)
    assert st["state"] == "ok" and "gap" not in st
    assert st["last_gap"] == {"from": iso(FROM), "to": iso(resumed)}
    assert [i.get("day") or i["kind"] for i in st["outbox"]] == [
        "2026-11-23",
        "2026-11-24",
        "2026-11-25",
        "2026-11-26",
        "summary",
    ]
    # 一分钟一张
    for minute in range(41, 46):
        orders_watch.run_schedule(ctx, _bj("2026-11-27", 16, minute))
    titles = [c["header"]["title"]["content"] for c in _cards(fake, "POD 销量")][::2]
    assert titles == [
        "POD 销量｜11-22 周日（更正）",
        "POD 销量｜11-23 周一（更正）",
        "POD 销量｜11-24 周二（更正）",
        "POD 销量｜11-25 周三（更正）",
        "POD 销量｜11-26 周四（更正）",
    ]
    summary = _cards(fake, "POD 新动销汇总")
    assert (
        len(summary) == 2
        and summary[0]["header"]["title"]["content"]
        == "POD 新动销汇总｜停单期间 11-22～11-27"
    )
    text = card_text(summary[0])
    assert "停单期间（11-22 06:58 ～ 11-27 15:30）第一次出单的款共 **2** 款" in text
    assert (
        "1. JUHP0002 2店：首单 11-23 10:12 · 累计 3 件" in text
        and "2. WMT0003 5店：首单 11-26 20:00 · 累计 1 件" in text
    )
    assert "FLR0001" not in text and "LMT0004" not in text and "可能还不全" not in text
    assert orders_watch.load(ctx)["outbox"] == []
    # 发完了：上一段停单仍认，之后的首单照常逐款推
    assert orders_watch.in_gap(
        ctx, _bj("2026-11-23", 10, 12)
    ) and not orders_watch.in_gap(ctx, _bj("2026-11-21", 10))
    assert orders_watch.run_schedule(ctx, _bj("2026-11-27", 16, 46)) == {}


def test_backfill_of_old_orders_counts_as_back(home, fake) -> None:
    """妙手补单先补进老单：最新一单还是几天前的，但比停单起点新，就算回来了（接着等补单入完账）。"""
    ctx = _stall(home, fake)
    _status(
        fake,
        "2026-11-27",
        through=_bj("2026-11-22", 9, 30),
        synced=_bj("2026-11-27", 15, 4),
    )
    _seen(fake, _bj("2026-11-27", 15, 4))
    out = orders_watch.run_schedule(ctx, _bj("2026-11-27", 15, 30))
    assert out["orders_watch"]["state"] == "recovering"
    assert "**妙手又进单了**：最新一单 11-22 09:30" in card_text(
        _cards(fake, "POD 订单恢复了")[0]
    )


def test_give_up_waiting_after_six_hours_and_empty_summary_is_not_sent(
    home, fake
) -> None:
    ctx = _stall(home, fake)
    # 还没推过停单那几天（例如单在早上 8 点前就回来了）：不补更正卡
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, daily_sales.META_DAY, "2026-11-21")
    _status(
        fake,
        "2026-11-23",
        through=_bj("2026-11-23", 7, 20),
        synced=_bj("2026-11-23", 7, 34),
    )
    _seen(fake, _bj("2026-11-23", 7, 34))
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 7, 40))
    assert out["orders_watch"]["state"] == "recovering"
    assert "补发：停单期间第一次出单的款有的话再发一张汇总" in card_text(
        _cards(fake, "POD 订单恢复了")[0]
    )
    # mooya 一直在收补单：6 小时到了照发
    step = _bj("2026-11-23", 7, 40)
    for n in range(1, 36):
        _seen(fake, step + dt.timedelta(minutes=10 * n))
        out = orders_watch.run_schedule(ctx, step + dt.timedelta(minutes=10 * n))
        assert "settled" not in out.get("orders_watch", {}), n
    _seen(fake, step + dt.timedelta(hours=6))
    out = orders_watch.run_schedule(ctx, step + dt.timedelta(hours=6))
    assert (
        out["orders_watch"]["settled"] is True
        and out["orders_watch"]["gave_up"] is True
    )
    # 停单期间一款新动销都没有：汇总不发，队列清空
    assert out["orders_watch"]["sent"] == {
        "kind": "summary",
        "sent": False,
        "reason": "没有要发的",
    }
    assert (
        _cards(fake, "POD 新动销汇总") == [] and orders_watch.load(ctx)["outbox"] == []
    )


def test_summary_says_it_may_be_incomplete_after_giving_up(home, fake) -> None:
    ctx = _stall(home, fake)
    _put_sale(
        ctx,
        "JUHP0002",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_bj("2026-11-23", 1, 0)),
            "unitsTotal": 2,
        },
        listed_at=iso(_bj("2026-11-10", 8)),
    )
    view = orders_watch.summary_view(ctx, FROM, _bj("2026-11-23", 7, 40), gave_up=True)
    assert view["count"] == 1 and view["codes"] == ["JUHP0002"]
    assert (
        view["lines"][-1]
        == "单回来 6 小时了 mooya 还在收补进来的单，这张汇总可能还不全"
    )


def test_failed_sends_retry_then_drop_and_doctor_warns(home, fake, monkeypatch) -> None:
    _watch(home, fake)
    ctx = reopen(home)
    _status(fake, "2026-11-23", through=FROM, synced=_bj("2026-11-23", 2, 34))
    monkeypatch.setattr(
        digest,
        "_send_all",
        lambda ctx, card: {
            "sent": False,
            "receivers": 0,
            "errors": [{"to": "POD 推送", "error": "飞书超时"}],
        },
    )
    out = orders_watch.run_schedule(ctx, _bj("2026-11-23", 3, 0))
    assert out["orders_watch"]["sent"]["sent"] is False
    st = orders_watch.load(ctx)
    assert st["outbox"][0]["tries"] == 1 and st["outbox"][0]["error"] == "飞书超时"
    # 队列里有卡时每分钟发一张，不问 mooya
    calls = _daily_calls(fake)
    for minute in range(1, orders_watch.SEND_TRIES):
        orders_watch.run_schedule(ctx, _bj("2026-11-23", 3, minute))
    assert _daily_calls(fake) == calls
    st = orders_watch.load(ctx)
    assert (
        st["outbox"] == []
        and st["dropped"][0]["kind"] == "stalled"
        and st["dropped"][0]["error"] == "飞书超时"
    )
    check = next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"] == orders_watch.CHECK
    )
    assert not check["ok"] and check["level"] == "warn"
    assert (
        "订单停了（妙手没进新单，妙手最新一单 11-22 06:58" in check["detail"]
        and "没发出去" in check["detail"]
    )


# ---------------------------------------------------------------- 停单期间的首单


def _sale(code: str, when: dt.datetime) -> dict:
    return {
        "code": code,
        "store": {"column": "2店 毛毯POD2店"},
        "monitor": {"firstOrderAt": iso(when), "unitsTotal": 1},
    }


def test_first_sales_inside_the_gap_are_not_pushed_one_by_one(home, fake) -> None:
    ctx = _stall(home, fake)
    now = _bj("2026-11-23", 3, 5)
    inside = _bj("2026-11-23", 1, 0)
    assert digest.fresh_first_sale(ctx, None, _sale("JUHP0002", inside), now) is None
    # 停单起点以前的首单照常
    before = _bj("2026-11-22", 6, 30)
    assert (
        digest.fresh_first_sale(ctx, None, _sale("JUHP0003", before), now)["code"]
        == "JUHP0003"
    )
    # 关掉停单提醒：不再压着
    set_config(home, "notify.orders_watch.enabled", False)
    assert (
        digest.fresh_first_sale(reopen(home), None, _sale("JUHP0002", inside), now)[
            "code"
        ]
        == "JUHP0002"
    )
    assert not orders_watch.in_gap(reopen(home), inside)


# ---------------------------------------------------------------- 手动补发、查看、配置


def test_manual_gap_lists_then_sends_and_refuses_while_automatic_runs(
    home, fake, capsys
) -> None:
    _watch(home, fake)
    ctx = reopen(home)
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, daily_sales.META_DAY, "2026-11-07")
    _put_sale(
        ctx,
        "JUHP0002",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_bj("2026-11-04", 10)),
            "unitsTotal": 3,
        },
        listed_at=iso(_bj("2026-10-10", 8)),
    )
    for day in ("2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"):
        _status(
            fake,
            day,
            through=_bj("2026-11-07", 14, 5),
            synced=_bj("2026-11-07", 15, 4),
            complete=True,
        )
    argv = (
        "report",
        "orders",
        "--gap-from",
        "2026-11-02T06:58+08:00",
        "--gap-to",
        "2026-11-07T15:30+08:00",
    )
    out = run(capsys, *argv)
    # 11-07 那张是单回来以后推的：只补 11-02～11-06
    assert out["dry_run"] is True and out["corrections"] == [
        "2026-11-02",
        "2026-11-03",
        "2026-11-04",
        "2026-11-05",
        "2026-11-06",
    ]
    assert out["summary"]["codes"] == ["JUHP0002"] and fake.feishu_cards == []
    assert orders_watch.load(reopen(home)).get("last_gap") is None
    out = run(capsys, *argv, "--send")
    assert [s.get("day") or s["kind"] for s in out["sent"]] == [
        *out["corrections"],
        "summary",
    ]
    assert all(s["sent"] for s in out["sent"]) and out["left"] == 0
    assert (
        len(_cards(fake, "POD 销量")) == 10 and len(_cards(fake, "POD 新动销汇总")) == 2
    )
    st = orders_watch.load(reopen(home))
    assert st["last_gap"] == {
        "from": iso(_bj("2026-11-02", 6, 58)),
        "to": iso(_bj("2026-11-07", 15, 30)),
    }
    assert orders_watch.in_gap(reopen(home), _bj("2026-11-04", 10))
    # 自动那一路正停着：不让手动补
    _status(fake, "2026-11-23", through=FROM, synced=_bj("2026-11-23", 2, 34))
    orders_watch.run_schedule(reopen(home), _bj("2026-11-23", 3, 0))
    from podflow import cli

    assert cli.main(list(argv)) != 0
    assert "自动的停单提醒正在处理" in capsys.readouterr().out
    assert cli.main(["report", "orders", "--send"]) != 0
    capsys.readouterr()


def test_report_orders_status_and_doctor(home, fake, capsys) -> None:
    _watch(home, fake)
    today = (
        dt.datetime.now(dt.UTC)
        .astimezone(daily_sales._tz(reopen(home)))
        .date()
        .isoformat()
    )
    now = dt.datetime.now(dt.UTC)
    _status(
        fake,
        today,
        through=now - dt.timedelta(hours=3),
        synced=now - dt.timedelta(minutes=12),
    )
    out = run(capsys, "report", "orders")
    assert (
        out["enabled"]
        and out["state"] == "ok"
        and out["stall_hours"] == 20
        and out["sync_hours"] == 3
    )
    assert (
        out["live"]["through_lag_hours"] == 3.0
        and out["live"]["synced_lag_minutes"] == 12
        and out["live"]["stalled"] is False
    )
    assert out["text"].startswith(
        "开着：妙手 20 小时没进新单、或 mooya 3 小时没从妙手拉单，就在推送群提醒；还没看过"
    )
    check = next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"] == orders_watch.CHECK
    )
    assert check["ok"] and check["detail"] == out["text"]
    set_config(home, "notify.orders_watch.enabled", False)
    check = next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"] == orders_watch.CHECK
    )
    assert check["ok"] and check["detail"].startswith("关着")
    assert orders_watch.run_schedule(reopen(home), now) == {}


def test_settings_validation(home, fake) -> None:
    ctx = reopen(home)
    assert orders_watch.settings(ctx) == {
        "enabled": False,
        "stall_hours": 20.0,
        "sync_hours": 3.0,
    }
    for bad in ({"stall_hours": "abc"}, {"stall_hours": 0}, {"sync_hours": -1}):
        set_config(home, "notify.orders_watch", {"enabled": True, **bad})
        with pytest.raises(ConfigError):
            orders_watch.settings(reopen(home))
        # 写错了：当没开，判断「今天」有没有停单用缺省
        assert orders_watch.enabled(reopen(home)) is False
        assert orders_watch.lagging(reopen(home), FROM, FROM + dt.timedelta(hours=20))
        check = next(
            c
            for c in doctor.run(reopen(home))["checks"]
            if c["check"] == orders_watch.CHECK
        )
        assert not check["ok"] and check["level"] == "error"
    set_config(
        home,
        "notify.orders_watch",
        {"enabled": True, "stall_hours": 30, "sync_hours": 1.5},
    )
    conf = orders_watch.settings(reopen(home))
    assert conf["stall_hours"] == 30 and conf["sync_hours"] == 1.5
    assert not orders_watch.lagging(reopen(home), FROM, FROM + dt.timedelta(hours=29))


def test_digest_schedule_runs_the_watch_and_survives_its_errors(
    home, fake, monkeypatch
) -> None:
    _watch(home, fake)
    ctx = reopen(home)
    _status(fake, "2026-11-23", through=FROM, synced=_bj("2026-11-23", 2, 34))
    out = digest.run_schedule(ctx, _bj("2026-11-23", 3, 0))
    assert out["orders_watch"]["state"] == "stalled"

    def boom(*_a, **_k):
        raise RuntimeError("坏了")

    monkeypatch.setattr(orders_watch, "run_schedule", boom)
    out = digest.run_schedule(ctx, _bj("2026-11-23", 3, 1))
    assert out["orders_watch_error"] == "RuntimeError: 坏了"
