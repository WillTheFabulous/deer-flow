"""Fork：网页对话里也认得「我」是谁（2026-12-07，feature-plans/pod-web-console）。

上游只给 IM 渠道发起的运行带 ``channel_user_id``（沙箱命令里的 DEERFLOW_CHANNEL_USER_ID），网页对话里 pod-blanket
人设的 ``--to-me``（规格图、查款、销量、排队发给本人）因此认不出人。浏览器会话（cookie 登录）发起的运行，登录人绑着
飞书时由服务端把他的飞书 open_id 写进运行上下文；客户端自己带的这个字段照旧被上游清掉，渠道（内部调用）和 PAT 发起的
运行原样不动。上游挂接点：app/gateway/services.py::start_run 里 inject_authenticated_user_context 之后一行。
"""

from __future__ import annotations

import logging
from typing import Any

from app.channels.fork.pod_web.identity import ViewerResolver
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION

logger = logging.getLogger(__name__)

CHANNEL_USER_ID_KEY = "channel_user_id"
_resolver = ViewerResolver()


async def inject_web_channel_identity(config: dict[str, Any], request: Any, *, resolver: ViewerResolver | None = None) -> None:
    runtime_context = config.get("context")
    if not isinstance(runtime_context, dict) or runtime_context.get(CHANNEL_USER_ID_KEY):
        return
    state = getattr(request, "state", None)
    if getattr(state, "auth_source", None) != AUTH_SOURCE_SESSION:
        return
    user_id = getattr(getattr(state, "user", None), "id", None)
    if user_id is None:
        return
    try:
        open_id = await (resolver or _resolver).open_id(str(user_id))
    except Exception:  # noqa: BLE001 - 查不到绑定就当网页对话不认人，不能挡住对话
        logger.warning("[WebIdentity] feishu binding lookup failed for %s", user_id, exc_info=True)
        return
    if open_id:
        runtime_context[CHANNEL_USER_ID_KEY] = open_id
