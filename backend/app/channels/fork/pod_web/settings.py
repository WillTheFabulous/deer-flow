"""插件配置：config.yaml ``plugins[].config``（改了要重启网关）。只放不涉密的数值，密钥照旧在 .env / secrets.env。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any


@dataclass(frozen=True)
class PodWebSettings:
    enabled: bool = True
    # 网页发起的 podctl 同时最多几个（单独计数，不占飞书那条路的名额）；每个 podctl 进程约 100–350MB
    podctl_concurrency: int = 2
    podctl_timeout_seconds: float = 30.0
    # 只读卡片（ui … / lookup）缓存几秒；任何写操作都会清空缓存
    cache_seconds: float = 15.0
    # 网关容器内存实占到上限的这个比例时，网页请求直接回 503（飞书优先）
    memory_reject_ratio: float = 0.85
    # 推送里的飞书图片在本机缓存的上限（MB）
    image_cache_mb: int = 300
    # 网页上传参考图 / 定制照片单张上限（MB），和飞书单聊一致
    upload_max_mb: int = 20
    # 一次最多传几张参考图，和飞书一次发多张的合并上限一致
    upload_max_files: int = 30
    # 推送流一页几条
    feed_page_size: int = 30

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> PodWebSettings:
        known = {f.name: f for f in fields(cls)}
        unknown = sorted(set(config) - set(known))
        if unknown:
            raise ValueError(f"pod-web 插件不认识的配置：{', '.join(unknown)}")
        values: dict[str, Any] = {}
        for name, value in config.items():
            default = getattr(cls, name)
            if isinstance(default, bool):
                if type(value) is not bool:
                    raise ValueError(f"pod-web 插件配置 {name} 要写 true / false")
            elif isinstance(default, int):
                if type(value) is not int or value <= 0:
                    raise ValueError(f"pod-web 插件配置 {name} 要写正整数")
            elif isinstance(default, float):
                if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
                    raise ValueError(f"pod-web 插件配置 {name} 要写正数")
                value = float(value)
            values[name] = value
        settings = cls(**values)
        if settings.memory_reject_ratio >= 1:
            raise ValueError("pod-web 插件配置 memory_reject_ratio 要小于 1")
        return settings
