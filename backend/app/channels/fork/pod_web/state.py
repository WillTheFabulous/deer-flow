"""插件在网关进程里的常驻资源（ExtensionService）：认人、网页专用的 podctl 通道、推送库连接池、飞书图片代理、文件签名。"""

from __future__ import annotations

from typing import Any

from app.channels.fork.pod_web.access import CardKeyGrants, FileSigner
from app.channels.fork.pod_web.cards import WebPodCards
from app.channels.fork.pod_web.feed import FeedStore
from app.channels.fork.pod_web.feishu_assets import FeishuAssets
from app.channels.fork.pod_web.guard import MemoryGate, WebPodBridge
from app.channels.fork.pod_web.identity import Viewer, ViewerResolver
from app.channels.fork.pod_web.podflow_env import podflow_home
from app.channels.fork.pod_web.settings import PodWebSettings


class PodWebState:
    def __init__(self, settings: PodWebSettings) -> None:
        self.settings = settings
        self.viewers = ViewerResolver()
        self.gate = MemoryGate(settings.memory_reject_ratio)
        self.bridge = WebPodBridge(
            concurrency=settings.podctl_concurrency,
            timeout=settings.podctl_timeout_seconds,
            cache_seconds=settings.cache_seconds,
            gate=self.gate,
        )
        self.feed = FeedStore()
        self.assets = FeishuAssets(cache_bytes=settings.image_cache_mb * 1024 * 1024)
        self.signer = FileSigner(lambda: [podflow_home()])
        self.grants = CardKeyGrants()

    def cards_for(self, viewer: Viewer) -> WebPodCards:
        return WebPodCards(bridge=self.bridge, signer=self.signer, viewer=viewer)

    async def start(self, deps: Any) -> None:
        return None

    async def stop(self) -> None:
        await self.feed.close()
        await self.assets.close()
