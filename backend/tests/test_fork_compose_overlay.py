"""Fork：dev 栈叠加文件 docker/docker-compose.cursor-agent.yaml 的不变式。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

OVERLAY = Path(__file__).resolve().parents[2] / "docker" / "docker-compose.cursor-agent.yaml"


class _ComposeLoader(yaml.SafeLoader):
    pass


def _construct_untagged(loader: yaml.SafeLoader, _suffix: str, node: yaml.Node) -> Any:
    # Compose 的 `!override` / `!reset` 只决定合并方式，这里按普通节点读出
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


_ComposeLoader.add_multi_constructor("!", _construct_untagged)


def _gateway() -> dict[str, Any]:
    compose = yaml.load(OVERLAY.read_text(encoding="utf-8"), Loader=_ComposeLoader)
    return compose["services"]["gateway"]


def test_gateway_runs_under_init() -> None:
    # podctl 后台任务（start_new_session）的父进程退出后过继给 1 号进程；没有 init 时 1 号是 uv，僵尸只增不减
    assert _gateway()["init"] is True
