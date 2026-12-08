"""网页登录人 → 飞书 open_id：查主库 channel_connections 里这个账号的飞书绑定（和飞书渠道认人用的是同一张表）。

POD 成员 = 绑着飞书的账号，或管理员。网页里的 ``--by`` / ``--viewer`` / ``--deliver`` / 上传人都用这个 open_id，
所以选中人、上传人、仪表盘归属和在飞书里点的一样。结果在进程里缓存一分钟：解绑 / 换绑最晚一分钟后生效。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

PROVIDER = "feishu"
OPEN_ID_RE = re.compile(r"^ou_[A-Za-z0-9_-]{4,64}$")
CACHE_TTL_SECONDS = 60.0
_CACHE_LIMIT = 512


@dataclass(frozen=True)
class Viewer:
    """一次网页请求的人：主库账号、是不是管理员、绑着的飞书 open_id（没绑是 None）。"""

    user_id: str
    is_admin: bool
    open_id: str | None

    @property
    def member(self) -> bool:
        return self.is_admin or self.open_id is not None

    @property
    def by(self) -> str | None:
        """交给引擎的操作人（和飞书卡片回调一样写 feishu:<open_id>）。"""
        return f"feishu:{self.open_id}" if self.open_id else None


def pick_open_id(connections: list[dict]) -> str | None:
    """绑定记录按更新时间从新到旧，取第一条有效的飞书绑定。"""
    for row in connections:
        open_id = row.get("external_account_id")
        if row.get("provider") == PROVIDER and row.get("status") == "connected" and isinstance(open_id, str) and OPEN_ID_RE.match(open_id):
            return open_id
    return None


class ViewerResolver:
    def __init__(self, *, ttl: float = CACHE_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._cache: dict[str, tuple[float, str | None]] = {}

    async def open_id(self, user_id: str) -> str | None:
        now = time.monotonic()
        hit = self._cache.get(user_id)
        if hit is not None and now - hit[0] < self._ttl:
            return hit[1]
        open_id = pick_open_id(await self._connections(user_id))
        if len(self._cache) >= _CACHE_LIMIT:
            self._cache.clear()
        self._cache[user_id] = (now, open_id)
        return open_id

    async def viewer(self, user_id: str, *, is_admin: bool) -> Viewer:
        return Viewer(user_id=user_id, is_admin=is_admin, open_id=await self.open_id(user_id))

    async def _connections(self, user_id: str) -> list[dict]:
        from deerflow.persistence.channel_connections.sql import ChannelConnectionRepository
        from deerflow.persistence.engine import get_session_factory

        factory = get_session_factory()
        if factory is None:
            return []
        return await ChannelConnectionRepository(factory).list_connections(user_id)
