"""精简通知（notify.style: brief）：第一次出单马上推（每款一张卡 + 图案原图文件），每天几次动销报告（新动销 / 今天还有单）。
任务进度、完成回执、失败红卡、异常都不发。`report todo` 仍可手动看待办。"""

from __future__ import annotations

import datetime as dt
import io
import os
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from conftest import card_buttons, card_images, card_text, make_png, reopen, set_config
from podflow import (
    bg,
    candidates,
    digest,
    doctor,
    feishu_table,
    lease,
    listed_table,
    notify,
    packages,
    scenes,
    shelf,
    store,
)
from podflow.util import dumps, iso, loads, utcnow
from test_scenes import _sets, _setup
from test_ui import _enable_feishu, run

TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_popen(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(pid=os.getpid())

    monkeypatch.setattr(bg.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(bg, "_current", None)
    monkeypatch.setattr(scenes, "_sleep", lambda s: None)
    return calls


def _brief(home, **todo) -> None:
    set_config(home, "notify.style", "brief")
    for key, value in todo.items():
        set_config(home, f"notify.todo.{key}", value)


def _at(hour: int, minute: int = 0, *, days: int = 0) -> dt.datetime:
    """今天（北京时间）hour:minute 对应的 UTC 时刻；days 往后挪几天。"""
    local = utcnow().astimezone(TZ).replace(hour=hour, minute=minute, second=0, microsecond=0) + dt.timedelta(days=days)
    return local.astimezone(dt.UTC)


def _titles(fake) -> list[str]:
    return [c["header"]["title"]["content"] for c in fake.feishu_cards]


def _lines(card: dict) -> list[str]:
    return [line for el in card["elements"] if el["tag"] == "markdown" for line in el["content"].split("\n") if line]


# ---------------------------------------------------------------- 开关与回执


def test_full_is_the_default_and_doctor_says_so(ctx) -> None:
    assert digest.enabled(ctx) is False
    check = next(c for c in doctor.run(ctx)["checks"] if c["check"] == "通知方式（notify.style）")
    assert check["ok"] and check["detail"].startswith("full：")


def test_user_actions_get_one_line_receipts(home, fake) -> None:
    _enable_feishu(home)
    _brief(home)
    ctx = reopen(home)
    analyze = digest.brief_bg_card(
        ctx,
        {"kind": "analyze", "subject": "S01"},
        {
            "seed_id": "S01",
            "family_id": "F01",
            "family_version": 1,
            "plan": {
                "batch_id": "B001",
                "family_id": "F01",
                "accepted": 40,
                "titles": ["1. 不该出现的方向标题"],
                "big_titles": ["2. 也不该出现"],
                "auto": {"picked": 40, "images": 112, "started": "BG0001"},
            },
        },
        ok=True,
    )
    assert analyze["header"]["title"]["content"] == "拆解完成｜S01"
    assert _lines(analyze) == ["40 个方向、约 112 张图，开始出图"]
    assert "方向标题" not in card_text(analyze)
    # 积压满了：一样一行，写明先排着
    queued = digest.brief_bg_card(
        ctx,
        {"kind": "plan", "subject": "F01"},
        {
            "batch_id": "B002",
            "family_id": "F01",
            "accepted": 20,
            "auto": {"picked": 20, "images": 56, "backlog": {"count": 1500}},
        },
        ok=True,
    )
    assert queued["header"]["title"]["content"] == "策划完成｜B002"
    assert _lines(queued) == ["20 个方向、约 56 张图，先排着：待审积压满了，选款处理一些后接着出"]
    # 自动确认没成功：要人去挑，两行 + 「去挑选」
    pick = digest.brief_bg_card(
        ctx,
        {"kind": "plan", "subject": "F01"},
        {
            "batch_id": "B003",
            "family_id": "F01",
            "accepted": 8,
            "auto_error": "系列被驳回",
        },
        ok=True,
    )
    assert _lines(pick) == ["8 个方向等你挑选", "自动确认没成功：系列被驳回"]
    assert card_buttons(pick)[0]["value"] == {
        "action": "pod_plan_view",
        "batch": "B003",
    }
    empty = digest.brief_bg_card(
        ctx,
        {"kind": "plan", "subject": "F01"},
        {"batch_id": "B004", "family_id": "F01", "accepted": 0, "exhausted": True},
        ok=True,
    )
    assert empty["header"]["title"]["content"] == "没有策划出新方向｜F01"
    assert empty["header"]["template"] == "orange"
    assert card_buttons(empty)[0]["value"] == {"action": "pod_history", "family": "F01"}
    accept = digest.brief_bg_card(
        ctx,
        {"kind": "accept", "subject": "S01"},
        {
            "seed_id": "S01",
            "approved": 2,
            "rejected": 142,
            "fresh": 3,
            "scenes": {"enabled": True, "auto": True, "queued": 2},
            "backlog": {"before": 343, "after": 199, "limit": 1500},
            "table_url": "https://example.feishu.cn/base/x",
            "source": "table",
        },
        ok=True,
    )
    assert accept["header"]["title"]["content"] == "选款完成｜S01"
    assert _lines(accept) == ["选中 2 · 没选 142 · 3 张新图留到下次，2 款开始出套图"]
    assert card_buttons(accept)[0]["url"] == "https://example.feishu.cn/base/x"
    fix = digest.brief_bg_card(ctx, {"kind": "fix", "subject": "IMG00009"}, {"jobs": 1}, ok=True)
    assert fix["header"]["title"]["content"] == "修改还没完成｜IMG00009"
    # 多工位的 worker 改完一张就回过一行：后台任务结束时不再重复
    assert (
        digest.brief_bg_card(
            ctx,
            {"kind": "fix", "subject": "IMG00009"},
            {"jobs": 1, "fix_cards": ["IMG00009"], "fix_only": True},
            ok=True,
        )
        is None
    )
    # 失败：两行红卡，第二行写怎么办
    failed = digest.brief_bg_card(
        ctx,
        {"kind": "analyze", "subject": "S01", "task_id": "BG0009"},
        {"error": "StageError", "detail": "P02 三次都没给全字段"},
        ok=False,
    )
    assert failed["header"]["template"] == "red"
    assert failed["header"]["title"]["content"] == "母版拆解失败｜S01"
    assert _lines(failed) == [
        "StageError：P02 三次都没给全字段",
        "在 POD 对话里说「S01 重新拆解」，或问原因",
    ]
    # 卡片还能组出来，但精简通知不再发出去（任务进度不汇报）
    assert notify.bg_finished(ctx, {"kind": "accept", "subject": "S01"}, {"approved": 1}, ok=True) == {"sent": False, "reason": digest.QUIET}
    quiet = notify.bg_finished(
        ctx,
        {"kind": "worker", "subject": None},
        {"jobs": 3, "batch_reports": ["B001"]},
        ok=True,
    )
    assert quiet == {"sent": False, "reason": digest.QUIET}
    assert notify.fix_finished(ctx, "IMG00009") == {
        "sent": False,
        "reason": digest.QUIET,
    }
    assert not fake.feishu_cards


def test_task_failures_are_not_pushed(home, fake) -> None:
    _enable_feishu(home)
    _brief(home)
    ctx = reopen(home)
    task = {"kind": "worker", "subject": None, "task_id": "BG0001"}
    boom = {"error": "RuntimeError", "detail": "租约丢失"}
    assert notify.bg_finished(ctx, task, boom, ok=False) == {
        "sent": False,
        "reason": digest.QUIET,
    }
    mine = {"kind": "extract", "subject": "S01"}
    assert notify.bg_finished(ctx, mine, boom, ok=False)["sent"] is False
    assert not fake.feishu_cards


# ---------------------------------------------------------------- 静默与待办


def test_scenes_and_archive_cards_go_quiet(home, fake, seed_image, spawned) -> None:
    _brief(home)
    ctx, picked = _setup(home, seed_image, approve=2)
    scenes.start(ctx, by="t", seed_id="S01")
    out = scenes.sync(ctx)
    assert [b["batch_id"] for b in out["packages"]["built"]] == ["B001"]
    # 没发「套图出完」卡，但照样记了已通知（切回 full 也不会补发一串旧卡）
    assert not any("套图" in t for t in _titles(fake))
    assert all(r["notified_at"] for r in _sets(ctx).values())
    assert {n["reason"] for n in out["notified"]} == {digest.QUIET}
    # 交付包打好了、还没标已下载：进待办「待下载」
    todo = digest.todo_items(ctx)
    pkg = packages.get(ctx, "S01", "B001")
    assert [(d["seed_id"], d["batch_id"], d["items"]) for d in todo["download"]] == [("S01", "B001", 2)]
    assert todo["download"][0]["url"] == pkg["export_url"]
    view = digest.todo_view(ctx)
    card = digest.todo_card(view)
    assert f"[下载]({pkg['export_url']})" in card_text(card)
    assert {"action": "pod_downloaded", "seed": "S01", "batch": "B001"} in [b.get("value") for b in card_buttons(card)]
    # 标了已下载就不再是待办
    packages.mark_downloaded(ctx, "S01", "B001", by="t", source="chat")
    assert digest.todo_items(ctx)["download"] == []
    # 归档卡、巡检提醒卡也不发
    assert shelf.announce(ctx, [{"seed_id": "S01", "label": "S01"}])["sent"] is False
    tick = notify.notify_tick(
        ctx,
        {
            "alerts": ["结果未知"],
            "decision": "needs_review",
            "reason": "r",
            "summary": "s",
        },
    )
    assert tick["sent"] is False
    assert not fake.feishu_cards


def test_parked_sets_wait_in_the_todo_and_failed_sets_go_red(home, fake, seed_image, spawned) -> None:
    _brief(home)
    ctx, picked = _setup(home, seed_image, approve=1)
    fake.mooya_script = ["queued", "waiting_human"]
    scenes.start(ctx, by="t", seed_id="S01")
    out = scenes.sync(ctx)
    assert out["parked"] and not fake.feishu_cards
    (parked,) = digest.todo_items(ctx)["parked"]
    assert parked["asset_id"] == picked[0] and parked["step"] == "白底图等人工确认"
    assert "套图等人工 1 款" in "\n".join(digest.todo_view(ctx)["lines"])
    # mooya 那边没出成：不发红卡，动销报告里也不写（异常不再推送）
    for job in fake.mooya_jobs.values():
        job.update(status="failed", frozen=True, no_images=True)
    scenes.sync(ctx)
    assert _sets(ctx)[picked[0]]["status"] == "failed"
    assert not fake.feishu_cards
    assert "套图没出成" not in "\n".join(digest.digest_view(ctx)["lines"])
    assert digest.todo_items(ctx)["parked"] == []


def test_todo_lists_pending_picks_with_table_links(home, fake, seed_image, spawned) -> None:
    _brief(home)
    ctx, picked = _setup(home, seed_image, approve=1)
    pending = int(ctx.db.scalar("SELECT COUNT(*) FROM reviews WHERE subject_type = 'asset_selection' AND status = 'open'"))
    assert pending > 0
    (item,) = digest.todo_items(ctx)["pick"]
    assert item["seed_id"] == "S01" and item["pending"] == pending
    assert item["unfinished"] == 0 and item["url"] is None
    candidates.sync(ctx)
    (item,) = digest.todo_items(ctx)["pick"]
    assert item["url"] and item["url"].startswith("https://")
    view = digest.todo_view(ctx)
    assert view["lines"][:2] == [
        f"**待挑选 1 个任务 · {pending} 张**",
        f"- S01：{pending} 张（已出完） [候选表]({item['url']})",
    ]
    # 只提醒待下载时，待挑选不算
    assert digest.todo_items(ctx, kinds=["download"])["count"] == 0


# ---------------------------------------------------------------- 调度


def _sales_source(home):
    """动销报告读 mooya 底账的镜像（listed_rows）。"""
    set_config(home, "temu.listed.source", "mooya")
    return reopen(home)


def _sold(ctx, code: str, last: dt.datetime) -> None:
    """一款早就出过单、last 那会儿又有一单（进「今天还有单」）。"""
    _put_sale(
        ctx,
        code,
        {"ordersSynced": True, "firstOrderAt": iso(last - dt.timedelta(days=20)), "lastOrderAt": iso(last), "unitsTotal": 3},
        listed_at=iso(last - dt.timedelta(days=30)),
    )


def test_schedule_sends_the_sales_report_not_hourly_todos(home, fake, seed_image, spawned) -> None:
    _brief(home)
    ctx, picked = _setup(home, seed_image, approve=1)
    ctx = _sales_source(home)
    # 08:30 第一次打开只记下时刻，不发；有待办也不再每小时提醒
    assert digest.run_schedule(ctx, _at(8, 30)) == {}
    assert ctx.db.get_meta(digest.META_DIGEST_SLOT).endswith("08:30 开始")
    assert digest.run_schedule(ctx, _at(9, 5)) == {}
    _sold(ctx, "FLR0001", _at(9, 30))
    out = digest.run_schedule(ctx, _at(10, 0))
    assert out["digest"]["sent"] and out["digest"]["slot"].endswith(" 10:00")
    assert _titles(fake)[-1].startswith("POD 动销｜")
    assert "todo" not in out
    assert digest.run_schedule(ctx, _at(10, 30)) == {}
    assert digest.run_schedule(ctx, _at(11, 0)) == {}
    assert not any(t.startswith("POD 待办") for t in _titles(fake))


def test_digest_goes_out_once_per_slot_and_catches_up(home, fake, seed_image, spawned) -> None:
    _brief(home, interval_minutes=0)
    ctx, picked = _setup(home, seed_image, approve=1)
    ctx = _sales_source(home)
    # 两天各有一款当天出单，两张报告都不是空的
    _sold(ctx, "FLR0001", _at(14, 0))
    _sold(ctx, "FLR0002", _at(9, 0, days=1))
    # 12:00 第一次打开：记下 10:00（不补发打开之前的时刻）
    assert digest.run_schedule(ctx, _at(12, 0)) == {}
    assert ctx.db.get_meta(digest.META_DIGEST_SLOT).endswith(" 10:00")
    assert digest.run_schedule(ctx, _at(14, 59)) == {}
    assert digest.run_schedule(ctx, _at(15, 0))["digest"]["sent"]
    assert digest.run_schedule(ctx, _at(15, 1)) == {}
    # 第二天错过了 10:00 和 15:00：16:20 只补发最近的一次
    assert digest.run_schedule(ctx, _at(9, 0, days=1)) == {}
    out = digest.run_schedule(ctx, _at(16, 20, days=1))
    assert out["digest"]["slot"].endswith(" 15:00")
    assert digest.run_schedule(ctx, _at(16, 21, days=1)) == {}
    assert len([t for t in _titles(fake) if t.startswith("POD 动销")]) == 2


def test_empty_digest_is_not_sent(home, fake) -> None:
    _enable_feishu(home)
    _brief(home)
    ctx = reopen(home)
    # 流水线暂停这类异常不再让报告发出去
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, "paused", "1")
    view = digest.digest_view(ctx)
    assert view["empty"] and view["lines"] == ["这段时间没有新的动销"]
    assert digest.send_digest(ctx)["reason"] == "没有新的动销"
    assert digest.send_digest(ctx)["sent"] is False
    assert digest.send_todo(ctx)["reason"] == "没有待办"
    assert not fake.feishu_cards


# ---------------------------------------------------------------- 状态总结的内容


def _put_sale(ctx, code: str, monitor: dict, *, listed_at: str, store: str = "1店") -> None:
    now = iso(utcnow())
    ledger = dumps({"store": {"key": "s1", "column": store}, "monitor": monitor})
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO listed_rows(code, client, store_key, listed_at, snapshot_json, ledger_json, attempts, created_at, updated_at) VALUES (?,?,?,?,?,?,0,?,?)",
            (code, "ai_temu", "s1", listed_at, "{}", ledger, now, now),
        )


