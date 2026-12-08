"""给人打开的「选款表」链接（table_links，2026-11-06 用户定）：这周周表格里看的人最近一次上传那天的候选表——那天有好几张时
先落还有待选的里最早上传的那张，都选完了落最新上传的那张，已归档的不算；这周没传过图、认不出是谁落今天的仪表盘；仪表盘还没建
或没开每周选款表时照旧（feishu_table.table_url）。工作台 / 已选款卡按 --viewer，机器人回复按 DEERFLOW_CHANNEL_USER_ID，
推送的卡片按收通知的人。"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from conftest import reopen, set_config
from podflow import candidates, cli, dashboard, feishu_table, scenes, table_links, uploaders
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_weekly_books import _weekly

pytestmark = pytest.mark.usefixtures("spawned")

ZHANG = "ou_zhang0001"
LI = "ou_li00000002"
WANG = "ou_wang000003"
# 11-06 周五 12:00（本地）：这一周是 11-02（周一）到 11-08
NOW = dt.datetime(2026, 11, 6, 4, 0, tzinfo=dt.UTC)
TODAY = "2026-11-06"
BOOK = "https://example.feishu.cn/wiki/wikW45"
DASH = f"{BOOK}?table=blkDash"


def _fix_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(table_links, "now_iso", lambda: NOW.isoformat())
    monkeypatch.setattr(dashboard, "utcnow", lambda: NOW)


def _link(seed_id: str) -> str:
    return f"{BOOK}?table=tbl{seed_id}"


def _task(ctx, seed_id: str, *, open_id: str, day: str, uploaded: str) -> None:
    """登记一个任务：上传人、归到哪一天、上传时间，和它的候选表。S01 是夹具出过图的那个，只改上传时间。"""
    exists = ctx.db.q1("SELECT 1 FROM seeds WHERE seed_id = ?", (seed_id,))
    with ctx.db.tx() as conn:
        if exists:
            conn.execute("UPDATE seeds SET created_at = ? WHERE seed_id = ?", (uploaded, seed_id))
        else:
            conn.execute(
                "INSERT INTO seeds(seed_id, sha256, original_path, status, created_at, updated_at) VALUES(?, ?, ?, 'new', ?, ?)",
                (seed_id, seed_id * 16, f"seeds/{seed_id}/original.png", uploaded, uploaded),
            )
        conn.execute(
            "INSERT INTO seed_places(seed_id, day, placed_at) VALUES(?, ?, ?) ON CONFLICT(seed_id) DO UPDATE SET day = excluded.day",
            (seed_id, day, uploaded),
        )
        conn.execute(
            "INSERT INTO candidate_tables(seed_id, table_id, url, created_at, updated_at) VALUES(?, ?, ?, ?, ?)"
            " ON CONFLICT(seed_id) DO UPDATE SET table_id = excluded.table_id, url = excluded.url",
            (seed_id, f"tbl{seed_id}", _link(seed_id), uploaded, uploaded),
        )
    uploaders._save(ctx, seed_id, source=uploaders.SOURCE_UPLOAD, open_id=open_id)


def _rows(ctx, seed_id: str, *, also: str | None = None) -> None:
    """夹具出的图都放进 seed_id 的候选表（选款待审还开着的就是待选）；also 给了就分一张还在待选的给它。"""
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO candidate_rows(asset_id, seed_id, record_id, updated_at) SELECT asset_id, ?, 'rec' || asset_id, ? FROM assets",
            (seed_id, NOW.isoformat()),
        )
    if also:
        open_one = ctx.db.scalar(
            "SELECT MAX(subject_id) FROM reviews WHERE subject_type = 'asset_selection' AND status = 'open'"
        )
        with ctx.db.tx() as conn:
            conn.execute("UPDATE candidate_rows SET seed_id = ? WHERE asset_id = ?", (also, open_one))


def _decide_all(ctx) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE reviews SET status = 'decided', decision = 'rejected', decided_at = ?"
            " WHERE subject_type = 'asset_selection' AND status = 'open'",
            (NOW.isoformat(),),
        )


def _archive(ctx, seed_id: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_shelf(seed_id, state, created_at, updated_at) VALUES(?, 'archived', ?, ?)",
            (seed_id, NOW.isoformat(), NOW.isoformat()),
        )


def _arrange(ctx) -> None:
    """张三：11-03 传过 S04；11-05 晚上传了三张——21:00 的 S02 没有待选，22:00 的 S01 和 23:00 的 S03 都还有待选；
    李四：11-04 的 S05；王五只在上周（10-30）传过 S06。"""
    _task(ctx, "S04", open_id=ZHANG, day="2026-11-03", uploaded="2026-11-03T02:00:00+00:00")
    _task(ctx, "S02", open_id=ZHANG, day="2026-11-05", uploaded="2026-11-05T13:00:00+00:00")
    _task(ctx, "S01", open_id=ZHANG, day="2026-11-05", uploaded="2026-11-05T14:00:00.123456Z")
    _task(ctx, "S03", open_id=ZHANG, day="2026-11-05", uploaded="2026-11-05T15:00:00+00:00")
    _task(ctx, "S05", open_id=LI, day="2026-11-04", uploaded="2026-11-04T02:00:00+00:00")
    _task(ctx, "S06", open_id=WANG, day="2026-10-30", uploaded="2026-10-30T02:00:00+00:00")
    _rows(ctx, "S01", also="S03")


def test_person_lands_on_latest_upload_day(home, fake, seed_image, monkeypatch) -> None:
    ctx, _ = _weekly(home, seed_image)
    _fix_now(monkeypatch)
    _arrange(ctx)
    # 最近一次上传是 11-05：还有待选的里最早上传的是 S01（S02 更早但已经没有待选）
    got = table_links.selection(ctx, f"feishu:{ZHANG}")
    assert got == {
        "viewer": ZHANG,
        "seed_id": "S01",
        "day": "2026-11-05",
        "url": _link("S01"),
        "kind": table_links.KIND_CANDIDATE,
    }
    assert table_links.selection_url(ctx, LI) == _link("S05")
    # 都选完了：落那天最新上传的 S03；S03 归档了落 S01（剩下的里最新的）；11-05 的都归档了落 11-03 的 S04
    _decide_all(ctx)
    assert table_links.selection(ctx, ZHANG)["seed_id"] == "S03"
    _archive(ctx, "S03")
    assert table_links.selection(ctx, ZHANG)["seed_id"] == "S01"
    _archive(ctx, "S01")
    _archive(ctx, "S02")
    assert table_links.selection(ctx, ZHANG)["seed_id"] == "S04"
    # 候选表建好了默认视图时直接打开「待选」
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, candidates.VIEWS_META_KEY, json.dumps({"done": {"tblS04": {"pending": "vewPick"}}}))
    assert table_links.selection_url(ctx, ZHANG) == f"{_link('S04')}&view=vewPick"


def test_falls_back_to_dashboard_then_default(home, fake, seed_image, monkeypatch) -> None:
    ctx, _ = _weekly(home, seed_image)
    _fix_now(monkeypatch)
    _arrange(ctx)
    # 仪表盘没开：这周没传过图的王五照旧（今天的「选中的款」/ 这周的周表格 / 旧表格）
    default = feishu_table.table_url(ctx)
    assert table_links.selection(ctx, WANG) == {
        "viewer": WANG,
        "seed_id": None,
        "day": None,
        "url": default,
        "kind": table_links.KIND_DEFAULT,
    }
    # 开了仪表盘、今天的建好了：这周没传过图、认不出是谁、没给人，都落今天的仪表盘
    set_config(home, "dashboard.enabled", True)
    ctx = reopen(home)
    dashboard._save_day(ctx, TODAY, info={"url": DASH}, refreshed_at=NOW.isoformat())
    for viewer in (WANG, None, "", "not-an-open-id", "feishu:"):
        got = table_links.selection(ctx, viewer)
        assert (got["kind"], got["url"]) == (table_links.KIND_DASHBOARD, DASH), viewer
    assert table_links.selection(ctx, ZHANG)["url"] == _link("S01")
    # 没开每周选款表：谁都照旧
    set_config(home, "table.weekly", False)
    ctx = reopen(home)
    assert table_links.selection(ctx, ZHANG)["kind"] == table_links.KIND_DEFAULT


def test_pushed_cards_use_the_notify_chat_owner(home, fake, seed_image, monkeypatch, tmp_path) -> None:
    ctx, _ = _weekly(home, seed_image)
    _fix_now(monkeypatch)
    _arrange(ctx)
    store_file = tmp_path / "store.json"
    store_file.write_text(
        json.dumps(
            {
                "feishu:oc_boss": {"thread_id": "t1", "user_id": ZHANG},
                "feishu:oc_boss:om_topic": {"thread_id": "t2", "user_id": LI},
                "feishu:oc_other": {"thread_id": "t3", "user_id": LI},
            }
        ),
        encoding="utf-8",
    )
    set_config(home, "table.uploader_store", str(store_file))
    set_config(home, "notify.feishu.receive_id_type", "chat_id")
    set_config(home, "notify.feishu.receive_id", "oc_boss")
    ctx = reopen(home)
    assert table_links.notify_viewer(ctx) == ZHANG
    # 套图出完卡的「打开选款表」按收通知的人给
    card = json.dumps(scenes.scenes_card(ctx, "S01", []), ensure_ascii=False)
    assert "打开选款表" in card and _link("S01") in card
    # 会话表里没有这个单聊、会话表读不了：认不出人
    set_config(home, "notify.feishu.receive_id", "oc_missing")
    assert table_links.notify_viewer(reopen(home)) is None
    store_file.write_text("{not json", encoding="utf-8")
    set_config(home, "notify.feishu.receive_id", "oc_boss")
    assert table_links.notify_viewer(reopen(home)) is None
    # 发给个人（open_id）时就是他
    set_config(home, "notify.feishu.receive_id_type", "open_id")
    set_config(home, "notify.feishu.receive_id", LI)
    assert table_links.notify_viewer(reopen(home)) == LI


def test_cli_viewer_and_bot_sender(home, fake, seed_image, monkeypatch, capsys) -> None:
    ctx, _ = _weekly(home, seed_image)
    _fix_now(monkeypatch)
    _arrange(ctx)
    monkeypatch.delenv(table_links.CHANNEL_USER_ENV, raising=False)
    assert cli.main(["ui", "dashboard", "--viewer", f"feishu:{ZHANG}"]) == 0
    assert json.loads(capsys.readouterr().out)["table_url"] == _link("S01")
    assert cli.main(["ui", "gallery", "--viewer", LI]) == 0
    assert json.loads(capsys.readouterr().out)["table_url"] == _link("S05")
    # 渠道没传人：认不出，照默认给
    assert cli.main(["ui", "dashboard"]) == 0
    assert json.loads(capsys.readouterr().out)["table_url"] == feishu_table.table_url(ctx)
    # 机器人回复：沙箱里带着发消息的人；今天的「选中的款」另给 selected_url
    monkeypatch.setenv(table_links.CHANNEL_USER_ENV, ZHANG)
    assert cli.main(["table", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["url"] == status["link"] == _link("S01")
    assert status["url_for"] == {"kind": "candidate", "viewer": ZHANG, "seed_id": "S01", "day": "2026-11-05"}
    assert status["selected_url"] == feishu_table.table_url(ctx)
    # --viewer 优先于沙箱里的人
    assert cli.main(["table", "status", "--viewer", f"feishu:{LI}"]) == 0
    assert json.loads(capsys.readouterr().out)["url_for"]["seed_id"] == "S05"
