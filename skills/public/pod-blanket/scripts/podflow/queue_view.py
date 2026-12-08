"""排队视图（2026-11-23，用户定，feature-plans/pod-fair-queue）：从裂变到套图，每个人每天上传的图走到哪了、还要排多久。

- 按「上传人 × 上传日」汇总（seed_uploaders / seeds.created_at 的本地日期，和 fair_order 一样）：传了几张、拆解策划中几张、
  裂变方向出完 / 总数 / 在出 / 排队、套图出完 / 选中 / 在出 / 等人工 / 排队，两段各自预计几点出完。只列今天和还有事在走的
  日子（只剩没进裂变的图的，最近两天才列）。待选几张只在 JSON 里（没勾的候选要点「选款完成」才清掉，不是排队）。
- 预计时间：按 fair_order 的规则排出整条队的先后（裂变是确认过的方向 + 选款里的修改，修改最先；套图是排着的），
  再按速度换成时间。速度取过去 PROFILE_DAYS 天里整小时都有排队的那些小时、按钟点取中位数，再乘最近 CALIBRATE_HOURS
  小时的实际快慢（今天比前几天同时段快 / 慢多少）；当前这一小时用最近 60 分钟（也要整段都有排队才算）；都没有时用名义速度。
  还在拆解策划的图按最近几天每张平均几个首轮方向、多久进队，先占上位置；之后还会来一轮二次大变化的图（有还会派生的原批次、
  拆解策划中的图）按最近每轮几个方向、在它前面的方向出完后 DERIVE_WAIT_MINUTES 分钟进队，也先占上位置（排两遍：
  第一遍不带二次大变化，估出每张图前面的方向几点出完）。
- 只读：和别的视图一样，bg.running 顺手把已经退出的后台任务记 failed。
- 卡片：单聊带「刷新」「打开工作台」；推送群（`--chat` 是 notify.push_group）过 notify.group_card 只留链接按钮；
  别的群只回一句话。
"""

from __future__ import annotations

import datetime as dt
import statistics
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import accumulate
from typing import Any
from zoneinfo import ZoneInfo

from . import (
    analyze_queue,
    bg,
    derive,
    fair_order,
    fixes,
    notify,
    scenes,
    state,
    uploaders,
    worker,
)
from .config import ConfigError
from .context import Ctx
from .stages.common import StageError
from .util import clip, iso, parse_iso, utcnow

# 看最近两周上传的图；更早的只在还有方向在排、在出，套图还在出时列
LOOKBACK_DAYS = 14
# 只剩没进裂变的图的日子，这几天内的才列
STALLED_DAYS = 2
# 速度、每张图几个方向、多久进队都看过去这几天
PROFILE_DAYS = 3
RECENT_MINUTES = 60
# 钟点曲线按最近这几小时（整段都有排队的）实际出完的快慢修正，倍数夹在 SCALE_RANGE 里；偏离 1 有 SCALE_SHOWN 才在标题行写
CALIBRATE_HOURS = 3
SCALE_RANGE = (0.4, 2.5)
SCALE_SHOWN = 0.15
# 小变化出完到二次大变化的方向进队（11-21 到 11-23 实测中位 16 分钟、p90 36 分钟）
DERIVE_WAIT_MINUTES = 20.0
# 方向在这么久内动过的参考图也看还会不会派生（小变化刚出完、二次大变化还没进队的）
DERIVE_RECENT_HOURS = 2
# 上传后这么久内还没有方向的算拆解策划中（后台进程还没起来也算）
FRESH_MINUTES = 90
# 看一个人时最多列几张参考图
SEEDS_SHOWN = 40
# 没有历史时：一个方向在一条工位上的耗时、一套套图在 mooya 上的耗时、每张图几个方向、多久进裂变队列
NOMINAL_JOB_MINUTES = 4.0
NOMINAL_SET_MINUTES = 25.0
DEFAULT_SEED_JOBS = 50
DEFAULT_ENTRY_MINUTES = 35.0
# 算到这么远还没轮到的写「两周以上」
HORIZON_DAYS = 14
NOBODY_NAME = "未登记上传人"
ME_WORDS = ("我", "我的", "自己", "本人")
ACTION_QUEUE = "pod_queue"
GROUP_ONLY_TEXT = "排队只在和我的单聊、「POD 推送」群里查"
RULE_TEXT = (
    "先出更早那天上传的，同一天按人轮流；预计按过去 3 天同时段的速度、再按最近 3 小时的实际快慢修正，"
    "含还没进队的二次大变化"
)
# 定时排队卡上一次发到哪个时刻（「2026-11-23 15:00」）
META_QUEUE_SLOT = "last_queue_slot"
ANALYZE_KINDS = ("analyze", "extract", "describe")
PLAN_KINDS = ("plan", "revise")
JOB_DONE = ("complete", "failed")
_WEEKDAYS = "一二三四五六日"


def _tz(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))


def _when(value: Any) -> dt.datetime | None:
    try:
        return parse_iso(value) if value else None
    except ValueError:
        return None


def _chunks(values: list[Any], size: int = 500):
    for i in range(0, len(values), size):
        yield values[i : i + size]


def _marks(values: list[Any] | tuple[Any, ...]) -> str:
    return ",".join("?" for _ in values)


# ---------------------------------------------------------------- 速度


@dataclass
class Speed:
    """一段队列的速度。by_hour：钟点 → 排满时每小时出完几个；recent：最近 60 分钟（整段都有排队才有）；fallback：没有这个
    钟点的数据时用；minutes：一件从开工到出完的典型耗时；last_hour：最近 60 分钟出完几个（不管排没排满）；
    scale：最近几小时实际出完 ÷ 钟点曲线在同一段的预期，往后的钟点都乘它（recent 不乘）；往快里修正时不超过最快那个钟点
    （或最近 60 分钟）——套图夜里本来就到 mooya 名额的顶，傍晚快了不等于夜里还能更快。"""

    by_hour: dict[int, float]
    recent: float | None
    fallback: float
    minutes: float
    last_hour: int
    tz: ZoneInfo
    scale: float = 1.0

    def rate(self, when: dt.datetime, *, current: bool) -> float:
        if current and self.recent:
            return self.recent
        hourly = self.by_hour.get(when.astimezone(self.tz).hour) or self.fallback
        if self.scale > 1 and self.by_hour:
            top = max(max(self.by_hour.values()), self.recent or 0.0)
            return min(hourly * self.scale, top)
        return hourly * self.scale

    def summary(self) -> dict[str, Any]:
        return {
            "by_hour": {h: round(v, 1) for h, v in sorted(self.by_hour.items())},
            "recent": self.recent,
            "fallback": round(self.fallback, 1),
            "minutes": round(self.minutes, 1),
            "last_hour": self.last_hour,
            "scale": round(self.scale, 2),
        }


