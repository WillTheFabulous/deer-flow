"""收图后的拆解排队（2026-11-30，batch.analyze_max_running）。

线上 11-29 20:31 一次收了 26 张图，网关给每张图起一个 `seed analyze --detach`，26 个进程同时跑把网关容器的 6G 吃满，
网关 worker 被 OOM 杀掉，飞书机器人和每分钟的巡检停了 6 个多小时。现在在跑的拆解类后台满了就排队，做完一个补一个。"""

from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

from conftest import make_png, reopen, set_config
from podflow import (
    analyze_queue,
    auto_retry,
    bg,
    cli,
    doctor,
    memguard,
    queue_view,
    shelf,
    tasks,
)
from podflow import db as dbmod
from podflow.stages import seed as seedmod
from podflow.stages.common import get_seed
from podflow.util import dumps, iso, loads, utcnow
from test_auto_retry import EXITED, GROUPS, _at, _batch, _family, _record, _task
from test_pattern_extract import run_error
from test_ui import run


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """拦下后台进程：记下启动参数和环境，pid 用本进程（视为存活）。"""
    calls: list[dict] = []

    def fake_popen(argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        return SimpleNamespace(pid=os.getpid())

    monkeypatch.setattr(bg.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(bg, "_current", None)
    # 在本进程里扮演后台任务时 cli.main 会打开「后台」连库重试，用例结束改回来
    monkeypatch.setattr(dbmod, "_background", False)
    return calls


def _seeds(ctx, tmp_path, n: int, *, start: int = 0) -> list[str]:
    ids = []
    for i in range(start, start + n):
        path = tmp_path / f"ref-{i}.png"
        path.write_bytes(make_png(300 + i, size=(988, 1282)))
        ids.append(seedmod.add_seed(ctx, path)["seed_id"])
    return ids


def _analyzing(spawned) -> list[str]:
    """拉起过的拆解后台，按拉起先后（argv = [python, podctl, seed, analyze, S…, …]）。"""
    return [c["argv"][4] for c in spawned if c["argv"][2:4] == ["seed", "analyze"]]


def _running_analyze(ctx) -> list[str]:
    return [
        r["task_id"]
        for r in ctx.db.q(
            "SELECT task_id FROM bg_tasks WHERE kind = 'analyze' AND status IN ('starting', 'running')"
            " ORDER BY started_at, task_id"
        )
    ]


def _done(ctx, task_id: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE bg_tasks SET status = 'done', result_json = '{}', finished_at = ?, updated_at = ? WHERE task_id = ?",
            (_at(0), _at(0), task_id),
        )


def _finish_child(capsys, monkeypatch: pytest.MonkeyPatch, task_id: str) -> None:
    """在本进程里扮演被拉起的后台跑完（命令本身换成桩），走 cli.main 的收尾。"""
    with monkeypatch.context() as m:
        m.setattr(cli, "_execute", lambda args: ({}, 0))
        m.setenv(bg.ENV_KEY, task_id)
        assert cli.main(["status"]) == 0
    capsys.readouterr()


def _run_child(capsys, monkeypatch: pytest.MonkeyPatch, call: dict) -> dict:
    """在本进程里扮演被拉起的后台进程：带上登记号真跑同样的命令。"""
    monkeypatch.setenv(bg.ENV_KEY, call["env"][bg.ENV_KEY])
    return run(capsys, *call["argv"][2:])


def _check(home) -> dict:
    return next(
        c
        for c in doctor.run(reopen(home))["checks"]
        if c["check"] == analyze_queue.CHECK
    )


def test_26_uploads_start_8_and_each_finish_starts_the_next(
    home, fake, tmp_path, capsys, spawned, monkeypatch
) -> None:
    ctx = reopen(home)
    ids = _seeds(ctx, tmp_path, 26)
    outs = [run(capsys, "seed", "analyze", s, "--detach", "--notify") for s in ids]
    # 前 8 个（缺省上限，11-30 中午起）和以前一样马上起（网关只看有没有报错，回的还是后台任务）
    assert analyze_queue.DEFAULT_MAX == 8
    assert all(o["detached"] and o["task_id"].startswith("BG") for o in outs[:8])
    assert _analyzing(spawned) == ids[:8]
    assert [o["queued"] for o in outs[8:]] == [True] * 18
    assert [o["position"] for o in outs[8:]] == list(range(1, 19))
    assert outs[8]["message"] == (
        f"{ids[8]} 排队拆解：同时最多拆 8 张（内存紧时更少），下一个就轮到它，轮到会自动开始，不用再发命令"
    )
    assert "前面还有 17 张" in outs[-1]["message"]
    assert analyze_queue.positions(ctx) == {s: n for n, s in enumerate(ids[8:], 1)}

    for _ in range(18):
        _finish_child(capsys, monkeypatch, _running_analyze(ctx)[0])
        assert analyze_queue.busy(bg.running(ctx)) == 8
    assert _analyzing(spawned) == ids
    assert analyze_queue.queued(ctx) == []
    # 排过队的命令和直接起的一样（去掉 --detach、留着 --notify），做完照样发通知
    assert [c["argv"][2:] for c in spawned] == [
        ["seed", "analyze", s, "--notify"] for s in ids
    ]
    assert (
        ctx.db.scalar(
            "SELECT COUNT(*) FROM bg_tasks WHERE kind = 'analyze' AND notify = 1"
        )
        == 26
    )
    waited = [
        loads(r["payload_json"])
        for r in ctx.db.q(
            "SELECT payload_json FROM events WHERE event = 'analyze_dequeued'"
        )
    ]
    assert len(waited) == 18 and all("task_id" in w for w in waited)


def test_finished_analysis_hands_its_slot_to_the_next(
    home, fake, tmp_path, capsys, spawned, monkeypatch
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second = _seeds(ctx, tmp_path, 2)
    run(capsys, "seed", "analyze", first, "--detach")
    assert (
        run(capsys, "seed", "analyze", second, "--detach", "--notify")["position"] == 1
    )
    # S01 的后台真拆一遍（含拆完的自动策划），收尾时把名额交给 S02
    _run_child(capsys, monkeypatch, spawned[0])
    assert get_seed(ctx, first)["latest_analysis_id"]
    assert _analyzing(spawned) == [first, second]
    assert (
        ctx.db.scalar(
            "SELECT notify FROM bg_tasks WHERE kind = 'analyze' AND subject = ?",
            (second,),
        )
        == 1
    )
    assert analyze_queue.queued(ctx) == []


def test_tick_restarts_the_queue_after_a_killed_analysis(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second = _seeds(ctx, tmp_path, 2)
    task = run(capsys, "seed", "analyze", first, "--detach")["task_id"]
    run(capsys, "seed", "analyze", second, "--detach")
    # 被 OOM 杀掉：进程没了、收尾没走到（线上 11-29 那 11 个），网关定时器下一分钟接上
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE bg_tasks SET pid = NULL, started_at = ? WHERE task_id = ?",
            (_at(5), task),
        )
    out = run(capsys, "tick", "--auto")
    assert len(out["analyze_queue"]) == 1
    assert _analyzing(spawned) == [first, second]
    assert (
        loads(
            ctx.db.scalar("SELECT result_json FROM bg_tasks WHERE task_id = ?", (task,))
        )["error"]
        == "exited"
    )
    # 队空了：之后的巡检什么也不拉
    assert "analyze_queue" not in run(capsys, "tick", "--auto")


def test_new_request_does_not_jump_the_queue(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second, third = _seeds(ctx, tmp_path, 3)
    task = run(capsys, "seed", "analyze", first, "--detach")["task_id"]
    run(capsys, "seed", "analyze", second, "--detach")
    # S01 做完了、还没轮到补拉（收尾没走到），这时又来一张：先拉排在前面的 S02，新来的排到它后面
    _done(ctx, task)
    out = run(capsys, "seed", "analyze", third, "--detach")
    assert out["queued"] and out["position"] == 1
    assert _analyzing(spawned) == [first, second]
    assert analyze_queue.positions(ctx) == {third: 1}


def test_queue_follows_arrival_not_seed_number(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second, third = _seeds(ctx, tmp_path, 3)
    run(capsys, "seed", "analyze", first, "--detach")
    # 编号大的先要拆（比如人先重拆它），同一秒里排进来也按先后，不按编号
    run(capsys, "seed", "analyze", third, "--detach")
    run(capsys, "seed", "analyze", second, "--detach")
    assert analyze_queue.positions(ctx) == {third: 1, second: 2}


def test_long_retry_waits_for_a_free_analysis_slot(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 2)
    ctx = reopen(home)
    failed, failed2, a, b = _seeds(ctx, tmp_path, 4)
    _task(ctx, "analyze", failed, EXITED, minutes=40)
    _task(ctx, "analyze", failed2, EXITED, minutes=30)
    task_a = run(capsys, "seed", "analyze", a, "--detach")["task_id"]
    run(capsys, "seed", "analyze", b, "--detach")
    # 到点该重拆，但拆解名额被收图占满：记下时间等空位
    assert auto_retry.kick(reopen(home), utcnow()) is None
    assert _analyzing(spawned) == [a, b]
    assert _record(ctx, failed)["next_at"] and _record(ctx, failed)["attempts"] == 0
    # 空出一个名额：只重拆先失败的那张，另一张接着等
    _done(ctx, task_a)
    out = auto_retry.kick(reopen(home), utcnow())
    assert [s["subject"] for s in out["started"]] == [failed]
    assert _analyzing(spawned) == [a, b, failed]
    assert _record(ctx, failed2)["attempts"] == 0
    # 名额又满了：新收的图排队
    later = _seeds(ctx, tmp_path, 1, start=4)[0]
    assert run(capsys, "seed", "analyze", later, "--detach")["queued"]


def test_queued_seed_is_left_to_the_queue(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, retried = _seeds(ctx, tmp_path, 2)
    _task(ctx, "analyze", retried, EXITED, minutes=30)
    task = run(capsys, "seed", "analyze", first, "--detach")["task_id"]
    # 拆失败的那张，人又发了一次：排上了；空出名额后由排队拉起，长重试不另起一个
    assert run(capsys, "seed", "analyze", retried, "--detach")["queued"]
    _done(ctx, task)
    assert auto_retry.kick(reopen(home), utcnow()) is None
    assert [t["seed_id"] for t in analyze_queue.kick(reopen(home))] == [retried]
    assert _analyzing(spawned) == [first, retried]


def test_same_seed_is_not_started_twice(home, fake, tmp_path, capsys, spawned) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second, third = _seeds(ctx, tmp_path, 3)
    task = run(capsys, "seed", "analyze", first, "--detach")["task_id"]
    err = run_error(capsys, "seed", "analyze", first, "--detach", "--notify")
    assert f"{first} 正在母版拆解（{task}）" in err["detail"]
    assert run(capsys, "seed", "analyze", second, "--detach")["position"] == 1
    assert run(capsys, "seed", "analyze", third, "--detach")["position"] == 2
    # 排着的又发一次：位置不变，命令换成新的，通知只加不减
    assert (
        run(capsys, "seed", "analyze", second, "--reanalyze", "--detach", "--notify")[
            "position"
        ]
        == 1
    )
    row = ctx.db.q1("SELECT * FROM analyze_queue WHERE seed_id = ?", (second,))
    assert (
        loads(row["argv_json"])
        == ["seed", "analyze", second, "--reanalyze", "--notify"]
        and row["notify"] == 1
    )
    run(capsys, "seed", "analyze", second, "--detach")
    assert (
        ctx.db.scalar("SELECT notify FROM analyze_queue WHERE seed_id = ?", (second,))
        == 1
    )
    assert _analyzing(spawned) == [first]
    assert (
        "没有 seed S99"
        in run_error(capsys, "seed", "analyze", "S99", "--detach")["detail"]
    )
    assert analyze_queue.positions(ctx) == {second: 1, third: 2}


def test_turn_comes_for_a_seed_already_running_or_gone(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second, third = _seeds(ctx, tmp_path, 3)
    task = run(capsys, "seed", "analyze", first, "--detach")["task_id"]
    run(capsys, "seed", "analyze", second, "--detach")
    run(capsys, "seed", "analyze", third, "--detach")
    # 排着的时候有人直接跑了 S02 的拆解（不带 --detach），还有一条参考图已经不在了
    manual = _task(ctx, "analyze", second, {}, status="running")
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO analyze_queue(seed_id, argv_json, notify, queued_at, updated_at) VALUES('S99', ?, 0, ?, ?)",
            (dumps(["seed", "analyze", "S99"]), _at(60), _at(60)),
        )
    # 名额满着也先把作废的清掉
    assert analyze_queue.kick(reopen(home)) == []
    assert analyze_queue.positions(ctx) == {third: 1}
    reasons = sorted(
        loads(r["payload_json"])["reason"]
        for r in ctx.db.q(
            "SELECT payload_json FROM events WHERE event = 'analyze_queue_dropped'"
        )
    )
    assert reasons == ["already_running", "seed_gone"]
    _done(ctx, task)
    _done(ctx, manual)
    assert [t["seed_id"] for t in analyze_queue.kick(reopen(home))] == [third]
    assert _analyzing(spawned) == [first, third]


def test_false_turns_the_queue_off_and_bad_values_fall_back(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", False)
    ctx = reopen(home)
    ids = _seeds(ctx, tmp_path, 8)
    assert all(run(capsys, "seed", "analyze", s, "--detach")["task_id"] for s in ids)
    assert _analyzing(spawned) == ids
    check = _check(home)
    assert check["level"] == "warn" and check["detail"].startswith("关着（false）")
    for bad in ("6", 0, -1, True, 2.5):
        set_config(home, "batch.analyze_max_running", bad)
        assert analyze_queue.max_running(reopen(home)) == analyze_queue.DEFAULT_MAX
        check = _check(home)
        assert check["level"] == "error" and "写错了" in check["detail"], bad
    set_config(home, "batch.analyze_max_running", 3)
    check = _check(home)
    assert check["ok"] and check["detail"] == (
        "同时最多 3 个拆解（含图案提取、画面描述、长重试拉起的，内存紧时更少）；在跑 8 个，"
        "读不到容器内存（不在容器里或没有上限），只按个数放行，没有排队的"
    )


def test_queued_seed_shows_as_in_progress_everywhere(
    home, fake, tmp_path, capsys, spawned
) -> None:
    set_config(home, "batch.analyze_max_running", 1)
    ctx = reopen(home)
    first, second, third = _seeds(ctx, tmp_path, 3)
    for s in (first, second, third):
        run(capsys, "seed", "analyze", s, "--detach")
    items = {t["seed_id"]: t for t in tasks.summaries(reopen(home))}
    assert items[first]["status"] == "analyzing"
    assert (
        items[second]["status"],
        items[second]["status_label"],
        items[second]["group"],
    ) == ("analyze_queued", "排队拆解", 1)
    assert items[second]["now"] == ["排队拆解：下一个就轮到它"]
    assert items[third]["now"] == ["排队拆解：前面还有 1 张，轮到会自动开始"]
    # 不当成要人处理的「待拆解」，也不能归档
    assert shelf.blockers(items[second], bg.running(ctx)) == ["排队拆解，做完再归档"]
    # 排队卡：传上来超过 90 分钟还没方向的，排着队的算拆解策划中，不算卡住
    long_ago = iso(utcnow() - dt.timedelta(hours=3))
    seeds = {
        s: queue_view.Seed(
            seed_id=s,
            uploaded_at=long_ago,
            day="2026-11-29",
            person="p",
            name=None,
            status="ingested",
            rights="unknown",
        )
        for s in (second, "S99")
    }
    queue_view._mark_analyzing(reopen(home), seeds, utcnow())
    assert seeds[second].analyzing and not seeds[second].stalled
    assert not seeds["S99"].analyzing
    # 排了一个多小时还没轮到：doctor 提醒看看在跑的拆解是不是卡住了
    check = _check(home)
    assert check["ok"] and f"排队 2 张：{second}、{third}" in check["detail"]
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE analyze_queue SET queued_at = ? WHERE seed_id = ?",
            (_at(75), second),
        )
    check = _check(home)
    assert check["level"] == "warn" and "超过 60 分钟没轮到" in check["detail"]


GIB = 1024**3


def _memory(
    monkeypatch,
    tmp_path,
    used_gib: float,
    *,
    limit_gib: float = 7.0,
    rss_mb: float = 100.0,
) -> None:
    """假的网关容器内存组（memguard）：上限 limit_gib、进程实占 used_gib；在跑的重活各占 rss_mb，还会涨到峰值。"""
    stat = tmp_path / "memory.stat"
    stat.write_text(
        f"total_cache {GIB}\ntotal_rss {int(used_gib * GIB)}\ntotal_swap 0\n"
        f"hierarchical_memory_limit {int(limit_gib * GIB)}\n",
        encoding="ascii",
    )
    monkeypatch.setattr(memguard, "CGROUP_V1", stat)
    monkeypatch.setattr(memguard, "rss_mb", lambda pid: None if pid is None else rss_mb)


def test_memory_holds_the_queue_and_lets_one_through_when_idle(
    home, fake, tmp_path, capsys, spawned, monkeypatch
) -> None:
    ctx = reopen(home)
    ids = _seeds(ctx, tmp_path, 7)
    # 实占 5.0G / 7G：再起一个拆解（峰值 0.44G）就过 70%；一个拆解都没在跑，按 85% 放 1 个
    _memory(monkeypatch, tmp_path, 5.0)
    outs = [run(capsys, "seed", "analyze", s, "--detach") for s in ids]
    assert outs[0]["task_id"].startswith("BG") and _analyzing(spawned) == ids[:1]
    assert [o["position"] for o in outs[1:]] == [1, 2, 3, 4, 5, 6]
    check = _check(home)
    assert check["ok"] and "在跑 1 个，内存实占 5.0G / 7.0G（71%）" in check["detail"]
    # 降到 3.0G：在跑的每个都还会涨 0.34G（100MB → 450MB），起到在跑 5 个停（再起要 3.0 + 0.44 + 5 × 0.34 > 4.9）
    _memory(monkeypatch, tmp_path, 3.0)
    started = [t["seed_id"] for t in analyze_queue.kick(reopen(home))]
    assert started == ids[1:5] and _analyzing(spawned) == ids[:5]
    assert analyze_queue.positions(ctx) == {ids[5]: 1, ids[6]: 2}
    # 关掉按内存放行：只按个数（8 个）
    set_config(home, "batch.memory_guard", False)
    assert [t["seed_id"] for t in analyze_queue.kick(reopen(home))] == ids[5:]
    assert analyze_queue.queued(ctx) == []


def test_long_retry_waits_for_memory(
    home, fake, tmp_path, capsys, spawned, monkeypatch
) -> None:
    ctx = reopen(home)
    failed, failed2 = _seeds(ctx, tmp_path, 2)
    _task(ctx, "analyze", failed, EXITED, minutes=50)
    _seed_id, family_id = _family(ctx, tmp_path, 2)
    _batch(ctx, family_id, "failed", {"failed_groups": GROUPS}, minutes=40)
    _task(ctx, "analyze", failed2, EXITED, minutes=30)
    # 实占 6.0G / 7G：一个拆解都没在跑也过了 85%，拆解和策划的重做都记下时间等着
    _memory(monkeypatch, tmp_path, 6.0)
    assert auto_retry.kick(reopen(home), utcnow()) is None and spawned == []
    assert all(_record(ctx, s)["next_at"] for s in (failed, failed2, family_id))
    # 4.3G：先失败的那张起了；它还会涨 0.34G，再起一个就过 70%（策划、另一张拆解都接着等）
    _memory(monkeypatch, tmp_path, 4.3)
    out = auto_retry.kick(reopen(home), utcnow())
    assert [s["subject"] for s in out["started"]] == [failed]
    # 4.0G：策划起了；再算上刚起的策划还会涨的，另一张拆解就过 70%，接着等
    _memory(monkeypatch, tmp_path, 4.0)
    out = auto_retry.kick(reopen(home), utcnow())
    assert [s["subject"] for s in out["started"]] == [family_id]
    # 降到 2.0G：剩下那张拆解也起了
    _memory(monkeypatch, tmp_path, 2.0)
    out = auto_retry.kick(reopen(home), utcnow())
    assert [s["subject"] for s in out["started"]] == [failed2]
    assert sorted(c["argv"][2:5] for c in spawned) == [
        ["plan", "--family", family_id],
        ["seed", "analyze", failed],
        ["seed", "analyze", failed2],
    ]
