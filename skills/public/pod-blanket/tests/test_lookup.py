"""对话框查款（2026-11-12，feature-plans/pod-chat-lookup）：发一个编号回一张信息卡。

- 认得货号（不分大小写，前面带「查」也行）、素材 IMG…、任务 S…、套图 SS…、批次 B…、Temu 商品 ID；认不出给提示。
- 货号卡：店、上架、动销（底账 monitor；订单没同步的用人填的销量）、图案、规格图、套图 / 上架图包、所在表格（直达那一行）、
  候选表；只上了一家店的素材、套图编号都转到货号卡；任务卡列出已上架的款。
- `podctl lookup --card` 给频道回复；`--to-me` 发给沙箱里发消息的人（DEERFLOW_CHANNEL_USER_ID），只发他一个人。
"""

from __future__ import annotations

import pytest

from conftest import card_images, card_text, reopen, set_config
from podflow import cli, feishu_table, listed_table, lookup, size_packs
from test_brief_notify import _links_of, _sell
from test_mooya_listing import S1
from test_pattern_links import _ledger
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")


def _shop(home, fake, seed_image):
    """三款写进飞书（签好图案链接、有记录分享链接），Deer0001 第一次出单。"""
    ctx, asset_id = _ledger(home, fake, seed_image)
    feishu_table.sync(ctx)
    _sell(fake, "ai_temu_deerflow", "Deer0001", units=3)
    listed_table.pull(ctx)
    return ctx, asset_id


def test_resolve_knows_every_kind_of_id(home, fake, seed_image) -> None:
    ctx, asset_id = _shop(home, fake, seed_image)
    seed_id = ctx.db.scalar("SELECT seed_id FROM listed_rows WHERE code = 'Deer0001'")
    batch_id = ctx.db.scalar("SELECT batch_id FROM batches ORDER BY batch_id LIMIT 1")
    assert lookup.resolve(ctx, "Deer0001") == {"kind": "code", "id": "Deer0001"}
    # 不分大小写、前面带「查」也行；写法按库里的
    assert lookup.resolve(ctx, "查 deer0001")["id"] == "Deer0001"
    assert lookup.resolve(ctx, "flr1103") == {"kind": "code", "id": "FLR1103"}
    assert lookup.resolve(ctx, asset_id.lower()) == {"kind": "asset", "id": asset_id}
    assert lookup.resolve(ctx, f"查询{seed_id}") == {"kind": "seed", "id": seed_id}
    assert lookup.resolve(ctx, batch_id) == {"kind": "batch", "id": batch_id, "seed_id": seed_id}
    set_id = ctx.db.scalar("SELECT set_id FROM scene_sets WHERE asset_id = ?", (asset_id,))
    assert lookup.resolve(ctx, set_id.lower()) == {"kind": "set", "id": set_id, "asset_id": asset_id}
    # Temu 商品 ID：人填的「Temu 商品 ID」列，或底账 monitor 里的 platformItemId
    fake.temu_add_listed("ai_temu", "FLR1103", {**S1}, listedAt="2026-10-30T10:57:00Z", human={"temu_product_id": "601099512345678"})
    item = fake.temu_listed[("ai_temu_deerflow", "Deer0001")]
    item["monitor"] = {**item["monitor"], "platformItemId": "7785140080"}
    item["updatedAt"] = fake.temu_tick()
    listed_table.pull(ctx)
    assert lookup.resolve(ctx, "601099512345678") == {"kind": "code", "id": "FLR1103", "goods_id": "601099512345678"}
    assert lookup.resolve(ctx, "7785140080")["id"] == "Deer0001"
    # 认不出、库里没有的
    for text in ("XYZ9999", "123456789012", "S9999", "IMG99999", "你好"):
        assert lookup.resolve(ctx, text) is None, text
    view = lookup.find(ctx, "XYZ9999")
    assert not view["found"] and "没找到「XYZ9999」" in view["lines"][0] and "货号" in view["lines"][0]
    # 货号、商品 ID 认不出时多写一句：已上架的款只认 mooya 底账，妙手里人工上的要回填（11-13 JUH0661）
    assert view["lines"][1] == (
        "- 已上架的款（mooya 底账）里没有这个货号：还没上架、写错了，"
        "或是在妙手里人工上的、还没补进 mooya 底账（找运维在 mooya 回填）"
    )
    assert "里没有这个商品 ID：还没上架、写错了" in lookup.find(ctx, "123456789012")["lines"][1]
    for text in ("IMG99999", "SS9999", "S9999", "你好"):
        assert len(lookup.find(ctx, text)["lines"]) == 1, text
    assert lookup.is_token("查 FLR0381") and lookup.is_token("7785140080") and not lookup.is_token("FLR0381 卖得怎么样")


