"""后台长时间重试的节奏与线路类失败判断（2026-11-19，long_retry）：上游线路一挂就是半小时到几个小时，短重试用完后按
15 分钟、1 小时、2 小时、3 小时、之后每 3 小时一次重试，从第一次失败起满 24 小时放弃；只重试线路类失败。"""

from __future__ import annotations

import datetime as dt

import pytest

from conftest import reopen, set_config
from podflow import long_retry
from podflow.config import ConfigError

T0 = dt.datetime(2026, 11, 19, 8, 0, tzinfo=dt.timezone.utc)
DEFAULT_DELAYS = [15, 60, 120, 180]


def _h(hours: float) -> dt.datetime:
    return T0 + dt.timedelta(hours=hours)


def test_schedule_and_give_up_after_24_hours() -> None:
    conf = dict(long_retry.DEFAULTS)
    # 每次重试都马上又失败：15 分钟、1 小时、2 小时、3 小时，之后每 3 小时，一共 9 次，满 24 小时放弃
    last, waits = T0, []
    for attempts in range(30):
        at = long_retry.next_at(
            conf, first_failed=T0, last_failed=last, attempts=attempts
        )
        if at is None:
            break
        waits.append((at - last) / dt.timedelta(minutes=1))
        last = at
    assert waits == [15, 60, 120, 180, 180, 180, 180, 180, 180]
    assert last - T0 <= dt.timedelta(hours=24)
    # 放弃从第一次失败算起：拉起的后台跑了很久才失败的，也不超过 24 小时
    assert long_retry.next_at(
        conf, first_failed=T0, last_failed=_h(20), attempts=5
    ) == _h(23)
    assert (
        long_retry.next_at(conf, first_failed=T0, last_failed=_h(23), attempts=5)
        is None
    )
    # 改了节奏：只写一个间隔就一直按它，满 give_up_hours（含那一刻）为止
    conf = {**conf, "delays_minutes": [30.0], "give_up_hours": 2.0}
    assert long_retry.next_at(conf, first_failed=T0, last_failed=T0, attempts=0) == _h(
        0.5
    )
    assert long_retry.next_at(
        conf, first_failed=T0, last_failed=_h(1.5), attempts=7
    ) == _h(2)
    assert (
        long_retry.next_at(conf, first_failed=T0, last_failed=_h(1.6), attempts=7)
        is None
    )


def test_settings_describe_and_legacy_keys(home) -> None:
    conf = long_retry.settings(reopen(home))
    assert (
        conf["enabled"]
        and conf["delays_minutes"] == DEFAULT_DELAYS
        and conf["give_up_hours"] == 24
    )
    assert conf["legacy"] == []
    assert (
        long_retry.describe(conf)
        == "15 分钟、1 小时、2 小时、3 小时，之后每 3 小时一次，第一次失败起满 24 小时放弃"
    )
    assert long_retry.describe(
        {**conf, "delays_minutes": [30.0, 90.0], "give_up_hours": 12.0}
    ) == ("30 分钟、90 分钟，之后每 90 分钟一次，第一次失败起满 12 小时放弃")
    # 只写开关也认
    set_config(home, "batch.auto_retry", False)
    assert long_retry.settings(reopen(home))["enabled"] is False
    # 旧写法（after_minutes 起翻倍、最多 max_attempts 次）不再认，记下来让 doctor 提示
    set_config(home, "batch.auto_retry", {"max_attempts": 3, "after_minutes": 15})
    conf = long_retry.settings(reopen(home))
    assert (
        conf["legacy"] == ["max_attempts", "after_minutes"]
        and conf["delays_minutes"] == DEFAULT_DELAYS
    )


@pytest.mark.parametrize(
    ("value", "word"),
    [
        ({"delays_minutes": []}, "delays_minutes"),
        ({"delays_minutes": [15, 0]}, "delays_minutes"),
        ({"delays_minutes": "15"}, "delays_minutes"),
        ({"delays_minutes": ["一刻钟"]}, "delays_minutes"),
        ({"give_up_hours": 0}, "give_up_hours"),
        ({"max_running": 0}, "max_running"),
        ({"give_up_hours": 48, "window_hours": 24}, "window_hours"),
        ("每天", "batch.auto_retry"),
    ],
)
def test_bad_settings(home, value, word) -> None:
    set_config(home, "batch.auto_retry", value)
    ctx = reopen(home)
    with pytest.raises(ConfigError, match=word):
        long_retry.settings(ctx)
    # DNA 补批、套图自愈这类业务流程里写错了按缺省节奏走，不挡流程
    assert long_retry.settings_or_defaults(ctx)["delays_minutes"] == DEFAULT_DELAYS


def test_line_failures() -> None:
    # 线上原话：LiteLLM 5xx、连不上、流式断开、连库满、mooya 出图连接断开、限流
    for text in (
        "P06 HTTP 502：bad gateway",
        "HTTP 503: upstream unavailable",
        "P02 连接 LiteLLM 失败：[Errno 111] Connection refused",
        "连接失败：[Errno 104] Connection reset by peer",
        "P05 流式响应中途报错：{'message': 'upstream closed'}",
        "连不上 mooya：ReadTimeout: timed out",
        "mooya 返回 HTTP 500：Internal Server Error",
        "pattern_pipeline_baseline 生图失败: Server disconnected without sending a response.",
        '(psycopg2.OperationalError) connection to server at "host.docker.internal" failed: FATAL:  remaining connection slots are reserved',
        "Error code: 429 - rate limited",
        "HTTP 408: request timeout",
    ):
        assert long_retry.line_failure(text), text
    # 过一阵也不会好：额度不足（LiteLLM 把 403 包在 500 里）、请求不对、安全审核、缺密钥、内容不合格
    for text in (
        'pattern_pipeline_baseline 生图失败: HTTP 500: {"error":{"message":"litellm.APIConnectionError: 所有调用池均失败(2次尝试):'
        ' L0:anyaigc25_flare=HTTP 403: {\\"error\\":{\\"message\\":\\"user quota is not enough',
        "P05 HTTP 403：user quota is not enough",
        "HTTP 400: rejected by the safety system",
        "HTTP 500: litellm.APIConnectionError: 所有调用池均失败: HTTP 400: Unknown parameter: 'format'.",
        'P06 HTTP 500：{"error":{"type":"invalid_request_error"}}',
        "secrets.env 缺少 LITELLM_API_KEY",
        "mooya 返回 HTTP 422：图太小",
        "与已有素材字节完全相同",
        "所有槽位均未出图",
        "",
        None,
    ):
        assert not long_retry.line_failure(text), text
    assert long_retry.http_codes("HTTP 500: … HTTP 403: …") == {500, 403}