def test_digest_sections(home, fake, seed_image, spawned) -> None:
    _brief(home)
    ctx, picked = _setup(home, seed_image, approve=1)
    ctx = _sales_source(home)
    now = _at(15, 0)
    _put_sale(
        ctx,
        "NEW001",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_at(12, 0)),
            "lastOrderAt": iso(_at(12, 0)),
            "firstSaleDays": 1.5,
            "unitsTotal": 2,
            "publishedAt": iso(_at(11, 0)),
        },
        listed_at=iso(_at(11, 0)),
    )
    _put_sale(
        ctx,
        "REPEAT1",
        {
            "ordersSynced": True,
            "firstOrderAt": iso(_at(8, 0)),
            "lastOrderAt": iso(_at(14, 0)),
            "unitsTotal": 4,
            "publishedAt": iso(_at(1, 0)),
        },
        listed_at=iso(_at(1, 0)),
    )
    old = iso(now - dt.timedelta(days=30))
    _put_sale(
        ctx,
        "STALE1",
        {"ordersSynced": True, "publishedAt": old, "unitsTotal": 0},
        listed_at=old,
        store="3店",
    )
    _put_sale(
        ctx,
        "NOSYNC",
        {"ordersSynced": False, "publishedAt": old},
        listed_at=old,
    )
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO bg_tasks(task_id, kind, subject, status, notify, started_at, updated_at, finished_at, result_json) VALUES (?,?,?,?,0,?,?,?,?)",
            (
                "BG9",
                "analyze",
                "S09",
                "failed",
                iso(_at(11, 0)),
                iso(_at(12, 0)),
                iso(_at(12, 0)),
                dumps({"error": "StageError"}),
            ),
        )
        ctx.db.set_meta(conn, "paused", "1")
        ctx.db.set_meta(conn, "pause_reason", "上线")
    view = digest.digest_view(ctx, now)
    text = "\n".join(view["lines"])
    assert view["title"].startswith("POD 动销｜") and not view["empty"]
    assert "**新动销**（自 10:00 起）" in text and "NEW001" in text and "动销 1.5 天" in text
    assert "**今天还有单**" in text and "REPEAT1" in text and "累计 4 件" in text
    # 上架很久还没出单的、异常（暂停、后台任务失败）都不写
    assert "STALE1" not in text and "NOSYNC" not in text and "上架超过" not in text
    assert "**异常**" not in text and "暂停" not in text and "S09" not in text
    assert "待挑选" not in text and "待生成" not in text and "今日已完成" not in text
    assert not {"alerts", "unsold", "level"} & set(view)
    card = digest.digest_card(view)
    assert card["header"]["template"] == "blue"
    assert [b["text"]["content"] for b in card_buttons(card)] == ["打开工作台"]