def test_store_number_codes_resolve(home, fake, seed_image) -> None:
    # 5店 / 6店精作款的货号带两位店号开头（05MT0001）：和字母开头的货号一样认、不分大小写；三位数字开头的不是编号
    ctx, _asset_id = _shop(home, fake, seed_image)
    s5 = {**S1, "key": "s5", "label": "5店", "name": "毛毯POD 5店", "column": "5店 毛毯POD 5店", "prefix": "05MT"}
    fake.temu_add_listed("ai_temu", "05MT0001", s5, listedAt="2026-11-12T12:36:08Z", source="backfill")
    listed_table.pull(ctx)
    assert lookup.resolve(ctx, "05mt0001") == {"kind": "code", "id": "05MT0001"}
    assert lookup.find(ctx, "查 05MT0001")["title"].startswith("05MT0001｜")
    assert lookup.is_token("05MT0001") and lookup.is_token("查 06MT0012")
    assert not lookup.is_token("123MT0001") and not lookup.is_token("05MT")


def test_product_card_has_sales_pattern_sizes_scenes_and_table(home, fake, seed_image) -> None:
    ctx, asset_id = _shop(home, fake, seed_image)
    view = lookup.find(ctx, "Deer0001")
    assert view["found"] and view["kind"] == "code" and view["title"].startswith("Deer0001｜")
    text = "\n".join(view["lines"])
    assert "首单" in text and "上架后 1.5 天" in text and "累计 3 件 / 1 单" in text
    assert f"素材：{asset_id}" in text
    assert "规格图：还没做；发「规格图 Deer0001」做一份" in text
    assert "所在表格：已上架的款" in text
    links = dict((label, url) for label, url, _kind in view["links"])
    pattern = ctx.db.q1("SELECT url FROM pattern_links WHERE kind = 'listed' AND key = 'Deer0001'")
    assert links["下载图案"] == pattern["url"]
    record = ctx.db.scalar("SELECT record_id FROM listed_rows WHERE code = 'Deer0001'")
    assert links["打开表格"] == f"https://example.feishu.cn/record/share-{record}"
    assert "候选表" in links
    scene = ctx.db.q1("SELECT export_url FROM scene_sets WHERE asset_id = ? ORDER BY created_at DESC", (asset_id,))
    assert scene["export_url"] and links["下载套图"] == scene["export_url"]
    assert any(line.startswith("- 套图：") for line in view["lines"])
    # 做了规格图以后：写拉伸还是裁切，多一个「规格图案」
    set_config(home, "temu.listed.sizes", {"enabled": True})
    ctx = reopen(home)
    size_packs.enqueue(ctx, ["Deer0001"])
    size_packs.run(ctx)
    pack = size_packs.get(ctx, "Deer0001")
    view = lookup.find(ctx, "Deer0001")
    assert pack["state"] == "ok" and f"- 规格图：{size_packs.method_text(pack)}" in view["lines"]
    assert dict((label, url) for label, url, _kind in view["links"])["规格图案"] == pack["url"]
    # 只上了一家店的素材、它的套图编号都转到货号卡
    assert lookup.find(ctx, asset_id)["id"] == "Deer0001"
    set_id = ctx.db.scalar("SELECT set_id FROM scene_sets WHERE asset_id = ?", (asset_id,))
    assert lookup.find(ctx, set_id)["id"] == "Deer0001"