def _floor_hour(when: dt.datetime) -> dt.datetime:
    return when.replace(minute=0, second=0, microsecond=0)


def _expected(
    by_hour: dict[int, float],
    fallback: float,
    begin: dt.datetime,
    end: dt.datetime,
    tz: ZoneInfo,
) -> float:
    """钟点曲线在 [begin, end) 这一段预期出完几个（跨整点的按各钟点分段算）。"""
    total, t = 0.0, begin
    while t < end:
        seg = min(_floor_hour(t) + dt.timedelta(hours=1), end)
        rate = by_hour.get(t.astimezone(tz).hour) or fallback
        total += rate * (seg - t).total_seconds() / 3600
        t = seg
    return total


def _profile(
    *,
    tz: ZoneInfo,
    spans: list[tuple[dt.datetime, dt.datetime]],
    finishes: list[dt.datetime],
    now: dt.datetime,
    nominal: float,
) -> tuple[dict[int, float], float | None, float, int, float]:
    """spans：证明「那段时间队里有活在等」的区间；finishes：出完（腾出位置）的时刻。一小时整段都被某个区间盖住才算排满，
    排满的小时按钟点取中位数；最近 CALIBRATE_HOURS 个整点小时只在那个钟点没有更早的样本时才用（不拿今天校准今天）。
    scale：截至现在的 CALIBRATE_HOURS 个一小时窗口里排满的那些，实际出完数 ÷ 钟点曲线在同一段的预期，夹在 SCALE_RANGE 里；
    没有出完过的样本（只有名义速度）或这几小时都没排满时为 1。返回 (by_hour, recent, fallback, last_hour, scale)。"""
    spans = sorted(spans)
    starts = [s for s, _ in spans]
    reach = list(accumulate((e for _, e in spans), max))
    done = sorted(finishes)

    def saturated(begin: dt.datetime, end: dt.datetime) -> bool:
        idx = bisect_right(starts, begin)
        return idx > 0 and reach[idx - 1] >= end

    def count(begin: dt.datetime, end: dt.datetime) -> int:
        return bisect_left(done, end) - bisect_left(done, begin)

    top = _floor_hour(now)
    samples: dict[int, list[int]] = defaultdict(list)
    fresh: dict[int, list[int]] = defaultdict(list)
    for k in range(PROFILE_DAYS * 24):
        end = top - dt.timedelta(hours=k)
        begin = end - dt.timedelta(hours=1)
        if saturated(begin, end):
            bucket = fresh if k < CALIBRATE_HOURS else samples
            bucket[begin.astimezone(tz).hour].append(count(begin, end))
    for hour, values in fresh.items():
        if hour not in samples:
            samples[hour] = values
    by_hour = {
        h: float(statistics.median(v))
        for h, v in samples.items()
        if statistics.median(v) > 0
    }
    every = [n for v in samples.values() for n in v if n > 0]
    fallback = max(float(statistics.median(every)) if every else nominal, 0.5)
    begin = now - dt.timedelta(minutes=RECENT_MINUTES)
    last_hour = count(begin, now + dt.timedelta(seconds=1))
    recent = float(last_hour) if last_hour and saturated(begin, now) else None
    actual = expected = 0.0
    for k in range(CALIBRATE_HOURS):
        end = now - dt.timedelta(hours=k)
        begin = end - dt.timedelta(hours=1)
        if saturated(begin, end):
            actual += count(begin, end)
            expected += _expected(by_hour, fallback, begin, end, tz)
    scale = 1.0
    if every and expected > 0:
        low, high = SCALE_RANGE
        scale = min(max(actual / expected, low), high)
    return by_hour, recent, fallback, last_hour, scale


def job_speed(
    ctx: Ctx, now: dt.datetime, lanes: int, waiting: set[str] | None = None
) -> Speed:
    """裂变出图的速度：出完（complete / failed）的方向数；排满的证明是方向从建出来到出完（还没出完的到现在）盖满整小时。
    waiting 给了时，就绪的方向只认在里面的（确认过的方向和修改：worker 真会领的，旧批次里没人领的不算排满）。"""
    since = iso(_floor_hour(now) - dt.timedelta(days=PROFILE_DAYS, hours=1))
    spans, finishes = [], []
    for r in ctx.db.q(
        "SELECT job_id, status, created_at, updated_at FROM jobs"
        " WHERE (status IN ('complete', 'failed') AND updated_at >= ?) OR status IN ('ready', 'running')",
        (since,),
    ):
        created, updated = _when(r["created_at"]), _when(r["updated_at"])
        if not created:
            continue
        if r["status"] in JOB_DONE:
            if updated:
                finishes.append(updated)
                # 失败的可能在后台长重试里等了很久，不拿它证明排满
                if r["status"] == "complete":
                    spans.append((created, updated))
        elif r["status"] == "running" or waiting is None or r["job_id"] in waiting:
            spans.append((created, now))
    tz = _tz(ctx)
    by_hour, recent, fallback, last_hour, scale = _profile(
        tz=tz,
        spans=spans,
        finishes=finishes,
        now=now,
        nominal=lanes * 60 / NOMINAL_JOB_MINUTES,
    )
    speed = Speed(by_hour, recent, fallback, 0.0, last_hour, tz, scale)
    current = speed.rate(now, current=True)
    speed.minutes = min(max(lanes * 60 / max(current, 0.5), 1.0), 120.0)
    return speed


def set_speed(ctx: Ctx, now: dt.datetime, capacity: int) -> Speed:
    """套图的速度：出完（交过 mooya、有 finished_at）的套数；排满的证明是有一套从入队到交出去（还没交的到现在）盖满整小时。"""
    since = iso(_floor_hour(now) - dt.timedelta(days=PROFILE_DAYS, hours=1))
    spans, finishes, took, recent_took = [], [], [], []
    cutoff = now - dt.timedelta(hours=3)
    for r in ctx.db.q(
        "SELECT status, created_at, submitted_at, finished_at FROM scene_sets"
        " WHERE submitted_at >= ? OR finished_at >= ? OR status = 'queued'",
        (since, since),
    ):
        created = _when(r["created_at"])
        submitted, finished = _when(r["submitted_at"]), _when(r["finished_at"])
        if created and (submitted or r["status"] == "queued"):
            spans.append((created, submitted or now))
        if submitted and finished:
            finishes.append(finished)
            took.append((finished, (finished - submitted).total_seconds() / 60))
            if finished >= cutoff:
                recent_took.append(took[-1][1])
    sample = (
        recent_took if len(recent_took) >= 5 else [m for _, m in sorted(took)[-50:]]
    )
    minutes = min(
        max(float(statistics.median(sample)) if sample else NOMINAL_SET_MINUTES, 3.0),
        240.0,
    )
    tz = _tz(ctx)
    by_hour, recent, fallback, last_hour, scale = _profile(
        tz=tz, spans=spans, finishes=finishes, now=now, nominal=capacity * 60 / minutes
    )
    return Speed(by_hour, recent, fallback, minutes, last_hour, tz, scale)