# ---------------------------------------------------------------- 命令、定时器与自检


def test_report_and_ui_commands(home, fake, seed_image, spawned, capsys) -> None:
    _brief(home)
    ctx, picked = _setup(home, seed_image, approve=1)
    out = run(capsys, "report", "digest")
    assert out["title"].startswith("POD 动销｜") and "notified" not in out
    out = run(capsys, "report", "todo")
    assert out["title"].startswith("POD 待办｜") and out["pick"][0]["seed_id"] == "S01"
    # 工作台「日报」按钮、人设的「【日报】」都给动销报告
    assert run(capsys, "ui", "daily")["title"].startswith("POD 动销｜")
    _sold(_sales_source(home), "FLR0001", utcnow())
    out = run(capsys, "report", "daily", "--notify")
    assert out["notified"]["sent"] and _titles(fake)[-1].startswith("POD 动销｜")
    out = run(capsys, "report", "todo", "--notify")
    assert out["notified"]["sent"] and _titles(fake)[-1].startswith("POD 待办｜")
    # 定时器：每分钟一跳，巡检照常
    out = run(capsys, "tick", "--auto")
    assert out["skipped"] is False and "notify_error" not in out
    # 总结时刻写错了：巡检照跑、不发总结，原因写在输出里；doctor 报错
    set_config(home, "schedule.digest_at", ["25:00"])
    with reopen(home).db.tx() as conn:
        conn.execute("DELETE FROM meta WHERE key = 'last_auto_tick_at'")
    out = run(capsys, "tick", "--auto")
    assert out["skipped"] is False and "HH:MM" in out["notify_error"]
    check = next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == "通知方式（notify.style）")
    assert not check["ok"] and check["level"] == "error"


