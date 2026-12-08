"""Fork：POD 网页端（2026-12，feature-plans/pod-web-console）。用上游全栈插件挂进 DeerFlow 网页，上游文件不用改。

- 页面：侧栏「POD 推送」「POD 工作台」「POD 快捷」三页（``/workspace/extensions/pod/<页>``），静态资源是
  ``fork/pod-web-ui`` 打好的包（``static/``），网关启动时快照，改了要重启网关。
- 接口：``/api/fork/pod/*``（routes.py），会话鉴权与 CSRF 由宿主强制；只给 POD 成员（绑着飞书的账号或管理员）。
- 推送：引擎发飞书消息时把卡片原样记进业务库 ``push_log``，网页按原样回放；工作台和快捷命令复用飞书工作台
  （pod_cards.PodCardsMixin）的卡片与按钮逻辑，只换收发那一层（cards.WebPodCards）。
- 在 config.yaml 的 ``plugins:`` 里登记（``use: app.channels.fork.pod_web:install``）；加载失败只记诊断、网关照常启动。
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from deerflow_extension_api import BrowserAssets, PluginContribution, extension

NAMESPACE = "pod"
BROWSER_MODULE = "pod.v1"
STATIC_DIR = Path(__file__).resolve().parent / "static"


@extension(api="0.2.4", name="pod-web")
def install(registry: Any, config: Mapping[str, Any]) -> None:
    from app.channels.fork.pod_web.routes import build_router
    from app.channels.fork.pod_web.settings import PodWebSettings
    from app.channels.fork.pod_web.state import PodWebState

    settings = PodWebSettings.from_config(config)
    state = PodWebState(settings)
    contribution = PluginContribution(
        namespace=NAMESPACE,
        title="POD 毛毯",
        description="飞书 POD 推送、工作台与快捷命令的网页版（只给绑定了飞书的 POD 成员）。",
        enabled=settings.enabled,
        frontend=BrowserAssets(BROWSER_MODULE, STATIC_DIR),
    )
    if registry.plugin(contribution) is not True:
        raise RuntimeError("这个 DeerFlow 不支持全栈插件，POD 网页端装不上")
    registry.routers((build_router(state),))
    registry.service(state)
