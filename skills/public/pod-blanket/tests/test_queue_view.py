"""排队视图（2026-11-23）：按上传人 × 上传日汇总裂变出图与套图的进度、预计几点出完（速度按钟点），
单聊 / 推送群 / 别的群三种卡片，「排队 名字」看一个人细到每张图，report queue 给人设。"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from conftest import card_buttons, card_text, reopen, set_config
from podflow import derive, digest, notify, queue_view
from podflow.config import ConfigError
from podflow.util import dumps, iso
from test_fair_queue import TZ, Lab, at
from test_ui import _enable_feishu, run

NOW = dt.datetime(2026, 11, 23, 18, 0, tzinfo=TZ)
NAMES = {"ou_jia0001": "甲", "ou_yi00002": "乙"}


def _asset(
    ctx,
    job_id: str,
    asset_id: str,
    *,
    status: str = "qc_pass",
    decision: str | None = None,
) -> None:
    variant = ctx.db.scalar("SELECT variant_id FROM jobs WHERE job_id = ?", (job_id,))
    when = at("11-21 12:00")
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO assets(asset_id, job_id, variant_id, slot_id, model, path, sha256, status, human_decision,"
            " created_at, updated_at) VALUES(?, ?, ?, 's#1', 'm', ?, ?, ?, ?, ?, ?)",
            (
                asset_id,
                job_id,
                variant,
                f"{asset_id}.png",
                f"sha-{asset_id}",
                status,
                decision,
                when,
                when,
            ),
        )


def _review(ctx, review_id: str, asset_id: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO reviews(review_id, subject_type, subject_id, status, created_at)"
            " VALUES(?, 'asset_selection', ?, 'open', ?)",
            (review_id, asset_id, at("11-21 12:00")),
        )


def _scene(
    ctx,
    set_id: str,
    asset_id: str,
    seed_id: str,
    status: str,
    created: str,
    submitted: str | None = None,
) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO scene_sets(set_id, asset_id, seed_id, status, preset, created_at, submitted_at, updated_at)"
            " VALUES(?, ?, ?, ?, 'pod_blanket', ?, ?, ?)",
            (
                set_id,
                asset_id,
                seed_id,
                status,
                at(created),
                at(submitted) if submitted else None,
                at(created),
            ),
        )


@pytest.fixture
def world(home, fake):
    """甲 11-21 传了 S701（方向 出完 1 / 在出 1 / 排队 1，待选 2 张，选中 2 款：1 套在出、1 套排队）、11-23 刚传了 S703；
    乙 11-21 传了 S702（2 个方向排队）。"""
    set_config(home, "table.uploader_names", NAMES)
    set_config(home, "scenes.enabled", True)
    ctx = reopen(home)
    lab = Lab(ctx)
    b701 = lab.seed("S701", "11-21 09:00", "ou_jia0001")
    done = lab.job(b701, "11-21 09:30", status="complete")
    lab.job(b701, "11-21 09:31", status="running")
    lab.job(b701, "11-21 09:32")
    b702 = lab.seed("S702", "11-21 10:00", "ou_yi00002")
    lab.job(b702, "11-21 10:30")
    lab.job(b702, "11-21 10:31")
    lab.seed("S703", NOW - dt.timedelta(minutes=10), "ou_jia0001")
    for n in (1, 2):
        _asset(ctx, done, f"IMG8{n:02d}", status="archived", decision="approved")
        _asset(ctx, done, f"IMG9{n:02d}")
        _review(ctx, f"RV9{n:02d}", f"IMG9{n:02d}")
    _scene(ctx, "SS0801", "IMG801", "S701", "submitted", "11-23 17:40", "11-23 17:50")
    _scene(ctx, "SS0802", "IMG802", "S701", "queued", "11-23 17:45")
    return ctx


def _group(view: dict, person: str, day: str) -> dict:
    return next(g for g in view["groups"] if g["person"] == person and g["day"] == day)


def test_overview_counts_and_eta_per_person_and_day(world) -> None:
    view = queue_view.build(world, now=NOW)
    a = _group(view, "ou_jia0001", "2026-11-21")
    assert a["uploaded"] == 1 and a["jobs"] == {
        "total": 3,
        "done": 1,
        "running": 1,
        "waiting": 1,
    }
    assert a["pending_selection"] == 2
    assert a["scenes"] == {
        "selected": 2,
        "done": 0,
        "busy": 1,
        "queued": 1,
        "parked": 0,
        "failed": 0,
        "missing": 0,
    }
    assert _group(view, "ou_jia0001", "2026-11-23")["analyzing"] == 1
    assert _group(view, "ou_yi00002", "2026-11-21")["jobs"]["waiting"] == 2
    # 一条工位、没有历史：名义 15 个 / 小时（4 分钟一个）。甲 J9003 先领（同一天大家都没在出时排得最久的先领、
    # 甲那条正在出的会先出完），乙两个跟上，甲 11-23 刚传的按最近每张 2 个方向、上传后 30 分钟进队占位
    assert a["fission_eta"] == iso(NOW + dt.timedelta(minutes=8))
    assert _group(view, "ou_yi00002", "2026-11-21")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=16)
    )
    assert _group(view, "ou_jia0001", "2026-11-23")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=24)
    )
    # 套图同时 2 套：排着的那套马上交，没有历史按 25 分钟一套
    assert a["scenes_eta"] == iso(NOW + dt.timedelta(minutes=25))
    lines = view["lines"]
    assert lines[0] == "**裂变出图**：排队 3 个方向 · 在出 1 · 最近 1 小时出完 0 个"
    assert lines[1] == "**套图**：排队 1 款 · 在出 1 · 最近 1 小时出完 0 套"
    assert lines[2] == queue_view.RULE_TEXT
    assert lines[3:] == [
        "",
        "**乙**",
        "- 11-21 周六 传 1 张：裂变 0/2（排队 2）预计 18:16 出完（约 16 分钟）",
        "",
        "**甲**",
        "- 11-21 周六 传 1 张：裂变 1/3（在出 1、排队 1）预计 18:08 出完（约 8 分钟）"
        " · 套图 0/2（在出 1、排队 1）预计 18:25 出完（约 25 分钟）",
        "- 11-23 周一 传 1 张：拆解策划中 1 张 · 裂变预计 18:24 出完（约 24 分钟）",
        "",
        "发「排队 名字」看一个人每张图的进度",
    ]
    assert view["empty"] is False


def test_only_today_and_days_with_work_are_listed(world) -> None:
    lab = Lab(world)
    # 11-18：方向都出完了、只剩一堆待选 → 不列；11-22：一张没进裂变 → 列（最近两天）；11-19 没进裂变的 → 不列
    old = lab.seed("S680", "11-18 09:00", "ou_yi00002")
    finished = lab.job(old, "11-18 09:30", status="complete")
    _asset(world, finished, "IMG680")
    _review(world, "RV680", "IMG680")
    lab.seed("S681", "11-22 09:00", "ou_yi00002")
    lab.seed("S682", "11-19 09:00", "ou_yi00002")
    view = queue_view.build(world, now=NOW)
    days = {(g["person"], g["day"]) for g in view["groups"]}
    assert ("ou_yi00002", "2026-11-18") not in days and (
        "ou_yi00002",
        "2026-11-19",
    ) not in days
    assert "- 11-22 周日 传 1 张：1 张没进裂变" in view["lines"]
    detail = queue_view.build(world, person="乙", now=NOW)
    assert "- S681：没进裂变（原因看工作台任务列表）" in detail["lines"]


def test_person_view_lists_each_seed(world) -> None:
    view = queue_view.build(world, person="甲", now=NOW)
    assert view["title"] == "POD 排队｜甲｜11-23 18:00"
    assert view["person"] == {"open_id": "ou_jia0001", "name": "甲"}
    body = view["lines"][3:]
    assert (
        "- S701：裂变 1/3（在出 1、排队 1）预计 18:08 出完（约 8 分钟） · 套图 0/2（在出 1、排队 1）预计 18:25 出完（约 25 分钟）"
        in body
    )
    assert "- S703：拆解策划中 · 裂变预计 18:24 出完（约 24 分钟）" in body
    assert not any("S702" in line for line in body)
    # 「我」认看的人，名字可以只写一部分，ou_… 原样
    assert (
        queue_view.build(world, person="我", viewer="feishu:ou_yi00002", now=NOW)[
            "person"
        ]["name"]
        == "乙"
    )
    assert queue_view.resolve_person(world, "ou_jia0001", None) == ("ou_jia0001", None)
    who, problem = queue_view.resolve_person(world, "我", None)
    assert who is None and "认不出你是谁" in problem
    who, problem = queue_view.resolve_person(world, "丙", None)
    assert who is None and problem == "没找到「丙」：认得的人有 乙、甲"
    view = queue_view.build(world, person="丙", now=NOW)
    assert view["person"] is None and view["lines"][-1] == problem


def test_ambiguous_name_asks_for_full_name(world, home) -> None:
    set_config(
        home, "table.uploader_names", {"ou_jia0001": "王小雪", "ou_yi00002": "王小明"}
    )
    who, problem = queue_view.resolve_person(reopen(home), "王小", None)
    assert who is None and problem == "「王小」对上了几个人：王小明、王小雪，写全名"
    assert queue_view.resolve_person(reopen(home), "小雪", None) == ("ou_jia0001", None)


def test_paused_pipeline_and_empty_queue(world) -> None:
    with world.db.tx() as conn:
        world.db.set_meta(conn, "paused", "1")
    view = queue_view.build(world, now=NOW)
    assert "流水线已暂停" in view["lines"][0]
    assert "裂变 0/2（排队 2） 流水线已暂停" in "\n".join(view["lines"])
    with world.db.tx() as conn:
        conn.execute("UPDATE jobs SET status = 'complete'")
        conn.execute(
            "UPDATE scene_sets SET status = 'done', finished_at = ?", (iso(NOW),)
        )
    view = queue_view.build(world, now=NOW + dt.timedelta(hours=3))
    assert view["empty"] is True


def test_profile_by_hour_and_start_times() -> None:
    # 过去三天一直有排队：白天（9–21 点）每小时出完 10 个，夜里 60 个
    finishes, spans = [], [(NOW - dt.timedelta(days=4), NOW)]
    for k in range(1, 73):
        begin = NOW - dt.timedelta(hours=k)
        n = 10 if 9 <= begin.hour <= 21 else 60
        finishes += [begin + dt.timedelta(minutes=m * 60 / n) for m in range(n)]
    by_hour, recent, fallback, last_hour, scale = queue_view._profile(
        tz=TZ, spans=spans, finishes=finishes, now=NOW, nominal=1
    )
    assert by_hour[10] == 10 and by_hour[3] == 60 and recent == 10 and last_hour == 10
    # 最近 3 小时和前几天同时段一样快：不修正
    assert scale == 1.0
    speed = queue_view.Speed(by_hour, None, fallback, 4.0, 0, TZ)
    late = NOW.replace(hour=21, minute=30)
    starts = queue_view.start_times(40, free=1, speed=speed, now=late)
    # 21:30 起：第一个马上开工；21 点这一小时还剩半小时出完 5 个，22 点起每小时 60 个
    assert starts[0] == late
    assert starts[5] == NOW.replace(hour=22, minute=0)
    assert starts[39] == NOW.replace(hour=22, minute=34)
    # 没有排满的小时不算：只有最近 3 小时一直有排队，其余钟点没有样本（这 3 个钟点没有更早的样本，就用最近的）
    spans = [(NOW - dt.timedelta(hours=3), NOW)]
    by_hour, recent, _, _, scale = queue_view._profile(
        tz=TZ, spans=spans, finishes=finishes, now=NOW, nominal=1
    )
    assert set(by_hour) == {15, 16, 17} and recent == 10 and scale == 1.0
    # 有两个空位：前两个马上开工，第三个等第一个出完（每小时 60 个 = 1 分钟一个）
    night = queue_view.Speed({h: 60.0 for h in range(24)}, None, 60.0, 4.0, 0, TZ)
    assert queue_view.start_times(3, free=2, speed=night, now=NOW) == [
        NOW,
        NOW,
        NOW + dt.timedelta(minutes=1),
    ]
    # 速度最低按每小时 0.1 个算：两周（336 小时）内轮得到 33 个，后面的写「两周以上」
    slow = queue_view.Speed({}, None, 0.01, 4.0, 0, TZ)
    starts = queue_view.start_times(40, free=0, speed=slow, now=NOW)
    assert starts[0] == NOW + dt.timedelta(hours=10) and starts[
        32
    ] == NOW + dt.timedelta(hours=330)
    assert starts[33:] == [None] * 7


def test_scale_follows_the_last_three_hours() -> None:
    spans = [(NOW - dt.timedelta(days=4), NOW)]

    def finishes(recent_rate: int) -> list[dt.datetime]:
        """过去三天每小时出完 20 个，最近 3 小时每小时 recent_rate 个。"""
        out = []
        for k in range(1, 73):
            begin = NOW - dt.timedelta(hours=k)
            n = recent_rate if k <= 3 else 20
            out += [begin + dt.timedelta(minutes=m * 60 / n) for m in range(n)]
        return out

    by_hour, recent, fallback, _, scale = queue_view._profile(
        tz=TZ, spans=spans, finishes=finishes(10), now=NOW, nominal=1
    )
    # 最近 3 小时不进钟点样本（这几个钟点前几天有样本），慢了一半：往后的钟点都按一半算，当前这一小时用最近 60 分钟
    assert by_hour[15] == by_hour[17] == 20 and scale == 0.5 and recent == 10
    speed = queue_view.Speed(by_hour, recent, fallback, 4.0, 0, TZ, scale)
    assert speed.rate(NOW, current=True) == 10
    assert speed.rate(NOW + dt.timedelta(hours=5), current=False) == 10
    assert speed.summary()["scale"] == 0.5
    # 这几个钟点前面只有一天的样本：今天的也不混进去（混进去中位数成 15，倍数只剩 0.67）
    short = [(NOW - dt.timedelta(hours=30), NOW)]
    by_hour, _, _, _, scale = queue_view._profile(
        tz=TZ, spans=short, finishes=finishes(10), now=NOW, nominal=1
    )
    assert by_hour[15] == 20 and scale == 0.5
    # 排着却一个没出：最低按 0.4 倍；快得多时最高 2.5 倍
    for rate, want in ((0, 0.4), (100, 2.5)):
        assert (
            queue_view._profile(
                tz=TZ, spans=spans, finishes=finishes(rate), now=NOW, nominal=1
            )[4]
            == want
        )
    # 往快里修正时不超过最快那个钟点（或最近 60 分钟）
    peak = {h: 20.0 for h in range(24)} | {3: 40.0}
    assert queue_view.Speed(peak, None, 20.0, 4.0, 0, TZ, 2.5).rate(
        NOW + dt.timedelta(hours=1), current=False
    ) == pytest.approx(40)
    assert queue_view.Speed(peak, 45.0, 20.0, 4.0, 0, TZ, 2.5).rate(
        NOW + dt.timedelta(hours=1), current=False
    ) == pytest.approx(45)
    # 最近 3 小时没排满（队里没活在等）：不修正
    idle = [(NOW - dt.timedelta(days=4), NOW - dt.timedelta(hours=4))]
    assert (
        queue_view._profile(
            tz=TZ, spans=idle, finishes=finishes(10), now=NOW, nominal=1
        )[4]
        == 1.0
    )


def test_scene_speed_is_scaled_too(world) -> None:
    # 过去三天每小时交完 4 套、最近 3 小时只有 2 套，一直有套图排着：套图的钟点曲线也按一半算
    long_ago = NOW - dt.timedelta(days=4)
    with world.db.tx() as conn:
        n = 0
        for k in range(1, 73):
            per_hour = 2 if k <= 3 else 4
            for m in range(per_hour):
                n += 1
                finished = (
                    NOW
                    - dt.timedelta(hours=k)
                    + dt.timedelta(minutes=m * 60 / per_hour + 1)
                )
                conn.execute(
                    "INSERT INTO scene_sets(set_id, asset_id, seed_id, status, preset, created_at, submitted_at,"
                    " finished_at, updated_at) VALUES(?, 'IMG801', 'S701', 'done', 'pod_blanket', ?, ?, ?, ?)",
                    (
                        f"SS9{n:04d}",
                        iso(long_ago),
                        iso(finished - dt.timedelta(minutes=20)),
                        iso(finished),
                        iso(finished),
                    ),
                )
        conn.execute(
            "INSERT INTO scene_sets(set_id, asset_id, seed_id, status, preset, created_at, updated_at)"
            " VALUES('SS99999', 'IMG802', 'S701', 'queued', 'pod_blanket', ?, ?)",
            (iso(long_ago), iso(long_ago)),
        )
    speed = queue_view.set_speed(world, NOW, 2)
    assert speed.by_hour[15] == 4 and speed.scale == 0.5


def test_header_shows_pace_and_pending_derived() -> None:
    fission = {
        "waiting": 1262,
        "running": 16,
        "derived": 350,
        "paused": False,
        "speed": queue_view.Speed({}, None, 10.0, 4.0, 7, TZ, 0.55),
    }
    scene = {
        "queued": 52,
        "busy": 12,
        "parked": 0,
        "speed": queue_view.Speed({}, None, 10.0, 20.0, 40, TZ, 1.1),
        "service_error": None,
    }
    lines = queue_view._header(fission, scene)
    assert lines[0] == (
        "**裂变出图**：排队 1,262 个方向（另有约 350 个二次大变化待进队） · 在出 16"
        " · 最近 1 小时出完 7 个 · 比前几天同时段慢 45%"
    )
    # 只差一成：不写
    assert lines[1] == "**套图**：排队 52 款 · 在出 12 · 最近 1 小时出完 40 套"
    fast = {
        **fission,
        "derived": 0,
        "speed": queue_view.Speed({}, None, 10.0, 4.0, 7, TZ, 1.3),
    }
    assert queue_view._header(fast, None)[0] == (
        "**裂变出图**：排队 1,262 个方向 · 在出 16 · 最近 1 小时出完 7 个 · 比前几天同时段快 30%"
    )


def _swap(ctx, batch_id: str, small: list[str]) -> None:
    """批次按换主体规则策划（小变化出完后自动派生一轮二次大变化），small 里的任务是小变化。"""
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE batches SET plan_json = ? WHERE batch_id = ?",
            (
                dumps(
                    {
                        "selection": {"by": "system:auto"},
                        "small_swap": {"count": len(small)},
                    }
                ),
                batch_id,
            ),
        )
        for job_id in small:
            conn.execute(
                "UPDATE variants SET plan_json = ? WHERE variant_id ="
                " (SELECT variant_id FROM jobs WHERE job_id = ?)",
                (dumps({"kind": "small"}), job_id),
            )


def _round(
    ctx, source: str, when: str | dt.datetime, *, batch_id=None, status="planned"
):
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO derived_rounds(source_batch_id, family_id, status, batch_id, created_by, created_at,"
            " updated_at) VALUES(?, ?, ?, ?, 'system:auto', ?, ?)",
            (
                source,
                "F" + source.removeprefix("B"),
                status,
                batch_id,
                at(when),
                at(when),
            ),
        )


def _derived_batch(ctx, lab, source: str, when: str | dt.datetime, jobs: int) -> str:
    """source 派生出的二次批次（同一个系列，记一条派生记录），带 jobs 个出完的方向。"""
    batch_id = f"{source}D"
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO batches(batch_id, family_id, family_version, status, size, plan_json, created_at,"
            " updated_at) VALUES(?, ?, 1, 'running', ?, ?, ?, ?)",
            (
                batch_id,
                "F" + source.removeprefix("B"),
                jobs,
                dumps({"selection": {"by": "system:auto"}, "derived_from": source}),
                at(when),
                at(when),
            ),
        )
    _round(ctx, source, when, batch_id=batch_id)
    for _ in range(jobs):
        lab.job(batch_id, when, status="complete")
    return batch_id


def test_derived_round_is_counted_before_it_is_planned(home, fake) -> None:
    set_config(home, "plan.derived.enabled", True)
    set_config(home, "plan.derived.count", 3)
    ctx = reopen(home)
    lab = Lab(ctx)
    batch = lab.seed("S710", "11-23 09:00", "ou_jia0001")
    _swap(ctx, batch, [lab.job(batch, "11-23 09:30"), lab.job(batch, "11-23 09:31")])
    view = queue_view.build(ctx, now=NOW)
    group = _group(view, "ou_jia0001", "2026-11-23")
    # 一条工位、名义 4 分钟一个：两个小变化 18:08 出完，二次大变化 20 分钟后（18:28）进队，还没有派生过就按
    # plan.derived.count 3 个占位，一进队就开工，18:32 出完
    assert group["derived_pending"] == 3 and view["fission"]["derived"] == 3
    assert group["fission_eta"] == iso(NOW + dt.timedelta(minutes=32))
    assert (
        "- 11-23 周一 传 1 张：裂变 0/2（排队 2、二次大变化约 3 个待进队）预计 18:32 出完（约 32 分钟）"
        in view["lines"]
    )
    assert view["lines"][0] == (
        "**裂变出图**：排队 2 个方向（另有约 3 个二次大变化待进队） · 在出 0 · 最近 1 小时出完 0 个"
    )
    # 小变化半小时前都出完、二次大变化还没进队：照样写上，按现在起 20 分钟进队算
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'complete', updated_at = ?",
            (iso(NOW - dt.timedelta(minutes=30)),),
        )
    view = queue_view.build(ctx, now=NOW)
    assert (
        "- 11-23 周一 传 1 张：裂变 2/2（二次大变化约 3 个待进队）预计 18:24 出完（约 24 分钟）"
        in view["lines"]
    )


def test_no_derived_placeholder_after_a_round_or_all_small_failed(home, fake) -> None:
    set_config(home, "plan.derived.enabled", True)
    set_config(home, "plan.derived.count", 3)
    ctx = reopen(home)
    lab = Lab(ctx)
    # 派生过了（有记录，跳过的也算）：不再占位
    done = lab.seed("S720", "11-23 09:00", "ou_jia0001")
    _swap(ctx, done, [lab.job(done, "11-23 09:30")])
    _round(ctx, done, "11-23 12:00", status="skipped")
    # 小变化全失败：永远不会派生
    failed = lab.seed("S721", "11-23 09:10", "ou_yi00002")
    _swap(ctx, failed, [lab.job(failed, "11-23 09:40", status="failed")])
    lab.job(failed, "11-23 09:41")
    # 还会派生的
    pending = lab.seed("S722", "11-23 09:20", "ou_yi00002")
    _swap(ctx, pending, [lab.job(pending, "11-23 09:50")])
    view = queue_view.build(ctx, now=NOW)
    assert view["fission"]["derived"] == 3
    assert {(g["person"], g["derived_pending"]) for g in view["groups"]} == {
        ("ou_jia0001", 0),
        ("ou_yi00002", 3),
    }
    set_config(home, "plan.derived.enabled", False)
    assert queue_view.build(reopen(home), now=NOW)["fission"]["derived"] == 0


def test_planning_seed_counts_first_round_and_derived_from_history(home, fake) -> None:
    set_config(home, "plan.derived.enabled", True)
    ctx = reopen(home)
    lab = Lab(ctx)
    # 前一天那张：首轮 1 个方向（上传后 30 分钟进队），之后派生出 2 个二次大变化 → 刚传的按首轮 1 个、二次 2 个占位
    old = lab.seed("S600", NOW - dt.timedelta(days=1), "ou_jia0001")
    lab.job(
        old, NOW - dt.timedelta(days=1) + dt.timedelta(minutes=30), status="complete"
    )
    _derived_batch(ctx, lab, old, NOW - dt.timedelta(hours=20), 2)
    lab.seed("S601", NOW - dt.timedelta(minutes=5), "ou_jia0001")
    # 更早那天还有 10 个刚进队的方向排在前面（18:40 才轮到刚传的这张）
    earlier = lab.seed("S590", "11-19 09:00", "ou_yi00002")
    for _ in range(10):
        lab.job(earlier, NOW - dt.timedelta(minutes=10))
    view = queue_view.build(ctx, now=NOW)
    group = _group(view, "ou_jia0001", "2026-11-23")
    # 首轮 1 个 18:40 开工、18:44 出完；二次大变化 2 个再过 20 分钟（19:04）进队、19:08 出完；拆解策划中的不写个数
    assert group["analyzing"] == 1 and group["derived_pending"] == 0
    assert group["fission_eta"] == iso(NOW + dt.timedelta(minutes=68))
    assert view["fission"]["derived"] == 0
    # 每轮几个按最近派生出的（中位），没有记录时按 plan.derived.count
    since = iso(NOW - dt.timedelta(days=3))
    assert derive.typical_round(ctx, since) == 2
    assert derive.typical_round(ctx, iso(NOW)) == derive.derived_settings(ctx)["count"]


def test_eta_text_and_day_label() -> None:
    assert (
        queue_view.eta_text(NOW + dt.timedelta(minutes=95), NOW, TZ)
        == "预计 19:35 出完（约 1.6 小时）"
    )
    assert (
        queue_view.eta_text(NOW + dt.timedelta(hours=10), NOW, TZ)
        == "预计 明天 04:00 出完（约 10 小时）"
    )
    assert (
        queue_view.eta_text(NOW + dt.timedelta(days=3), NOW, TZ)
        == "预计 11-26 18:00 出完（约 3 天）"
    )
    assert queue_view.eta_text(None, NOW, TZ) == "预计两周以上"
    assert queue_view.day_label("2026-11-20") == "11-20 周五"


def test_just_uploaded_waits_for_planning_before_its_slot(home, fake) -> None:
    ctx = reopen(home)
    lab = Lab(ctx)
    # 前一天那张图：1 个方向、上传后 30 分钟进队 → 刚传的这张按 1 个方向、30 分钟后进队占位
    old = lab.seed("S600", NOW - dt.timedelta(days=1), "ou_jia0001")
    lab.job(
        old, NOW - dt.timedelta(days=1) + dt.timedelta(minutes=30), status="complete"
    )
    lab.seed("S601", NOW - dt.timedelta(minutes=5), "ou_jia0001")
    view = queue_view.build(ctx, now=NOW)
    group = _group(view, "ou_jia0001", "2026-11-23")
    # 工位空着也要等它策划完（25 分钟后）才开工，再加一个方向的 4 分钟
    assert group["analyzing"] == 1 and group["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=29)
    )
    # 只剩一个在出的方向：按一个方向耗时的一半算
    busy = lab.seed("S602", NOW - dt.timedelta(minutes=30), "ou_yi00002")
    lab.job(busy, NOW - dt.timedelta(minutes=10), status="running")
    view = queue_view.build(ctx, now=NOW)
    assert _group(view, "ou_yi00002", "2026-11-23")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=2)
    )
    assert _group(view, "ou_jia0001", "2026-11-23")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=29)
    )


def test_old_unconfirmed_jobs_do_not_slow_the_estimate(world) -> None:
    lab = Lab(world)
    # 旧批次里没确认、worker 不会领的就绪方向：不算「一直有排队」，不把速度拉低
    legacy = lab.seed("S650", "11-18 09:00", "ou_yi00002")
    with world.db.tx() as conn:
        conn.execute(
            "UPDATE batches SET plan_json = '{}' WHERE batch_id = ?", (legacy,)
        )
    lab.job(legacy, "11-18 09:30")
    view = queue_view.build(world, now=NOW)
    assert view["fission"]["waiting"] == 3
    assert _group(view, "ou_jia0001", "2026-11-21")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=8)
    )


def test_older_day_finishes_first_in_eta(world) -> None:
    lab = Lab(world)
    old = lab.seed("S690", "11-20 08:00", "ou_yi00002")
    lab.job(old, "11-23 17:00")
    view = queue_view.build(world, now=NOW)
    # 前一天的那个方向排在最前面，11-21 的都往后挪一个
    assert _group(view, "ou_yi00002", "2026-11-20")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=8)
    )
    assert _group(view, "ou_jia0001", "2026-11-21")["fission_eta"] == iso(
        NOW + dt.timedelta(minutes=12)
    )


def test_card_for_chat_push_group_and_other_groups(world, home) -> None:
    out = queue_view.ui_view(world, now=NOW)
    buttons = card_buttons(out["card"])
    assert [b["text"]["content"] for b in buttons] == ["刷新", "打开工作台"]
    assert buttons[0]["value"] == {"action": "pod_queue"}
    person = queue_view.ui_view(world, person="甲", now=NOW)
    assert card_buttons(person["card"])[0]["value"] == {
        "action": "pod_queue",
        "person": "ou_jia0001",
    }
    set_config(home, "notify.push_group", {"name": "POD 推送", "chat_id": "oc_push"})
    ctx = reopen(home)
    group = queue_view.ui_view(
        ctx, chat="oc_push", viewer="feishu:ou_jia0001", person="我", now=NOW
    )
    assert (
        group["title"].startswith("POD 排队｜甲｜")
        and card_buttons(group["card"]) == []
    )
    other = queue_view.ui_view(ctx, chat="oc_other", now=NOW)
    assert other["refused"] is True and card_text(other["card"]).endswith(
        queue_view.GROUP_ONLY_TEXT
    )


def test_card_stays_small_with_many_people(home, fake) -> None:
    people = {f"ou_person{i:02d}": f"同事{i}" for i in range(6)}
    set_config(home, "table.uploader_names", people)
    ctx = reopen(home)
    lab = Lab(ctx)
    n = 0
    for person in people:
        for day in ("11-19", "11-20", "11-21", "11-22", "11-23"):
            for _ in range(8):
                n += 1
                batch = lab.seed(f"S{5000 + n}", f"{day} 09:00", person)
                for _ in range(5):
                    lab.job(batch, f"{day} 09:30")
    view = queue_view.build(ctx, now=NOW)
    assert len(view["groups"]) == 30
    assert len(json.dumps(queue_view.card(view), ensure_ascii=False).encode()) < 18_000
    detail = queue_view.build(ctx, person="同事1", now=NOW)
    assert (
        sum(1 for line in detail["lines"] if line.startswith("- S"))
        == queue_view.SEEDS_SHOWN
    )


def test_scheduled_queue_card_to_push_group(world, home, fake) -> None:
    _enable_feishu(home)
    set_config(home, "notify.style", "brief")
    set_config(home, "notify.push_group", {"name": "POD 推送", "chat_id": "oc_push"})
    set_config(home, "notify.queue_report", {"enabled": True, "at": ["10:00", "15:00"]})
    ctx = reopen(home)
    morning = NOW.replace(hour=10, minute=5)
    # 第一次打开只记下现在，不补发
    assert queue_view.run_schedule(ctx, morning) == {}
    assert ctx.db.get_meta(queue_view.META_QUEUE_SLOT) == "2026-11-23 10:00"
    assert queue_view.run_schedule(ctx, morning + dt.timedelta(minutes=1)) == {}
    out = queue_view.run_schedule(ctx, NOW.replace(hour=15, minute=1))
    assert (
        out["queue_report"]["slot"] == "2026-11-23 15:00"
        and out["queue_report"]["sent"] is True
    )
    assert fake.feishu_sent[-1]["to"] == "oc_push" and fake.feishu_sent[-1][
        "title"
    ].startswith("POD 排队｜")
    assert card_buttons(fake.feishu_cards[-1]) == []
    assert queue_view.run_schedule(ctx, NOW.replace(hour=15, minute=2)) == {}
    # 队列空了：到点只记下、不发
    with ctx.db.tx() as conn:
        conn.execute("UPDATE jobs SET status = 'complete'")
        conn.execute(
            "UPDATE scene_sets SET status = 'done', finished_at = ?", (iso(NOW),)
        )
    sent = len(fake.feishu_sent)
    out = digest.run_schedule(
        ctx, NOW.replace(hour=10, minute=1) + dt.timedelta(days=1)
    )
    assert out["queue_report"] == {
        "slot": "2026-11-24 10:00",
        "sent": False,
        "reason": "两段队列都空着",
    }
    assert len(fake.feishu_sent) == sent
    assert "排队卡 10:00 / 15:00（队列空着不发）" in digest.settings_text(ctx)
    # at 不写跟动销报告同一时刻；写错报 ConfigError
    set_config(home, "notify.queue_report", {"enabled": True})
    assert queue_view.report_settings(reopen(home))["at"] == [(10, 0), (15, 0), (21, 0)]
    set_config(home, "notify.queue_report", {"enabled": True, "at": ["25:00"]})
    with pytest.raises(ConfigError):
        queue_view.report_settings(reopen(home))


def test_cli_ui_and_report_queue(world, home, fake, capsys, monkeypatch) -> None:
    _enable_feishu(home)
    out = run(capsys, "ui", "queue", "--person", "甲", "--viewer", "feishu:ou_jia0001")
    assert out["title"].startswith("POD 排队｜甲｜") and out["card"]["elements"]
    monkeypatch.setenv("DEERFLOW_CHANNEL_USER_ID", "ou_asker")
    out = run(capsys, "report", "queue", "--to-me")
    assert out["sent"]["sent"] is True
    assert [m["to"] for m in fake.feishu_sent] == ["ou_asker"]
    out = run(capsys, "report", "queue", "--notify")
    assert out["notified"]["sent"] is True and fake.feishu_sent[-1]["to"] == "oc_test"
    assert notify.CARD_ACTION_DASHBOARD in json.dumps(fake.feishu_cards[-1])