def test_full_style_keeps_the_daily_report(home, fake, capsys) -> None:
    _enable_feishu(home)
    assert run(capsys, "ui", "daily")["title"].startswith("POD 日报｜")
    out = run(capsys, "report", "daily", "--notify")
    assert out["notified"]["sent"] and len(fake.feishu_cards) == 1
    assert _titles(fake)[0].startswith("POD 日报｜")


def test_doctor_describes_the_brief_schedule(home, fake) -> None:
    _brief(home)
    check = next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == "通知方式（notify.style）")
    assert check["ok"] and check["detail"] == (
        "brief：动销报告 10:00 / 15:00 / 21:00；第一次出单 36 小时内马上推（带图案原图）；发到 notify.feishu 那个单聊"
    )
    # 11-09 那一版的 unsold_days 还写在配置里也不报错
    set_config(home, "notify.sales", {"fresh_hours": 24, "unsold_days": 7})
    check = next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == "通知方式（notify.style）")
    assert check["ok"] and "第一次出单 24 小时内马上推（带图案原图）" in check["detail"]
    set_config(home, "notify.style", "loud")
    check = next(c for c in doctor.run(reopen(home))["checks"] if c["check"] == "通知方式（notify.style）")
    assert not check["ok"] and check["level"] == "warn"
    assert digest.enabled(reopen(home)) is False