def start_times(
    count: int, *, free: int, speed: Speed, now: dt.datetime
) -> list[dt.datetime | None]:
    """按先后排好的 count 件各自几点开工：前 free 件马上开工，之后每出完一件开工下一件，出完的速度按钟点；
    算到 HORIZON_DAYS 天后还没轮到的为 None。"""
    out: list[dt.datetime | None] = []
    horizon = now + dt.timedelta(days=HORIZON_DAYS)
    t, seg_end, current, done = now, _floor_hour(now) + dt.timedelta(hours=1), True, 0.0
    for i in range(count):
        if i < free:
            out.append(now)
            continue
        need = i - free + 1
        while t <= horizon:
            rate = max(speed.rate(t, current=current), 0.1)
            room = rate * (seg_end - t).total_seconds() / 3600
            if done + room >= need:
                t += dt.timedelta(hours=(need - done) / rate)
                done = float(need)
                break
            done += room
            t, seg_end, current = seg_end, seg_end + dt.timedelta(hours=1), False
        if t > horizon:
            out.extend([None] * (count - i))
            break
        out.append(t)
    return out


# ---------------------------------------------------------------- 取数


@dataclass
class Seed:
    seed_id: str
    uploaded_at: str
    day: str
    person: str
    name: str | None
    status: str
    rights: str
    jobs: Counter = field(default_factory=Counter)
    first_job_at: str | None = None
    last_job_at: str | None = None
    # 已经建出来的方向里属于二次批次的
    derived_jobs: int = 0
    waiting: int = 0
    pending: int = 0
    analyzing: bool = False
    virtual: int = 0
    # 还没进队、按最近每轮几个先占位的二次大变化
    derived: int = 0
    selected: int = 0
    scenes: Counter = field(default_factory=Counter)
    fission_eta: dt.datetime | None = None
    fission_unknown: bool = False
    scenes_eta: dt.datetime | None = None
    scenes_unknown: bool = False

    @property
    def jobs_total(self) -> int:
        return sum(self.jobs.values())

    @property
    def jobs_done(self) -> int:
        return sum(self.jobs[s] for s in JOB_DONE)

    @property
    def running(self) -> int:
        return self.jobs["running"]

    @property
    def restricted(self) -> bool:
        return self.rights == "restricted" or self.status == "blocked"

    @property
    def stalled(self) -> bool:
        """没有方向、也没在拆解策划（拆解失败、策划没出方向、参考图待确认）。"""
        return not self.jobs_total and not self.analyzing and not self.restricted

    @property
    def busy(self) -> bool:
        """还有事在走：拆解策划、方向在排 / 在出、套图在排 / 在出 / 等人工。"""
        return bool(
            self.analyzing
            or self.waiting
            or self.running
            or self.scenes["busy"]
            or self.scenes["queued"]
            or self.scenes["parked"]
        )

    def later(self, attr: str, when: dt.datetime) -> None:
        current = getattr(self, attr)
        if current is None or when > current:
            setattr(self, attr, when)


def _active_seed_ids(ctx: Ctx, pending: list[str]) -> set[str]:
    """还有方向在排、在出，或套图还在出的参考图（不管多早传的）。"""
    out: set[str] = set()
    for chunk in _chunks(pending):
        out |= {
            r["seed_id"]
            for r in state.rows_of(
                ctx.db,
                f"{state.JOB_SEED_SQL} WHERE j.job_id IN ({_marks(chunk)})",
                tuple(chunk),
            )
            if r["seed_id"]
        }
    out |= {
        r["seed_id"]
        for r in state.rows_of(
            ctx.db, f"{state.JOB_SEED_SQL} WHERE j.status = 'running'"
        )
        if r["seed_id"]
    }
    out |= {
        r["seed_id"]
        for r in ctx.db.q(
            f"SELECT DISTINCT seed_id FROM scene_sets WHERE status IN ({_marks(scenes.ACTIVE)})",
            scenes.ACTIVE,
        )
    }
    return out


def _load_seeds(ctx: Ctx, now: dt.datetime, active: set[str]) -> dict[str, Seed]:
    """最近两周（再加上还有事在走的更早几天）每张参考图：上传人、上传日、方向各状态几个、待选几张。"""
    tz = str(ctx.setting("timezone", "Asia/Shanghai"))
    since = now - dt.timedelta(days=LOOKBACK_DAYS)
    for chunk in _chunks(sorted(active)):
        for r in ctx.db.q(
            f"SELECT created_at FROM seeds WHERE seed_id IN ({_marks(chunk)})",
            tuple(chunk),
        ):
            when = _when(r["created_at"])
            if when and when < since:
                since = when
    # 从那一天的零点起整天都取：「传了几张」算整天
    since_iso = iso(
        since.astimezone(_tz(ctx)).replace(hour=0, minute=0, second=0, microsecond=0)
    )
    out: dict[str, Seed] = {}
    for r in ctx.db.q(
        "SELECT s.seed_id, s.created_at, s.status, s.rights_status, u.open_id, n.name FROM seeds s"
        " LEFT JOIN seed_uploaders u ON u.seed_id = s.seed_id"
        " LEFT JOIN seed_names n ON n.seed_id = s.seed_id"
        " WHERE s.created_at >= ?",
        (since_iso,),
    ):
        out[r["seed_id"]] = Seed(
            seed_id=r["seed_id"],
            uploaded_at=r["created_at"],
            day=fair_order.local_day(r["created_at"], tz),
            person=r["open_id"] or fair_order.NOBODY,
            name=r["name"],
            status=r["status"] or "",
            rights=r["rights_status"] or "",
        )
    if not out:
        return out
    for r in ctx.db.q(
        "SELECT f.seed_id, j.status, COUNT(*) AS n, MIN(j.created_at) AS first, MAX(j.updated_at) AS last,"
        " COUNT(d.batch_id) AS derived FROM jobs j"
        " JOIN batches b ON b.batch_id = j.batch_id"
        " JOIN families f ON f.family_id = b.family_id AND f.family_version = b.family_version"
        " JOIN seeds s ON s.seed_id = f.seed_id"
        " LEFT JOIN (SELECT DISTINCT batch_id FROM derived_rounds WHERE batch_id IS NOT NULL) d"
        " ON d.batch_id = j.batch_id"
        " WHERE s.created_at >= ? GROUP BY f.seed_id, j.status",
        (since_iso,),
    ):
        seed = out.get(r["seed_id"])
        if seed:
            seed.jobs[r["status"]] += int(r["n"])
            seed.derived_jobs += int(r["derived"] or 0)
            if r["first"] and (
                seed.first_job_at is None or r["first"] < seed.first_job_at
            ):
                seed.first_job_at = r["first"]
            if r["last"] and (seed.last_job_at is None or r["last"] > seed.last_job_at):
                seed.last_job_at = r["last"]
    for r in ctx.db.q(
        "SELECT f.seed_id, COUNT(*) AS n FROM reviews r JOIN assets a ON a.asset_id = r.subject_id"
        " JOIN jobs j ON j.job_id = a.job_id JOIN batches b ON b.batch_id = j.batch_id"
        " JOIN families f ON f.family_id = b.family_id AND f.family_version = b.family_version"
        " JOIN seeds s ON s.seed_id = f.seed_id"
        " WHERE r.subject_type = 'asset_selection' AND r.status = 'open' AND s.created_at >= ? GROUP BY f.seed_id",
        (since_iso,),
    ):
        if r["seed_id"] in out:
            out[r["seed_id"]].pending = int(r["n"])
    return out


