"""以应用身份（tenant_access_token）调飞书开放平台：通知卡片和选款表共用。

凭证 FEISHU_APP_ID / FEISHU_APP_SECRET 放在 secrets.env。一个 Client 进入时取 token，用 with 包住一次完整的操作；token 只有
2 小时有效期，表格同步这类长任务会跑过它：剩不到 TOKEN_MARGIN 秒就先重取，接口回令牌失效（TOKEN_INVALID）时重取一次再调
（2026-11-21 线上：同步跑到一个多小时，建文件夹、上传图片报 99991663）。

应用机器人自己也有一个 ou_ 开头的 open_id（2026-11-10 查实：仪表盘里的「飞书用户 …dcdc」就是它）：程序以应用身份写的格子，
最后修改人、记录变更事件的操作人都是它。判断「人改的」要排除它，见 bot_open_id / Client.program_ids。
"""

from __future__ import annotations

import time
from typing import Any

from . import http
from .context import Ctx
from .util import dumps, loads, now_iso

FEISHU_BASE = "https://open.feishu.cn/open-apis"
# 令牌无效 / 过期的业务码
TOKEN_INVALID = frozenset({99991661, 99991663, 99991668})
# token 剩不到这么多秒就先重取（飞书在剩不到 30 分钟时才发新 token，旧的到期前照样能用）
TOKEN_MARGIN = 300
# 没回 expire 时按飞书写明的 2 小时算
TOKEN_TTL = 7200
_clock = time.monotonic
# podflow.yaml 里可手填机器人的 open_id（优先于问飞书）
BOT_SETTING = "feishu.bot_open_id"
# 问到的记在业务库 meta：{app_id, open_id, at}
BOT_META_KEY = "feishu.bot"
# 这个进程里问过的：app_id → open_id（问不到记空串，这个进程里不再问）
_BOTS: dict[str, str] = {}


class FeishuError(RuntimeError):
    def __init__(self, message: str, *, code: Any = None, msg: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.msg = msg


def _resendable(files: dict[str, Any] | None) -> bool:
    """上传的内容是字节串时才能原样重发（读过的文件流再发就是空的）。"""
    return all(
        isinstance(item[1] if isinstance(item, tuple) else item, (bytes, str))
        for item in (files or {}).values()
    )


class Client:
    def __init__(self, ctx: Ctx, *, timeout: float = 30) -> None:
        self._ctx = ctx
        self._timeout = timeout
        self._http: Any = None
        self._token = ""
        self._expires_at = 0.0

    def __enter__(self) -> Client:
        if not self._ctx.secrets.get("FEISHU_APP_ID") or not self._ctx.secrets.get(
            "FEISHU_APP_SECRET"
        ):
            raise FeishuError("secrets.env 缺少 FEISHU_APP_ID / FEISHU_APP_SECRET")
        self._http = http.make_client(self._timeout)
        try:
            self._refresh()
        except BaseException:
            self._http.close()
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        self._http.close()

    def _refresh(self) -> None:
        """取 token，到期时刻按本地单调时钟记（expire 是剩余秒数）。"""
        token = self._http.post(
            f"{FEISHU_BASE}/auth/v3/tenant_access_token/internal",
            json={
                "app_id": self._ctx.secrets.get("FEISHU_APP_ID"),
                "app_secret": self._ctx.secrets.get("FEISHU_APP_SECRET"),
            },
        ).json()
        if token.get("code") != 0:
            raise FeishuError(
                f"获取 tenant_access_token 失败：{token.get('msg')}",
                code=token.get("code"),
                msg=str(token.get("msg") or ""),
            )
        self._token = token["tenant_access_token"]
        self._expires_at = _clock() + float(token.get("expire") or TOKEN_TTL)

    def call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """调一个接口，返回 data；业务码不是 0 时抛 FeishuError（带 code 与 msg）。"""
        return (
            self._body(
                method, path, params=params, json=json, data=data, files=files
            ).get("data")
            or {}
        )

    def _body(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if _clock() >= self._expires_at - TOKEN_MARGIN:
            self._refresh()
        body = self._send(
            method, path, params=params, json=json, data=data, files=files
        )
        if body.get("code") in TOKEN_INVALID and _resendable(files):
            self._refresh()
            body = self._send(
                method, path, params=params, json=json, data=data, files=files
            )
        if body.get("code") != 0:
            raise FeishuError(
                f"{method} {path} 失败：{body.get('code')} {body.get('msg')}",
                code=body.get("code"),
                msg=str(body.get("msg") or ""),
            )
        return body

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None,
        json: Any,
        data: dict[str, Any] | None,
        files: dict[str, Any] | None,
    ) -> dict[str, Any]:
        resp = self._http.request(
            method,
            f"{FEISHU_BASE}{path}",
            params=params,
            json=json,
            data=data,
            files=files,
            headers={"Authorization": f"Bearer {self._token}"},
        )
        try:
            return resp.json()
        except ValueError:
            raise FeishuError(
                f"{method} {path} 返回 HTTP {resp.status_code}", code=resp.status_code
            ) from None

    def bot_info(self) -> dict[str, Any]:
        """GET /bot/v3/info：应用机器人的信息（open_id、app_name）；这个接口的返回体里是 bot，不在 data 下。"""
        return self._body("GET", "/bot/v3/info").get("bot") or {}

    def program_ids(self) -> frozenset[str]:
        """程序自己的 open_id（应用机器人；问不到为空）：回读时最后修改人是它的不算人改。"""
        bot = bot_open_id(self._ctx, self)
        return frozenset({bot}) if bot else frozenset()


def bot_open_id(
    ctx: Ctx, api: Client | None = None, *, fetch: bool = False
) -> str | None:
    """应用机器人自己的 open_id：podflow.yaml 手填的优先，其次这个进程里问过的、业务库 meta 里记下的（同一个 app_id）；
    都没有时，给了 api（或 fetch=True 自己开一个）就问一次 GET /bot/v3/info 并记进 meta。问不到返回 None，
    这个进程里不再问（照旧把它当人看，不挡流程）。"""
    manual = str(ctx.setting(BOT_SETTING) or "").strip()
    if manual:
        return manual
    app_id = str(ctx.secrets.get("FEISHU_APP_ID") or "")
    if app_id in _BOTS:
        return _BOTS[app_id] or None
    saved = loads(ctx.db.get_meta(BOT_META_KEY), None) or {}
    if saved.get("open_id") and saved.get("app_id") == app_id:
        _BOTS[app_id] = str(saved["open_id"])
        return _BOTS[app_id]
    if api is None and not fetch:
        return None
    from httpx import HTTPError  # 只在要问飞书时用到

    try:
        if api is None:
            with Client(ctx) as own:
                info = own.bot_info()
        else:
            info = api.bot_info()
    except (FeishuError, HTTPError, OSError):
        _BOTS[app_id] = ""
        return None
    open_id = str(info.get("open_id") or "")
    _BOTS[app_id] = open_id
    if open_id:
        with ctx.db.tx() as conn:
            ctx.db.set_meta(
                conn,
                BOT_META_KEY,
                dumps({"app_id": app_id, "open_id": open_id, "at": now_iso()}),
            )
    return open_id or None


def is_program(ctx: Ctx, by: str | None) -> bool:
    """操作人（feishu:ou_… 或裸 open_id）是不是应用机器人自己（只看已经知道的，不问飞书）。"""
    bot = bot_open_id(ctx)
    return bool(bot) and str(by or "").removeprefix("feishu:") == bot
