"""网页流量不挤飞书：网页发起的 podctl 单独限流、只读结果缓存几秒，网关容器内存紧时网页请求先停。

- 内存按网关容器自己的内存组算实占（cgroup v1：total_rss + total_swap；v2：anon + 换出），不含可回收的文件缓存，
  口径和网关看门狗、引擎的 memguard 一致。读数缓存 2 秒。
- ``ui …`` / ``lookup …`` 是只读的，同样的参数几秒内直接给缓存；别的命令（审核、策划、出图、标已下载……）都会改业务库，
  跑之前和跑完都清空缓存，下一张卡片一定是新的。
"""

from __future__ import annotations

import asyncio
import copy
import time
from pathlib import Path
from typing import Any

from app.channels.fork.pod_bridge import PodBridge, PodctlError

CGROUP_ROOT = Path("/sys/fs/cgroup")
_GATE_TTL_SECONDS = 2.0
_CACHE_LIMIT = 64
READ_COMMANDS = frozenset({"ui", "lookup"})
# ui 下面给文件路径的（原图）不缓存：路径背后的本机副本两小时后会被清掉
_UNCACHED_UI = frozenset({"originals"})
BUSY_MESSAGE = "服务器内存紧张，网页这边先停一下：过几分钟再试（飞书里照常能用）"


def _stat_values(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition(" ")
        if value.strip().isdigit():
            values[key] = int(value)
    return values


def read_cgroup_usage(root: Path = CGROUP_ROOT) -> tuple[int, int] | None:
    """(实占字节, 上限字节)；读不到或没设上限返回 None。"""
    v1 = root / "memory" / "memory.stat"
    if v1.is_file():
        stat = _stat_values(v1)
        limit = stat.get("hierarchical_memory_limit", 0)
        if not 0 < limit < 1 << 60:
            return None
        return stat.get("total_rss", 0) + stat.get("total_swap", 0), limit
    v2 = root / "memory.stat"
    limit_file = root / "memory.max"
    if v2.is_file() and limit_file.is_file():
        raw = limit_file.read_text(encoding="utf-8").strip()
        if not raw.isdigit():
            return None
        swap_file = root / "memory.swap.current"
        swap = int(swap_file.read_text(encoding="utf-8").strip() or 0) if swap_file.is_file() else 0
        return _stat_values(v2).get("anon", 0) + swap, int(raw)
    return None


class MemoryGate:
    def __init__(self, ratio: float, *, root: Path = CGROUP_ROOT) -> None:
        self.ratio = ratio
        self._root = root
        self._checked = 0.0
        self._busy = False

    def busy(self) -> bool:
        now = time.monotonic()
        if now - self._checked >= _GATE_TTL_SECONDS:
            try:
                usage = read_cgroup_usage(self._root)
            except (OSError, ValueError):
                usage = None
            self._busy = usage is not None and usage[0] >= usage[1] * self.ratio
            self._checked = now
        return self._busy

    async def abusy(self) -> bool:
        return await asyncio.to_thread(self.busy)


class WebPodBridge(PodBridge):
    """网页这条路专用的 podctl：同时最多 concurrency 个（飞书那条路另算），只读结果缓存 cache_seconds 秒。"""

    def __init__(self, *, concurrency: int, timeout: float, cache_seconds: float, gate: MemoryGate) -> None:
        super().__init__(timeout=timeout)
        self._slots = asyncio.Semaphore(concurrency)
        self._cache_seconds = cache_seconds
        self._cache: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}
        self._gate = gate

    @staticmethod
    def cacheable(args: tuple[str, ...]) -> bool:
        if not args or args[0] not in READ_COMMANDS:
            return False
        return not (args[0] == "ui" and len(args) > 1 and args[1] in _UNCACHED_UI)

    def clear(self) -> None:
        self._cache.clear()

    async def run(self, *args: str) -> dict[str, Any]:
        key = tuple(args)
        cacheable = self.cacheable(key)
        if cacheable:
            hit = self._cache.get(key)
            if hit is not None and time.monotonic() - hit[0] < self._cache_seconds:
                return copy.deepcopy(hit[1])
        else:
            self.clear()
        if await self._gate.abusy():
            raise PodctlError(BUSY_MESSAGE)
        async with self._slots:
            data = await super().run(*args)
        if cacheable:
            if len(self._cache) >= _CACHE_LIMIT:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (time.monotonic(), copy.deepcopy(data))
        else:
            self.clear()
        return data
