"""推送里的飞书图片 / 文件：网关用应用身份（tenant token）向飞书取回来转给网页。

- 卡片里的图是引擎传到飞书的（``im/v1/images``，消息图片），按 key 调 ``GET im/v1/images/:key``；文件消息（图案 JPG、
  规格图压缩包）按 file_key 调 ``GET im/v1/files/:key``。两个接口都只认这个应用自己传的，正好是推送里的这些。
- 图片是缩略图（几十到几百 KB），取过的存在数据目录 ``web-cache/images``，总量超过上限删最早用过的；文件（最大 30MB）
  不落盘，边取边转给浏览器。
- 谁能取哪个 key 由调用方先查（feed.asset_owner / 卡片放行名单），这里只管取。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from app.channels.fork.pod_web.podflow_env import feishu_credentials, podflow_home

FEISHU_BASE = "https://open.feishu.cn/open-apis"
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{4,200}$")
_TOKEN_EXPIRED_CODES = frozenset({99991661, 99991663, 99991668})
_IMAGE_MAX_BYTES = 10 * 1024 * 1024
_PRUNE_EVERY = 20
_SIGNATURES = (
    (b"\x89PNG", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"RIFF", "image/webp"),
)


class AssetError(RuntimeError):
    pass


def image_mime(head: bytes) -> str:
    for prefix, mime in _SIGNATURES:
        if head.startswith(prefix):
            return mime
    return "application/octet-stream"


def _prune(directory: Path, max_bytes: int) -> None:
    entries = []
    total = 0
    for entry in os.scandir(directory):
        if entry.is_file():
            stat = entry.stat()
            entries.append((stat.st_mtime, stat.st_size, entry.path))
            total += stat.st_size
    if total <= max_bytes:
        return
    for _mtime, size, path in sorted(entries):
        Path(path).unlink(missing_ok=True)
        total -= size
        if total <= max_bytes * 0.8:
            return


def _store(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.part")
    temp.write_bytes(data)
    temp.replace(path)


def _cached(path: Path) -> bytes | None:
    if not path.is_file():
        return None
    os.utime(path)
    return path.read_bytes()


class FeishuAssets:
    def __init__(self, *, cache_bytes: int, home: Callable[[], Path] = podflow_home, base_url: str = FEISHU_BASE) -> None:
        self._home = home
        self._base = base_url.rstrip("/")
        self._cache_bytes = cache_bytes
        self._client: httpx.AsyncClient | None = None
        self._token: str | None = None
        self._token_until = 0.0
        self._lock = asyncio.Lock()
        self._writes = 0

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
        return self._client

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def _tenant_token(self, *, refresh: bool = False) -> str:
        async with self._lock:
            if self._token and not refresh and time.monotonic() < self._token_until:
                return self._token
            try:
                app_id, secret = await asyncio.to_thread(feishu_credentials, self._home())
            except Exception as exc:  # noqa: BLE001 - 凭证读不出来：取不了图，原因给人看
                raise AssetError(str(exc)) from exc
            response = await self._http().post(f"{self._base}/auth/v3/tenant_access_token/internal", json={"app_id": app_id, "app_secret": secret})
            data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            token = data.get("tenant_access_token")
            if response.status_code != 200 or data.get("code") != 0 or not token:
                raise AssetError(f"飞书应用凭证换 token 失败（{data.get('code', response.status_code)}）")
            self._token = str(token)
            self._token_until = time.monotonic() + max(60, int(data.get("expire") or 7200) - 300)
            return self._token

    async def _get(self, path: str, *, stream: bool) -> httpx.Response:
        refreshed = False
        while True:
            token = await self._tenant_token(refresh=refreshed)
            request = self._http().build_request("GET", f"{self._base}{path}", headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"})
            response = await self._http().send(request, stream=stream)
            if response.status_code == 200 and not response.headers.get("content-type", "").startswith("application/json"):
                return response
            body = await response.aread()
            await response.aclose()
            try:
                code = int(json.loads(body).get("code"))
            except (ValueError, TypeError, AttributeError):
                code = response.status_code
            if code in _TOKEN_EXPIRED_CODES and not refreshed:
                refreshed = True
                continue
            raise AssetError(f"飞书没给这个资源（{code}）")

    async def image(self, key: str) -> tuple[bytes, str]:
        """(图片字节, MIME)：先看本机缓存，没有再向飞书取。"""
        if not KEY_RE.match(key):
            raise AssetError("无效的图片 key")
        path = self._home() / "web-cache" / "images" / key
        data = await asyncio.to_thread(_cached, path)
        if data is None:
            response = await self._get(f"/im/v1/images/{key}", stream=False)
            data = response.content
            if not data or len(data) > _IMAGE_MAX_BYTES:
                raise AssetError("图片为空或太大")
            await asyncio.to_thread(_store, path, data)
            self._writes += 1
            if self._writes % _PRUNE_EVERY == 0:
                await asyncio.to_thread(_prune, path.parent, self._cache_bytes)
        return data, image_mime(data[:16])

    async def file(self, key: str) -> httpx.Response:
        """文件消息里的文件，返回还没读的流式响应（调用方读完要 aclose）。"""
        if not KEY_RE.match(key):
            raise AssetError("无效的文件 key")
        return await self._get(f"/im/v1/files/{key}", stream=True)
