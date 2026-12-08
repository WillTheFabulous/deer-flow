"""podctl 进程的 OOM 优先级（2026-11-30）：内存满时内核先杀 podctl 后台，出图 worker 低一档，网关（0）留到最后。

线上 11-29 20:36 网关容器 6G 满了，内核杀掉的是网关 worker；uvicorn --reload 的监督进程不重拉它，飞书和巡检停了 6 个多小时。"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

import pytest

from podflow import oom

PODCTL = Path(__file__).resolve().parents[1] / "scripts" / "podctl.py"


def test_score_by_command() -> None:
    assert oom.score_for(["seed", "analyze", "S01"]) == oom.DEFAULT_ADJ == 500
    assert oom.score_for(["tick", "--auto"]) == 500
    assert oom.score_for(["worker", "--source", "fix"]) == oom.WORKER_ADJ == 300
    assert oom.score_for([]) == 500
    assert oom.DEFAULT_ADJ > oom.WORKER_ADJ > 0


def test_apply_writes_the_score_and_never_blocks(tmp_path) -> None:
    path = tmp_path / "oom_score_adj"
    path.write_text("0\n", encoding="ascii")
    assert oom.apply(["tick", "--auto"], path) == 500
    assert path.read_text(encoding="ascii") == "500\n"
    assert oom.apply(["worker", "--source", "directions"], path) == 300
    assert path.read_text(encoding="ascii") == "300\n"
    # 不是 Linux、没有 /proc、写不进去：照常跑命令
    assert oom.apply(["seed", "add"], tmp_path / "missing" / "oom_score_adj") is None


@pytest.mark.parametrize("argv", [["--help"], ["worker", "--help"]])
def test_podctl_entry_sets_its_own_score_first(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """按脚本方式跑 podctl.py（--help 只打印用法就退出）：开跑命令前先按命令调好自己的 oom_score_adj。"""
    calls: list[list[str]] = []
    monkeypatch.setattr(
        oom, "apply", lambda args, path=oom.OOM_SCORE_ADJ: calls.append(list(args))
    )
    monkeypatch.setattr(sys, "argv", [str(PODCTL), *argv])
    monkeypatch.setattr(sys, "path", list(sys.path))
    with pytest.raises(SystemExit) as done:
        runpy.run_path(str(PODCTL), run_name="__main__")
    assert done.value.code == 0
    assert calls == [argv]
    assert "usage: podctl" in capsys.readouterr().out
