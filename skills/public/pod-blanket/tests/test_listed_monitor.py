"""已上架款监控（2026-11-07，feature-plans/pod-listed-monitoring；mooya feature-plans/temu-listed-monitoring）：

- mooya 底账每行带 monitor 块（妙手发布记录 / 订单算的），「已上架的款」/ 精作款多 12 列程序列（上架时间、类目、后台链接、
  发布失败、首单时间、动销天数、最近一单、订单数、近 30 天销量、售后件数、取消件数、售后原因）；
- 发布记录有商品 ID 的行「Temu 商品 ID」改由程序写，订单同步上了的店「累计销量」「近 7 天销量」「累计销售额」「数据更新日期」
  改由程序写：人再改不推给 mooya、下次同步改回，没同步的店照旧人填；
- 数字按数值比（飞书把 1018.0 回成 1018 不算人改、不反复重写）；老表补列、改说明；
- 店铺级提醒：妙手授权快到期、订单同步上了却好几天没有新订单。
"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import reopen, set_config
from podflow import digest, feishu, feishu_table, listed_table, views
from podflow.util import dumps
from test_mooya_listing import S1, S2, _ledger_source, _listed_records, _mooya_stores
from test_temu import _ready, spawned  # noqa: F401 — spawned 是夹具

pytestmark = pytest.mark.usefixtures("spawned")

SELLER = "https://seller.kuajingmaihuo.com/goods/product-create/product-edit?productId=4213430985"
FULL_MONITOR = {
    "publishedAt": "2026-09-02T02:00:40Z",
    "platformItemId": "4213430985",
    "sellerUrl": SELLER,
    "category": "家居、厨房用品>床上用品>毯子、盖毯>小盖毯、午休毯",
    "publishFailures": 1,
    "lastPublishError": "中文或英文标题中包含不合规词",
    "ordersSynced": True,
    "firstOrderAt": "2026-10-14T12:58:57Z",
    "lastOrderAt": "2026-11-05T01:00:00Z",
    "firstSaleDays": 42.5,
    "ordersTotal": 3,
    "unitsTotal": 4,
    "units7d": 2,
    "units30d": 4,
    "revenue": 1018.0,
    "afterSalesUnits": 1,
    "cancelUnits": 1,
    "sizes": {"60*80": 2, "50*60": 2},
    "afterSales": {"return_and_refund": 1},
    "reasons": {"投递失败": 2, "误购": 1, "描述不准确": 1, "发错货了": 1},
    "at": "2026-11-07T04:00:00Z",
}
PUBLISH_ONLY = {
    "publishedAt": "2026-10-25T03:30:20Z",
    "platformItemId": None,
    "sellerUrl": None,
    "category": "毯子、盖毯>小盖毯、午休毯",
    "publishFailures": 0,
    "lastPublishError": None,
    "ordersSynced": False,
    # 订单没同步时 mooya 给的订单数都是空；这里故意留一份旧数，验证 deer-flow 不写
    "ordersTotal": 9,
    "unitsTotal": 9,
    "firstOrderAt": "2026-10-26T01:00:00Z",
    "at": "2026-11-07T04:00:00Z",
}


def _row(ctx, code: str) -> dict:
    return next(r for r in listed_table.rows(ctx) if r["code"] == code)


def _ms(text: str) -> int:
    return int(dt.datetime.fromisoformat(text).timestamp() * 1000)


def _setup(home, fake, seed_image):
    _ready(home, fake, seed_image)
    _mooya_stores(fake)
    _ledger_source(home)
    ctx = reopen(home)
    fake.temu_add_listed("ai_temu", "FLR0089", {**S1}, listedAt="2026-09-01T03:00:00Z", source="backfill",
                         human={"sales_total": 5, "temu_product_id": "人填的"}, monitor=dict(FULL_MONITOR))
    fake.temu_add_listed("ai_temu", "JUH0615", {**S2}, listedAt="2026-10-25T03:30:00Z", source="backfill",
                         monitor=dict(PUBLISH_ONLY))
    fake.temu_add_listed("ai_temu", "FLR0042", {**S1}, listedAt="2026-06-01T03:00:00Z", source="backfill")
    listed_table.pull(ctx)
    feishu_table.sync(ctx)
    return ctx


def test_monitor_block_fills_columns_and_order_columns_move_to_program(home, fake, seed_image) -> None:
    ctx = _setup(home, fake, seed_image)
    rows = {r["code"]: r for r in listed_table.rows(ctx)}
    assert rows["FLR0089"]["ledger"]["monitor"]["unitsTotal"] == 4
    records = _listed_records(fake, ctx)
    one = records["FLR0089"]
    assert one["上架时间"] == _ms("2026-09-02T02:00:40+00:00")
    assert one["类目"] == "毯子、盖毯>小盖毯、午休毯"
    assert one["后台链接"]["link"] == SELLER and one["后台链接"]["text"] == "卖家中心 4213430985"
    assert one["发布失败"] == "1 次：中文或英文标题中包含不合规词"
    assert one["首单时间"] == _ms("2026-10-14T12:58:57+00:00") and one["最近一单"] == _ms("2026-11-05T01:00:00+00:00")
    assert one["动销天数"] == 42.5 and one["订单数"] == 3 and one["近 30 天销量"] == 4
    assert one["售后件数"] == 1 and one["取消件数"] == 1
    assert one["售后原因"] == "投递失败 2、发错货了 1、描述不准确 1"
    # 订单同步上了的店：销量几列改由程序写（盖过人填的 5），Temu 商品 ID 用发布记录的
    assert one["累计销量"] == 4 and one["近 7 天销量"] == 2 and one["累计销售额"] == 1018.0
    assert one["数据更新日期"] == listed_table._day_ms(ctx, "2026-11-07T04:00:00Z")
    assert one["Temu 商品 ID"] == "4213430985"
    # 只有发布记录、订单没同步：发布那几列写，订单那几列不写，人填列照旧
    two = records["JUH0615"]
    assert two["上架时间"] == _ms("2026-10-25T03:30:20+00:00") and "发布失败" not in two
    assert not {"首单时间", "订单数", "累计销量", "Temu 商品 ID", "后台链接"} & set(two)
    # mooya 还没算过的行：新列都不写
    assert not set(listed_table.MONITOR_COLUMNS) & set(records["FLR0042"])
    assert listed_table.program_owned(ctx, rows["FLR0089"]) == ("Temu 商品 ID", *listed_table.ORDER_COLUMNS)
    assert listed_table.program_owned(ctx, rows["JUH0615"]) == ()
    # 新建的表带全部新列、说明是新的
    meta = listed_table._meta(ctx)
    info = feishu_table.base(ctx)
    with feishu.Client(ctx) as api:
        fields = {f["field_name"]: f for f in views.list_fields(api, info, meta["table_id"])}
    assert set(listed_table.MONITOR_COLUMNS) <= set(fields) and meta["fields_version"] == listed_table.FIELDS_VERSION
    assert "程序按订单写" in fields["累计销量"]["description"]["text"]


def test_program_owned_columns_are_reverted_not_pushed(home, fake, seed_image) -> None:
    ctx = _setup(home, fake, seed_image)
    records = _listed_records(fake, ctx)
    listed_table.read_back(ctx)
    before = len(fake.temu_calls)
    flr, juh = records["FLR0089"]["record_id"], records["JUH0615"]["record_id"]
    # 只改原来人填、现在程序写的列（不碰监控列）：不推给 mooya，下次同步改回
    fake.bitable_records[flr].update({"累计销量": 99, "Temu 商品 ID": "999", "Temu 状态": "在售"})
    fake.bitable_records[juh].update({"累计销量": 7})
    listed_table.read_back(ctx)
    pushes = {c[1]: c[2]["fields"] for c in fake.temu_calls[before:] if c[1].endswith("/human")}
    # 还是人填的列（Temu 状态、订单没同步的店的销量）照旧推
    assert pushes["/temu/listed/FLR0089/human"] == {"temu_status": "在售"}
    assert pushes["/temu/listed/JUH0615/human"] == {"sales_total": 7}
    assert "FLR0089" in [r["code"] for r in listed_table._pending(ctx)]
    feishu_table.sync(ctx)
    again = _listed_records(fake, ctx)["FLR0089"]
    assert again["累计销量"] == 4 and again["Temu 商品 ID"] == "4213430985"
    # 监控列人改了：同样改回
    fake.bitable_records[flr]["订单数"] = 0
    listed_table.read_back(ctx)
    assert "FLR0089" in [r["code"] for r in listed_table._pending(ctx)]
    feishu_table.sync(ctx)
    assert _listed_records(fake, ctx)["FLR0089"]["订单数"] == 3
    logged = {r["field"] for r in ctx.db.q("SELECT field FROM table_cell_log WHERE code = 'FLR0089'")}
    assert {"累计销量", "订单数"} <= logged


def test_takeover_by_orders_is_not_logged_as_human_edit(home, fake, seed_image) -> None:
    """订单还没同步时人填了 5；这家店订单同步上了，程序按订单写成 2：这一下是程序写的，不记成人改。"""
    ctx = _setup(home, fake, seed_image)
    record_id = _listed_records(fake, ctx)["JUH0615"]["record_id"]
    fake.bitable_records[record_id]["累计销量"] = 5
    listed_table.read_back(ctx)
    base = ctx.db.scalar("SELECT COUNT(*) FROM table_cell_log WHERE code = 'JUH0615' AND field = '累计销量'")
    fake.temu_add_listed("ai_temu", "JUH0615", {**S2}, listedAt="2026-10-25T03:30:00Z", source="backfill",
                         human={"sales_total": 5},
                         monitor={**PUBLISH_ONLY, "ordersSynced": True, "unitsTotal": 2, "units7d": 1, "units30d": 2,
                                  "ordersTotal": 2, "revenue": 420.0, "afterSalesUnits": 0, "cancelUnits": 0})
    listed_table.pull(ctx)
    feishu_table.sync(ctx)
    assert _listed_records(fake, ctx)["JUH0615"]["累计销量"] == 2
    listed_table.read_back(ctx)
    after = ctx.db.scalar("SELECT COUNT(*) FROM table_cell_log WHERE code = 'JUH0615' AND field = '累计销量'")
    assert after == base, "程序接管后写进去的值被记成了人改"


def test_numbers_compare_by_value_no_rewrite_loop(home, fake, seed_image) -> None:
    ctx = _setup(home, fake, seed_image)
    record_id = _listed_records(fake, ctx)["FLR0089"]["record_id"]
    listed_table.read_back(ctx)
    # 飞书把 1018.0 回成 1018、42.5 原样：不算改过，不再重写
    fake.bitable_records[record_id]["累计销售额"] = 1018
    listed_table.read_back(ctx)
    assert listed_table._pending(ctx) == []
    assert listed_table._same_cell(1018, 1018.0) and listed_table._same_cell("3", 3)
    assert not listed_table._same_cell(None, 0) and listed_table._same_cell([{"text": "a"}], "a")


def test_monitor_changes_rewrite_the_row(home, fake, seed_image) -> None:
    ctx = _setup(home, fake, seed_image)
    # mooya 算出新一单：拉回来程序列变了，下次同步写这一行
    fake.temu_add_listed("ai_temu", "FLR0089", {**S1}, listedAt="2026-09-01T03:00:00Z", source="backfill",
                         human={"sales_total": 5}, monitor={**FULL_MONITOR, "unitsTotal": 5, "ordersTotal": 4})
    listed_table.pull(ctx)
    assert [r["code"] for r in listed_table._pending(ctx)] == ["FLR0089"]
    feishu_table.sync(ctx)
    one = _listed_records(fake, ctx)["FLR0089"]
    assert one["累计销量"] == 5 and one["订单数"] == 4


def test_old_tables_get_monitor_columns_and_new_help(home, fake, seed_image) -> None:
    ctx = _setup(home, fake, seed_image)
    meta = listed_table._meta(ctx)
    table = fake.bitable_tables[meta["table_id"]]
    # 退回版本 2 的样子：没有监控那几列、销量几列还是「你来填」的说明
    table["fields"] = [f for f in table["fields"] if f["field_name"] not in listed_table.MONITOR_COLUMNS]
    for f in table["fields"]:
        if f["field_name"] in listed_table.RETOLD_V3:
            f["description"] = {"disable_sync": True, "text": listed_table.HUMAN_HELP}
    for record_id, cells in fake.bitable_records.items():
        if fake.bitable_record_tables.get(record_id) == meta["table_id"]:
            for name in listed_table.MONITOR_COLUMNS:
                cells.pop(name, None)
    meta["fields_version"] = 2
    listed_table._save_meta(ctx, meta)
    # 老表的行哈希没变（老表的程序格子不含监控列）：带监控数据的行也得算待写，不然永远补不上新列
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE listed_rows SET written_hash = ? WHERE code = ?",
            (listed_table._hash(listed_table.program_cells(ctx, _row(ctx, "FLR0089"))), "FLR0089"),
        )
    assert "FLR0089" in [r["code"] for r in listed_table._pending(ctx)]
    feishu_table.sync(ctx)
    names = {f["field_name"]: f for f in table["fields"]}
    assert set(listed_table.MONITOR_COLUMNS) <= set(names)
    assert names["Temu 商品 ID"]["description"]["text"] == listed_table.PRODUCT_HELP
    assert all(names[n]["description"]["text"] == listed_table.ORDERS_HELP for n in listed_table.ORDER_COLUMNS)
    assert listed_table._meta(ctx)["fields_version"] == listed_table.FIELDS_VERSION
    assert _listed_records(fake, ctx)["FLR0089"]["上架时间"] == _ms("2026-09-02T02:00:40+00:00")
    event = ctx.db.q1(
        "SELECT payload_json FROM events WHERE event = 'listed_table_fields_added' ORDER BY event_id DESC LIMIT 1"
    )
    assert event and "retold" in event["payload_json"]


def test_store_alerts_for_auth_expiry_and_quiet_orders(home, fake) -> None:
    set_config(home, "temu.listed.source", "mooya")
    ctx = reopen(home)
    now = dt.datetime(2026, 11, 27, 4, 0, tzinfo=dt.UTC)
    stores = {
        "deerflow": {
            "s1": {"key": "s1", "label": "1店", "auth": {"expiresAt": "2026-12-10T10:48:25Z"},
                   "orders": {"enabled": True, "lastOrderAt": "2026-11-26T01:00:00Z"}},
            "s3": {"key": "s3", "label": "3店", "auth": {"expiresAt": "2027-01-21T07:32:13Z"},
                   "orders": {"enabled": True, "lastOrderAt": "2026-11-20T01:00:00Z"}},
            "s4": {"key": "s4", "label": "4店", "auth": {"expiresAt": "2026-11-20T00:00:00Z"},
                   "orders": {"enabled": True, "lastOrderAt": None}},
        },
        "ai_temu": {
            "s1": {"key": "s1", "label": "1店", "auth": {"expiresAt": "2026-12-10T10:48:25Z"},
                   "orders": {"enabled": True, "lastOrderAt": "2026-11-26T01:00:00Z"}},
            "s2": {"key": "s2", "label": "2店", "auth": {"expiresAt": "2027-01-11T02:14:53Z"},
                   "orders": {"enabled": False, "lastOrderAt": "2026-11-01T01:00:00Z"}},
        },
    }
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, listed_table.STORES_META_KEY, dumps(stores))
    alerts = digest.store_alerts(ctx, now=now)
    by = {(a["store"], a["kind"]): a["text"] for a in alerts}
    # 1店 13 天后到期（两个客户端各报一次，只算一条）；4店已过期；3店 7 天没有新订单；2店订单没开同步不报
    assert set(by) == {("1店", "auth"), ("4店", "auth"), ("3店", "orders")} and len(alerts) == 3
    assert "12-10 到期（还剩 13 天）" in by[("1店", "auth")]
    assert "已过期" in by[("4店", "auth")]
    assert by[("3店", "orders")].startswith("7 天没有新订单（最近一单 11-20 09:00）")
    assert all(a["asset_id"] is None and a["asset"] == "店铺" for a in alerts)
    lines = digest._todo_lines({"pick": [], "download": [], "parked": [], "listing": alerts}, bold=False)
    assert any(line.startswith("- 店铺 1店：妙手授权 12-10 到期") for line in lines)
    set_config(home, "temu.listed.auth_warn_days", 0)
    set_config(home, "temu.listed.orders_quiet_days", 0)
    assert digest.store_alerts(reopen(home), now=now) == []
