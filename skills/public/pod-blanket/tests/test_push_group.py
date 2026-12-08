"""推送群（2026-11-20，feature-plans/pod-push-group）：配了 notify.push_group，新动销、动销报告、每日销量、「发给大家」和
没指定接收人的通知都只发到这个群一份，群里的卡片只留链接按钮；对话框里本人要的（规格图、销量）照旧回他的单聊。
`podctl notify --create-group` 以应用身份建群：成员缺省是 notify.sales.receivers，群主缺省是 notify.feishu 那个人。"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from conftest import card_buttons, reopen, set_config
from podflow import cli, daily_sales, digest, doctor, listed_table, notify, size_packs
from podflow.util import loads, utcnow
from test_brief_notify import _brief, _links_of, _sale_cards, _sales_ledger, _sell
from test_size_packs import PACK_SENT, RECEIVERS, _sent_to, _sizes_on
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import _enable_feishu

pytestmark = pytest.mark.usefixtures("spawned")

GROUP = {"name": "POD 推送", "chat_id": "oc_push"}
SALES = {
    "title": "POD 销量｜昨天",
    "lines": ["合计 1 件"],
    "ok": True,
    "dashboard_url": "https://example.feishu.cn/dash",
}


def _run(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _callbacks(card: dict) -> list[str]:
    """卡片上点了要网关处理的按钮（不是打开链接的）。"""
    return [b["text"]["content"] for b in card_buttons(card) if not b.get("url")]


def _notify_check(ctx) -> dict:
    return next(
        c for c in doctor.run(ctx)["checks"] if c["check"] == "通知方式（notify.style）"
    )


def _sold_with_pack(home, fake, seed_image):
    """Deer0001 第一次出单、规格图案包做好（新动销还等着下一分钟发），推送群和两个接收人都配上。"""
    ctx, _asset_id = _sales_ledger(home, fake, seed_image)
    _sizes_on(home)
    set_config(home, "notify.push_group", GROUP)
    ctx = reopen(home)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    listed_table.pull(ctx)
    assert size_packs.run(ctx)["built"] == 1
    fake.feishu_sent.clear()
    fake.feishu_cards.clear()
    return ctx


def test_push_group_replaces_receivers_and_doctor_says_so(home, fake) -> None:
    _brief(home)
    set_config(home, "notify.sales.receivers", RECEIVERS)
    set_config(home, "notify.push_group", GROUP)
    ctx = reopen(home)
    assert digest.receivers(ctx) == [
        {
            "key": "oc_push",
            "to": ("chat_id", "oc_push"),
            "name": "POD 推送",
            "group": True,
        }
    ]
    # 建群时的默认成员仍是 receivers 里的人
    assert digest.receiver_open_ids(ctx) == ["ou_weixiao", "ou_panshuai"]
    check = _notify_check(ctx)
    assert check["ok"] and check["detail"].endswith(
        "发到推送群「POD 推送」（大家共用，每条一份；单聊只回本人的请求）"
    )
    # 只写 chat_id 也认；chat_id 留空、{} 都算没配，回到逐人发
    set_config(home, "notify.push_group", "oc_only")
    assert digest.receivers(reopen(home))[0]["name"] == "推送群"
    for empty in ({"name": "POD 推送", "chat_id": ""}, {}):
        set_config(home, "notify.push_group", empty)
        assert [t["to"] for t in digest.receivers(reopen(home))] == [
            ("open_id", "ou_weixiao"),
            ("open_id", "ou_panshuai"),
        ]
    # 写错了 doctor 报错
    for bad in ({"name": "POD 推送", "chat_id": "ou_weixiao"}, ["oc_push"]):
        set_config(home, "notify.push_group", bad)
        ctx = reopen(home)
        with pytest.raises(digest.ConfigError):
            digest.receivers(ctx)
        check = _notify_check(ctx)
        assert not check["ok"] and check["level"] == "error"
    # 配了群，receivers 写错照样报（回退时要能直接用）
    set_config(home, "notify.push_group", GROUP)
    set_config(home, "notify.sales.receivers", [{"name": "没写 id"}])
    with pytest.raises(digest.ConfigError):
        digest.receivers(reopen(home))


def test_new_sale_and_reports_go_to_the_group_once_with_only_link_buttons(
    home, fake, seed_image
) -> None:
    ctx = _sold_with_pack(home, fake, seed_image)
    assert digest.run_schedule(ctx)["sales"] == {
        "sent": True,
        "count": 1,
        "files": 1,
        "packs": 1,
    }
    # 群里一份：卡片 → 图案原图 → 规格图压缩包；接收人的单聊什么都没收到
    assert _sent_to(fake, "oc_push") == [
        ("interactive", "新动销｜Deer0001"),
        ("file", "Deer0001_图案.jpg"),
        ("file", "Deer0001_规格图案.zip"),
    ]
    card = _sale_cards(fake)["Deer0001"]
    assert set(_links_of(card)) == {
        "下载图案",
        "规格图案",
        "打开表格",
    } and not _callbacks(card)
    assert loads(ctx.db.get_meta(digest.META_SALES_PENDING), []) == []
    # 动销报告、「发给大家」的规格图、每日销量、没指定接收人的通知：都只发到群里一份
    report = digest.send_digest(
        ctx, view=digest.digest_view(ctx, since=utcnow() - dt.timedelta(days=1))
    )
    assert report == {"sent": True, "receivers": 1}
    assert digest.send_pack(ctx, "Deer0001") == {"sent": True, "receivers": 1}
    assert daily_sales.send_all(ctx, SALES) == {"sent": True, "receivers": 1}
    assert notify.send_text(ctx, "推送群测试")["sent"]
    later = _sent_to(fake, "oc_push")[3:]
    assert later[0][0] == "interactive" and later[0][1].startswith("POD 动销｜")
    assert later[1:] == [
        *PACK_SENT,
        ("interactive", "POD 销量｜昨天"),
        ("text", "推送群测试"),
    ]
    assert {(m["to"], m["id_type"]) for m in fake.feishu_sent} == {
        ("oc_push", "chat_id")
    }
    # 群里的卡片都没有回调按钮；链接按钮照留，按钮全是回调的整行去掉
    assert not any(_callbacks(c) for c in fake.feishu_cards)
    assert _links_of(fake.feishu_cards[-1]) == {
        "今日仪表盘": "https://example.feishu.cn/dash"
    }
    plain = notify.pod_card("只有工作台按钮", ["一行"])
    assert notify.send_pod_card(ctx, plain, "只有工作台按钮")["sent"]
    assert [el["tag"] for el in fake.feishu_cards[-1]["elements"]] == ["markdown"]
    # 原卡片不动（同一张卡还要发给别人时不受影响）
    assert _callbacks(plain) == ["打开工作台", "查看待审"]


def test_requests_from_a_p2p_chat_still_answer_there_with_buttons(
    home, fake, seed_image
) -> None:
    ctx = _sold_with_pack(home, fake, seed_image)
    # 对话框里要规格图：只发他本人的单聊，「打开工作台」照留（单聊里点得动）
    assert size_packs.deliver(ctx, "Deer0001", "ou_asker")["sent"] == {
        "sent": True,
        "receivers": 1,
    }
    assert _sent_to(fake, "ou_asker") == PACK_SENT
    assert _callbacks(fake.feishu_cards[-1]) == ["打开工作台"]
    # 单聊「销量」
    assert daily_sales.send_to(ctx, SALES, "ou_asker")["sent"]
    assert _callbacks(fake.feishu_cards[-1]) == ["打开工作台"]
    assert {(m["to"], m["id_type"]) for m in fake.feishu_sent} == {
        ("ou_asker", "open_id")
    }


def test_removing_the_group_goes_back_to_every_receiver(home, fake, seed_image) -> None:
    ctx = _sold_with_pack(home, fake, seed_image)
    set_config(home, "notify.push_group", {})
    ctx = reopen(home)
    assert digest.run_schedule(ctx)["sales"]["count"] == 2
    for who in ("ou_weixiao", "ou_panshuai"):
        assert _sent_to(fake, who)[0] == ("interactive", "新动销｜Deer0001")
        assert "打开工作台" in _links_of(_sale_cards(fake)["Deer0001"])
    assert not _sent_to(fake, "oc_push")


def test_create_group_command(home, fake, capsys, tmp_path) -> None:
    _brief(home)
    _enable_feishu(home)
    set_config(home, "notify.sales.receivers", RECEIVERS)
    # notify.feishu 那个单聊（oc_test）是盘帅的：他当群主
    store_file = tmp_path / "store.json"
    store_file.write_text(
        json.dumps({"feishu:oc_test": {"user_id": "ou_panshuai"}}), encoding="utf-8"
    )
    set_config(home, "table.uploader_store", str(store_file))
    code, out = _run(capsys, "notify", "--create-group", "POD 推送")
    assert code == 0
    assert (out["chat_id"], out["name"], out["owner"], out["members"]) == (
        "oc_group_1",
        "POD 推送",
        "ou_panshuai",
        ["ou_weixiao", "ou_panshuai"],
    )
    assert (
        out["config"] == "notify:\n  push_group: {name: POD 推送, chat_id: oc_group_1}"
    )
    (request,) = fake.feishu_chats
    assert (
        request["params"]["user_id_type"] == "open_id"
        and len(request["params"]["uuid"]) == 32
    )
    assert request["body"] == {
        "name": "POD 推送",
        "description": digest.GROUP_DESCRIPTION,
        "owner_id": "ou_panshuai",
        "user_id_list": ["ou_weixiao", "ou_panshuai"],
        "chat_mode": "group",
        "chat_type": "private",
    }
    # 建好往群里发一条说明（按现在的设置写）
    assert out["welcome"]["sent"]
    (welcome,) = [m for m in fake.feishu_sent if m["to"] == "oc_group_1"]
    assert (welcome["id_type"], welcome["msg_type"]) == ("chat_id", "text")
    assert (
        "新动销" in welcome["title"]
        and "动销报告" in welcome["title"]
        and "喂图、查款" in welcome["title"]
    )
    payload = loads(
        reopen(home).db.scalar(
            "SELECT payload_json FROM events WHERE event = 'push_group_created'"
        ),
        {},
    )
    assert payload["chat_id"] == "oc_group_1"
    # 再执行一次：同一个 uuid，飞书认成同一个群
    code, again = _run(capsys, "notify", "--create-group", "POD 推送")
    assert code == 0 and again["chat_id"] == "oc_group_1"
    assert fake.feishu_chats[1]["params"]["uuid"] == request["params"]["uuid"]
    # 指定成员和群主：群主不在成员里时补到最前面
    code, _out = _run(
        capsys,
        "notify",
        "--create-group",
        "试试",
        "--members",
        "ou_aaaa，ou_bbbb",
        "--owner",
        "feishu:ou_cccc",
    )
    assert code == 0
    assert (
        fake.feishu_chats[-1]["body"]["owner_id"],
        fake.feishu_chats[-1]["body"]["user_id_list"],
    ) == ("ou_cccc", ["ou_cccc", "ou_aaaa", "ou_bbbb"])
    # 群名一样、成员不一样：是另一个群
    code, other = _run(
        capsys, "notify", "--create-group", "POD 推送", "--members", "ou_aaaa"
    )
    assert code == 0 and other["chat_id"] != "oc_group_1"
    assert fake.feishu_chats[-1]["params"]["uuid"] != request["params"]["uuid"]
    # 写错、没开权限：报错，不建群
    for argv, needle in (
        (("notify", "--create-group", "x", "--members", "韦笑"), "open_id"),
        (("notify", "--owner", "ou_cccc"), "--create-group"),
        (("notify", "--create-group", " "), "群名"),
    ):
        code, out = _run(capsys, *argv)
        assert code != 0 and needle in out["detail"]
    fake.feishu_chat_scope_missing = True
    code, out = _run(capsys, "notify", "--create-group", "POD 推送2")
    assert code != 0 and "99991672" in out["detail"]
    assert len(fake.feishu_chats) == 4
