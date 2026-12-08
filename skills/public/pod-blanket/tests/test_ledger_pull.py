"""拉 mooya 底账单独成后台（2026-11-11）：新动销靠它发现。以前只在候选表巡检（table poll，一次半小时）里顺带拉，它在跑时
不会再拉起，底账三四十分钟才拉一次。现在网关定时器每分钟看一眼，到了 temu.listed.pull_minutes、没有进程在拉就拉起
`temu listed pull --due`；租约保证候选表巡检、搬单和它同一时刻只有一个在拉。"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import reopen
from podflow import cli, lease, listed_table
from podflow.util import iso, utcnow
from test_pattern_links import _ledger
from test_temu import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import run

pytestmark = pytest.mark.usefixtures("spawned")

ARGV = ["temu", "listed", "pull", "--due"]


def _pulls(spawned) -> list[list[str]]:  # noqa: F811
    return [argv[2:] for argv in spawned if argv[2:] == ARGV]


def _age(ctx, minutes: float) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, listed_table.PULLED_META_KEY, iso(utcnow() - dt.timedelta(minutes=minutes)))


def test_kick_pull_spawns_only_when_due_and_not_running(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, _asset_id = _ledger(home, fake, seed_image)
    # 刚拉过：不拉
    assert listed_table.kick_pull(ctx) is None
    _age(ctx, 3)
    assert listed_table.kick_pull(ctx) and _pulls(spawned) == [ARGV]
    # 已经有一个在跑：不再拉起
    assert listed_table.kick_pull(ctx) is None and len(_pulls(spawned)) == 1


def test_pull_due_respects_the_interval_and_the_lease(home, fake, seed_image, capsys) -> None:
    ctx, _asset_id = _ledger(home, fake, seed_image)
    _age(ctx, 3)
    out = run(capsys, "temu", "listed", "pull", "--due")
    assert "pulled" in out and out["errors"] == []
    # 刚拉过：跳过
    assert run(capsys, "temu", "listed", "pull", "--due")["skipped"]
    # 别的进程正在拉：到点了也跳过，定时器也不拉起
    _age(ctx, 3)
    other = reopen(home)
    assert lease.take(other, listed_table.PULL_LEASE, listed_table.PULL_LEASE_SECONDS)
    assert listed_table.pull_now(ctx) is None and listed_table.kick_pull(ctx) is None
    lease.drop(other, listed_table.PULL_LEASE)
    assert "pulled" in listed_table.pull_now(ctx)
    # 拉完放掉租约
    assert not lease.active(ctx, listed_table.PULL_LEASE)


def test_auto_tick_kicks_the_pull_every_minute(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, _asset_id = _ledger(home, fake, seed_image)
    # 10 分钟巡检刚跑过（巡检段跳过）：拉底账照样每分钟看
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, "last_auto_tick_at", iso(utcnow()))
    assert "ledger_pull" not in cli._auto_tick(ctx)
    _age(ctx, 3)
    out = cli._auto_tick(ctx)
    assert out["skipped"] and out["ledger_pull"] and _pulls(spawned) == [ARGV]