def test_todo_settings_validation(home, fake) -> None:
    _brief(home)
    window = digest.todo_settings(reopen(home))["active_hours"]
    # 缺省 09:00–21:00：开始含、结束不含
    assert digest._in_window(_at(9, 0).astimezone(TZ), window)
    assert digest._in_window(_at(20, 59).astimezone(TZ), window)
    assert not digest._in_window(_at(21, 0).astimezone(TZ), window)
    assert not digest._in_window(_at(8, 59).astimezone(TZ), window)
    _brief(home, active_hours="22:00-07:00", kinds=["pick", "parked"])
    ctx = reopen(home)
    settings = digest.todo_settings(ctx)
    assert settings["kinds"] == ["pick", "parked"]
    # 跨午夜的时段
    assert digest._in_window(_at(23, 30).astimezone(TZ), settings["active_hours"])
    assert digest._in_window(_at(6, 59).astimezone(TZ), settings["active_hours"])
    assert not digest._in_window(_at(7, 0).astimezone(TZ), settings["active_hours"])
    set_config(home, "notify.todo.kinds", ["pick", "loud"])
    with pytest.raises(digest.ConfigError):
        digest.todo_settings(reopen(home))
    set_config(home, "notify.todo.kinds", ["pick"])
    set_config(home, "notify.todo.active_hours", "9点到21点")
    with pytest.raises(digest.ConfigError):
        digest.todo_settings(reopen(home))
    set_config(home, "notify.todo.active_hours", "")
    assert digest.todo_settings(reopen(home))["active_hours"] is None
    set_config(home, "schedule.digest_at", "21:00, 10:00")
    assert digest.digest_times(reopen(home)) == [(10, 0), (21, 0)]