def _scene_state(status: str) -> str:
    if status in scenes.OK_FINAL:
        return "done"
    if status in scenes.BUSY:
        return "busy"
    if status in scenes.PARKED:
        return "parked"
    if status == "queued":
        return "queued"
    return "failed"


def _attach_scenes(ctx: Ctx, seeds: dict[str, Seed]) -> None:
    """每张参考图选中几款、每款最近一套套图在什么状态（没交过的算 missing）。"""
    if not scenes.enabled(ctx) or not seeds:
        return
    approved: dict[str, str] = {}
    for chunk in _chunks(sorted(seeds)):
        for a in ctx.db.q(
            "SELECT a.asset_id, f.seed_id FROM assets a JOIN variants v ON v.variant_id = a.variant_id"
            " JOIN families f ON f.family_id = v.family_id AND f.family_version = v.family_version"
            f" WHERE a.human_decision = 'approved' AND a.status = 'archived' AND f.seed_id IN ({_marks(chunk)})",
            tuple(chunk),
        ):
            approved[a["asset_id"]] = a["seed_id"]
    latest = scenes.latest_sets(ctx, list(approved))
    for asset_id, seed_id in approved.items():
        seed = seeds[seed_id]
        seed.selected += 1
        row = latest.get(asset_id)
        seed.scenes[_scene_state(row["status"]) if row else "missing"] += 1


def _mark_analyzing(ctx: Ctx, seeds: dict[str, Seed], now: dt.datetime) -> None:
    """没有方向的参考图：后台在拆解 / 提取图案 / 写画面描述 / 策划、在排队拆解，或刚传上来，算拆解策划中。"""
    running = bg.running(ctx)
    busy = {t["subject"] for t in running if t["kind"] in ANALYZE_KINDS}
    busy |= analyze_queue.queued_ids(ctx)
    families = sorted(
        {t["subject"] for t in running if t["kind"] in PLAN_KINDS and t["subject"]}
    )
    if families:
        busy |= {
            r["seed_id"]
            for r in ctx.db.q(
                f"SELECT DISTINCT seed_id FROM families WHERE family_id IN ({_marks(families)})",
                tuple(families),
            )
        }
    fresh = now - dt.timedelta(minutes=FRESH_MINUTES)
    for seed in seeds.values():
        if seed.jobs_total or seed.restricted:
            continue
        uploaded = _when(seed.uploaded_at)
        seed.analyzing = seed.seed_id in busy or bool(uploaded and uploaded >= fresh)


# ---------------------------------------------------------------- 排队先后与预计时间


def _history(seeds: dict[str, Seed], now: dt.datetime) -> tuple[float, float]:
    """最近几天传的图（传了 6 小时以上、已经有方向的）：每张平均几个首轮方向（二次大变化另算）、上传后多久进队（分钟）。"""
    begin, end = now - dt.timedelta(days=PROFILE_DAYS), now - dt.timedelta(hours=6)
    counts, delays = [], []
    for seed in seeds.values():
        uploaded, first = _when(seed.uploaded_at), _when(seed.first_job_at)
        if not (uploaded and first and begin <= uploaded <= end and seed.jobs_total):
            continue
        counts.append(max(seed.jobs_total - seed.derived_jobs, 1))
        delays.append(max((first - uploaded).total_seconds() / 60, 0.0))
    jobs = float(statistics.median(counts)) if counts else float(DEFAULT_SEED_JOBS)
    entry = float(statistics.median(delays)) if delays else DEFAULT_ENTRY_MINUTES
    return jobs, entry


def _line(
    order: str,
    fix_items: list[fair_order.Item],
    rest: list[fair_order.Item],
    running: Counter,
    lanes: int,
) -> list[fair_order.Item]:
    """整条裂变队的先后：修改最先，其余按领取顺序。"""
    if order in ("fair", "fifo"):
        # 旧的两种顺序：这里按进队先后近似
        return [
            *sorted(fix_items, key=lambda i: (i.arrived, i.rank)),
            *sorted(rest, key=lambda i: (i.arrived, i.rank)),
        ]
    first = fair_order.ordered(fix_items, running, capacity=lanes)
    return first + fair_order.ordered(
        rest, running + Counter(it.person for it in first), capacity=lanes
    )


def _finishes(
    line: list[fair_order.Item], *, free: int, speed: Speed, now: dt.datetime
) -> tuple[dict[str, dt.datetime], set[str]]:
    """按先后换成时间：每张参考图排着的最后一个几点出完（占位的不早于它进队），两周内轮不到的参考图另列。"""
    done: dict[str, dt.datetime] = {}
    unknown: set[str] = set()
    for it, start in zip(
        line, start_times(len(line), free=free, speed=speed, now=now), strict=True
    ):
        if start is None:
            unknown.add(it.seed_id)
            continue
        arrive = (
            (it.payload or {}).get("arrive") if isinstance(it.payload, dict) else None
        )
        if isinstance(arrive, dt.datetime) and arrive > start:
            start = arrive
        finish = start + dt.timedelta(minutes=speed.minutes)
        if it.seed_id not in done or finish > done[it.seed_id]:
            done[it.seed_id] = finish
    return done, unknown


