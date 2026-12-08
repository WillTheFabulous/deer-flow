"""后台长时间重试的节奏与「线路类失败」判断（2026-11-19，batch.auto_retry）。

上游线路（LiteLLM、出图、mooya、飞书、OSS）一挂就是半小时到几个小时，各处的短重试（几秒到几分钟）用完就记成失败。
这里给出统一的长重试节奏：第 n 次重试前等 delays_minutes[n]（用完按最后一个重复，缺省 15 分钟、1 小时、2 小时、3 小时，
之后每 3 小时一次），从第一次失败起满 give_up_hours（24）小时放弃，在 doctor 里列出来。
拆解 / 策划 / 出图任务 / 二次大变化 / 飞书表格 / OSS 上传的记录在 auto_retries（auto_retry.py），DNA 补批在 dna_backfills，
套图看 scene_sets 的失败串，三处共用这里的节奏。只重试线路类失败（line_failure）：内容不合格、被安全审核拦、额度不足、
请求不对这些过一阵也不会好。
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .config import ConfigError

SETTING = "batch.auto_retry"
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "delays_minutes": [15, 60, 120, 180],
    "give_up_hours": 24.0,
    "window_hours": 72.0,
    "max_running": 3,
}
# 2026-11-19 前的写法（after_minutes 起翻倍、最多 max_attempts 次）：已不用，写了也不认，doctor 提示换掉
LEGACY_KEYS = ("max_attempts", "after_minutes")

# 4xx 里这几种是上游一时忙不过来（超时、冲突、太早、限流），算线路类；5xx 全算
LINE_STATUS = frozenset({408, 409, 425, 429})
_CODE = re.compile(r"(?:HTTP|Error code:?)\s*(\d{3})")
# 带这些字样的是请求本身被拒（安全审核、内容策略、参数不对、缺密钥），过一阵也不会好
_REFUSED = (
    "safety system",
    "content_policy",
    "moderation",
    "invalid_request_error",
    "Unknown parameter",
    "secrets.env 缺少",
)
# 没带状态码时，这些字样说明是连不上 / 断了 / 超时
_LINE_MARKERS = (
    "连不上",
    "连接失败",
    "连接 LiteLLM 失败",
    "流式响应",
    "Connection error",
    "connection to server",
    "Connection refused",
    "Server disconnected",
    "RemoteProtocolError",
    "timed out",
    "Timeout",
    "TimeoutError",
    "OperationalError",
    "too many connections",
    "CERTIFICATE_VERIFY_FAILED",
    "APIConnectionError",
    "所有调用池均失败",
)


def settings(ctx: Any) -> dict[str, Any]:
    """batch.auto_retry（写 true / false 也认，只当开关）；写错时报 ConfigError。"""
    raw = ctx.setting(SETTING, {})
    if raw is None:
        raw = {}
    if isinstance(raw, bool):
        raw = {"enabled": raw}
    if not isinstance(raw, dict):
        raise ConfigError(f"{SETTING} 要写成一组设置：{raw!r}")
    out = dict(DEFAULTS, enabled=bool(raw.get("enabled", DEFAULTS["enabled"])))
    delays = raw.get("delays_minutes", DEFAULTS["delays_minutes"])
    if not isinstance(delays, list) or not delays:
        raise ConfigError(f"{SETTING}.delays_minutes 要写成分钟数的列表：{delays!r}")
    try:
        out["delays_minutes"] = [float(d) for d in delays]
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{SETTING}.delays_minutes 要写数字：{delays!r}") from exc
    if any(d <= 0 for d in out["delays_minutes"]):
        raise ConfigError(f"{SETTING}.delays_minutes 每一项都要大于 0：{delays!r}")
    for key, cast, low in (
        ("give_up_hours", float, 1),
        ("window_hours", float, 1),
        ("max_running", int, 1),
    ):
        value = raw.get(key, DEFAULTS[key])
        try:
            number = cast(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{SETTING}.{key} 要写数字：{value!r}") from exc
        if number < low:
            raise ConfigError(f"{SETTING}.{key} 不能小于 {low}：{value!r}")
        out[key] = number
    if out["window_hours"] < out["give_up_hours"]:
        raise ConfigError(
            f"{SETTING}.window_hours（{out['window_hours']:g}）不能小于 give_up_hours（{out['give_up_hours']:g}）"
        )
    out["legacy"] = [k for k in LEGACY_KEYS if k in raw]
    return out


def settings_or_defaults(ctx: Any) -> dict[str, Any]:
    """DNA 补批、套图自愈这类业务流程里用：写错了按缺省节奏走，不挡流程（auto_retry 和 doctor 会报配置错）。"""
    try:
        return settings(ctx)
    except ConfigError:
        return {**DEFAULTS, "legacy": []}


def next_at(
    conf: dict[str, Any],
    *,
    first_failed: dt.datetime,
    last_failed: dt.datetime,
    attempts: int,
) -> dt.datetime | None:
    """已经重试过 attempts 次、最近一次在 last_failed 失败：下一次什么时候重试；超过第一次失败起 give_up_hours 返回 None（放弃）。"""
    delays = conf["delays_minutes"]
    wait = delays[min(max(attempts, 0), len(delays) - 1)]
    at = last_failed + dt.timedelta(minutes=wait)
    if at > first_failed + dt.timedelta(hours=conf["give_up_hours"]):
        return None
    return at


def _span(minutes: float) -> str:
    if minutes >= 60 and minutes % 60 == 0:
        return f"{minutes / 60:g} 小时"
    return f"{minutes:g} 分钟"


def describe(conf: dict[str, Any]) -> str:
    """「15 分钟、1 小时、2 小时、3 小时，之后每 3 小时一次，第一次失败起满 24 小时放弃」。"""
    delays = conf["delays_minutes"]
    steps = "、".join(_span(d) for d in delays)
    return f"{steps}，之后每 {_span(delays[-1])}一次，第一次失败起满 {conf['give_up_hours']:g} 小时放弃"


def http_codes(text: Any) -> set[int]:
    return {int(c) for c in _CODE.findall(str(text or ""))}


def line_failure(text: Any) -> bool:
    """这条失败是不是线路类（过一阵会好）：5xx / 408 / 409 / 425 / 429、连不上、断开、超时、连库失败。
    里层带着别的 4xx（400 请求不对、403 额度不足……）或安全审核、内容策略的不算，LiteLLM 会把它们包在 500 里。"""
    text = str(text or "")
    if not text or any(mark in text for mark in _REFUSED):
        return False
    codes = http_codes(text)
    if any(400 <= c < 500 and c not in LINE_STATUS for c in codes):
        return False
    if any(c >= 500 or c in LINE_STATUS for c in codes):
        return True
    return any(mark in text for mark in _LINE_MARKERS)