def test_fresh_first_order_pushes_once_and_skips_backfill(home, fake, seed_image, spawned, monkeypatch) -> None:
    from test_listed_monitor import _setup
    from test_mooya_listing import S1, _ledger_source

    ctx = _setup(home, fake, seed_image)
    _enable_feishu(home)
    _ledger_source(home)
    _brief(home)
    ctx = reopen(home)
    assert not any(title.startswith("新动销") for title in _titles(fake))
    recent = iso(utcnow() - dt.timedelta(hours=2))
    fake.temu_add_listed(
        "ai_temu",
        "FLR0042",
        {**S1},
        listedAt="2026-06-01T03:00:00Z",
        source="backfill",
        monitor={
            "ordersSynced": True,
            "firstOrderAt": recent,
            "lastOrderAt": recent,
            "firstSaleDays": 2.0,
            "unitsTotal": 1,
            "ordersTotal": 1,
            "publishedAt": "2026-06-01T03:00:00Z",
        },
    )
    out = listed_table.pull(ctx)
    assert out["sales"]["sent"] is True and out["sales"]["count"] == 1 and out["sales"]["files"] == 1
    assert [t for t in _titles(fake) if t.startswith("新动销")] == ["新动销｜FLR0042"]
    assert "1 件" in card_text(fake.feishu_cards[-1])
    assert list(_sent_files(fake)) == ["FLR0042_图案.jpg"]
    # 同一款销量再变：首单已经记过，不再推
    fake.temu_add_listed(
        "ai_temu",
        "FLR0042",
        {**S1},
        listedAt="2026-06-01T03:00:00Z",
        source="backfill",
        monitor={
            "ordersSynced": True,
            "firstOrderAt": recent,
            "lastOrderAt": recent,
            "firstSaleDays": 2.0,
            "unitsTotal": 3,
            "ordersTotal": 2,
            "publishedAt": "2026-06-01T03:00:00Z",
        },
    )
    listed_table.pull(ctx)
    assert [t for t in _titles(fake) if t.startswith("新动销")] == ["新动销｜FLR0042"]
    # 几个月前的首单是回填，不推
    fake.temu_add_listed(
        "ai_temu",
        "OLD0001",
        {**S1},
        listedAt="2026-01-01T00:00:00Z",
        source="backfill",
        monitor={
            "ordersSynced": True,
            "firstOrderAt": "2026-02-01T00:00:00Z",
            "unitsTotal": 3,
            "ordersTotal": 1,
            "publishedAt": "2026-01-01T00:00:00Z",
        },
    )
    listed_table.pull(ctx)
    assert [t for t in _titles(fake) if t.startswith("新动销")] == ["新动销｜FLR0042"]
    # 没发出去的下一分钟再试，过了就不再留着
    fresh = iso(utcnow() - dt.timedelta(hours=1))
    fake.temu_add_listed(
        "ai_temu",
        "NEW0002",
        {**S1},
        listedAt="2026-11-01T00:00:00Z",
        source="backfill",
        monitor={
            "ordersSynced": True,
            "firstOrderAt": fresh,
            "lastOrderAt": fresh,
            "firstSaleDays": 1,
            "unitsTotal": 2,
            "ordersTotal": 1,
            "publishedAt": "2026-11-01T00:00:00Z",
        },
    )
    real_send = digest._send

    def fail_once(ctx, card, **kwargs):
        return {"sent": False, "error": "飞书超时"}

    monkeypatch.setattr(digest, "_send", fail_once)
    failed = listed_table.pull(ctx)
    assert failed["sales"]["sent"] is False
    assert loads(ctx.db.get_meta(digest.META_SALES_PENDING), [])[0]["code"] == "NEW0002"
    monkeypatch.setattr(digest, "_send", real_send)
    # 用现在的时间补发：模拟的 08:30 早于这张首单，会被当成还没发生而丢掉
    retried = digest.run_schedule(ctx)
    assert retried["sales"]["sent"] is True and retried["sales"]["count"] == 1
    assert [t for t in _titles(fake) if t.startswith("新动销")] == [
        "新动销｜FLR0042",
        "新动销｜NEW0002",
    ]
    assert list(_sent_files(fake)) == ["FLR0042_图案.jpg", "NEW0002_图案.jpg"]
    assert ctx.db.get_meta(digest.META_SALES_PENDING) in (None, "[]", dumps([]))