def test_crafted_and_unsynced_rows(home, fake, seed_image) -> None:
    ctx, _asset_id = _shop(home, fake, seed_image)
    # 精作款：没有素材和套图；有上架图包时给「上架图包」；订单没同步的店写人填的销量
    fake.temu_add_listed(
        "ai_temu",
        "FLR1103",
        {**S1},
        listedAt="2026-10-30T10:57:00Z",
        package={"url": "https://oss.mooya.test/pkg/FLR1103.zip", "expiresAt": "2027-01-01T00:00:00Z"},
        human={"sales_total": 7, "sales_7d": 2, "data_updated_on": "2026-11-10"},
    )
    listed_table.pull(ctx)
    view = lookup.find(ctx, "FLR1103")
    text = "\n".join(view["lines"])
    assert "精作款" in text and "素材" not in text and "套图" not in text
    assert "销量（人填）：累计 7 件，近 7 天 2 件（2026-11-10 填）" in text
    assert dict((label, url) for label, url, _kind in view["links"])["上架图包"] == "https://oss.mooya.test/pkg/FLR1103.zip"
    # 对不上图案管线任务的老款：写明没有图案，没有「下载图案」
    old = lookup.find(ctx, "FLR0042")
    assert "图案：没有" in "\n".join(old["lines"]) and "下载图案" not in [label for label, _u, _k in old["links"]]


def test_task_card_lists_listed_items(home, fake, seed_image) -> None:
    ctx, _asset_id = _shop(home, fake, seed_image)
    seed_id = ctx.db.scalar("SELECT seed_id FROM listed_rows WHERE code = 'Deer0001'")
    view = lookup.find(ctx, seed_id)
    assert view["kind"] == "seed" and view["title"].startswith(seed_id)
    text = "\n".join(view["lines"])
    assert "已上架 1 款" in text and "Deer0001" in text and "首单" in text and "累计 3 件" in text
    assert "出图" in text and "候选表" in [label for label, _u, _k in view["links"]]
    batch_id = ctx.db.scalar("SELECT batch_id FROM batches ORDER BY batch_id LIMIT 1")
    batch = lookup.find(ctx, batch_id)
    assert batch["id"] == seed_id and batch["lines"][0] == f"- {batch_id} 是这个任务的"


def test_cli_card_and_to_me(home, fake, seed_image, capsys, monkeypatch) -> None:
    ctx, _asset_id = _shop(home, fake, seed_image)
    out = run(capsys, "lookup", "查", "Deer0001", "--card")
    assert out["found"] and out["id"] == "Deer0001" and {link["label"] for link in out["links"]} >= {"下载图案", "打开表格"}
    card = out["card"]
    assert card["header"]["title"]["content"].startswith("Deer0001｜") and card_images(card)
    assert _links_of(card)["下载图案"] and "首单" in card_text(card)
    assert "_thumb" not in out
    # 没找到：照样给一张（橙色）卡
    missing = run(capsys, "lookup", "XYZ9999", "--card")
    assert not missing["found"] and missing["card"]["header"]["template"] == "orange"
    # --to-me：发给沙箱里发消息的人；不在飞书对话里（没有这个环境变量）报错
    monkeypatch.delenv("DEERFLOW_CHANNEL_USER_ID", raising=False)
    assert cli.main(["lookup", "Deer0001", "--to-me"]) != 0
    assert "认不出你是谁" in capsys.readouterr().out
    fake.feishu_sent.clear()
    monkeypatch.setenv("DEERFLOW_CHANNEL_USER_ID", "ou_asker")
    sent = run(capsys, "lookup", "Deer0001", "--to-me")
    assert sent["sent"]["sent"] and [(m["to"], m["msg_type"]) for m in fake.feishu_sent] == [("ou_asker", "interactive")]
    assert fake.feishu_sent[0]["title"].startswith("Deer0001｜")
    assert cli.main(["lookup", "Deer0001", "--send-to", "not-an-id"]) != 0