def _derived_items(
    ctx: Ctx,
    seeds: dict[str, Seed],
    done: dict[str, dt.datetime],
    speed: Speed,
    now: dt.datetime,
) -> list[fair_order.Item]:
    """还没进队的二次大变化先占位：有还会派生的原批次的参考图（在排、在出，或方向刚动过的）和拆解策划中的图
    （新批次都按换主体规则策划），各按最近每轮几个方向，在它前面的方向（done 是第一遍的结果）出完后
    DERIVE_WAIT_MINUTES 分钟进队；个数记在 seed.derived。"""
    if not derive.enabled(ctx):
        return []
    touched = now - dt.timedelta(hours=DERIVE_RECENT_HOURS)
    watch = [
        s.seed_id
        for s in seeds.values()
        if s.waiting
        or s.running
        or ((_when(s.last_job_at) or touched) > touched and s.jobs_total)
    ]
    later = derive.pending_seeds(ctx, watch) | {
        s.seed_id for s in seeds.values() if s.analyzing
    }
    later &= set(seeds)
    if not later:
        return []
    size = derive.typical_round(ctx, iso(now - dt.timedelta(days=PROFILE_DAYS)))
    out: list[fair_order.Item] = []
    for seed_id in sorted(later):
        seed = seeds[seed_id]
        base = max(done.get(seed_id, now), now)
        if seed.running:
            base = max(base, now + dt.timedelta(minutes=speed.minutes / 2))
        arrive = base + dt.timedelta(minutes=DERIVE_WAIT_MINUTES)
        seed.derived = size
        out += [
            fair_order.Item(
                key=f"{seed_id}#d{k}",
                seed_id=seed_id,
                day=seed.day,
                person=seed.person,
                uploaded_at=seed.uploaded_at,
                arrived=iso(arrive),
                payload={"arrive": arrive},
            )
            for k in range(size)
        ]
    return out


def _fission(
    ctx: Ctx,
    seeds: dict[str, Seed],
    pending: list[str],
    fixing: set[str],
    now: dt.datetime,
) -> dict[str, Any]:
    """裂变出图：排出先后，给每张参考图记预计出完时间；返回总数、速度、还没进队的二次大变化几个。"""
    tz = str(ctx.setting("timezone", "Asia/Shanghai"))
    lanes = max(1, int(ctx.setting("batch.workers", 1) or 1))
    speed = job_speed(ctx, now, lanes, set(pending))
    items: list[fair_order.Item] = []
    for chunk in _chunks(pending):
        items += state.job_items(
            ctx.db, f"j.job_id IN ({_marks(chunk)})", tuple(chunk), tz=tz
        )
    for it in items:
        if it.seed_id in seeds:
            seeds[it.seed_id].waiting += 1
    running = state.running_by_person(ctx.db)
    per_seed, entry = _history(seeds, now)
    virtual: list[fair_order.Item] = []
    for seed in seeds.values():
        if not seed.analyzing:
            continue
        arrive = max(
            (_when(seed.uploaded_at) or now) + dt.timedelta(minutes=entry), now
        )
        seed.virtual = max(1, round(per_seed))
        virtual += [
            fair_order.Item(
                key=f"{seed.seed_id}#{k}",
                seed_id=seed.seed_id,
                day=seed.day,
                person=seed.person,
                uploaded_at=seed.uploaded_at,
                arrived=iso(arrive),
                payload={"arrive": arrive},
            )
            for k in range(seed.virtual)
        ]
    order = str(ctx.setting("batch.queue_order", fair_order.ORDER) or fair_order.ORDER)
    fix_items = [it for it in items if it.key in fixing]
    rest = [it for it in items if it.key not in fixing] + virtual
    paused = ctx.db.get_meta("paused") == "1"
    if not paused:
        free = max(0, lanes - sum(running.values()))
        line = _line(order, fix_items, rest, running, lanes)
        done, unknown = _finishes(line, free=free, speed=speed, now=now)
        extra = _derived_items(ctx, seeds, done, speed, now)
        if extra:
            line = _line(order, fix_items, rest + extra, running, lanes)
            done, unknown = _finishes(line, free=free, speed=speed, now=now)
        for seed_id, finish in done.items():
            if seed_id in seeds:
                seeds[seed_id].later("fission_eta", finish)
        for seed_id in unknown:
            if seed_id in seeds:
                seeds[seed_id].fission_unknown = True
        for seed in seeds.values():
            if seed.running:
                seed.later("fission_eta", now + dt.timedelta(minutes=speed.minutes / 2))
    return {
        "waiting": len(items),
        "running": sum(running.values()),
        "derived": sum(s.derived for s in seeds.values() if not s.analyzing),
        "lanes": lanes,
        "paused": paused,
        "order": order,
        "speed": speed,
    }


def _scenes(
    ctx: Ctx, seeds: dict[str, Seed], now: dt.datetime
) -> dict[str, Any] | None:
    """套图：排着的按交 mooya 的先后，给每张参考图记预计出完时间；返回总数、速度。关着套图时为 None。"""
    if not scenes.enabled(ctx):
        return None
    capacity = max(1, int(ctx.setting("scenes.max_in_flight", 2) or 1))
    speed = set_speed(ctx, now, capacity)
    queued = scenes._rows(ctx, ("queued",))
    busy = scenes._rows(ctx, scenes.BUSY)
    parked = scenes._rows(ctx, scenes.PARKED)
    items = scenes.queue_items(ctx, queued)
    if scenes.queue_order(ctx) != "fifo":
        items = fair_order.ordered(
            items, scenes.busy_by_person(ctx, busy), capacity=capacity
        )
    free = max(0, capacity - len(busy))
    for it, start in zip(
        items, start_times(len(items), free=free, speed=speed, now=now), strict=True
    ):
        seed = seeds.get(it.seed_id)
        if not seed:
            continue
        if start is None:
            seed.scenes_unknown = True
            continue
        seed.later("scenes_eta", start + dt.timedelta(minutes=speed.minutes))
    for row in busy:
        seed = seeds.get(row["seed_id"])
        if seed:
            submitted = _when(row["submitted_at"]) or now
            seed.later(
                "scenes_eta",
                max(
                    submitted + dt.timedelta(minutes=speed.minutes),
                    now + dt.timedelta(minutes=5),
                ),
            )
    return {
        "queued": len(queued),
        "busy": len(busy),
        "parked": len(parked),
        "capacity": capacity,
        "order": scenes.queue_order(ctx),
        "speed": speed,
        "service_error": scenes._service_backoff(ctx),
    }


# ---------------------------------------------------------------- 文字


