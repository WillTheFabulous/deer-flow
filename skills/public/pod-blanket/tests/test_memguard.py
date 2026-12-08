"""按容器内存实占放行（2026-11-30，batch.memory_guard）：拆解、长重试、对话框规格图起之前看网关容器的内存组，
实占（进程 RSS + 换出去的，不含文件缓存）加上这一个的峰值不超过上限 × 比例才起。11-29 一次 26 个拆解把 6G 吃满。"""

from __future__ import annotations

import pytest

from conftest import reopen, set_config
from podflow import doctor, memguard
from podflow.config import ConfigError

GIB = 1024**3


def _v1(
    tmp_path,
    used_gib: float,
    *,
    limit: int | None = 7 * GIB,
    swap_gib: float = 0.0,
    cache_gib: float = 2.0,
):
    path = tmp_path / "v1" / "memory.stat"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"total_cache {int(cache_gib * GIB)}",
        f"total_rss {int(used_gib * GIB)}",
        f"total_swap {int(swap_gib * GIB)}",
    ]
    if limit is not None:
        lines.append(f"hierarchical_memory_limit {limit}")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def _proc(tmp_path, rss_kb: dict[int, int]):
    root = tmp_path / "proc"
    for pid, kb in rss_kb.items():
        (root / str(pid)).mkdir(parents=True, exist_ok=True)
        (root / str(pid) / "status").write_text(
            f"Name:\tpython\nVmPeak:\t 999999 kB\nVmRSS:\t {kb} kB\n", encoding="ascii"
        )
    return root


def _check(home) -> dict:
    return next(
        c for c in doctor.run(reopen(home))["checks"] if c["check"] == memguard.CHECK
    )


def test_settings_defaults_switch_and_bad_values(home) -> None:
    assert memguard.settings(reopen(home)) == memguard.DEFAULTS
    set_config(home, "batch.memory_guard", False)
    assert memguard.settings(reopen(home))["enabled"] is False
    set_config(home, "batch.memory_guard", {"start_ratio": 0.6})
    assert memguard.settings(reopen(home)) == {**memguard.DEFAULTS, "start_ratio": 0.6}
    for bad in (
        {"start_ratio": 0},
        {"chat_ratio": 1.5},
        {"idle_ratio": "很多"},
        {"start_ratio": True},
        "开",
    ):
        set_config(home, "batch.memory_guard", bad)
        with pytest.raises(ConfigError):
            memguard.settings(reopen(home))
        # 拉起后台时写错了也不挡：按缺省比例
        assert memguard.settings_or_defaults(reopen(home)) == memguard.DEFAULTS


def test_usage_reads_rss_plus_swap_without_cache(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        memguard, "CGROUP_V1", _v1(tmp_path, 2.5, swap_gib=0.5, cache_gib=3.0)
    )
    assert memguard.usage() == {"used": 3 * GIB, "limit": 7 * GIB}
    assert memguard.describe() == "内存实占 3.0G / 7.0G（43%）"
    # 没设上限（接近 2^63）、读不到：都当读不到
    monkeypatch.setattr(
        memguard, "CGROUP_V1", _v1(tmp_path, 2.5, limit=9223372036854771712)
    )
    assert memguard.usage() is None
    monkeypatch.setattr(memguard, "CGROUP_V1", tmp_path / "missing" / "memory.stat")
    assert memguard.usage() is None
    assert memguard.describe() == "读不到容器内存（不在容器里或没有上限），只按个数放行"


def test_usage_falls_back_to_cgroup_v2(tmp_path, monkeypatch) -> None:
    root = tmp_path / "v2"
    root.mkdir()
    (root / "memory.stat").write_text(
        f"anon {2 * GIB}\nfile {3 * GIB}\n", encoding="ascii"
    )
    (root / "memory.swap.current").write_text(f"{GIB // 2}\n", encoding="ascii")
    (root / "memory.max").write_text("max\n", encoding="ascii")
    monkeypatch.setattr(memguard, "CGROUP_V1", tmp_path / "missing" / "memory.stat")
    monkeypatch.setattr(memguard, "CGROUP_V2_DIR", root)
    assert memguard.usage() is None
    (root / "memory.max").write_text(f"{6 * GIB}\n", encoding="ascii")
    assert memguard.usage() == {"used": 2 * GIB + GIB // 2, "limit": 6 * GIB}


def test_rss_and_ramp_of_running_heavy_tasks(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        memguard, "PROC", _proc(tmp_path, {101: 102400, 102: 512000, 103: 204800})
    )
    assert (
        memguard.rss_mb(101) == 100.0
        and memguard.rss_mb(999) is None
        and memguard.rss_mb(None) is None
    )
    running = [
        {"kind": "analyze", "pid": 101},  # 刚起，还差 350MB
        {"kind": "analyze", "pid": 102},  # 500MB，已过峰值
        {"kind": "plan", "pid": 103},  # 不在这次算的几类里
        {"kind": "extract", "pid": 999},  # 读不到：当已到峰值（实占里有了）
        {"kind": "worker", "pid": 101},
    ]
    assert memguard.ramp_mb(running, ("analyze", "extract"), 450) == 350.0
    assert memguard.ramp_mb(running, ("analyze", "plan"), 450) == 350.0 + 250.0


def test_room_by_ratio_switch_and_unreadable(home, tmp_path, monkeypatch) -> None:
    ctx = reopen(home)
    # 读不到容器内存：放行（只按个数）
    assert memguard.room(ctx, 10_000)
    monkeypatch.setattr(memguard, "CGROUP_V1", _v1(tmp_path, 4.0))
    # 7G：70% = 4.9G，80% = 5.6G，85% = 5.95G
    assert memguard.room(ctx, 0.85 * 1024)
    assert not memguard.room(ctx, 0.95 * 1024)
    assert memguard.room(ctx, 1.5 * 1024, "chat_ratio") and not memguard.room(
        ctx, 1.7 * 1024, "chat_ratio"
    )
    assert memguard.room(ctx, 1.9 * 1024, "idle_ratio") and not memguard.room(
        ctx, 2.0 * 1024, "idle_ratio"
    )
    set_config(home, "batch.memory_guard", {"start_ratio": 0.9})
    assert memguard.room(reopen(home), 2.0 * 1024)
    set_config(home, "batch.memory_guard", False)
    assert memguard.room(reopen(home), 100 * 1024)


def test_doctor_line(home, tmp_path, monkeypatch) -> None:
    check = _check(home)
    assert check["ok"] and check["detail"] == (
        "开着：拆解 / 长重试实占加预估不超过上限 70% 才起，对话框规格图 80%，一个拆解都没在跑时 85% 也放 1 个；"
        "读不到容器内存（不在容器里或没有上限），只按个数放行"
    )
    monkeypatch.setattr(memguard, "CGROUP_V1", _v1(tmp_path, 2.1))
    assert _check(home)["detail"].endswith("内存实占 2.1G / 7.0G（30%）")
    # 实占已过 70%：新的拆解会先排着
    monkeypatch.setattr(memguard, "CGROUP_V1", _v1(tmp_path, 5.6))
    check = _check(home)
    assert check["level"] == "warn" and check["detail"].endswith(
        "内存实占 5.6G / 7.0G（80%），新的拆解先排着"
    )
    set_config(home, "batch.memory_guard", False)
    check = _check(home)
    assert check["level"] == "warn" and check["detail"].startswith("关着（false）")
    set_config(home, "batch.memory_guard", {"chat_ratio": 2})
    check = _check(home)
    assert check["level"] == "error" and "chat_ratio 要在 0–1 之间" in check["detail"]
