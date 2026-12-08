"""排队顺序 day_person（2026-11-23，用户定）：裂变出图领任务、套图交 mooya 都是「更早那天上传的先出，同一天按人轮流
（在出最少的人先领，一样多时排得最久的先领），同一个人按上传先后」；选款里的修改照旧最先。"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from conftest import reopen, set_config
from podflow import doctor, fair_order, mooya, scenes, state
from podflow.util import dumps, iso, utcnow
from podflow.worker import Worker
from test_scenes import _setup, spawned  # noqa: F401 - spawned 是夹具

TZ = ZoneInfo("Asia/Shanghai")


def at(text: str | dt.datetime) -> str:
    """「11-21 08:30」（北京时间）或 datetime → 库里的 ISO 时间。"""
    if isinstance(text, dt.datetime):
        return iso(text)
    return iso(
        dt.datetime.strptime(f"2026-{text}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    )


class Lab:
    """直接往库里写参考图 / 系列 / 批次 / 任务（不走拆解策划），排队只看这些行。"""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        # 同一个库里再开一个 Lab 接着编号
        self.n = int(ctx.db.scalar("SELECT COUNT(*) FROM jobs") or 0)

    def seed(
        self, seed_id: str, uploaded: str | dt.datetime, person: str | None = None
    ) -> str:
        """一张参考图连同它的系列、一个批次；返回批次号。"""
        num = seed_id.removeprefix("S")
        when = at(uploaded)
        with self.ctx.db.tx() as conn:
            conn.execute(
                "INSERT INTO seeds(seed_id, sha256, original_path, created_at, updated_at) VALUES(?, ?, ?, ?, ?)",
                (seed_id, f"sha-{seed_id}", f"seeds/{seed_id}.png", when, when),
            )
            conn.execute(
                "INSERT INTO analyses(analysis_id, seed_id, analysis_version, result_json, coverage_json, created_at)"
                " VALUES(?, ?, 1, '{}', '{}', ?)",
                (f"{seed_id}-A01", seed_id, when),
            )
            conn.execute(
                "INSERT INTO families(family_id, family_version, analysis_id, seed_id, status, spec_json, created_at,"
                " updated_at) VALUES(?, 1, ?, ?, 'approved', '{}', ?, ?)",
                (f"F{num}", f"{seed_id}-A01", seed_id, when, when),
            )
            conn.execute(
                "INSERT INTO batches(batch_id, family_id, family_version, status, size, plan_json, created_at, updated_at)"
                " VALUES(?, ?, 1, 'running', 50, ?, ?, ?)",
                (
                    f"B{num}",
                    f"F{num}",
                    dumps({"selection": {"by": "system:auto"}}),
                    when,
                    when,
                ),
            )
            if person:
                conn.execute(
                    "INSERT INTO seed_uploaders(seed_id, open_id, source, created_at, updated_at) VALUES(?, ?, 'upload', ?, ?)",
                    (seed_id, person, when, when),
                )
        return f"B{num}"

    def job(
        self, batch_id: str, created: str | dt.datetime, *, status: str = "ready"
    ) -> str:
        self.n += 1
        job_id, variant_id = f"J9{self.n:03d}", f"V9{self.n:03d}"
        when = at(created)
        family_id = (
            self.ctx.db.scalar(
                "SELECT family_id FROM batches WHERE batch_id = ?", (batch_id,)
            )
            or "F0"
        )
        with self.ctx.db.tx() as conn:
            conn.execute(
                "INSERT INTO variants(variant_id, family_id, family_version, batch_id, plan_hash, plan_json, created_at)"
                " VALUES(?, ?, 1, ?, ?, '{}', ?)",
                (variant_id, family_id, batch_id, f"hash-{variant_id}", when),
            )
            conn.execute(
                "INSERT INTO jobs(job_id, variant_id, batch_id, stage, status, created_at, updated_at)"
                " VALUES(?, ?, ?, 'S06', ?, ?, ?)",
                (job_id, variant_id, batch_id, status, when, when),
            )
        return job_id


@pytest.fixture
def lab(ctx) -> Lab:
    return Lab(ctx)


def claims(ctx, n: int, order: str = fair_order.ORDER, **kwargs) -> list[str]:
    """连着领 n 个（不放回）：领到的算在出。"""
    out = []
    for _ in range(n):
        job = state.claim_job(ctx.db, "w", lease_seconds=60, order=order, **kwargs)
        if job is None:
            break
        out.append(job["job_id"])
    return out


def test_older_upload_day_first_even_if_its_job_came_later(ctx, lab) -> None:
    early = lab.seed("S901", "11-20 09:00", "ou_a")
    late = lab.seed("S902", "11-21 09:00", "ou_b")
    newer = lab.job(late, "11-21 09:30")
    # 前一天上传的图后来才建的方向（二次大变化 / 继续裂变 / 重出）：跟着原图那天，排在新一天前面
    older = lab.job(early, "11-21 10:00")
    assert claims(ctx, 2) == [older, newer]
    with ctx.db.tx() as conn:
        conn.execute("UPDATE jobs SET status = 'ready'")
    # 原来的按任务轮流只看建的先后
    assert claims(ctx, 1, order="fair") == [newer]


def test_same_day_alternates_people_by_running_then_longest_wait(ctx, lab) -> None:
    a = lab.seed("S911", "11-21 08:00", "ou_a")
    b = lab.seed("S912", "11-21 09:00", "ou_b")
    c = lab.seed("S913", "11-21 10:00", "ou_c")
    a1, a2, a3 = (lab.job(a, f"11-21 08:3{i}") for i in range(3))
    b1, b2 = (lab.job(b, f"11-21 09:3{i}") for i in range(2))
    c1 = lab.job(c, "11-21 10:30")
    # 都没在出时排得最久的人先领；之后在出最少的人先领，一样多时看谁排在最前的那件进队最早
    assert claims(ctx, 6) == [a1, b1, c1, a2, b2, a3]


def test_tie_goes_to_whoever_waited_longest_not_who_uploaded_first(ctx, lab) -> None:
    a = lab.seed("S917", "11-21 08:00", "ou_a")
    b = lab.seed("S918", "11-21 09:00", "ou_b")
    # 甲的图传得早，但这个方向（二次大变化）12 点才进队；乙 09:30 就在排了
    later = lab.job(a, "11-21 12:00")
    waiting = lab.job(b, "11-21 09:30")
    assert claims(ctx, 2) == [waiting, later]


def test_running_jobs_count_against_their_person(ctx, lab) -> None:
    a = lab.seed("S915", "11-21 08:00", "ou_a")
    b = lab.seed("S916", "11-21 09:00", "ou_b")
    lab.job(a, "11-21 08:20", status="running")
    lab.job(a, "11-21 08:21", status="running")
    a3 = lab.job(a, "11-21 08:22")
    b1 = lab.job(b, "11-21 09:30")
    # A 已经有两个在出：B 虽然排得晚也先领
    assert claims(ctx, 2) == [b1, a3]


def test_within_one_person_earlier_upload_first(ctx, lab) -> None:
    first = lab.seed("S921", "11-21 08:00", "ou_a")
    second = lab.seed("S922", "11-21 09:00", "ou_a")
    later_upload = lab.job(second, "11-21 09:30")
    earlier_upload = lab.job(first, "11-21 12:00")
    assert claims(ctx, 2) == [earlier_upload, later_upload]


def test_unknown_uploader_is_one_person_and_fixes_still_first(ctx, lab) -> None:
    a = lab.seed("S931", "11-21 08:00", "ou_a")
    x = lab.seed("S932", "11-21 08:10")
    y = lab.seed("S933", "11-21 08:20")
    a1 = lab.job(a, "11-21 08:30")
    a2 = lab.job(a, "11-21 08:31")
    x1 = lab.job(x, "11-21 08:32")
    y1 = lab.job(y, "11-21 08:33")
    later = lab.seed("S934", "11-22 08:00", "ou_b")
    fix = lab.job(later, "11-22 08:30")
    variant = ctx.db.scalar("SELECT variant_id FROM jobs WHERE job_id = ?", (fix,))
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO assets(asset_id, job_id, variant_id, slot_id, model, path, sha256, status, human_decision,"
            " created_at, updated_at) VALUES('IMG99001', ?, ?, 's#1', 'm', 'x.png', 'sha-fix', 'repair_pending',"
            " 'needs_changes', ?, ?)",
            (fix, variant, at("11-22 09:00"), at("11-22 09:00")),
        )
    # 修改最先（哪怕是后一天的）；认不出上传人的两张图算同一个人，和 A 轮流，不多占一份
    assert claims(ctx, 5) == [fix, a1, x1, a2, y1]


def test_scope_and_moved_batches(ctx, lab) -> None:
    a = lab.seed("S941", "11-21 08:00", "ou_a")
    a1 = lab.job(a, "11-21 08:30")
    a2 = lab.job(a, "11-21 08:31")
    assert claims(ctx, 2, job_ids=[a2]) == [a2]
    assert (
        state.claim_job(
            ctx.db, "w", lease_seconds=60, order=fair_order.ORDER, job_ids=[]
        )
        is None
    )
    # 批次挪到没有系列的名下（旧数据）：按任务进队那天、认不出上传人照样能领
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO batches(batch_id, family_id, family_version, status, size, created_at, updated_at)"
            " VALUES('B9999', 'F9999', 1, 'running', 1, ?, ?)",
            (at("11-21 07:00"), at("11-21 07:00")),
        )
        conn.execute("UPDATE jobs SET batch_id = 'B9999' WHERE job_id = ?", (a1,))
    assert claims(ctx, 1) == [a1]


def test_ordered_window_does_not_carry_counts_into_the_next_day() -> None:
    def make(key: str, day: str, person: str) -> fair_order.Item:
        return fair_order.item(
            key=key,
            seed_id="S1",
            uploaded_at=at(f"{day} 08:00"),
            open_id=person,
            arrived=at(f"{day} 08:00") + key,
            tz="Asia/Shanghai",
        )

    items = [make(f"a{i}", "11-20", "A") for i in range(5)]
    items += [make(f"x{i}", "11-21", "A") for i in range(2)] + [
        make(f"y{i}", "11-21", "B") for i in range(2)
    ]
    keys = [it.key for it in fair_order.ordered(items, capacity=2)]
    # 同时只能出 2 个：前一天 A 出的早出完了，第二天 A、B 轮流
    assert keys == ["a0", "a1", "a2", "a3", "a4", "y0", "x0", "y1", "x1"]
    # 不给 capacity（一轮里连着交）只加不减：A 累计多，B 先交完
    assert [it.key for it in fair_order.ordered(items)][-4:] == ["y0", "y1", "x0", "x1"]
    # 现在在出的按人算进窗口
    same_day = [make(f"a{i}", "11-21", "A") for i in range(3)] + [
        make(f"b{i}", "11-21", "B") for i in range(3)
    ]
    keys = [it.key for it in fair_order.ordered(same_day, {"A": 2}, capacity=2)]
    assert keys == ["b0", "a0", "b1", "a1", "b2", "a2"]
    assert fair_order.pick([]) is None


def test_scenes_submit_older_upload_day_first(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, picked = _setup(home, seed_image, approve=2, max_in_flight=1)
    queued = scenes.start(ctx, by="t", seed_id="S01")["queued"]
    assert [q["set_id"] for q in queued] == ["SS0001", "SS0002"]
    # SS0002 那款改记在一张前一天上传的参考图名下（另一个人）
    Lab(ctx).seed("S950", utcnow() - dt.timedelta(days=1), "ou_b")
    with ctx.db.tx() as conn:
        conn.execute("UPDATE scene_sets SET seed_id = 'S950' WHERE set_id = 'SS0002'")
    rows = scenes._rows(ctx, ("queued",))
    assert [r["set_id"] for r in scenes.submit_order(ctx, rows)] == ["SS0002", "SS0001"]
    with mooya.Pool(ctx) as pool:
        out = {"submitted": [], "finished": [], "errors": []}
        assert scenes._pass(ctx, pool, out) == "ok"
    assert out["submitted"] == ["SS0002"]
    assert scenes.busy_by_person(ctx) == {"ou_b": 1}
    set_config(home, "scenes.queue_order", "fifo")
    assert [r["set_id"] for r in scenes.submit_order(reopen(home), rows)] == [
        "SS0001",
        "SS0002",
    ]


def test_scenes_same_day_alternate_people(ctx, lab) -> None:
    def row(set_id: str, seed_id: str, created: str) -> dict:
        return {
            "set_id": set_id,
            "seed_id": seed_id,
            "created_at": at(created),
            "asset_id": f"IMG{set_id}",
        }

    lab.seed("S961", "11-21 08:00", "ou_a")
    lab.seed("S962", "11-21 09:00", "ou_b")
    lab.seed("S963", "11-20 09:00", "ou_c")
    rows = [
        row("SS0101", "S961", "11-22 10:00"),
        row("SS0102", "S961", "11-22 10:00"),
        row("SS0103", "S961", "11-22 10:00"),
        row("SS0104", "S962", "11-22 11:00"),
        row("SS0105", "S963", "11-22 12:00"),
    ]
    busy = [row("SS0100", "S961", "11-22 09:00")]
    order = [r["set_id"] for r in scenes.submit_order(ctx, rows, busy)]
    # 前一天的先交；同一天 A 已经有一套在出，B 先交，之后才轮到 A
    assert order == ["SS0105", "SS0104", "SS0101", "SS0102", "SS0103"]


def test_worker_claims_with_day_person_and_timezone(ctx, monkeypatch) -> None:
    seen: dict = {}

    def fake_claim(db, owner, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(state, "claim_job", fake_claim)
    worker = Worker(ctx)
    assert worker.queue_order == fair_order.ORDER and worker._claim(0) is None
    assert seen["order"] == fair_order.ORDER and seen["tz"] == "Asia/Shanghai"
    set_config(ctx.home, "batch.queue_order", "fifo")
    assert Worker(reopen(ctx.home)).queue_order == "fifo"
    # 写错了按 day_person
    set_config(ctx.home, "batch.queue_order", "round")
    assert Worker(reopen(ctx.home)).queue_order == fair_order.ORDER


def test_doctor_lines(ctx) -> None:
    line = next(
        c
        for c in doctor._worker_checks(ctx)
        if c["check"] == "领取顺序（batch.queue_order）"
    )
    assert line["ok"] and line["detail"].startswith("day_person：选款里的修改最先")
    set_config(ctx.home, "batch.queue_order", "round")
    line = next(
        c
        for c in doctor._worker_checks(reopen(ctx.home))
        if c["check"] == "领取顺序（batch.queue_order）"
    )
    assert not line["ok"] and "按 day_person" in line["detail"]
    assert scenes.queue_order(reopen(ctx.home)) == fair_order.ORDER