def _clock(when: dt.datetime, now: dt.datetime, tz: ZoneInfo) -> str:
    local, today = when.astimezone(tz), now.astimezone(tz).date()
    if local.date() == today:
        return f"{local:%H:%M}"
    if local.date() == today + dt.timedelta(days=1):
        return f"明天 {local:%H:%M}"
    return f"{local:%m-%d %H:%M}"


def _span(minutes: float) -> str:
    if minutes < 60:
        return f"约 {max(1, round(minutes))} 分钟"
    hours = minutes / 60
    if hours < 48:
        return f"约 {f'{hours:.1f}'.removesuffix('.0')} 小时"
    return f"约 {f'{hours / 24:.1f}'.removesuffix('.0')} 天"


def eta_text(
    when: dt.datetime | None, now: dt.datetime, tz: ZoneInfo, *, unknown: bool = False
) -> str:
    """「预计 20:10 出完（约 1.5 小时）」；排到两周以后写「预计两周以上」。"""
    if unknown or when is None:
        return "预计两周以上"
    minutes = max((when - now).total_seconds() / 60, 1)
    return f"预计 {_clock(when, now, tz)} 出完（{_span(minutes)}）"


def day_label(day: str) -> str:
    when = dt.date.fromisoformat(day)
    return f"{when:%m-%d} 周{_WEEKDAYS[when.weekday()]}"


class _Writer:
    """按一组参考图写各段进度（一天一个人的一组，或一张）。"""

    def __init__(self, now: dt.datetime, tz: ZoneInfo, paused: bool) -> None:
        self.now, self.tz, self.paused = now, tz, paused

    def fission(self, seeds: list[Seed]) -> str | None:
        total = sum(s.jobs_total for s in seeds)
        done = sum(s.jobs_done for s in seeds)
        waiting = sum(s.waiting for s in seeds)
        running = sum(s.running for s in seeds)
        virtual = sum(s.virtual for s in seeds if s.analyzing)
        # 拆解策划中的图本来就不写个数，它们占位的二次大变化也不写
        later = sum(s.derived for s in seeds if not s.analyzing)
        stuck = total - done - waiting - running
        if not (waiting or running or virtual or later):
            if not total:
                return None
            return "裂变出完" + (f"（卡住 {stuck} 个）" if stuck > 0 else "")
        parts = [
            f"{label} {n}"
            for label, n in (("在出", running), ("排队", waiting), ("卡住", stuck))
            if n > 0
        ]
        if later:
            parts.append(f"二次大变化约 {later} 个待进队")
        text = "裂变"
        if total:
            text += f" {done}/{total}" + (f"（{'、'.join(parts)}）" if parts else " ")
        if self.paused:
            return text.rstrip() + " 流水线已暂停"
        when = max((s.fission_eta for s in seeds if s.fission_eta), default=None)
        return text + eta_text(
            when, self.now, self.tz, unknown=any(s.fission_unknown for s in seeds)
        )

    def scenes(self, seeds: list[Seed]) -> str | None:
        selected = sum(s.selected for s in seeds)
        if not selected:
            return None
        count: Counter[str] = Counter()
        for s in seeds:
            count.update(s.scenes)
        labels = (
            ("busy", "在出"),
            ("queued", "排队"),
            ("parked", "等人工"),
            ("failed", "没出成"),
            ("missing", "未交"),
        )
        parts = [f"{label} {count[key]}" for key, label in labels if count[key]]
        if not parts:
            return f"套图出完 {count['done']} 款"
        text = f"套图 {count['done']}/{selected}（{'、'.join(parts)}）"
        if count["busy"] or count["queued"]:
            when = max((s.scenes_eta for s in seeds if s.scenes_eta), default=None)
            text += eta_text(
                when, self.now, self.tz, unknown=any(s.scenes_unknown for s in seeds)
            )
        return text

    def parts(self, seeds: list[Seed], *, single: bool = False) -> list[str]:
        out = []
        if single:
            seed = seeds[0]
            if seed.analyzing:
                out.append("拆解策划中")
            elif seed.restricted:
                out.append("授权受限")
            elif seed.stalled:
                out.append("没进裂变（原因看工作台任务列表）")
        else:
            for label, n in (
                ("拆解策划中 {} 张", sum(1 for s in seeds if s.analyzing)),
                ("授权受限 {} 张", sum(1 for s in seeds if s.restricted)),
                ("{} 张没进裂变", sum(1 for s in seeds if s.stalled)),
            ):
                if n:
                    out.append(label.format(n))
        # 待选不写：没勾的候选要点「选款完成」才清掉，一直挂着几百上千张，不是排队
        for text in (self.fission(seeds), self.scenes(seeds)):
            if text:
                out.append(text)
        return out


@dataclass
class Group:
    person: str
    day: str
    seeds: list[Seed]

    def shown(self, today: str, recent: str) -> bool:
        """今天传的、还有事在走的日子都列；只剩没进裂变的图，最近两天的才列。"""
        if self.day == today or any(s.busy for s in self.seeds):
            return True
        return self.day >= recent and any(s.stalled for s in self.seeds)

    def latest(self, attr: str) -> str | None:
        values = [getattr(s, attr) for s in self.seeds if getattr(s, attr)]
        return iso(max(values)) if values else None

    def summary(self, name: str | None) -> dict[str, Any]:
        count: Counter[str] = Counter()
        for s in self.seeds:
            count.update(s.scenes)
        return {
            "person": self.person,
            "name": name,
            "day": self.day,
            "uploaded": len(self.seeds),
            "analyzing": sum(1 for s in self.seeds if s.analyzing),
            "jobs": {
                "total": sum(s.jobs_total for s in self.seeds),
                "done": sum(s.jobs_done for s in self.seeds),
                "running": sum(s.running for s in self.seeds),
                "waiting": sum(s.waiting for s in self.seeds),
            },
            "derived_pending": sum(s.derived for s in self.seeds if not s.analyzing),
            "pending_selection": sum(s.pending for s in self.seeds),
            "scenes": {
                "selected": sum(s.selected for s in self.seeds),
                **{
                    k: count[k]
                    for k in ("done", "busy", "queued", "parked", "failed", "missing")
                },
            },
            "fission_eta": self.latest("fission_eta"),
            "scenes_eta": self.latest("scenes_eta"),
        }


# ---------------------------------------------------------------- 认人


def _names(ctx: Ctx, people: set[str]) -> dict[str, str]:
    return {
        p: NOBODY_NAME
        if p == fair_order.NOBODY
        else (uploaders.cached_name(ctx, p) or f"…{p[-4:]}")
        for p in people
    }


