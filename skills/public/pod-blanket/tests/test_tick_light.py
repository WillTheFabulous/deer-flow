"""10 分钟巡检不再当场判断「表格要不要同步」（2026-11-11）：那几项判断（has_sync_work）要十几到三十几秒，网关等一次巡检
只给 30 秒，超时后面的拉起全轮不到。巡检只在没有同步在跑时拉起 `table sync --if-needed`，由后台自己判断，没活就退出。"""

from __future__ import annotations

import pytest

from conftest import reopen
from podflow import candidates, cli, feishu_table, lease
from test_feishu_table import _setup
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")

ARGV = ["table", "sync", "--if-needed"]


def _boom(*_args, **_kwargs):
    raise AssertionError("巡检里不该当场判断表格要不要同步")


def _idle(ctx) -> None:
    """把建库时拉起的后台都记成跑完了（假 Popen 的 pid 是测试进程自己，一直算活着）。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE bg_tasks SET status = 'done' WHERE status IN ('starting', 'running')")


def test_tick_spawns_the_background_check_without_judging(home, fake, seed_image, spawned, monkeypatch) -> None:  # noqa: F811
    ctx = _setup(home, seed_image)
    _idle(ctx)
    monkeypatch.setattr(feishu_table, "has_sync_work", _boom)
    monkeypatch.setattr(feishu_table, "_has_work", _boom)
    spawned.clear()
    out = cli._auto_tick(ctx)
    assert out["table_sync"] and [argv[2:] for argv in spawned].count(ARGV) == 1


def test_kick_check_waits_for_a_running_sync_or_the_lease(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx = _setup(home, seed_image)
    _idle(ctx)
    spawned.clear()
    assert feishu_table.kick_check(ctx)
    # 已经有同步在跑：不再拉起
    assert feishu_table.kick_check(ctx) is None
    _idle(ctx)
    # 别的进程正在同步（持租约）：也不拉起
    other = reopen(home)
    assert lease.take(other, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
    assert feishu_table.kick_check(ctx) is None
    lease.drop(other, feishu_table.LEASE_KEY)
    assert feishu_table.kick_check(ctx)
    assert [argv[2:] for argv in spawned] == [ARGV, ARGV]


def test_if_needed_sync_skips_without_work(home, fake, seed_image, capsys, monkeypatch) -> None:
    _setup(home, seed_image)
    calls: list[str] = []
    monkeypatch.setattr(feishu_table, "sync", lambda ctx, retry=False: calls.append("selected") or {"added": 0})
    monkeypatch.setattr(candidates, "sync", lambda ctx, retry=False: calls.append("candidates") or {})
    monkeypatch.setattr(feishu_table, "has_sync_work", lambda ctx: False)
    assert run(capsys, "table", "sync", "--if-needed") == {"skipped": "没有要同步的"}
    assert calls == []
    monkeypatch.setattr(feishu_table, "has_sync_work", lambda ctx: True)
    out = run(capsys, "table", "sync", "--if-needed")
    assert out["added"] == 0 and calls == ["selected", "candidates"]
    # 不带 --if-needed 照旧直接同步、不判断
    monkeypatch.setattr(feishu_table, "has_sync_work", _boom)
    run(capsys, "table", "sync")
    assert calls == ["selected", "candidates", "selected", "candidates"]
