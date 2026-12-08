"""podctl 进程的 OOM 优先级（2026-11-30）。

podctl 的后台（拆解、策划、出图 worker、规格图……）和网关跑在同一个容器、同一个内存上限里。内存满时内核按「占用 + oom_score_adj」
挑进程杀：2026-11-29 20:36 杀掉的是网关 worker，uvicorn --reload 的监督进程不会重拉它，飞书机器人和每分钟的巡检一起停了 6 个多小时。
podctl 进程一启动就调高自己的 oom_score_adj（在 0–1000 之间调不需要特权），内存再满时内核先杀 podctl 后台（拆解 / 策划 /
二次大变化有后台长重试兜底），出图 worker 比其它后台低一档（中断会留下要人对账的「结果未知」出图），网关（0）留到最后。
"""

from __future__ import annotations

from pathlib import Path

OOM_SCORE_ADJ = Path("/proc/self/oom_score_adj")
DEFAULT_ADJ = 500
WORKER_ADJ = 300
# 出图的进程：podctl worker …（修改用的 worker 也是这条命令）
_WORKER_COMMANDS = frozenset({"worker"})


def score_for(argv: list[str]) -> int:
    return WORKER_ADJ if argv and argv[0] in _WORKER_COMMANDS else DEFAULT_ADJ


def apply(argv: list[str], path: Path = OOM_SCORE_ADJ) -> int | None:
    """把本进程的 oom_score_adj 调成 score_for(argv)；调好了返回这个值，不是 Linux、没有 /proc、写不进去返回 None（不挡命令）。"""
    target = score_for(argv)
    try:
        if path.read_text(encoding="ascii").strip() != str(target):
            path.write_text(f"{target}\n", encoding="ascii")
    except (OSError, ValueError):
        return None
    return target
