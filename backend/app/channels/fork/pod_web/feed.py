"""推送流：读业务库 push_log（引擎 notify._send 每发一条飞书消息写一行），只读，不起 podctl。

- 谁能看：推送群（audience = group）所有 POD 成员都能看；发给个人的（user）只有 receive_id 是自己 open_id 的人能看；
  发到别的会话的（chat）只给管理员。
- 生产库是 Postgres（psycopg 小连接池，最多 2 个连接，空闲 5 分钟就放掉）；没配 Postgres 时读数据目录下的 SQLite（测试用）。
- 卡片里的飞书图片 / 文件只放行出现在自己看得到的推送里的 key（asset_owner）。
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.channels.fork.pod_web.identity import Viewer
from app.channels.fork.pod_web.podflow_env import database_target, podflow_home

COLUMNS = ("push_id", "ts", "kind", "title", "audience", "msg_type", "content_json", "file_name", "file_size", "ok", "error")
SCOPES = ("all", "group", "mine")
MAX_LIMIT = 100
_POOL_MAX = 2


class FeedUnavailable(RuntimeError):
    pass


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def visibility(viewer: Viewer, scope: str) -> tuple[str, list[Any]]:
    group = "audience = 'group'"
    mine = "(audience = 'user' AND receive_id = ?)"
    if scope == "group":
        return group, []
    if scope == "mine":
        return (mine, [viewer.open_id]) if viewer.open_id else ("1 = 0", [])
    parts, params = [group], []
    if viewer.open_id:
        parts.append(mine)
        params.append(viewer.open_id)
    if viewer.is_admin:
        parts.append("audience = 'chat'")
    return f"({' OR '.join(parts)})", params


def _sqlite_fetch(path: str, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    if not Path(path).is_file():
        raise FeedUnavailable("pod-blanket 业务库还没建")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


class FeedStore:
    def __init__(self, home: Callable[[], Path] = podflow_home) -> None:
        self._home = home
        self._target: tuple[str, str] | None = None
        self._pool: Any = None
        self._lock = asyncio.Lock()

    async def _resolve(self) -> tuple[str, str]:
        if self._target is None:
            try:
                self._target = await asyncio.to_thread(database_target, self._home())
            except Exception as exc:  # noqa: BLE001 - 配置读不出来就是看不了推送，原因给人看
                raise FeedUnavailable(str(exc)) from exc
        return self._target

    async def _pg_pool(self, url: str) -> Any:
        async with self._lock:
            if self._pool is None:
                from psycopg.rows import dict_row
                from psycopg_pool import AsyncConnectionPool

                pool = AsyncConnectionPool(
                    url,
                    min_size=0,
                    max_size=_POOL_MAX,
                    max_idle=300,
                    timeout=10,
                    kwargs={"row_factory": dict_row, "autocommit": True},
                    open=False,
                )
                await pool.open(wait=False)
                self._pool = pool
        return self._pool

    async def fetch(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        kind, target = await self._resolve()
        try:
            if kind == "sqlite":
                return await asyncio.to_thread(_sqlite_fetch, target, sql, params)
            pool = await self._pg_pool(target)
            async with pool.connection() as conn:
                cursor = await conn.execute(sql.replace("?", "%s"), params)
                return list(await cursor.fetchall())
        except FeedUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - 表还没建（引擎没升级）、库连不上：都只是网页暂时看不了
            message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            if "push_log" in message and ("exist" in message or "no such table" in message):
                message = "推送记录还没开始（引擎升级后第一条推送起才有）"
            raise FeedUnavailable(message[:200]) from exc

    async def close(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            await pool.close()

    async def page(
        self,
        viewer: Viewer,
        *,
        scope: str = "all",
        before: int | None = None,
        after: int | None = None,
        kind: str | None = None,
        query: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        """按 push_id 从新到旧；给了 after 时取比它新的（轮询新推送），给了 before 时往前翻。"""
        where, params = visibility(viewer, scope)
        clauses = [where]
        if before is not None:
            clauses.append("push_id < ?")
            params.append(before)
        if after is not None:
            clauses.append("push_id > ?")
            params.append(after)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if query:
            pattern = f"%{_like(query)}%"
            clauses.append("(title LIKE ? ESCAPE '\\' OR content_json LIKE ? ESCAPE '\\')")
            params += [pattern, pattern]
        order = "ASC" if after is not None and before is None else "DESC"
        sql = f"SELECT {', '.join(COLUMNS)} FROM push_log WHERE {' AND '.join(clauses)} ORDER BY push_id {order} LIMIT ?"
        rows = await self.fetch(sql, (*params, max(1, min(limit, MAX_LIMIT))))
        return sorted(rows, key=lambda row: -int(row["push_id"]))

    async def kinds(self, viewer: Viewer, *, scope: str = "all") -> list[dict[str, Any]]:
        where, params = visibility(viewer, scope)
        sql = f"SELECT kind, COUNT(*) AS count FROM push_log WHERE {where} GROUP BY kind ORDER BY count DESC"
        return [{"kind": row["kind"], "count": int(row["count"])} for row in await self.fetch(sql, tuple(params))]

    async def asset_owner(self, viewer: Viewer, key: str) -> dict[str, Any] | None:
        """这个飞书 key（img_key / file_key）出现在哪条自己看得到的推送里；没有返回 None。"""
        where, params = visibility(viewer, "all")
        sql = f"SELECT push_id, msg_type, file_name, file_size FROM push_log WHERE {where} AND (' ' || asset_keys || ' ') LIKE ? ESCAPE '\\' ORDER BY push_id DESC LIMIT 1"
        rows = await self.fetch(sql, (*params, f"% {_like(key)} %"))
        return rows[0] if rows else None
