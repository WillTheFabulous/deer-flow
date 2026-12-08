"""每日销量总结（daily_sales.py，2026-11-13）：等昨天的单在妙手里到齐（mooya complete）推「昨日销量」（最晚 wait_until 照发），
各客户端按妙手店铺合并、认不出货号的同一店只算一次、排名前 top 款；随时查 `report sales` / `ui sales`。
2026-11-17 起卡片写「妙手订单进到几点下的单」（mooya ordersThrough；老 mooya 没有时写「订单同步到」）。
假 mooya 的 /temu/sales/daily 在 conftest 的 FakeProvider._mooya_temu。"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from conftest import card_buttons, card_text, reopen, set_config
from podflow import daily_sales, digest, doctor
from podflow.config import ConfigError
from podflow.stages.common import StageError
from test_ui import _enable_feishu, run

TZ = ZoneInfo("Asia/Shanghai")
RECEIVERS = [{"name": "韦笑", "open_id": "ou_weixiao"}, {"name": "盘帅", "open_id": "ou_panshuai"}]
DAY = "2026-11-13"


def _bj(day: str, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00").replace(tzinfo=TZ).astimezone(dt.UTC)


def _store(key, label, shop, units=0, orders=0, active=0, new=0, unmatched=0):
    return {
        "key": key,
        "label": label,
        "column": f"{label} 店名{key[-1]}",
        "shopId": shop,
        "units": units,
        "orders": orders,
        "activeCodes": active,
        "newCodes": new,
        "unmatchedUnits": unmatched,
        "unmatchedOrders": unmatched,
    }


def _code(code, label, units, orders, *, new=False, total=None):
    return {"code": code, "store": "s?", "label": label, "units": units, "orders": orders, "isNew": new, "unitsTotal": total}


def _payload(
    day: str = DAY,
    *,
    synced: str = "2026-11-13T16:12:00Z",
    complete: bool = True,
    tenant: str = "deerflow",
    through: str | None = None,
):
    if tenant == "deerflow":
        stores = [
            _store("s1", "1店", "17356855", 2, 1, 1, 0, unmatched=1),
            _store("s3", "3店", "19569774", 5, 4, 3, 1),
            _store("s4", "4店", "19569702"),
        ]
        # FLow0002 件数多、单数少：排名先看件数
        codes = [
            _code("FLow0002", "3店", 3, 1, total=9),
            _code("FLRP0001", "1店", 2, 2, total=3),
            _code("FLow0003", "3店", 1, 1, total=4),
            _code("FLow0001", "3店", 1, 1, new=True, total=1),
        ]
    else:
        stores = [_store("s1", "1店", "17356855", 4, 3, 1, 1, unmatched=1), _store("s2", "2店", "18580271")]
        codes = [_code("FLR0089", "1店", 4, 3, new=True, total=4)]
    out = {"date": day, "ordersSyncedAt": synced, "complete": complete, "stores": stores, "codes": codes}
    # 不传 through = 老 mooya（11-17 之前没有 ordersThrough）
    if through is not None:
        out["ordersThrough"] = through
    return out


def _setup(home, fake, *, enabled: bool = True, **conf) -> None:
    _enable_feishu(home)
    with open(home / "secrets.env", "a", encoding="utf-8") as fh:
        fh.write("MOOYA_SERVICE_TOKEN_DEERFLOW=test-mooya-deerflow\nMOOYA_TOKEN_AI_TEMU=test-mooya-ai-temu\n")
    fake.mooya_tokens["test-mooya-ai-temu"] = ("temu-ledger-ai-temu", "ai_temu")
    set_config(
        home,
        "mooya.clients",
        {"deerflow": {"token_name": "MOOYA_SERVICE_TOKEN_DEERFLOW"}, "ai_temu": {"token_name": "MOOYA_TOKEN_AI_TEMU"}},
    )
    set_config(home, "temu.listed.source", "mooya")
    set_config(home, "temu.listed.clients", ["deerflow", "ai_temu"])
    set_config(home, "notify.style", "brief")
    set_config(home, "notify.sales.receivers", RECEIVERS)
    set_config(home, "notify.daily_sales", {"enabled": enabled, **conf})


def _sales(fake, day: str = DAY, **kw) -> None:
    fake.temu_sales[("ai_temu_deerflow", day)] = _payload(day, **kw)
    fake.temu_sales[("ai_temu", day)] = _payload(day, **kw, tenant="ai_temu")


def _sales_calls(fake) -> list:
    return [c for c in fake.temu_calls if c[1] == "/temu/sales/daily"]


def _cards(fake) -> list[dict]:
    return [c for c in fake.feishu_cards if c["header"]["title"]["content"].startswith("POD 销量")]


# ---------------------------------------------------------------- 哪一天、配置


def test_resolve_day_understands_relative_and_short_dates(home, fake) -> None:
    ctx = reopen(home)
    now = _bj("2026-11-14", 0, 5)
    assert daily_sales.resolve_day(ctx, None, now) == "2026-11-13"
    for text, want in (
        ("昨天", "2026-11-13"),
        ("yesterday", "2026-11-13"),
        ("今日", "2026-11-14"),
        ("前天", "2026-11-12"),
        ("11-12", "2026-11-12"),
        ("11月2日", "2026-11-02"),
        ("11/2", "2026-11-02"),
        ("2026-11-01", "2026-11-01"),
    ):
        assert daily_sales.resolve_day(ctx, text, now) == want, text
    # 只写月日、还没到的：去年那一天
    assert daily_sales.resolve_day(ctx, "12-31", _bj("2026-01-02", 9)) == "2025-12-31"
    # 星期几（11-14 是周六）：「周X」是今天或之前最近的周 X，「上周X」是上一个自然周（周一起算）的周 X
    for text, want in (
        ("周一", "2026-11-09"),
        ("周六", "2026-11-14"),
        ("周日", "2026-11-08"),
        ("礼拜天", "2026-11-08"),
        ("星期三", "2026-11-11"),
        ("上周一", "2026-11-02"),
        ("上周日", "2026-11-08"),
        ("上星期六", "2026-11-07"),
    ):
        assert daily_sales.resolve_day(ctx, text, now) == want, text
    # 周一当天问「周一」是今天，问「上周一」是七天前
    monday = _bj("2026-11-16", 10)
    assert daily_sales.resolve_day(ctx, "周一", monday) == "2026-11-16"
    assert daily_sales.resolve_day(ctx, "上周一", monday) == "2026-11-09"
    for bad in ("明天", "2026-11-20", "13-40", "abc", "周八", "下周一"):
        with pytest.raises(StageError):
            daily_sales.resolve_day(ctx, bad, now)


def test_settings_defaults_and_validation(home, fake) -> None:
    ctx = reopen(home)
    # 测试配置关着；样例开着
    assert daily_sales.settings(ctx)["enabled"] is False
    set_config(home, "notify.daily_sales", {"enabled": True})
    conf = daily_sales.settings(reopen(home))
    assert conf == {"enabled": True, "at": (0, 0), "wait_until": (10, 0), "top": 10}
    # 配置里写空：落到代码缺省（也是 10:00，妙手早上那批 6:30–8:00 进来之后）
    set_config(home, "notify.daily_sales", {"enabled": True, "at": None, "wait_until": None})
    assert daily_sales.settings(reopen(home))["wait_until"] == (10, 0)
    set_config(home, "notify.daily_sales", {"enabled": True, "at": "02:00", "wait_until": "01:00"})
    with pytest.raises(ConfigError):
        daily_sales.settings(reopen(home))
    set_config(home, "notify.daily_sales", {"enabled": True, "top": 0})
    with pytest.raises(ConfigError):
        daily_sales.settings(reopen(home))


def test_doctor_mentions_daily_sales(home, fake) -> None:
    _setup(home, fake)
    check = next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == "通知方式（notify.style）")
    assert check["ok"] and "每日销量 00:00 起等昨天的单在妙手里到齐、最晚 10:00 发，排名前 10 款" in check["detail"]
    set_config(home, "notify.daily_sales", {"enabled": True, "at": "03:00", "wait_until": "01:00"})
    check = next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == "通知方式（notify.style）")
    assert not check["ok"] and "wait_until" in check["detail"]


# ---------------------------------------------------------------- 合并与卡片


def test_two_clients_merge_by_shop_and_card_lists_stores_and_ranking(home, fake) -> None:
    _setup(home, fake)
    _sales(fake)
    ctx = reopen(home)
    view = daily_sales.build(ctx, None, _bj("2026-11-14", 0, 20))
    assert view["title"] == "POD 销量｜11-13 周五"
    # 1店在两个客户端各一行：件数相加；认不出货号的 1 件两边都报，只算一次
    one = view["stores"][0]
    assert one["name"] == "1店 店名1" and one["units"] == 6 and one["orders"] == 4 and one["activeCodes"] == 2
    assert one["newCodes"] == 1 and one["unmatchedUnits"] == 1
    assert [s["label"] for s in view["stores"]] == ["1店", "2店", "3店", "4店"]
    assert view["totals"] == {"units": 12, "orders": 9, "activeCodes": 5, "newCodes": 2, "unmatchedUnits": 1}
    # 排名：件数 → 单数 → 货号
    assert [c["code"] for c in view["codes"]] == ["FLR0089", "FLow0002", "FLRP0001", "FLow0001", "FLow0003"]
    assert view["lines"] == [
        "**合计** 12 件 · 9 单 · 动销 5 款（新动销 2 款）",
        "",
        "**各店**",
        "- 1店 店名1：6 件 · 4 单 · 动销 2 款（新 1）；另 1 件对不上货号",
        "- 2店 店名2：0 件",
        "- 3店 店名3：5 件 · 4 单 · 动销 3 款（新 1）",
        "- 4店 店名4：0 件",
        "",
        "**销量排名**",
        "1. FLR0089 1店：4 件 · 3 单 · 新动销",
        "2. FLow0002 3店：3 件 · 1 单 · 累计 9 件",
        "3. FLRP0001 1店：2 件 · 累计 3 件",
        "4. FLow0001 3店：1 件 · 新动销",
        "5. FLow0003 3店：1 件 · 累计 4 件",
        "",
        "订单同步到 11-14 00:12",
    ]
    card = daily_sales.card(view)
    assert card["header"]["title"]["content"] == "POD 销量｜11-13 周五"
    assert [b["value"] for b in card_buttons(card)] == [{"action": "pod_dashboard"}]
    # 两个客户端各问一次、都问的是这一天
    assert sorted(c[2]["date"] for c in _sales_calls(fake)) == [DAY, DAY]


def test_top_limit_folds_the_rest_and_today_says_so_far(home, fake) -> None:
    _setup(home, fake, top=2)
    _sales(fake, "2026-11-14", synced="2026-11-14T02:30:00Z", complete=False)
    view = daily_sales.build(reopen(home), "今天", _bj("2026-11-14", 10, 45))
    assert view["title"] == "POD 销量｜今天 11-14（截至 10:45）"
    # 今天还没完：只写同步到几点，不写「不全」
    assert view["lines"][-6:] == [
        "**销量排名**",
        "1. FLR0089 1店：4 件 · 3 单 · 新动销",
        "2. FLow0002 3店：3 件 · 1 单 · 累计 9 件",
        "- 另 3 款共 4 件",
        "",
        "订单同步到 11-14 10:30",
    ]
    assert [c["code"] for c in view["codes"]] == ["FLR0089", "FLow0002"] and view["more_codes"] == 3


def test_incomplete_day_and_missing_client_are_written_on_the_card(home, fake) -> None:
    _setup(home, fake)
    fake.temu_sales[("ai_temu_deerflow", DAY)] = _payload(synced="2026-11-13T15:40:00Z", complete=False)
    fake.temu_sales_fail["ai_temu"] = 404
    view = daily_sales.build(reopen(home), DAY, _bj("2026-11-14", 1, 0))
    assert view["ok"] and not view["complete"]
    assert view["lines"][-2:] == [
        "订单同步到 11-13 23:40，这一天的数可能还不全",
        "ai_temu 那边没读到：mooya 还没上按天销量接口（/temu/sales/daily）",
    ]
    # 精作款那边没读到：只剩流水线款的数
    assert view["totals"]["units"] == 8 and [c["code"] for c in view["codes"]][0] == "FLow0002"


BATCHES = "妙手每天约 0 点后、早上 7 点前后各从 Temu 拉一次单"


def test_card_says_how_far_miaoshou_orders_reach(home, fake) -> None:
    """2026-11-17：卡片写妙手订单进到哪一单（mooya ordersThrough），不再写 mooya 拉单拉到几点。"""
    _setup(home, fake)
    # 过去的一天、到齐了：妙手已经进了次日 07:02 下的单
    _sales(fake, synced="2026-11-14T00:00:00Z", through="2026-11-13T23:02:00Z")
    view = daily_sales.build(reopen(home), DAY, _bj("2026-11-14", 8, 30))
    assert view["complete"] and view["ordersThrough"] == "2026-11-13T23:02:00+00:00"
    assert view["lines"][-1] == "妙手订单进到 11-14 07:02 下的单，这一天的单已到齐"
    # 过去的一天、没齐：拉单游标早过了零点，妙手却只进到这一天 07:02 的单（11-16 那次就是这样）
    _sales(fake, synced="2026-11-13T17:29:00Z", complete=False, through="2026-11-12T23:02:00Z")
    view = daily_sales.build(reopen(home), DAY, _bj("2026-11-14", 1, 30))
    assert not view["complete"]
    assert view["lines"][-1] == f"妙手订单只进到 11-13 07:02 下的单，这一天的数还不全；{BATCHES}"
    # 两个客户端各报一个：取早的那个
    fake.temu_sales[("ai_temu", DAY)] = _payload(
        DAY, synced="2026-11-13T17:29:00Z", complete=False, tenant="ai_temu", through="2026-11-12T23:05:00Z"
    )
    assert daily_sales.build(reopen(home), DAY, _bj("2026-11-14", 1, 30))["ordersThrough"] == "2026-11-12T23:02:00+00:00"
    # 有一边是老 mooya（没给 ordersThrough）：退回写拉单游标
    fake.temu_sales[("ai_temu", DAY)] = _payload(DAY, synced="2026-11-13T17:29:00Z", complete=False, tenant="ai_temu")
    view = daily_sales.build(reopen(home), DAY, _bj("2026-11-14", 1, 30))
    assert view["ordersThrough"] is None and view["lines"][-1] == "订单同步到 11-14 01:29，这一天的数可能还不全"


def test_today_title_and_last_line_say_how_far_orders_reach(home, fake) -> None:
    _setup(home, fake)
    _sales(fake, "2026-11-14", synced="2026-11-14T02:30:00Z", complete=False, through="2026-11-13T23:02:00Z")
    view = daily_sales.build(reopen(home), "今天", _bj("2026-11-14", 10, 45))
    assert view["title"] == "POD 销量｜今天 11-14（妙手订单进到 07:02）"
    assert view["lines"][-1] == f"妙手订单进到 11-14 07:02 下的单；{BATCHES}"
    # 今天的单一单都还没进来：标题写到前一天那一单
    _sales(fake, "2026-11-14", synced="2026-11-13T17:30:00Z", complete=False, through="2026-11-13T15:43:00Z")
    view = daily_sales.build(reopen(home), "今天", _bj("2026-11-14", 1, 45))
    assert view["title"] == "POD 销量｜今天 11-14（妙手订单进到 11-13 23:43）"


def test_day_with_no_orders_in_says_missing_not_zero(home, fake) -> None:
    """2026-11-27：妙手 11-22 06:58 起停单，11-26 那张六店都是 0 件、只在最后一行小字写着「只进到 11-22 06:58」，看起来像没卖。
    现在妙手最新一单早于这一天零点就是一单都没进来：红卡、标题写「订单没进来」、不列各店的 0 件、写明怎么处理。"""
    _setup(home, fake)
    _sales(
        fake,
        "2026-11-26",
        synced="2026-11-27T05:32:00Z",
        complete=False,
        through="2026-11-21T22:58:00Z",
    )
    view = daily_sales.build(reopen(home), "2026-11-26", _bj("2026-11-27", 10))
    assert (
        view["state"] == daily_sales.STATE_MISSING
        and view["title"] == "POD 销量｜11-26 周四（订单没进来）"
    )
    assert view["lines"] == [
        "**这一天的单一单都没进来，不是卖了 0 件**",
        "妙手最新一单停在 11-22 06:58，已经 5 天 3 小时没进新单",
        f"**要做**：{daily_sales.MIAOSHOU_FIX}",
    ]
    assert daily_sales.card(view)["header"]["template"] == "red"
    # 开着停单提醒：写明单补进来以后会补发更正卡
    set_config(home, "notify.orders_watch", {"enabled": True})
    view = daily_sales.build(reopen(home), "2026-11-26", _bj("2026-11-27", 10))
    assert view["lines"][-1] == "单补进来以后会补发更正卡"
    # 定时那一路到 10:00 照发这张红卡
    ctx = reopen(home)
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, daily_sales.META_DAY, "2026-11-25")
    out = daily_sales.run_schedule(ctx, _bj("2026-11-27", 10))
    assert out["daily_sales"]["sent"] is True
    assert (
        _cards(fake)[0]["header"]["title"]["content"]
        == "POD 销量｜11-26 周四（订单没进来）"
    )


def test_partial_today_and_correction_titles(home, fake) -> None:
    _setup(home, fake)
    # 零点之后的单进来过、次日的还没有：还不全
    _sales(fake, synced="2026-11-13T17:29:00Z", complete=False, through="2026-11-12T23:02:00Z")
    view = daily_sales.build(reopen(home), DAY, _bj("2026-11-14", 1, 30))
    assert (
        view["state"] == daily_sales.STATE_PARTIAL
        and view["title"] == "POD 销量｜11-13 周五（还不全）"
    )
    assert (
        daily_sales.card(view)["header"]["template"] == "blue"
        and "**各店**" in view["lines"]
    )
    data = daily_sales.fetch(reopen(home), DAY)
    assert (
        daily_sales.view(
            reopen(home), DAY, data, _bj("2026-11-14", 1, 30), correction=True
        )["title"]
        == "POD 销量｜11-13 周五（更正·还不全）"
    )
    _sales(fake, synced="2026-11-14T00:00:00Z", through="2026-11-13T23:02:00Z")
    data = daily_sales.fetch(reopen(home), DAY)
    view = daily_sales.view(
        reopen(home), DAY, data, _bj("2026-11-14", 8, 30), correction=True
    )
    assert (
        view["state"] == daily_sales.STATE_COMPLETE
        and view["title"] == "POD 销量｜11-13 周五（更正）"
    )
    # 今天：凌晨等妙手那一批是常态，不算没进单
    _sales(
        fake,
        "2026-11-14",
        synced="2026-11-13T21:00:00Z",
        complete=False,
        through="2026-11-13T15:59:00Z",
    )
    view = daily_sales.build(reopen(home), "今天", _bj("2026-11-14", 5))
    assert (
        view["state"] == daily_sales.STATE_TODAY
        and view["title"] == "POD 销量｜今天 11-14（妙手订单进到 11-13 23:59）"
    )
    # 妙手停了 20 小时：今天也是没进单
    view = daily_sales.build(reopen(home), "今天", _bj("2026-11-14", 20))
    assert (
        view["state"] == daily_sales.STATE_MISSING
        and view["title"] == "POD 销量｜今天 11-14（订单没进来）"
    )
    assert view["lines"][0] == "**今天的单一单都没进来，不是卖了 0 件**"
    assert view["lines"][1] == "妙手最新一单停在 11-13 23:59，已经 20 小时没进新单"


def test_empty_day_and_nothing_read(home, fake) -> None:
    _setup(home, fake)
    fake.temu_stores["ai_temu_deerflow"] = [{"key": "s3", "label": "3店", "column": "3店 CozWeave H"}]
    view = daily_sales.build(reopen(home), "2026-10-01", _bj("2026-11-14", 9))
    assert view["ok"] and view["lines"][:5] == [
        "**合计** 0 件 · 0 单 · 动销 0 款",
        "",
        "**各店**",
        "- 3店 CozWeave H：0 件",
        "",
    ]
    assert "这一天没有动销" in view["lines"]
    fake.temu_sales_fail.update({"ai_temu_deerflow": 503, "ai_temu": 503})
    view = daily_sales.build(reopen(home), "2026-10-01", _bj("2026-11-14", 9))
    assert not view["ok"] and view["lines"][0] == "这一天的销量没读到"
    assert daily_sales.card(view)["header"]["template"] == "orange"


def test_local_ledger_source_cannot_report(home, fake) -> None:
    _setup(home, fake)
    set_config(home, "temu.listed.source", "local")
    with pytest.raises(StageError, match="没接 mooya 底账"):
        daily_sales.build(reopen(home), None, _bj("2026-11-14", 9))
    # 定时那一路不报错、不问 mooya
    assert daily_sales.run_schedule(reopen(home), _bj("2026-11-14", 0, 30)) == {}
    assert _sales_calls(fake) == []


# ---------------------------------------------------------------- 定时


def test_schedule_first_open_only_records_then_waits_for_sync_and_sends_once(home, fake) -> None:
    _setup(home, fake)
    ctx = reopen(home)
    # 第一次打开（11-13 傍晚）：记下 11-12，不发、不问 mooya
    assert daily_sales.run_schedule(ctx, _bj(DAY, 19)) == {}
    assert ctx.db.get_meta(daily_sales.META_DAY) == "2026-11-12" and _sales_calls(fake) == []
    assert daily_sales.run_schedule(ctx, _bj(DAY, 23, 59)) == {}
    # 0 点：订单只同步到 23:40，等
    _sales(fake, synced="2026-11-13T15:40:00Z", complete=False)
    out = daily_sales.run_schedule(ctx, _bj("2026-11-14", 0, 1))
    assert out["daily_sales"]["waiting"] == "这一天的单还没到齐" and _cards(fake) == []
    assert ctx.db.get_meta(daily_sales.META_DAY) == "2026-11-12"
    # 00:12 同步过零点：发给两个人，记下 11-13
    _sales(fake)
    out = daily_sales.run_schedule(ctx, _bj("2026-11-14", 0, 13))
    assert out["daily_sales"] == {"day": DAY, "complete": True, "sent": True, "receivers": 2}
    assert sorted(m["to"] for m in fake.feishu_sent if m["title"].startswith("POD 销量")) == ["ou_panshuai", "ou_weixiao"]
    assert "订单同步到 11-14 00:12" in card_text(_cards(fake)[0])
    assert ctx.db.get_meta(daily_sales.META_DAY) == DAY
    # 发过了：之后每分钟都不再问、不再发
    calls = len(_sales_calls(fake))
    assert daily_sales.run_schedule(ctx, _bj("2026-11-14", 0, 14)) == {}
    assert daily_sales.run_schedule(ctx, _bj("2026-11-14", 23, 59)) == {}
    assert len(_sales_calls(fake)) == calls and len(_cards(fake)) == 2


def test_schedule_sends_anyway_at_wait_until(home, fake) -> None:
    _setup(home, fake)
    ctx = reopen(home)
    daily_sales.run_schedule(ctx, _bj(DAY, 12))
    # 妙手早上那批一直没进来：缺省等到 10:00 照发，卡片写明不全
    _sales(fake, synced="2026-11-14T01:59:00Z", complete=False, through="2026-11-12T23:02:00Z")
    assert "waiting" in daily_sales.run_schedule(ctx, _bj("2026-11-14", 9, 59))["daily_sales"]
    out = daily_sales.run_schedule(ctx, _bj("2026-11-14", 10, 0))
    assert out["daily_sales"]["sent"] is True and out["daily_sales"]["complete"] is False
    assert f"妙手订单只进到 11-13 07:02 下的单，这一天的数还不全；{BATCHES}" in card_text(_cards(fake)[0])
    assert ctx.db.get_meta(daily_sales.META_DAY) == DAY


def test_schedule_waits_for_the_morning_batch_instead_of_sending_at_one(home, fake) -> None:
    """11-16 那次：00:29 拉单游标过了零点就发了，妙手晚上那批（07:02 以后的单）还没进来，卡片只有 42 件。
    现在 mooya 要妙手里进来过次日的单才算齐：0 点、1 点都接着等，早上那批进来才发。"""
    _setup(home, fake)
    ctx = reopen(home)
    daily_sales.run_schedule(ctx, _bj(DAY, 12))
    _sales(fake, synced="2026-11-13T16:29:00Z", complete=False, through="2026-11-12T23:02:00Z")
    for hour, minute in ((0, 30), (1, 0), (7, 0)):
        out = daily_sales.run_schedule(ctx, _bj("2026-11-14", hour, minute))
        assert out["daily_sales"]["waiting"] == "这一天的单还没到齐", (hour, minute)
        assert out["daily_sales"]["ordersThrough"] == "2026-11-12T23:02:00+00:00"
    assert _cards(fake) == [] and ctx.db.get_meta(daily_sales.META_DAY) == "2026-11-12"
    _sales(fake, synced="2026-11-13T23:29:00Z", through="2026-11-13T23:20:00Z")
    out = daily_sales.run_schedule(ctx, _bj("2026-11-14", 7, 31))
    assert out["daily_sales"] == {"day": DAY, "complete": True, "sent": True, "receivers": 2}
    assert "妙手订单进到 11-14 07:20 下的单，这一天的单已到齐" in card_text(_cards(fake)[0])


def test_schedule_retries_unreadable_mooya_then_gives_up(home, fake) -> None:
    _setup(home, fake)
    ctx = reopen(home)
    daily_sales.run_schedule(ctx, _bj(DAY, 12))
    fake.temu_sales_fail.update({"ai_temu_deerflow": 404, "ai_temu": 503})
    # 缺省 wait_until 10:00，再试 2 小时：12:00 放弃这一天
    out = daily_sales.run_schedule(ctx, _bj("2026-11-14", 11, 59))
    assert out["daily_sales"]["waiting"] == "mooya 读不到" and len(out["daily_sales"]["errors"]) == 2
    assert ctx.db.get_meta(daily_sales.META_DAY) == "2026-11-12"
    out = daily_sales.run_schedule(ctx, _bj("2026-11-14", 12, 0))
    assert out["daily_sales"]["sent"] is False and "不发" in out["daily_sales"]["reason"]
    assert ctx.db.get_meta(daily_sales.META_DAY) == DAY and _cards(fake) == []


def test_schedule_respects_at_and_disabled(home, fake) -> None:
    _setup(home, fake, at="08:00", wait_until="09:00")
    ctx = reopen(home)
    daily_sales.run_schedule(ctx, _bj(DAY, 12))
    _sales(fake)
    assert daily_sales.run_schedule(ctx, _bj("2026-11-14", 7, 59)) == {}
    assert _sales_calls(fake) == []
    assert daily_sales.run_schedule(ctx, _bj("2026-11-14", 8, 0))["daily_sales"]["sent"] is True
    set_config(home, "notify.daily_sales.enabled", False)
    ctx = reopen(home)
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, daily_sales.META_DAY, "2026-11-12")
    assert daily_sales.run_schedule(ctx, _bj("2026-11-14", 8, 30)) == {}


def test_schedule_takes_a_lease(home, fake, monkeypatch) -> None:
    _setup(home, fake)
    ctx = reopen(home)
    daily_sales.run_schedule(ctx, _bj(DAY, 12))
    _sales(fake)
    monkeypatch.setattr(daily_sales.lease, "take", lambda *a, **k: False)
    assert daily_sales.run_schedule(ctx, _bj("2026-11-14", 0, 20)) == {}
    assert _cards(fake) == [] and ctx.db.get_meta(daily_sales.META_DAY) == "2026-11-12"


def test_digest_schedule_runs_daily_sales_and_survives_its_errors(home, fake, monkeypatch) -> None:
    _setup(home, fake)
    ctx = reopen(home)
    daily_sales.run_schedule(ctx, _bj(DAY, 12))
    _sales(fake)
    out = digest.run_schedule(ctx, _bj("2026-11-14", 0, 20))
    assert out["daily_sales"]["sent"] is True

    def boom(*_a, **_k):
        raise RuntimeError("坏了")

    monkeypatch.setattr(daily_sales, "run_schedule", boom)
    out = digest.run_schedule(ctx, _bj("2026-11-14", 0, 21))
    assert out["daily_sales_error"] == "RuntimeError: 坏了"


# ---------------------------------------------------------------- 随时查


def test_report_sales_cli_card_to_me_and_ui(home, fake, capsys, monkeypatch) -> None:
    _setup(home, fake, enabled=False)
    today = dt.datetime.now(TZ).date()
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    _sales(fake, yesterday)
    out = run(capsys, "report", "sales", "--card")
    assert out["date"] == yesterday and out["totals"]["units"] == 12
    assert out["card"]["header"]["title"]["content"].startswith("POD 销量｜")
    assert fake.feishu_cards == []
    monkeypatch.setenv("DEERFLOW_CHANNEL_USER_ID", "ou_asker")
    out = run(capsys, "report", "sales", "--date", "昨天", "--to-me")
    assert out["sent"]["sent"] is True
    assert [m["to"] for m in fake.feishu_sent] == ["ou_asker"]
    out = run(capsys, "ui", "sales", "--date", "今天")
    assert out["title"].startswith("POD 销量｜今天") and out["card"]["elements"]
    # 随时查不动定时那一路记下的日子
    assert reopen(home).db.get_meta(daily_sales.META_DAY) is None
    assert cli_error(capsys, "ui", "sales", "--date", "明天")


def cli_error(capsys, *argv: str) -> bool:
    from podflow import cli

    code = cli.main(list(argv))
    capsys.readouterr()
    return code != 0
