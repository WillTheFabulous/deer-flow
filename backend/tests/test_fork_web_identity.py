"""Fork：网页对话按登录人的飞书绑定写 channel_user_id（app/channels/fork/web_identity.py + services.start_run 里的挂接点）。

浏览器会话发起的运行：登录人绑着飞书就写他的 open_id（pod-blanket 人设的 --to-me 在网页对话里也认得人）；
渠道（内部）、PAT、免登录模式发起的运行，以及已经带了 channel_user_id 的，一律不动；查不到绑定不能挡住对话。
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest

from app.channels.fork.pod_web.identity import ViewerResolver
from app.channels.fork.web_identity import inject_web_channel_identity
from app.gateway import services


class FakeResolver(ViewerResolver):
    def __init__(self, mapping: dict[str, str], *, fail: bool = False) -> None:
        super().__init__()
        self.mapping = mapping
        self.fail = fail

    async def _connections(self, user_id: str) -> list[dict]:
        if self.fail:
            raise RuntimeError("database is down")
        open_id = self.mapping.get(user_id)
        return [{"provider": "feishu", "status": "connected", "external_account_id": open_id}] if open_id else []


def _request(auth_source: str, user_id: str | None = "u1") -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(auth_source=auth_source, user=SimpleNamespace(id=user_id) if user_id else None))


def _inject(config: dict, request: SimpleNamespace, resolver: ViewerResolver) -> dict:
    asyncio.run(inject_web_channel_identity(config, request, resolver=resolver))
    return config


def test_browser_session_runs_get_the_bound_open_id() -> None:
    config = _inject({"context": {"user_id": "u1"}}, _request("session"), FakeResolver({"u1": "ou_webuser"}))
    assert config["context"]["channel_user_id"] == "ou_webuser"


@pytest.mark.parametrize("source", ["internal", "pat", "auth_disabled"])
def test_other_callers_are_left_alone(source: str) -> None:
    config = _inject({"context": {}}, _request(source), FakeResolver({"u1": "ou_webuser"}))
    assert "channel_user_id" not in config["context"]


def test_an_existing_channel_identity_wins() -> None:
    config = _inject({"context": {"channel_user_id": "ou_feishuuser"}}, _request("session"), FakeResolver({"u1": "ou_webuser"}))
    assert config["context"]["channel_user_id"] == "ou_feishuuser"


def test_unbound_users_anonymous_requests_and_lookup_failures_add_nothing() -> None:
    assert "channel_user_id" not in _inject({"context": {}}, _request("session", "u2"), FakeResolver({"u1": "ou_webuser"}))["context"]
    assert "channel_user_id" not in _inject({"context": {}}, _request("session", None), FakeResolver({"u1": "ou_webuser"}))["context"]
    assert "channel_user_id" not in _inject({"context": {}}, _request("session"), FakeResolver({}, fail=True))["context"]
    assert _inject({}, _request("session"), FakeResolver({"u1": "ou_webuser"})) == {}


def test_start_run_calls_the_hook_after_the_upstream_context_injection() -> None:
    source = inspect.getsource(services.start_run)
    upstream = source.index("inject_authenticated_user_context(")
    fork = source.index("await inject_web_channel_identity(config, request)")
    assert upstream < fork