# ---------------------------------------------------------------- 新动销：图案原图和所在表格


def _sell(fake, tenant: str, code: str, *, hours_ago: float = 2, units: int = 1) -> None:
    """mooya 算出这一款第一次出单（hours_ago 小时前）：底账那一行带上 monitor，下次拉底账就拿到。"""
    item = fake.temu_listed[(tenant, code)]
    when = iso(utcnow() - dt.timedelta(hours=hours_ago))
    item["monitor"] = {
        "ordersSynced": True,
        "firstOrderAt": when,
        "lastOrderAt": when,
        "firstSaleDays": 1.5,
        "unitsTotal": units,
        "ordersTotal": 1,
        "publishedAt": item.get("listedAt"),
    }
    item["updatedAt"] = fake.temu_tick()


def _sales_ledger(home, fake, seed_image):
    """test_pattern_links 的三款（这条流水线上的 Deer0001、精作款 FLR1103、回填老款 FLR0042）写进飞书以后打开精简通知。"""
    from test_pattern_links import _ledger

    ctx, asset_id = _ledger(home, fake, seed_image)
    feishu_table.sync(ctx)
    _brief(home)
    fake.feishu_cards.clear()
    return reopen(home), asset_id


def _sale_cards(fake) -> dict[str, dict]:
    return {
        c["header"]["title"]["content"].removeprefix("新动销｜"): c
        for c in fake.feishu_cards
        if c["header"]["title"]["content"].startswith("新动销｜")
    }


def _sent_files(fake) -> dict[str, bytes]:
    """发出去的文件消息：{文件名: 内容}（按发送顺序）。"""
    return {fake.feishu_files[k]["name"]: fake.feishu_files[k]["data"] for k in fake.feishu_file_messages}


def _links_of(card) -> dict[str, str | None]:
    return {b["text"]["content"]: b.get("url") for b in card_buttons(card)}


def _image_size(data: bytes) -> tuple[str, tuple[int, int]]:
    from PIL import Image

    img = Image.open(io.BytesIO(data))
    return img.format, img.size


