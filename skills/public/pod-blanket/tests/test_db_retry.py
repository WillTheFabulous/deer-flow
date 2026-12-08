"""连不上库、角色连接数满时的容错：Postgres 建连接按退避重试（后台任务多等一会儿）；裂变策划里丢掉的组并发跑完后再试一次；
等模型 / DNA 编译时放下数据库连接（事务里不放）；连接数满报 db_busy。"""

from __future__ import annotations

import sys
import threading
import types

import pytest

from conftest import reopen
from podflow import auto_retry, bg, cli, db as dbmod, dna as dnamod, llm
from podflow.stages import plan as planmod


class _OperationalError(Exception):
    pass


def _fake_psycopg(monkeypatch: pytest.MonkeyPatch, fail_times: int) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(dbmod, "_background", False)

    def connect(url, **kwargs):
        calls.append(url)
        if len(calls) <= fail_times:
            raise _OperationalError(
                'FATAL:  too many connections for role "pod_blanket"'
            )
        return types.SimpleNamespace(closed=False, execute=lambda *a, **k: None)

    monkeypatch.setitem(
        sys.modules,
        "psycopg",
        types.SimpleNamespace(connect=connect, OperationalError=_OperationalError),
    )
    monkeypatch.setattr(dbmod.time, "sleep", lambda _s: None)
    return calls


