"""网页能打开哪些图片和文件：

- 本机文件（工作台卡片的缩略图、「发原图」的原图）：卡片里写 ``web:<令牌>``，令牌是 HMAC 签过的
  （文件真实路径, 过期时间, 账号），只放行 pod-blanket 数据目录下的图片和压缩包。签名密钥每次网关启动随机生成，
  重启后旧页面里的图要刷新一下。
- 卡片里的飞书图片（查款卡这类引擎直接给的飞书卡片，图已经传到了飞书）：发给谁的卡片里出现过的 img_key，
  这个人 6 小时内可以取。推送里的图另按 push_log 判断（feed.asset_owner）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

WEB_KEY_PREFIX = "web:"
ALLOWED_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".zip"})
TOKEN_TTL_SECONDS = 2 * 3600
CARD_KEY_TTL_SECONDS = 6 * 3600
_CARD_KEYS_PER_USER = 2000


class AccessDenied(RuntimeError):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class FileSigner:
    def __init__(self, roots: Callable[[], list[Path]], *, ttl: int = TOKEN_TTL_SECONDS) -> None:
        self._roots = roots
        self._ttl = ttl
        self._key = secrets.token_bytes(32)

    def _allowed(self, path: Path) -> Path | None:
        try:
            real = path.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if real.suffix.lower() not in ALLOWED_SUFFIXES or not real.is_file():
            return None
        for root in self._roots():
            try:
                if real.is_relative_to(root.resolve()):
                    return real
            except OSError:
                continue
        return None

    def _mac(self, body: str) -> str:
        return _b64(hmac.new(self._key, body.encode("ascii"), hashlib.sha256).digest()[:18])

    def sign(self, path: str | Path, user_id: str, *, name: str | None = None) -> str | None:
        """name 是下载时给的文件名（如「IMG00325_羊驼河马小熊猫.png」），不给就用文件本身的名字。"""
        real = self._allowed(Path(path))
        if real is None:
            return None
        payload = [str(real), int(time.time()) + self._ttl, user_id, name or real.name]
        body = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        return f"{body}.{self._mac(body)}"

    def verify(self, token: str, user_id: str) -> tuple[Path, str]:
        """(文件真实路径, 下载名)。"""
        body, _, mac = token.partition(".")
        if not body or not mac or not hmac.compare_digest(mac, self._mac(body)):
            raise AccessDenied("链接无效（网关重启过的话刷新一下页面）")
        try:
            path, expires, owner, name = json.loads(_unb64(body))
        except (ValueError, TypeError):
            raise AccessDenied("链接无效") from None
        if owner != user_id:
            raise AccessDenied("这个链接是别人的")
        if int(expires) < time.time():
            raise AccessDenied("链接过期了：刷新一下页面")
        real = self._allowed(Path(path))
        if real is None:
            raise AccessDenied("文件已经不在了：刷新一下页面")
        return real, str(name)


def card_image_keys(card: Any) -> list[str]:
    """卡片里所有飞书图片 key（不含网页自己的 web: 令牌）。"""
    keys: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "img_key" and isinstance(value, str) and value and not value.startswith(WEB_KEY_PREFIX):
                    keys.append(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(card)
    return list(dict.fromkeys(keys))


class CardKeyGrants:
    """发给某人的卡片里出现过的飞书图片 key：这个人 CARD_KEY_TTL_SECONDS 内可以取。"""

    def __init__(self, *, ttl: int = CARD_KEY_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._grants: dict[str, dict[str, float]] = {}

    def grant(self, user_id: str, card: Any) -> None:
        keys = card_image_keys(card)
        if not keys:
            return
        now = time.time()
        bucket = self._grants.setdefault(user_id, {})
        for key in keys:
            bucket[key] = now + self._ttl
        if len(bucket) > _CARD_KEYS_PER_USER:
            for key, _ in sorted(bucket.items(), key=lambda item: item[1])[: len(bucket) - _CARD_KEYS_PER_USER]:
                bucket.pop(key, None)

    def allowed(self, user_id: str, key: str) -> bool:
        expires = self._grants.get(user_id, {}).get(key)
        return expires is not None and expires >= time.time()
