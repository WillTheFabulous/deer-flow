"""推送记录（2026-12-07，feature-plans/pod-web-console）：notify._send 每发一条飞书消息写一行 push_log，网页端按它原样回放。

发成功、失败都记；推送群的卡片记去掉回调按钮之后的样子；文件消息按 upload_file 记下的 push_files 带上文件名和大小；
写库出错只记日志、发消息照旧；超过 notify.push_log_days 天的顺手删掉。
"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from conftest import reopen, set_config
from podflow import notify
from podflow.util import iso, utcnow
from test_notify import _enable_feishu

GROUP = {"name": "POD 推送", "chat_id": "oc_push"}


def _rows(ctx) -> list[dict]:
    return [dict(r) for r in ctx.db.q("SELECT * FROM push_log ORDER BY push_id")]


def _card(title: str) -> dict:
    return notify.pod_card(
        title,
        ["**FLRP2384** 第一单"],
        links=[("打开表格", "https://example.feishu.cn/base/x", "primary")],
        images=[("img_v3_abc", "图案"), ("img_v3_def", "效果")],
    )


@pytest.fixture
def push_ctx(home, fake):
    _enable_feishu(home)
    set_config(home, "notify.push_group", GROUP)
    ctx = reopen(home)
    yield ctx
    ctx.db.close()


def test_group_card_is_recorded_as_sent(push_ctx, fake) -> None:
    out = notify.send_card(push_ctx, _card("新动销｜FLRP2384"))
    assert out == {"sent": True, "message_id": "om_test"}
    [row] = _rows(push_ctx)
    assert row["audience"] == "group" and row["receive_id"] == "oc_push" and row["receive_id_type"] == "chat_id"
    assert row["kind"] == "新动销" and row["title"] == "新动销｜FLRP2384"
    assert row["ok"] == 1 and row["error"] is None and row["message_id"] == "om_test"
    assert row["asset_keys"] == "img_v3_abc img_v3_def"
    content = json.loads(row["content_json"])
    # 记的是推送群实际收到的卡片：回调按钮（打开工作台 / 查看待审）去掉了，链接按钮还在
    labels = [b["text"]["content"] for e in content["elements"] if e.get("tag") == "action" for b in e["actions"]]
    assert labels == ["打开表格"]
    assert content == fake.feishu_cards[-1]


def test_personal_card_and_file_are_recorded_for_that_person(push_ctx, fake) -> None:
    notify.send_pod_card(push_ctx, _card("规格图案｜FLRP2384"), "规格图案", to=("open_id", "ou_asker"))
    out = notify.send_file(push_ctx, b"zip-bytes", "FLRP2384_规格图案.zip", to=("open_id", "ou_asker"))
    assert out["sent"] is True
    card_row, file_row = _rows(push_ctx)
    assert card_row["audience"] == "user" and card_row["receive_id"] == "ou_asker" and card_row["kind"] == "规格图案"
    # 发给个人的卡片不去回调按钮
    content = json.loads(card_row["content_json"])
    assert any(b.get("value") for e in content["elements"] if e.get("tag") == "action" for b in e["actions"])
    assert file_row["msg_type"] == "file" and file_row["kind"] == "文件"
    assert file_row["file_name"] == "FLRP2384_规格图案.zip" and file_row["file_size"] == len(b"zip-bytes")
    assert file_row["title"] == "FLRP2384_规格图案.zip"
    key = json.loads(file_row["content_json"])["file_key"]
    assert file_row["asset_keys"] == key


def test_file_name_survives_sending_the_key_later_in_another_process(push_ctx, home, fake) -> None:
    key = notify.upload_file(push_ctx, b"jpg-bytes", "FLRP2384_图案.jpg")
    later = reopen(home)
    notify.send_file_key(later, key, to=("open_id", "ou_other"))
    [row] = _rows(later)
    assert row["file_name"] == "FLRP2384_图案.jpg" and row["file_size"] == len(b"jpg-bytes")
    later.db.close()


def test_failed_send_is_recorded_and_still_raises(push_ctx, fake) -> None:
    fake.feishu_fail_receivers["ou_gone"] = 1
    with pytest.raises(notify.NotifyError):
        notify.send_card(push_ctx, _card("定制成图｜FLRP2384 50x60"), to=("open_id", "ou_gone"))
    [row] = _rows(push_ctx)
    assert row["ok"] == 0 and row["message_id"] is None and "230013" in (row["error"] or "")
    assert row["kind"] == "定制"


def test_text_message_uses_its_first_line_as_title(push_ctx) -> None:
    notify.send_text(push_ctx, "3店建箱已恢复\n样板补好了")
    [row] = _rows(push_ctx)
    assert row["msg_type"] == "text" and row["title"] == "3店建箱已恢复" and row["kind"] == "上架提醒"


def test_database_trouble_does_not_block_sending(push_ctx, fake, monkeypatch) -> None:
    def broken(ctx, statements):
        raise RuntimeError("database is down")

    monkeypatch.setattr(notify, "_db_write", broken)
    assert notify.send_text(push_ctx, "POD 排队")["sent"] is True
    assert fake.feishu_messages[-1] == "POD 排队"
    assert _rows(push_ctx) == []


def test_recording_inside_an_open_transaction_joins_it(push_ctx) -> None:
    with push_ctx.db.tx() as conn:
        conn.execute("INSERT INTO meta(key, value) VALUES('push-test', '1')")
        notify.send_text(push_ctx, "POD 销量｜12-07")
    [row] = _rows(push_ctx)
    assert row["kind"] == "销量"
    assert push_ctx.db.get_meta("push-test") == "1"


def test_old_rows_are_dropped_after_push_log_days(push_ctx, home) -> None:
    set_config(home, "notify.push_log_days", 2)
    ctx = reopen(home)
    old = iso(utcnow() - dt.timedelta(days=3))
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO push_log(ts, kind, title, audience, receive_id_type, receive_id, msg_type, content_json, ok)"
            " VALUES(?, '其他', 'old', 'group', 'chat_id', 'oc_push', 'text', '{}', 1)",
            (old,),
        )
        conn.execute("INSERT INTO push_files(file_key, file_name, file_size, created_at) VALUES('file_old', 'a.zip', 1, ?)", (old,))
    notify.send_text(ctx, "POD 动销｜12-07 21:00")
    assert [r["title"] for r in _rows(ctx)] == ["POD 动销｜12-07 21:00"]
    assert ctx.db.scalar("SELECT COUNT(*) FROM push_files WHERE file_key = 'file_old'") == 0
    ctx.db.close()


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("新动销｜FLRP2384", "新动销"),
        ("POD 新动销汇总｜停单期间 11-22～11-26", "新动销"),
        ("规格图案｜FLRP2384", "规格图案"),
        ("POD 动销｜12-07 21:00", "动销"),
        ("POD 销量｜12-06 周日（更正）", "销量"),
        ("POD 订单停了", "停单"),
        ("POD 订单恢复了", "停单"),
        ("POD 排队", "排队"),
        ("上架没成｜3 单", "上架提醒"),
        ("上架没交出去｜16 款", "上架提醒"),
        ("5店建箱卡住", "上架提醒"),
        ("定制成图｜FLRP2384 50x60", "定制"),
        ("选款表已建好", "选款表"),
        ("套图出完｜S01 动物三伙伴水彩 1008", "套图"),
        ("FLR0381｜1店", "其他"),
    ],
)
def test_push_kind_follows_the_title(title: str, kind: str) -> None:
    assert notify.push_kind("interactive", title) == kind