def test_pg_connect_retries_until_a_slot_frees(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_psycopg(monkeypatch, fail_times=2)
    conn = dbmod.PgDB("postgresql://u@h/db").conn()
    assert len(calls) == 3 and conn.raw.closed is False


def test_pg_connect_gives_up_after_the_last_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _fake_psycopg(monkeypatch, fail_times=99)
    with pytest.raises(_OperationalError):
        dbmod.PgDB("postgresql://u@h/db").conn()
    assert len(calls) == len(dbmod.CONNECT_RETRY_DELAYS) + 1


def test_plan_groups_lost_to_transient_errors_are_retried(
    home, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = reopen(home)
    seen: dict[str, int] = {}

    def run_stage(ctx, stage, *, scope_id, job_id, variables, **kwargs):
        # 2026-11-06 起 _run_groups 另传 images（P05 附图）与 extra_validate（覆盖校验）
        assert set(kwargs) <= {"images", "extra_validate"}
        key = scope_id.rsplit(":", 1)[-1]
        seen[key] = seen.get(key, 0) + 1
        if key == "g2" and seen[key] == 1:
            raise RuntimeError(
                'connection failed: too many connections for role "pod_blanket"'
            )
        if key == "g3":
            raise llm.StageOutputInvalid("P05", ["无法解析为 JSON 对象"])
        return {"key": key}

    monkeypatch.setattr(planmod.llm, "run_stage", run_stage)
    groups = [{"key": "g1"}, {"key": "g2"}, {"key": "g3"}]
    outputs, failures = planmod._run_groups(
        ctx, "B999", groups, "策划", lambda g: {}, {}
    )
    # 连接出错的那组再试一次就成了；输出校验没过的不再试（run_stage 里已经重答过）
    assert sorted(outputs) == ["g1", "g2"] and list(failures) == ["g3"]
    assert seen == {"g1": 1, "g2": 2, "g3": 1}
    event = ctx.db.q1(
        "SELECT payload_json FROM events WHERE scope = ? AND event = ?",
        ("B999", "plan_groups_retried"),
    )
    assert '"recovered": ["g2"]' in event["payload_json"].replace("'", '"')


def test_background_tasks_wait_about_two_minutes_for_a_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _fake_psycopg(monkeypatch, fail_times=99)
    monkeypatch.setattr(dbmod, "_background", True)
    with pytest.raises(_OperationalError):
        dbmod.PgDB("postgresql://u@h/db").conn()
    assert len(calls) == len(dbmod.BACKGROUND_CONNECT_RETRY_DELAYS) + 1
    # 前台命令要在网关的 30 秒限时内回话；后台任务多等，免得模型回完话却记不下结果
    assert sum(dbmod.CONNECT_RETRY_DELAYS) < 30
    assert sum(dbmod.BACKGROUND_CONNECT_RETRY_DELAYS) >= 110


def test_cli_waits_longer_only_in_background_tasks(
    home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dbmod, "_background", False)
    monkeypatch.setattr(bg, "_current", None)
    monkeypatch.setattr(cli, "_execute", lambda args: ({}, 0))
    assert cli.main(["status"]) == 0
    assert dbmod.connect_retry_delays() == dbmod.CONNECT_RETRY_DELAYS
    monkeypatch.setenv(bg.ENV_KEY, "BG99999")
    assert cli.main(["status"]) == 0
    assert dbmod.connect_retry_delays() == dbmod.BACKGROUND_CONNECT_RETRY_DELAYS


def test_release_keeps_the_connection_inside_a_transaction(home) -> None:
    ctx = reopen(home)
    try:
        with ctx.db.tx():
            ctx.db.release()
            assert ctx.db._local.conn is not None
        ctx.db.release()
        assert ctx.db._local.conn is None
        # 下次用库时自动重连
        assert ctx.db.scalar("SELECT 1") == 1
    finally:
        ctx.db.close()


class _FakeRaw:
    def __init__(self, status: int) -> None:
        self.closed = False
        self.info = types.SimpleNamespace(transaction_status=status)

    def close(self) -> None:
        self.closed = True


def test_pg_release_closes_only_outside_a_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idle, in_transaction = 0, 2
    status = types.SimpleNamespace(IDLE=idle)
    monkeypatch.setitem(
        sys.modules,
        "psycopg",
        types.SimpleNamespace(pq=types.SimpleNamespace(TransactionStatus=status)),
    )
    pg = dbmod.PgDB("postgresql://u@h/db")
    raw = _FakeRaw(in_transaction)
    pg._local.conn = dbmod.PgConn(raw)
    pg.release()
    assert pg._local.conn is not None and not raw.closed
    raw.info.transaction_status = idle
    pg.release()
    assert pg._local.conn is None and raw.closed
    pg.release()


def _watch_release(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> tuple[threading.Event, set[int]]:
    """记下谁在拿着连接时放下了它；主线程放过一次就亮灯。"""
    main = threading.get_ident()
    main_released = threading.Event()
    released: set[int] = set()
    real = type(ctx.db).release

    def release(self) -> None:
        if getattr(self._local, "conn", None) is not None:
            released.add(threading.get_ident())
        real(self)
        if threading.get_ident() == main:
            main_released.set()

    monkeypatch.setattr(type(ctx.db), "release", release)
    return main_released, released


def test_plan_groups_leave_no_idle_connections(
    home, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = reopen(home)
    main_released, released = _watch_release(ctx, monkeypatch)
    # 在后台任务里：bg.step 每做完一组都要写库
    monkeypatch.setattr(bg, "_current", "BG99999")
    ran: set[int] = set()
    calls: dict[str, int] = {}

    def run_stage(ctx, stage, *, scope_id, job_id, variables, **kwargs):
        key = scope_id.rsplit(":", 1)[-1]
        calls[key] = calls.get(key, 0) + 1
        # 主线程等这几路 P05 时已经放下了连接
        assert main_released.wait(5)
        ctx.db.scalar("SELECT 1")
        ran.add(threading.get_ident())
        return {"key": key}

    monkeypatch.setattr(planmod.llm, "run_stage", run_stage)
    groups = [{"key": f"g{i}"} for i in range(1, 4)]
    outputs, failures = planmod._run_groups(
        ctx, "B999", groups, "策划", lambda g: {}, {}
    )
    assert sorted(outputs) == ["g1", "g2", "g3"] and not failures
    assert calls == {"g1": 1, "g2": 1, "g3": 1}
    # 线程池的线程做完一组就放下连接，主线程最后也没留着
    assert ran and ran <= released
    assert getattr(ctx.db._local, "conn", None) is None


def test_llm_backoff_does_not_hold_a_connection(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcomes = [llm._Attempt(retry_delay=1.0), llm._Attempt(text="{}", call_id="C1")]
    held: list[bool] = []

    def attempt(ctx, **kwargs):
        # 每次尝试都要记账（预留 / 结算）
        ctx.db.scalar("SELECT 1")
        return outcomes.pop(0)

    monkeypatch.setattr(llm, "_chat_attempt", attempt)
    monkeypatch.setattr(
        llm,
        "_sleep",
        lambda s: held.append(getattr(ctx.db._local, "conn", None) is not None),
    )
    text, _, call_id, _ = llm._chat_once(
        ctx,
        stage="P05",
        scope_id="plan:B999:g1",
        model="gpt-6.1-sol-high",
        messages=[{"role": "user", "content": "hi"}],
        estimated_cost=0.0,
        json_mode=True,
        asset_id=None,
    )
    assert (text, call_id, held) == ("{}", "C1", [False])


DNA_SETTINGS = {
    "levels": ["low"],
    "modes": ["dna_only_generation"],
    "target_model": "gpt_image_25_sunburst",
    "category": "blanket",
    "output_intent": "auto",
    "user_requirement": "",
    "timeout_seconds": 5.0,
}


def test_waiting_for_dna_does_not_hold_a_connection(
    home, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = reopen(home)
    main_released, _ = _watch_release(ctx, monkeypatch)
    held: list[bool] = []

    class FakeMooya:
        def __init__(self, ctx, client=None) -> None:
            self.ctx = ctx

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            return None

        def compile_pattern_dna(self, **kwargs):
            held.append(getattr(self.ctx.db._local, "conn", None) is not None)
            return {"items": []}

    monkeypatch.setattr(dnamod, "_settings_or_raise", lambda ctx: DNA_SETTINGS)
    monkeypatch.setattr(dnamod, "upload_image", lambda ctx, seed_id: b"img")
    monkeypatch.setattr(dnamod.mooya, "Client", FakeMooya)
    monkeypatch.setattr(dnamod.mooya, "submit_client", lambda ctx: "deerflow")
    # 补批同步编译：等 mooya 的几分钟里主线程不占连接
    ctx.db.conn()
    assert dnamod.compile_image(
        ctx, b"img", seed_id="S01", idempotency_key="dna:a"
    ) == {"items": []}
    assert held == [False]

    real_compile = dnamod.compile_image

    def slow_compile(ctx, data, **kwargs):
        # 策划开头起的后台编译比 P05 慢：主线程 wait() 时先放下连接
        assert main_released.wait(5)
        return real_compile(ctx, data, **kwargs)

    main_released.clear()
    monkeypatch.setattr(dnamod, "compile_image", slow_compile)
    pending = dnamod.start_compile(ctx, "S01", idempotency_key="dna:b")
    ctx.db.conn()
    assert pending.wait() == {"items": []}
    assert getattr(ctx.db._local, "conn", None) is None


def test_db_busy_is_reported_plainly_and_retried(
    home, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = 'connection failed: connection to server at "172.17.0.1", port 5431 failed: FATAL:  '
    for reason in (
        'too many connections for role "pod_blanket"',
        "sorry, too many clients already",
        "remaining connection slots are reserved for non-replication superuser connections",
    ):

        def busy(ctx, args, reason=reason):
            raise _OperationalError(prefix + reason)

        monkeypatch.setitem(cli.HANDLERS, "status", busy)
        out, code = cli._execute(cli.build_parser().parse_args(["status"]))
        assert code == 1 and out == {
            "error": "db_busy",
            "detail": cli.DB_BUSY_DETAIL,
        }, reason
    # 网关按 too many connections 认临时错误（pod_cards._transient_podctl_error）；后台拆解 / 策划照样自动重试
    assert "too many connections" in out["detail"]
    assert auto_retry.transient_failure(out)
    # 别的程序出错照旧
    monkeypatch.setitem(cli.HANDLERS, "status", lambda ctx, args: {}["missing"])
    out, code = cli._execute(cli.build_parser().parse_args(["status"]))
    assert (
        code == 1
        and out["error"] == "internal"
        and out["detail"].startswith("KeyError")
    )