def test_new_sale_card_brings_pattern_and_table(home, fake, seed_image, spawned) -> None:
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    pattern = make_png(7, size=(120, 160))
    fake.mooya_pattern_files["/pattern/FLR1103.png"] = pattern
    for tenant, code in (("ai_temu_deerflow", "Deer0001"), ("ai_temu", "FLR1103"), ("ai_temu", "FLR0042")):
        _sell(fake, tenant, code)
    out = listed_table.pull(ctx)
    assert (out["sales"]["count"], out["sales"]["files"]) == (3, 2)
    cards = _sale_cards(fake)
    assert set(cards) == {"Deer0001", "FLR1103", "FLR0042"}
    rows = {r["code"]: r for r in listed_table.rows(ctx)}
    links = {r["key"]: dict(r) for r in ctx.db.q("SELECT * FROM pattern_links WHERE kind = 'listed'")}
    # 这条流水线上的款：现有的一行 + 所在表格 + 图案缩略图；「下载图案」是表里那一格的链接，「打开表格」是这一行的分享链接
    deer = cards["Deer0001"]
    text = card_text(deer)
    assert "首单" in text and "动销 1.5 天" in text and "1 件" in text and "所在表格：已上架的款" in text
    assert card_images(deer)
    deer_links = _links_of(deer)
    assert deer_links["下载图案"] == links["Deer0001"]["url"]
    assert deer_links["打开表格"] == f"https://example.feishu.cn/record/share-{rows['Deer0001']['record_id']}"
    assert "打开工作台" in deer_links
    # 精作款：「下载图案」是 mooya 签好的链接，原图从那里下载
    assert _links_of(cards["FLR1103"])["下载图案"].startswith("https://oss.mooya.test/pattern/FLR1103.png")
    assert card_images(cards["FLR1103"])
    # 对不上图案管线任务的回填老款：照样一张卡，写明没有图案，不发文件
    old = cards["FLR0042"]
    assert "没有图案" in card_text(old) and "下载图案" not in _links_of(old) and not card_images(old)
    # 每张卡后面跟一条原图文件（2026-11-11 起转成 JPG，尺寸不变）
    asset_path = ctx.db.scalar("SELECT path FROM assets WHERE asset_id = ?", (asset_id,))
    files = _sent_files(fake)
    assert set(files) == {"Deer0001_图案.jpg", "FLR1103_图案.jpg"}
    original = _image_size(store.ensure_local(ctx, asset_path).read_bytes())[1]
    assert _image_size(files["Deer0001_图案.jpg"]) == ("JPEG", original)
    assert _image_size(files["FLR1103_图案.jpg"]) == ("JPEG", (120, 160))
    assert {f["type"] for f in fake.feishu_files.values()} == {"stream"}
    assert loads(ctx.db.get_meta(digest.META_SALES_PENDING), []) == []
    # 同一款销量又变了：首单记过了，不再推
    _sell(fake, "ai_temu", "FLR1103", units=3)
    listed_table.pull(ctx)
    assert len([t for t in _titles(fake) if t.startswith("新动销")]) == 3 and len(fake.feishu_file_messages) == 2


def test_new_sale_file_retries_without_a_second_card(home, fake, seed_image, spawned) -> None:
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    fake.feishu_fail_files = 1
    out = listed_table.pull(ctx)
    assert (out["sales"]["count"], out["sales"]["files"]) == (1, 0)
    assert "上传文件" in out["sales"]["errors"][0]["error"]
    (pending,) = loads(ctx.db.get_meta(digest.META_SALES_PENDING), [])
    mine = pending["to"]["default"]
    assert mine["card"] and mine["fails"] == 1 and "file" not in mine and "done" not in mine
    # 下一分钟只补文件，卡片不重发
    assert digest.run_schedule(ctx)["sales"] == {"sent": True, "count": 0, "files": 1, "packs": 0}
    assert [t for t in _titles(fake) if t.startswith("新动销")] == ["新动销｜Deer0001"]
    assert list(_sent_files(fake)) == ["Deer0001_图案.jpg"]
    assert loads(ctx.db.get_meta(digest.META_SALES_PENDING), []) == []


def test_new_sale_pattern_over_the_file_limit_sends_only_the_card(home, fake, seed_image, spawned, monkeypatch) -> None:
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    monkeypatch.setattr(notify, "FILE_MAX_BYTES", 10)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    out = listed_table.pull(ctx)
    assert out["sales"] == {"sent": True, "count": 1, "files": 0, "packs": 0}
    card = _sale_cards(fake)["Deer0001"]
    assert "超过飞书文件上限" in card_text(card) and "下载图案" in _links_of(card) and card_images(card)
    assert not fake.feishu_file_messages
    assert loads(ctx.db.get_meta(digest.META_SALES_PENDING), []) == []
    # 直接调发文件也一样：超过上限不上传
    assert notify.send_file(ctx, b"x" * 11, "big.png") == {"sent": False, "reason": notify.TOO_LARGE}
    assert not fake.feishu_files


def test_only_one_process_sends_new_sales(home, fake, seed_image, spawned) -> None:
    ctx, asset_id = _sales_ledger(home, fake, seed_image)
    other = reopen(home)
    assert lease.take(other, digest.SALES_LEASE, 600)
    _sell(fake, "ai_temu_deerflow", "Deer0001")
    out = listed_table.pull(ctx)
    assert out["sales"] == {"sent": False, "reason": "另一个进程正在发新动销"}
    assert not _sale_cards(fake)
    lease.drop(other, digest.SALES_LEASE)
    assert digest.run_schedule(ctx)["sales"]["count"] == 1
    assert list(_sent_files(fake)) == ["Deer0001_图案.jpg"]