def _known_people(ctx: Ctx) -> dict[str, str]:
    """认得出名字的上传人：{open_id: 姓名}（通讯录取到的 + table.uploader_names 手填的）。"""
    out = {
        r["open_id"]: r["name"]
        for r in ctx.db.q("SELECT open_id, name FROM uploaders WHERE name IS NOT NULL")
    }
    manual = ctx.setting(uploaders.NAMES_SETTING) or {}
    if isinstance(manual, dict):
        out.update({str(k): str(v) for k, v in manual.items() if v})
    return out


def resolve_person(
    ctx: Ctx, text: str | None, viewer: str | None
) -> tuple[str | None, str | None]:
    """--person 认成 open_id：「我」= 看的人；ou_… 原样；名字先全等、再包含。返回 (open_id, 认不出时的说明)。"""
    from . import table_links  # 选款表链接依赖不少模块，用时再导入

    value = str(text or "").strip()
    if not value:
        return None, None
    if value in ME_WORDS:
        me = table_links.viewer_open_id(viewer)
        return (me, None) if me else (None, "认不出你是谁：「我的排队」要在飞书里问我")
    if value.removeprefix("feishu:").startswith("ou_"):
        plain = table_links.viewer_open_id(value)
        return (
            (plain, None) if plain else (None, f"「{clip(value, 30)}」不是飞书 open_id")
        )
    people = _known_people(ctx)
    exact = [p for p, n in people.items() if n == value]
    if len(exact) == 1:
        return exact[0], None
    fuzzy = exact or [p for p, n in people.items() if value in n or n in value]
    if len(fuzzy) == 1:
        return fuzzy[0], None
    if fuzzy:
        return (
            None,
            f"「{value}」对上了几个人：{'、'.join(sorted({people[p] for p in fuzzy}))}，写全名",
        )
    known = "、".join(sorted(set(people.values()))) or "（还没有）"
    return None, f"没找到「{value}」：认得的人有 {known}"


# ---------------------------------------------------------------- 对外


def build(
    ctx: Ctx,
    *,
    person: str | None = None,
    viewer: str | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """排队视图：总览（每人每天一行）或一个人（细到每张参考图）。预计时间都按整条队算。"""
    now = now or utcnow()
    who, problem = resolve_person(ctx, person, viewer)
    fixing = {f["job_id"] for f in fixes.pending(ctx)}
    pending = worker.chosen_jobs(ctx)
    seeds = _load_seeds(ctx, now, _active_seed_ids(ctx, pending))
    _mark_analyzing(ctx, seeds, now)
    _attach_scenes(ctx, seeds)
    fission = _fission(ctx, seeds, pending, fixing, now)
    scene = _scenes(ctx, seeds, now)
    tz = _tz(ctx)
    local = now.astimezone(tz)
    today = local.date().isoformat()
    recent = (local.date() - dt.timedelta(days=STALLED_DAYS)).isoformat()
    buckets: dict[tuple[str, str], list[Seed]] = defaultdict(list)
    for seed in seeds.values():
        buckets[(seed.person, seed.day)].append(seed)
    groups = [
        Group(p, d, sorted(v, key=lambda s: (s.uploaded_at, s.seed_id)))
        for (p, d), v in sorted(buckets.items(), key=lambda kv: kv[0][1])
    ]
    groups = [g for g in groups if g.shown(today, recent)]
    names = _names(ctx, {g.person for g in groups} | ({who} if who else set()))
    writer = _Writer(now, tz, fission["paused"])
    lines = _header(fission, scene)
    title = f"POD 排队｜{local:%m-%d %H:%M}"
    if problem:
        lines += ["", problem]
    elif who:
        title = f"POD 排队｜{names[who]}｜{local:%m-%d %H:%M}"
        lines += _person_lines(writer, [g for g in groups if g.person == who])
    else:
        body: list[str] = []
        for p in sorted(
            {g.person for g in groups},
            key=lambda p: (p == fair_order.NOBODY, names[p], p),
        ):
            body += ["", f"**{names[p]}**"]
            for g in (g for g in groups if g.person == p):
                parts = writer.parts(g.seeds) or ["都出完了"]
                body.append(
                    f"- {day_label(g.day)} 传 {len(g.seeds)} 张：{' · '.join(parts)}"
                )
        lines += (
            body + ["", "发「排队 名字」看一个人每张图的进度"]
            if body
            else ["", "现在没有在排、在出的图"]
        )
    empty = not (
        fission["waiting"]
        or fission["running"]
        or (scene and (scene["queued"] or scene["busy"]))
    )
    return {
        "title": title,
        "lines": lines,
        "empty": empty,
        "person": {"open_id": who, "name": names[who]} if who and not problem else None,
        "problem": problem,
        "fission": {
            **{k: v for k, v in fission.items() if k != "speed"},
            "speed": fission["speed"].summary(),
        },
        "scenes": None
        if scene is None
        else {
            **{k: v for k, v in scene.items() if k != "speed"},
            "speed": scene["speed"].summary(),
        },
        "groups": [g.summary(names.get(g.person)) for g in groups],
        "generated_at": iso(now),
    }


def _pace(speed: Speed) -> str:
    """今天比前几天同时段快 / 慢得明显（修正倍数偏离 1 有 SCALE_SHOWN）时：「 · 比前几天同时段慢 45%」。"""
    diff = speed.scale - 1
    if abs(diff) < SCALE_SHOWN:
        return ""
    return f" · 比前几天同时段{'慢' if diff < 0 else '快'} {round(abs(diff) * 100)}%"


def _header(fission: dict[str, Any], scene: dict[str, Any] | None) -> list[str]:
    later = fission.get("derived") or 0
    head = (
        f"**裂变出图**：排队 {fission['waiting']:,} 个方向"
        + (f"（另有约 {later:,} 个二次大变化待进队）" if later else "")
        + f" · 在出 {fission['running']}"
        f" · 最近 1 小时出完 {fission['speed'].last_hour} 个{_pace(fission['speed'])}"
    )
    lines = [head + (" · 流水线已暂停" if fission["paused"] else "")]
    if scene is not None:
        text = f"**套图**：排队 {scene['queued']:,} 款 · 在出 {scene['busy']}"
        if scene["parked"]:
            text += f" · 等人工 {scene['parked']}"
        text += (
            f" · 最近 1 小时出完 {scene['speed'].last_hour} 套{_pace(scene['speed'])}"
        )
        if scene["service_error"]:
            text += " · mooya 配置出错，暂停交单"
        lines.append(text)
    lines.append(RULE_TEXT)
    return lines


def _person_lines(writer: _Writer, groups: list[Group]) -> list[str]:
    if not groups:
        return ["", "这个人现在没有在排、在出的图（今天也没传）"]
    lines: list[str] = []
    shown = 0
    for g in groups:
        parts = writer.parts(g.seeds) or ["都出完了"]
        lines += [
            "",
            f"**{day_label(g.day)} 传 {len(g.seeds)} 张**：{' · '.join(parts)}",
        ]
        quiet = 0
        for seed in g.seeds:
            if not (seed.busy or seed.stalled) or shown >= SEEDS_SHOWN:
                quiet += 1
                continue
            label = seed.seed_id + (f" {clip(seed.name, 16)}" if seed.name else "")
            lines.append(
                f"- {label}：{' · '.join(writer.parts([seed], single=True)) or '都出完了'}"
            )
            shown += 1
        if quiet:
            lines.append(f"- 另 {quiet} 张出完了或没有要处理的")
    return lines


def card(view: dict[str, Any], *, group: bool = False) -> dict[str, Any]:
    """排队卡：单聊带「刷新」「打开工作台」；推送群过 group_card（没有链接按钮，整行去掉）。"""
    refresh: dict[str, Any] = {"action": ACTION_QUEUE}
    if view.get("person"):
        # 刷新按 open_id 认人（姓名可能取不到、以后可能重名）
        refresh["person"] = view["person"]["open_id"]
    out = notify.pod_card(
        view["title"],
        view["lines"],
        level="attention" if view.get("problem") else "normal",
        buttons=[
            ("刷新", refresh, "primary"),
            ("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default"),
        ],
    )
    return notify.group_card(out) if group else out


def fallback_text(view: dict[str, Any]) -> str:
    return "\n".join(
        [view["title"], *(line.replace("**", "") for line in view["lines"])]
    )


def chat_allowed(ctx: Ctx, chat_id: str | None) -> bool | None:
    """群里查排队只认推送群：没给 chat_id（单聊）为 None，是推送群 True，别的群 False。"""
    if not chat_id:
        return None
    group = notify.push_group(ctx)
    return bool(group and group["chat_id"] == chat_id)


def ui_view(
    ctx: Ctx,
    *,
    person: str | None = None,
    viewer: str | None = None,
    chat: str | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """网关用（单聊「排队」、工作台「排队」按钮、推送群 @机器人）：视图 + card。别的群只回一句话。"""
    allowed = chat_allowed(ctx, chat)
    if allowed is False:
        view = {
            "title": "POD 排队",
            "lines": [GROUP_ONLY_TEXT],
            "refused": True,
            "empty": True,
        }
        view["card"] = notify.group_card(notify.pod_card(view["title"], view["lines"]))
        return view
    view = build(ctx, person=person, viewer=viewer, now=now)
    view["card"] = card(view, group=bool(allowed))
    return view


def send_group(ctx: Ctx, view: dict[str, Any]) -> dict[str, Any]:
    """发给大家：配了推送群发到群里（卡片只留链接按钮），没配逐个发给动销接收人。"""
    from . import digest  # 精简通知依赖本模块的上游，用时再导入

    return digest._send_all(ctx, card(view, group=bool(notify.push_group(ctx))))


def report_settings(ctx: Ctx) -> dict[str, Any]:
    """定时排队卡（notify.queue_report）：{enabled（代码缺省关、样例开）, at: [(时, 分)]}；at 不写跟动销报告同一时刻。"""
    from . import digest  # 同 send_group

    conf = ctx.setting("notify.queue_report", {}) or {}
    if not isinstance(conf, dict):
        raise ConfigError(f"notify.queue_report 要写成一组设置：{conf!r}")
    raw = conf.get("at")
    if raw in (None, "", []):
        times = digest.digest_times(ctx)
    else:
        if isinstance(raw, str):
            raw = [
                part
                for part in raw.replace("，", ",").replace(",", " ").split()
                if part
            ]
        if not isinstance(raw, list | tuple):
            raise ConfigError(f"notify.queue_report.at 要写成时刻列表：{raw!r}")
        times = sorted({digest._hhmm(v) for v in raw})
    return {"enabled": bool(conf.get("enabled", False)), "at": times}


def settings_text(ctx: Ctx) -> str:
    conf = report_settings(ctx)
    if not conf["enabled"] or not conf["at"]:
        return "不定时发排队卡"
    return (
        "排队卡 "
        + " / ".join(f"{h:02d}:{m:02d}" for h, m in conf["at"])
        + "（队列空着不发）"
    )


def run_schedule(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any]:
    """每分钟的定时器（digest.run_schedule 末尾）：到了 notify.queue_report 的时刻发一张排队总览给大家（推送群）。
    第一次打开只记下现在、从下一个时刻开始发；先记再发（发不出去也不每分钟重试刷屏）；两段队列都空着不发。"""
    conf = report_settings(ctx)
    if not conf["enabled"] or not conf["at"]:
        return {}
    now = now or utcnow()
    local = now.astimezone(_tz(ctx))
    past = [(h, m) for h, m in conf["at"] if (h, m) <= (local.hour, local.minute)]
    slot = f"{local:%Y-%m-%d} {max(past)[0]:02d}:{max(past)[1]:02d}" if past else None
    recorded = ctx.db.get_meta(META_QUEUE_SLOT)
    if recorded is not None and (not slot or recorded == slot):
        return {}
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, META_QUEUE_SLOT, slot or f"{local:%Y-%m-%d %H:%M} 开始")
    if recorded is None:
        return {}
    view = build(ctx, now=now)
    if view["empty"]:
        return {
            "queue_report": {"slot": slot, "sent": False, "reason": "两段队列都空着"}
        }
    return {"queue_report": {"slot": slot, **send_group(ctx, view)}}


def report(
    ctx: Ctx, *, person: str | None, to_me: bool, notify_all: bool
) -> dict[str, Any]:
    """podctl report queue（人设用）：--to-me 发到问的人和机器人的单聊，--notify 发给大家。"""
    from . import table_links  # 同 resolve_person

    viewer = table_links.env_viewer()
    view = build(ctx, person=person, viewer=viewer)
    if to_me:
        if not viewer:
            raise StageError(
                "认不出你是谁：--to-me 只能在飞书对话里用（沙箱里没有 DEERFLOW_CHANNEL_USER_ID）"
            )
        try:
            view["sent"] = notify.send_pod_card(
                ctx, card(view), fallback_text(view), to=("open_id", viewer)
            )
        except notify.NotifyError as exc:
            view["sent"] = {"sent": False, "error": str(exc)}
    if notify_all:
        view["notified"] = send_group(ctx, view)
    return view
