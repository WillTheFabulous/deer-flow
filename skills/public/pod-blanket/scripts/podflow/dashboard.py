"""每日仪表盘（dashboard.enabled，deer-flow feature-plans/pod-daily-dashboard）：每周选款表里每天的文件夹（「11-04 周三」）
放一个「11-04 仪表盘」（飞书原生仪表盘：指标卡、柱状图、饼图、近 14 天趋势折线，组件的筛选写死那一天，飞书只认
["ExactDate", 毫秒]）。图表只能读同一本表格里的数，所以每本周表格根目录的「仪表盘数据」文件夹里有自己的「看板数据」
（一行 = 一天 × 一个对象：整体、每家店、每个人（上传人 / 勾的人），没认出的合成「未认出的人」）和「看板构成」（饼图用：一行 =
一天 × 图组 × 项目）；一天的数写进它那一周，也写进趋势窗口（前 13 天）盖到它的后几周——新的一周第一次用时把前几天回填进去。
2026-11-04 18:02 那一版单独的「POD 每日仪表盘」那本由 dashboard migrate 搬进各天的文件夹后删掉。

- 口径（2026-11-06 用户定；11-07 曾改成全部归上传日，11-09 用户要回到这一版，好按天总结实际的选款工作量）：扔图（上传
  参考图）、裂变方向 / 出图、待选按事件发生的时间（timezone 的本地日界线）算、算给上传人（seed_uploaders，补登记的也算）；
  选中、套图生成完成 / 失败、自动化上架按选中那天算、算给勾的人（store_listings.chosen_by）——这一天选的款，套图之后哪天
  出完、哪天上的架都记回这一天，所以前几天的数会继续涨；没选按点「选款完成」那天、算给点的人（reviews.decided_by）。精作
  上架不经过候选表，仍按上架那天算。快照列（出图中、待选、套图在出、上架流水线…）是刷新那一刻的值；第二天早上 9 点把
  前一天定稿（快照停在那一刻），零点到 9 点前一天继续刷新。定稿后按选中日记的列跟着之后的套图和上架更新，不限天数
  （_due_follow：那天选的款又出完套图、上了架、取消了勾，就回头重算，快照不动）。候选表、「选中的款」在周表格里仍按参考图
  上传那天放（books.place），和这里的口径无关。
- 写：dashboard_rows 记每天每行的值（dim「构成」是「看板构成」的行），dashboard_records 按周表格记飞书行号和上次写进去的
  内容，只写变了的行（当天和还没定稿的前一天，整体那一行每次都写，它的「更新时间」就是这次刷新的时间）；全是 0 的人员行
  删掉；人删掉的行重建。
- 仪表盘：建在那天所在的周表格、挪进那天的文件夹，组件按 blocks(ctx) 串行建（官方要求不能并发），位置用 12 列栅格写死；每做
  一步记一次，断了接着做。建好后给编辑者和阅读者补「仅可阅读」（books.grant_dashboards_read；没开高级权限则不用）。
  没开仪表盘权限（base:dashboard:*）时数照样写，错误记在那一天上。授权失败也只记在那一天上，不挡写数。
- 调度：网关定时器每分钟的 `tick --auto` 都看一眼 kick（不跟 10 分钟的总巡检走）：今天、还没到定稿时刻的前一天、以及
  上次刷新之后那天选的款又有新动作的日子，上次刷新已过 dashboard.refresh_minutes（缺省 5）时，后台跑 `dashboard sync`。
  前一天到第二天本地 09:00 才定稿；已定稿的日子只写数变了的行。要建周表格 / 那天的文件夹时拿选款表同步的租约，表格同步在跑时
  这一轮先不建。
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import bg, books, feishu, feishu_table, lease, scenes, store, uploaders, views
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .util import (
    canonical_json,
    dumps,
    iso,
    loads,
    now_iso,
    parse_iso,
    sha256_text,
    utcnow,
)

DIM_OVERALL, DIM_STORE, DIM_PERSON = "整体", "店铺", "人员"
DIMS = (DIM_OVERALL, DIM_STORE, DIM_PERSON)
# 2026-11-06 维度「上传人」改叫「人员」（选中 / 套图 / 上架改算给勾的人）：飞书单选选项原地改名，记下的行和行号原地改
RENAMED_DIMS = {"上传人": DIM_PERSON}
KEY_ALL = "all"
KEY_NONE = "_none"
NONE_NAME = "未认出的人"
FLOW, SNAP, TOTAL = "flow", "snapshot", "total"
OV, ST, UP = DIM_OVERALL, DIM_STORE, DIM_PERSON
CANCELLED = "cancelled"
# 整体那一行的值里记下快照是哪一刻算的（不写进飞书；定稿后回头重算时说明照旧）
SNAP_AT = "_snapshot_at"

# 18:02 那一版单独的那本（已停用，dashboard migrate 删掉它）
BASE_TITLE = "POD 每日仪表盘"
OLD_BASE_META_KEY = "dashboard.base"
# 每本周表格里放两张表的文件夹，和各本的表信息
DATA_FOLDER = "仪表盘数据"
BOOKS_META_KEY = "dashboard.books"
# 新建 / 整本复制的多维表格自带的空仪表盘
BLANK_DASHBOARD_NAMES = ("Dashboard", "仪表盘")
DATA_TABLE = "看板数据"
MIX_TABLE = "看板构成"
DASHBOARD_SCOPES = "base:dashboard:read / create / update / delete"
F_NAME = "名称"
F_DAY = "日期"
F_DIM = "维度"
F_UPDATED = "更新时间"
F_FINAL = "已定稿"
F_NOTE = "说明"
F_ORDER = "排序"
F_GROUP = "图组"
F_ITEM = "项目"
F_VALUE = "数值"
DIM_MIX = "构成"
# 「看板构成」：饼图 / 环形图按「项目」分组，所以把整体那一行里同一组的几列拆成一行一项（行按「图组/指标键」认）
MIX_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("方向构成", (("small", "小变化"), ("big", "大变化"), ("derived", "二次大变化"))),
    ("选款结果", (("picked", "选中（款）"), ("rejected", "没选（张）"))),
    (
        "上架流水线",
        (
            ("queue", "自动化待上架"),
            ("miaoshou", "妙手中"),
            ("alerts", "要人看"),
            ("listed", "今天选的已上架"),
        ),
    ),
    (
        "套图",
        (
            ("scenes_done", "今天选的已出完"),
            ("scenes_failed", "今天选的没出成"),
            ("scenes_active", "生成中"),
            ("scenes_parked", "等人工"),
        ),
    ),
)
TREND_DAYS = 14
# 组件改了就加一：已建的仪表盘下一次刷新到它那天时（或 dashboard migrate）删掉照新的重建（4 是 11-07 按上传日的说明）
BLOCKS_VERSION = 5
VIEW_ALL = "全部"
# 视图键 → (视图名, 筛的维度)
DIM_VIEWS = {
    "overall": ("整体", DIM_OVERALL),
    "stores": ("按店铺", DIM_STORE),
    "people": ("按人员", DIM_PERSON),
}
# 旧视图名 → 新视图名（升级时原地改名，视图 id 不变）
RENAMED_VIEWS = {"按上传人": "按人员"}
# 两张表的列改了就加一（ensure_week_tables 把已建的表升上来：按 RENAMED_FIELDS 原地改名、补缺的列、删 DROPPED_FIELDS）
FIELDS_VERSION = 5
# 版本 2（2026-11-05 用户定）：裂变出图和套图生成分开叫，自动化上架和精作上架分开写（版本 1 的列名 → 版本 2 的列名）
RENAMED_V2 = {
    "新方向": "裂变方向",
    "出图": "裂变出图",
    "没出成的方向": "裂变没出成的方向",
    "出图中的方向": "裂变出图中的方向",
    "待出图": "裂变待出图",
    "套图出完": "套图生成完成",
    "套图没出成": "套图生成失败",
    "套图在出": "套图生成中",
    "套图等人工": "套图生成等人工",
    "已上架": "自动化上架",
    "精作款上架": "精作上架",
    "排队待上架": "自动化待上架",
    "妙手中": "自动化上架中（妙手）",
    "上架要人看": "自动化上架要人看",
    "本周已上架": "本周自动化上架",
    "累计已上架": "累计自动化上架",
}
# 版本 3（2026-11-06 用户定）：套图和自动化上架按选中那天算，列名写明（版本 2 的列名 → 版本 3 的列名）
RENAMED_V3 = {
    "套图生成完成": "套图生成完成（按选中日）",
    "套图生成失败": "套图生成失败（按选中日）",
    "自动化上架": "自动化上架（按选中日）",
    "本周自动化上架": "本周自动化上架（按选中日）",
}
# 版本 4（2026-11-07 用户定）：这些列曾按参考图上传那天算（版本 3 的列名 → 版本 4 的列名）
RENAMED_V4 = {
    "套图生成完成（按选中日）": "套图生成完成（按上传日）",
    "套图生成失败（按选中日）": "套图生成失败（按上传日）",
    "自动化上架（按选中日）": "自动化上架（按上传日）",
    "本周自动化上架（按选中日）": "本周自动化上架（按上传日）",
}
# 版本 5（2026-11-09 用户定）：回到按选中那天算（版本 4 的列名 → 版本 5 的列名，和版本 3 的一样）
RENAMED_V5 = {new: old for old, new in RENAMED_V4.items()}
RENAMED_STEPS = (RENAMED_V2, RENAMED_V3, RENAMED_V4, RENAMED_V5)


def _current_field(name: str) -> str:
    """任何一版的列名依次改到现在的列名。"""
    for step in RENAMED_STEPS:
        name = step.get(name, name)
    return name


# 任何一版的旧列名 → 现在的列名（版本 1 的列名直接改到最新；改完还是自己的不列）
RENAMED_FIELDS = {
    old: new
    for step in RENAMED_STEPS
    for old in step
    if (new := _current_field(old)) != old
}
# 「勾店铺」（款 × 店）并进「选中」：店铺行就是这家店勾了几款
DROPPED_FIELDS = ("勾店铺",)

LEASE_KEY = "dashboard_syncer"
LEASE_SECONDS = 600
# 建周表格 / 那天的文件夹时拿选款表同步的租约（建周表格要整本复制，最多等一分半钟）
CREATE_LEASE_SECONDS = 300
DEFAULT_REFRESH_MINUTES = 5
# 表格同步正占着租约、这一轮没建成时，隔这么久再来
BUSY_RETRY_MINUTES = 5
# 第二天本地这个时刻才把前一天定稿（零点到这时继续刷新，含快照）
FINALIZE_CLOCK = dt.time(9, 0)
# 过了定稿时刻这么久以内，快照算收尾时的；再晚（网关停过）就不改快照、只重算当天发生的
SNAPSHOT_GRACE = dt.timedelta(hours=2)
# 只回头定稿这么多天以内的
FINALIZE_DAYS = 3
# 出图中的方向：还没出完（排队、在出、暂停等恢复）
RUNNING_JOBS = ("ready", "running", "blocked")
LEFT_SLOTS = ("pending", "unknown")
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)


@dataclass(frozen=True)
class Metric:
    key: str
    field: str
    kind: str
    dims: tuple[str, ...]
    help: str


METRICS: tuple[Metric, ...] = (
    # 选中（2026-11-05 用户定：就是候选表里的勾；2026-11-06：人员一行算给勾的人）
    Metric(
        "picked",
        "选中",
        FLOW,
        (OV, ST, UP),
        "这一天候选表里勾了店铺、过了 5 分钟犹豫期还勾着的（款）：整体和人员一款只算一次（算给勾的人），就是交去做套图的"
        "款数；店铺行是勾了这家店的款数；后来取消的不算",
    ),
    Metric(
        "rejected",
        "没选",
        FLOW,
        (OV, UP),
        "这一天点「选款完成」时没选中的裂变图（张），算给点的人",
    ),
    Metric("pending", "待选", SNAP, (OV, UP), "刷新时还等人选的裂变图（张），算给上传人"),
    # 裂变出图（参考图拆解 → 策划方向 → 生图）：都算给上传人
    Metric(
        "seeds",
        "上传参考图",
        FLOW,
        (OV, UP),
        "这一天登记的参考图（一张图一个任务），按上传时间、算给上传人",
    ),
    Metric(
        "directions",
        "裂变方向",
        FLOW,
        (OV, UP),
        "这一天策划出的裂变方向：小变化 + 大变化 + 二次大变化",
    ),
    Metric("small", "其中小变化", FLOW, (OV, UP), "裂变方向里的小变化"),
    Metric("big", "其中大变化", FLOW, (OV, UP), "裂变方向里的单字段大改和三处组合"),
    Metric(
        "derived",
        "其中二次大变化",
        FLOW,
        (OV, UP),
        "裂变方向里以小变化图为底图的二次大变化",
    ),
    Metric(
        "images", "裂变出图", FLOW, (OV, UP), "这一天出的裂变图（张），不含没出成的"
    ),
    Metric(
        "jobs_failed",
        "裂变没出成的方向",
        FLOW,
        (OV, UP),
        "这一天最后没出成图的裂变方向",
    ),
    Metric(
        "jobs_running",
        "裂变出图中的方向",
        SNAP,
        (OV, UP),
        "刷新时还没出完的裂变方向（排队、在出、暂停的都算）",
    ),
    Metric(
        "images_left",
        "裂变待出图",
        SNAP,
        (OV, UP),
        "刷新时这些方向还要出的裂变图（张）",
    ),
    # 套图生成（选中的款交 mooya 出场景套图）：完成 / 失败按选中那天算、算给勾的人
    Metric(
        "scenes_done",
        "套图生成完成（按选中日）",
        FLOW,
        (OV, UP),
        "这一天选中的款里 mooya 已经出完套图的（款，缺图的也算）：套图哪天出完都记回选中那天、算给勾的人；"
        "没有选中记录的老套图按出完那天算",
    ),
    Metric(
        "scenes_failed",
        "套图生成失败（按选中日）",
        FLOW,
        (OV, UP),
        "这一天选中的款里套图没出成的（款）：最后一套没出成、也没在重出；记回选中那天",
    ),
    Metric(
        "scenes_active",
        "套图生成中",
        SNAP,
        (OV, UP),
        "刷新时排队或在 mooya 出图的套图（款），算给勾的人",
    ),
    Metric(
        "scenes_parked",
        "套图生成等人工",
        SNAP,
        (OV, UP),
        "刷新时停在 mooya 等人工 / 已暂停的套图（款），算给勾的人",
    ),
    # 上架：自动化（候选表勾店铺 → 套图 → mooya 全自动上架，按选中那天算）和精作（mooya 交付工作台人工精作的
    # 1店 / 2店，按上架那天算）分开
    Metric(
        "listed",
        "自动化上架（按选中日）",
        FLOW,
        (OV, ST, UP),
        "这一天选中的款里已经在 Temu 上架的（款 × 店）：候选表勾店铺 → 套图 → mooya 自动上架；哪天上的架都记回选中"
        "那天、算给勾的人，所以前几天的数会随上架继续涨",
    ),
    Metric(
        "crafted",
        "精作上架",
        FLOW,
        (OV, ST),
        "这一天上架的精作款（mooya 交付工作台人工精作的 1店 / 2店，款），不经过候选表，按上架那天算",
    ),
    Metric(
        "queue",
        "自动化待上架",
        SNAP,
        (OV, ST, UP),
        "刷新时勾了店铺、还没进妙手的（款 × 店）：等套图、准备上架图、排队；算给勾的人",
    ),
    Metric(
        "miaoshou",
        "自动化上架中（妙手）",
        SNAP,
        (OV, ST, UP),
        "刷新时已进妙手、还没上架的（款 × 店）：建箱、采集箱、发布中；算给勾的人",
    ),
    Metric(
        "alerts",
        "自动化上架要人看",
        SNAP,
        (OV, ST, UP),
        "刷新时自动化上架这一路要人看的（款 × 店）：没上成、货号 / 品牌、卡太久、标题、Temu 驳回；算给勾的人",
    ),
    Metric(
        "week_listed",
        "本周自动化上架（按选中日）",
        TOTAL,
        (OV, ST),
        "这一周周一到这一天选中的款里已经上架的（款 × 店），不含精作款",
    ),
    Metric(
        "week_crafted",
        "本周精作上架",
        TOTAL,
        (OV, ST),
        "这一周周一到这一天上架的精作款（款）",
    ),
    Metric(
        "total_listed",
        "累计自动化上架",
        TOTAL,
        (OV, ST),
        "到这一天为止选中的款里已经上架的（款 × 店），不含精作款",
    ),
    Metric(
        "total_crafted",
        "累计精作上架",
        TOTAL,
        (OV, ST),
        "到这一天为止上架的精作款（款）",
    ),
)
SNAP_KEYS = frozenset(m.key for m in METRICS if m.kind == SNAP)
FIELD_HELP = {
    F_NAME: "整体 / 店铺 / 人员（飞书姓名；取不到时可在 podflow.yaml 的 table.uploader_names 手填）：人员一行里上传参考图、"
    "裂变、待选算给上传人，选中、没选、套图、自动化上架算给勾的人",
    F_UPDATED: "这一行数字最后一次变的时间；当天和还没定稿的前一天，整体那一行是最近一次刷新的时间（每 5 分钟算一次）",
    F_FINAL: "第二天早上 9 点程序把前一天定稿：快照列停在那一刻；按选中日记的列（选中、套图生成完成 / 失败、自动化上架…）"
    "定稿后还会跟着那天选的款之后出完的套图和上的架更新",
}


# ---------------------------------------------------------------- 开关与日子


def enabled(ctx: Ctx) -> bool:
    """dashboard.enabled，还要开着每周选款表（仪表盘放在周表格里那天的文件夹）。"""
    return bool(ctx.setting("dashboard.enabled", False)) and books.enabled(ctx)


def refresh_minutes(ctx: Ctx) -> float:
    try:
        value = float(
            ctx.setting("dashboard.refresh_minutes", DEFAULT_REFRESH_MINUTES) or 0
        )
    except (TypeError, ValueError):
        value = DEFAULT_REFRESH_MINUTES
    return max(5.0, value or DEFAULT_REFRESH_MINUTES)


def _tz(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))


def today(ctx: Ctx, now: dt.datetime | None = None) -> str:
    return (now or utcnow()).astimezone(_tz(ctx)).date().isoformat()


def _day_end(ctx: Ctx, day: str) -> dt.datetime:
    start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), _tz(ctx))
    return start + dt.timedelta(days=1)


def _finalize_at(ctx: Ctx, day: str) -> dt.datetime:
    """这一天的定稿时刻：第二天本地 09:00。哪一天发生的事仍按零点分界。"""
    return dt.datetime.combine(
        dt.date.fromisoformat(day) + dt.timedelta(days=1), FINALIZE_CLOCK, _tz(ctx)
    )


def _close_plan(ctx: Ctx, day: str, now: dt.datetime, *, already: bool) -> tuple[bool, bool]:
    """这一天这次刷新要不要重算快照、要不要定稿。今天不定稿。已经定稿的不再改快照。
    前一天未到第二天 09:00：连快照一起刷新、不定稿；09:00 起 2 小时内连快照定稿；再晚只定稿。"""
    if day == today(ctx, now):
        return True, False
    if already:
        return False, True
    deadline = _finalize_at(ctx, day)
    return now <= deadline + SNAPSHOT_GRACE, now >= deadline


def _instant(ts: Any) -> dt.datetime | None:
    """时间戳（各表里有 +00:00 也有 Z、带不带毫秒；不带时区的按 UTC）→ 带时区的时刻；空的、写坏的返回 None。"""
    try:
        when = parse_iso(str(ts)) if ts else None
    except ValueError:
        return None
    if when is not None and when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    return when


def _local(ctx: Ctx, ts: Any) -> str | None:
    """时间戳落在本地哪一天。"""
    when = _instant(ts)
    return when.astimezone(_tz(ctx)).date().isoformat() if when else None


def _window(day: str) -> tuple[str, str]:
    """SQL 先按字符串粗筛的范围（前后各放一天，时区和写法不同都落在里面），再在 Python 里按本地日期细筛。"""
    when = dt.date.fromisoformat(day)
    return (when - dt.timedelta(days=1)).isoformat(), (
        when + dt.timedelta(days=2)
    ).isoformat()


def check_day(text: str) -> str:
    try:
        return dt.date.fromisoformat(str(text).strip()).isoformat()
    except ValueError as exc:
        raise StageError(f"日期要写成 YYYY-MM-DD：{text!r}") from exc


# ---------------------------------------------------------------- 统计


class _Tally:
    """按整体 / 店铺 / 人员累加；每个指标只记进它有的那几维。人员缺省按 seed_id 找上传人，person 给了就算给这个人
    （勾的人、点「选款完成」的人）。"""

    def __init__(self, owners: dict[str, str], program: frozenset[str] = frozenset()) -> None:
        self.owners = owners
        self.program = program
        self.overall: Counter[str] = Counter()
        self.stores: dict[str, Counter[str]] = defaultdict(Counter)
        self.people: dict[str, Counter[str]] = defaultdict(Counter)
        self.dims = {m.key: m.dims for m in METRICS}

    def add(
        self,
        metric: str,
        *,
        seed_id: str | None = None,
        store_key: str | None = None,
        person: str | None = None,
        n: int = 1,
    ) -> None:
        dims = self.dims[metric]
        self.overall[metric] += n
        if store_key and ST in dims:
            self.stores[store_key][metric] += n
        if UP in dims:
            who = person if person is not None else self.owners.get(seed_id or "", KEY_NONE)
            self.people[who][metric] += n


def _owners(ctx: Ctx) -> dict[str, str]:
    """任务 → 上传人 open_id（补登记的也算）；登记了会话、还没认出 open_id 的算未认出。"""
    return {
        r["seed_id"]: r["open_id"] or KEY_NONE
        for r in ctx.db.q("SELECT seed_id, open_id FROM seed_uploaders")
    }


def _program(ctx: Ctx) -> frozenset[str]:
    """应用机器人自己的 open_id（只看已经记下的，不问飞书）：它也是 ou_ 开头，记在它名下的操作不算哪个人。"""
    bot = feishu.bot_open_id(ctx)
    return frozenset({bot}) if bot else frozenset()


def _person(by: Any, program: frozenset[str] = frozenset()) -> str:
    """操作人（store_listings.chosen_by / reviews.decided_by，飞书里点的记成 feishu:ou_…）→ open_id；程序代勾的
    （cursor-agent:…）、应用机器人自己（program）、没记的算未认出的人。"""
    text = str(by or "")
    open_id = text.removeprefix("feishu:")
    if text.startswith("feishu:") and uploaders.OPEN_ID.fullmatch(open_id) and open_id not in program:
        return open_id
    return KEY_NONE


@dataclass(frozen=True)
class _Pick:
    """一款的选中：最早选中的那家店（store_listings 一行）的选中时刻、任务和勾的人。"""

    at: str
    seed_id: str
    person: str


class _Picks:
    """store_listings 一次读完：每一行（款 × 店）和每一款的选中。first 只看没取消的（选中就是它）；一款的店都取消了，
    套图仍记回最早勾的那一次（any），只是不算进选中。"""

    def __init__(self, ctx: Ctx, program: frozenset[str] = frozenset()) -> None:
        self.program = program
        self.rows = [
            dict(r)
            for r in ctx.db.q(
                "SELECT asset_id, seed_id, store_key, state, chosen_by, chosen_at, listed_at FROM store_listings"
            )
        ]
        self.first: dict[str, _Pick] = {}
        cancelled: dict[str, _Pick] = {}
        earliest: dict[str, dt.datetime] = {}
        for r in self.rows:
            when = _instant(r["chosen_at"])
            if when is None:
                continue
            key = (r["state"] == CANCELLED, r["asset_id"])
            if key in earliest and earliest[key] <= when:
                continue
            earliest[key] = when
            pick = _Pick(str(r["chosen_at"]), r["seed_id"], _person(r["chosen_by"], program))
            (cancelled if r["state"] == CANCELLED else self.first)[r["asset_id"]] = pick
        self.any = {**cancelled, **self.first}


_SEED_OF_VARIANT = " JOIN families f ON f.family_id = v.family_id AND f.family_version = v.family_version"


def _kind_bucket(plan: dict[str, Any]) -> str | None:
    kind = plan.get("kind")
    if kind == "small":
        return "small"
    if kind == "derived" or plan.get("derived_from"):
        return "derived"
    if kind in ("big", "combo"):
        return "big"
    return None


def _flows(ctx: Ctx, tally: _Tally, day: str) -> None:
    lo, hi = _window(day)
    for r in ctx.db.q(
        "SELECT seed_id, created_at FROM seeds WHERE created_at >= ? AND created_at < ?",
        (lo, hi),
    ):
        if _local(ctx, r["created_at"]) == day:
            tally.add("seeds", seed_id=r["seed_id"])
    for r in ctx.db.q(
        "SELECT v.created_at, v.plan_json, f.seed_id FROM variants v"
        + _SEED_OF_VARIANT
        + " WHERE v.created_at >= ? AND v.created_at < ?",
        (lo, hi),
    ):
        if _local(ctx, r["created_at"]) != day:
            continue
        tally.add("directions", seed_id=r["seed_id"])
        bucket = _kind_bucket(loads(r["plan_json"], {}) or {})
        if bucket:
            tally.add(bucket, seed_id=r["seed_id"])
    for r in ctx.db.q(
        "SELECT a.created_at, f.seed_id FROM assets a JOIN variants v ON v.variant_id = a.variant_id"
        + _SEED_OF_VARIANT
        + " WHERE a.created_at >= ? AND a.created_at < ? AND a.status <> 'failed'",
        (lo, hi),
    ):
        if _local(ctx, r["created_at"]) == day:
            tally.add("images", seed_id=r["seed_id"])
    for r in ctx.db.q(
        "SELECT j.updated_at, f.seed_id FROM jobs j JOIN variants v ON v.variant_id = j.variant_id"
        + _SEED_OF_VARIANT
        + " WHERE j.status = 'failed' AND j.updated_at >= ? AND j.updated_at < ?",
        (lo, hi),
    ):
        if _local(ctx, r["updated_at"]) == day:
            tally.add("jobs_failed", seed_id=r["seed_id"])
    for r in ctx.db.q(
        "SELECT r.decided_at, r.decision, r.decided_by FROM reviews r JOIN assets a ON a.asset_id = r.subject_id"
        " JOIN variants v ON v.variant_id = a.variant_id"
        + _SEED_OF_VARIANT
        + " WHERE r.subject_type = 'asset_selection' AND r.status = 'decided'"
        " AND r.decided_at >= ? AND r.decided_at < ?",
        (lo, hi),
    ):
        if _local(ctx, r["decided_at"]) == day and r["decision"] == "rejected":
            # 没选算给点「选款完成」的人
            tally.add("rejected", person=_person(r["decided_by"], tally.program))


def _listings(ctx: Ctx, tally: _Tally, day: str, picks: _Picks) -> None:
    """选中与上架：选中（store_listings 的勾）、自动化上架（按选中那天）、精作上架（按上架那天），本周 / 累计两路分开。
    store_listings 的行在勾店铺过了犹豫期、定下来时才写（stores.choose），chosen_at 是人勾的那一刻（2026-11-10 起；之前
    是定下来的时刻，晚 5 分钟）。自动化上架记回
    这一行（款 × 店）的选中日、算给勾的人；取消了的不算；没记选中时间的（不该有）按上架那天、算给上传人。"""
    from . import crafted  # 精作款依赖上架模块，放到用时再导入

    monday = books.week_start(day).isoformat()
    for r in picks.rows:
        chosen = _local(ctx, r["chosen_at"])
        if r["state"] == CANCELLED:
            continue
        if chosen == day:
            tally.stores[r["store_key"]]["picked"] += 1
        if not r["listed_at"]:
            continue
        cohort = chosen or _local(ctx, r["listed_at"])
        if not cohort or cohort > day:
            continue
        if cohort == day:
            tally.add(
                "listed",
                seed_id=r["seed_id"],
                store_key=r["store_key"],
                person=_person(r["chosen_by"], picks.program) if chosen else None,
            )
        if cohort >= monday:
            tally.add("week_listed", store_key=r["store_key"])
        tally.add("total_listed", store_key=r["store_key"])
    # 整体和人员按款：这一款最早定下来的那家店是哪天、谁勾的（再勾别的店不算又选中一次）
    for pick in picks.first.values():
        if _local(ctx, pick.at) == day:
            tally.add("picked", person=pick.person)
    clients = crafted.clients(ctx)
    if not clients:
        return
    marks = ",".join("?" for _ in clients)
    for r in ctx.db.q(
        f"SELECT store_key, listed_at FROM listed_rows WHERE client IN ({marks})",
        tuple(clients),
    ):
        listed = _local(ctx, r["listed_at"])
        if not listed or listed > day:
            continue
        if listed == day:
            tally.add("crafted", store_key=r["store_key"])
        if listed >= monday:
            tally.add("week_crafted", store_key=r["store_key"])
        tally.add("total_crafted", store_key=r["store_key"])


def _scene_sets(ctx: Ctx, tally: _Tally, day: str, picks: _Picks) -> None:
    """套图生成完成 / 失败（款）：记回这一款的选中日、算给勾的人。有一套出完（缺图也算）就是完成；没有出完、最后一套没出成
    的算失败（在重出、等人工、取消了的都不算）。没有选中记录的老套图（10-30 前的流程）按出完那天、算给上传人。"""
    sets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in ctx.db.q(
        "SELECT set_id, asset_id, seed_id, status, finished_at, created_at FROM scene_sets"
    ):
        sets[r["asset_id"]].append(dict(r))
    for asset_id, rows in sets.items():
        rows.sort(key=scenes.set_order)
        done = [s for s in rows if s["status"] in scenes.OK_FINAL]
        if not done and rows[-1]["status"] != "failed":
            continue
        metric = "scenes_done" if done else "scenes_failed"
        pick = picks.any.get(asset_id)
        if pick:
            if _local(ctx, pick.at) == day:
                tally.add(metric, person=pick.person)
            continue
        decisive = done[0] if done else rows[-1]
        if _local(ctx, decisive["finished_at"]) == day:
            tally.add(metric, seed_id=decisive["seed_id"])


def _snapshot(ctx: Ctx, tally: _Tally, errors: list[str], picks: _Picks) -> None:
    """现在这一刻：出图中、待出图、待选、套图在出 / 等人工、上架流水线、上架要人看。"""
    marks = ",".join("?" for _ in RUNNING_JOBS)
    left = {
        r["job_id"]: int(r["n"])
        for r in ctx.db.q(
            f"SELECT s.job_id, COUNT(*) AS n FROM job_slots s JOIN jobs j ON j.job_id = s.job_id"
            f" WHERE j.status IN ({marks}) AND s.status IN ({','.join('?' for _ in LEFT_SLOTS)})"
            " GROUP BY s.job_id",
            (*RUNNING_JOBS, *LEFT_SLOTS),
        )
    }
    for r in ctx.db.q(
        "SELECT j.job_id, f.seed_id FROM jobs j JOIN variants v ON v.variant_id = j.variant_id"
        + _SEED_OF_VARIANT
        + f" WHERE j.status IN ({marks})",
        RUNNING_JOBS,
    ):
        tally.add("jobs_running", seed_id=r["seed_id"])
        if left.get(r["job_id"]):
            tally.add("images_left", seed_id=r["seed_id"], n=left[r["job_id"]])
    for r in ctx.db.q(
        "SELECT f.seed_id FROM reviews r JOIN assets a ON a.asset_id = r.subject_id"
        " JOIN variants v ON v.variant_id = a.variant_id"
        + _SEED_OF_VARIANT
        + " WHERE r.subject_type = 'asset_selection' AND r.status = 'open'"
    ):
        tally.add("pending", seed_id=r["seed_id"])
    active: dict[str, str] = {}
    parked: dict[str, str] = {}
    for r in ctx.db.q(
        f"SELECT asset_id, seed_id, status FROM scene_sets WHERE status IN ({','.join('?' for _ in scenes.ACTIVE)})",
        scenes.ACTIVE,
    ):
        (parked if r["status"] in scenes.PARKED else active)[r["asset_id"]] = r[
            "seed_id"
        ]

    def chooser(asset_id: str) -> str | None:
        pick = picks.any.get(asset_id)
        return pick.person if pick else None

    for asset_id, seed_id in active.items():
        tally.add("scenes_active", seed_id=seed_id, person=chooser(asset_id))
    for asset_id, seed_id in parked.items():
        if asset_id not in active:
            tally.add("scenes_parked", seed_id=seed_id, person=chooser(asset_id))
    _pipeline(ctx, tally, errors, picks)


def _pipeline(ctx: Ctx, tally: _Tally, errors: list[str], picks: _Picks) -> None:
    from . import stores, temu  # 上架模块依赖很多模块，放到用时再导入

    queued = (temu.STATE_CHOSEN, temu.STATE_QUEUED)
    owners: dict[tuple[str, str], tuple[str, str | None]] = {}
    for r in picks.rows:
        person = _person(r["chosen_by"], picks.program) if r["chosen_at"] else None
        owners[(r["asset_id"], r["store_key"])] = (r["seed_id"], person)
        if r["state"] in queued:
            tally.add("queue", seed_id=r["seed_id"], store_key=r["store_key"], person=person)
        elif r["state"] in temu.MIAOSHOU_STATES:
            tally.add("miaoshou", seed_id=r["seed_id"], store_key=r["store_key"], person=person)
    if not temu.enabled(ctx):
        return
    try:
        by_label = {s.label: s.key for s in stores.all_stores(ctx)}
        items = temu.alerts(ctx)
    except Exception as exc:  # noqa: BLE001 - 要人看的这一列算不出来不挡看板
        errors.append(f"上架要人看没算出来：{type(exc).__name__}: {exc}"[:200])
        return
    for item in items:
        key = by_label.get(item.get("store"), item.get("store"))
        seed_id, person = owners.get((item["asset_id"], key), (None, None))
        tally.add("alerts", seed_id=seed_id, store_key=key, person=person)


def _store_specs(ctx: Ctx) -> list[Any]:
    from . import stores  # 上架模块依赖很多模块，放到用时再导入

    try:
        return stores.all_stores(ctx)
    except Exception:  # noqa: BLE001 - 店铺配置写错了（doctor 报）就不列店铺行
        return []


def _values(
    counter: Counter[str], dim: str, *, snapshot: bool
) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for m in METRICS:
        if dim not in m.dims:
            continue
        out[m.key] = (
            None if (m.kind == SNAP and not snapshot) else int(counter.get(m.key, 0))
        )
    return out


def metrics(
    ctx: Ctx,
    day: str,
    *,
    snapshot: bool = True,
    names: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """这一天的看板行（只读）：{rows: [{dim, key, name, order, values, note}], errors}。snapshot=False 时快照列为 None
    （调用方用上一次记下的值）。names(open_id) 给人员的飞书姓名（缺省只看缓存）。"""
    program = _program(ctx)
    tally = _Tally(_owners(ctx), program)
    picks = _Picks(ctx, program)
    errors: list[str] = []
    _flows(ctx, tally, day)
    _listings(ctx, tally, day, picks)
    _scene_sets(ctx, tally, day, picks)
    if snapshot:
        _snapshot(ctx, tally, errors, picks)
    rows: list[dict[str, Any]] = [
        {
            "dim": DIM_OVERALL,
            "key": KEY_ALL,
            "name": DIM_OVERALL,
            "order": 0,
            "values": _values(tally.overall, DIM_OVERALL, snapshot=snapshot),
            "note": "",
        }
    ]
    for i, spec in enumerate(_store_specs(ctx)):
        rows.append(
            {
                "dim": DIM_STORE,
                "key": spec.key,
                "name": spec.column,
                "order": 10 + i,
                "values": _values(
                    tally.stores.get(spec.key, Counter()), DIM_STORE, snapshot=snapshot
                ),
                "note": f"全自动货号 {spec.prefix}",
            }
        )
    lookup = names or (lambda open_id: uploaders.cached_name(ctx, open_id))
    people = []
    for key, counter in tally.people.items():
        values = _values(counter, DIM_PERSON, snapshot=snapshot)
        if not any(values.values()):
            continue
        if key == KEY_NONE:
            name, note = (
                NONE_NAME,
                (
                    "没认出上传人的任务（2026-11-03 前登记、没补上的：podctl seed uploaders backfill / seed uploader 补），"
                    "或不是在飞书里勾的选中（程序代勾）"
                ),
            )
        else:
            got = lookup(key)
            name = got or f"飞书用户 …{key[-4:]}"
            note = (
                ""
                if got
                else (
                    f"飞书姓名还没取到：应用要开 {uploaders.CONTACT_SCOPE}（获取用户基本信息），"
                    f"或在 podflow.yaml 的 {uploaders.NAMES_SETTING} 手填"
                )
            )
        people.append(
            {
                "dim": DIM_PERSON,
                "key": key,
                "name": name,
                "values": values,
                "note": note,
            }
        )
    people.sort(key=lambda r: (r["key"] == KEY_NONE, r["name"]))
    for i, row in enumerate(people):
        row["order"] = 100 + i
    return {"day": day, "rows": rows + people, "errors": errors}


# ---------------------------------------------------------------- 仪表盘那本表格：两张表的列与视图


def data_field_specs() -> list[dict[str, Any]]:
    """「看板数据」：一行 = 一天 × 一个对象（整体 / 店铺 / 人员）。"""
    specs: list[dict[str, Any]] = [
        {
            "field_name": F_NAME,
            "type": 1,
            "description": {"disable_sync": True, "text": FIELD_HELP[F_NAME]},
        },
        {"field_name": F_DAY, "type": 5, "property": {"date_formatter": "yyyy/MM/dd"}},
        {
            "field_name": F_DIM,
            "type": 3,
            "property": {"options": [{"name": d} for d in DIMS]},
        },
    ]
    specs += [
        {
            "field_name": m.field,
            "type": 2,
            "property": {"formatter": "0"},
            "description": {"disable_sync": True, "text": m.help},
        }
        for m in METRICS
    ]
    specs += [
        {
            "field_name": F_UPDATED,
            "type": 5,
            "property": {"date_formatter": "yyyy/MM/dd HH:mm"},
            "description": {"disable_sync": True, "text": FIELD_HELP[F_UPDATED]},
        },
        {
            "field_name": F_FINAL,
            "type": 7,
            "description": {"disable_sync": True, "text": FIELD_HELP[F_FINAL]},
        },
        {"field_name": F_NOTE, "type": 1},
        {"field_name": F_ORDER, "type": 2, "property": {"formatter": "0"}},
    ]
    return specs


def mix_field_specs() -> list[dict[str, Any]]:
    """「看板构成」：一行 = 一天 × 图组 × 项目（饼图按「项目」分组）。"""
    return [
        {"field_name": F_ITEM, "type": 1},
        {"field_name": F_DAY, "type": 5, "property": {"date_formatter": "yyyy/MM/dd"}},
        {
            "field_name": F_GROUP,
            "type": 3,
            "property": {"options": [{"name": g} for g, _ in MIX_GROUPS]},
        },
        {"field_name": F_VALUE, "type": 2, "property": {"formatter": "0"}},
        {"field_name": F_ORDER, "type": 2, "property": {"formatter": "0"}},
    ]


def visible_for(view_key: str) -> list[str]:
    """「看板数据」每个视图看得见的列（先后）：全部 = 所有列；三个维度视图只露这一维有的指标。「排序」都藏起来。"""
    tail = [F_UPDATED, F_FINAL, F_NOTE]
    if view_key == "all":
        return [F_NAME, F_DAY, F_DIM, *(m.field for m in METRICS), *tail]
    dim = DIM_VIEWS[view_key][1]
    return [F_NAME, F_DAY, *(m.field for m in METRICS if dim in m.dims), *tail]


def _sort_by_day(
    api: feishu.Client, info: dict[str, Any], table_id: str, view_id: str
) -> None:
    """新的日子在上，同一天按「排序」。"""
    views._v3_put(
        api,
        f"{views._v3_view(info, table_id, view_id)}/sort",
        {
            "sort_config": [
                {"field": F_DAY, "desc": True},
                {"field": F_ORDER, "desc": False},
            ]
        },
    )


def _data_views(
    api: feishu.Client, info: dict[str, Any], table_id: str
) -> dict[str, str]:
    """「看板数据」的四个视图（同名的认回来，旧名字的原地改名）：第一个表格「全部」，「整体」「按店铺」「按人员」按维度筛。"""
    existing = views.list_views(api, info, table_id)
    named = {v["view_name"]: v["view_id"] for v in existing}
    ids = {"all": named.get(VIEW_ALL) or views._first_grid(existing)["view_id"]}
    dim_field = views._field(views.list_fields(api, info, table_id), F_DIM)
    for key, (name, dim) in DIM_VIEWS.items():
        old = next(
            (named[o] for o, n in RENAMED_VIEWS.items() if n == name and o in named),
            None,
        )
        rename = name if old and name not in named else None
        ids[key] = (
            named.get(name) or old or views._create(api, info, table_id, name, "grid")
        )
        views._patch(
            api,
            info,
            table_id,
            ids[key],
            name=rename,
            filter_info=views.is_option(dim_field, dim),
        )
    for key, view_id in ids.items():
        _sort_by_day(api, info, table_id, view_id)
        views.set_visible_fields(api, info, table_id, view_id, visible_for(key))
    return ids


def _mix_views(
    api: feishu.Client, info: dict[str, Any], table_id: str
) -> dict[str, str]:
    """「看板构成」只有「全部」：按日期、排序排（饼图按视图顺序摆项目），藏起「排序」。"""
    first = views._first_grid(views.list_views(api, info, table_id))["view_id"]
    _sort_by_day(api, info, table_id, first)
    views.set_visible_fields(
        api, info, table_id, first, [F_ITEM, F_DAY, F_GROUP, F_VALUE]
    )
    return {"all": first}


def ensure_fields(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    specs: list[dict[str, Any]],
) -> list[str]:
    """表里缺的列补上（按列名），返回补了哪几列。"""
    path = f"/bitable/v1/apps/{info['app_token']}/tables/{table_id}/fields"
    have = {f.get("field_name") for f in views.list_fields(api, info, table_id)}
    added = []
    for spec in specs:
        if spec["field_name"] not in have:
            api.call("POST", path, json=spec)
            added.append(spec["field_name"])
    return added


_TABLES: dict[str, tuple[str, Callable[[], list[dict[str, Any]]], Any]] = {
    "data": (DATA_TABLE, data_field_specs, _data_views),
    "mix": (MIX_TABLE, mix_field_specs, _mix_views),
}


# ---------------------------------------------------------------- 每本周表格里的两张表（「仪表盘数据」文件夹）


def week_tables(ctx: Ctx) -> dict[str, Any]:
    """{周表格: {app_token, folder_id, tables: {data, mix: {table_id, views}}, backfilled}}（meta dashboard.books）。"""
    return loads(ctx.db.get_meta(BOOKS_META_KEY), {}) or {}


def _save_week(ctx: Ctx, bid: str, entry: dict[str, Any]) -> None:
    meta = week_tables(ctx)
    meta[bid] = entry
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, BOOKS_META_KEY, dumps(meta))


def week_ready(entry: dict[str, Any] | None) -> bool:
    tables = (entry or {}).get("tables") or {}
    return bool(
        entry and entry.get("folder_id") and all(tables.get(k) for k in _TABLES)
    )


def table_info(entry: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "app_token": entry["app_token"],
        "table_id": entry["tables"][kind]["table_id"],
    }


def window(bid: str) -> tuple[str, str]:
    """这本周表格的两张表里放哪几天：这一周，加上它之前 TREND_DAYS - 1 天（周一的近 14 天趋势要用）。"""
    monday = books.week_monday(bid)
    start = monday - dt.timedelta(days=TREND_DAYS - 1)
    return start.isoformat(), (monday + dt.timedelta(days=6)).isoformat()


def with_parts(ctx: Ctx, bids: list[str]) -> list[str]:
    """这几周的每一本（续本也有自己的「看板数据」「看板构成」：仪表盘只读得到同一本里的表）；还没建的周照原样留着。"""
    out: list[str] = []
    for bid in bids:
        out += [b["book_id"] for b in books.parts(ctx, bid)] or [bid]
    return list(dict.fromkeys(out))


def books_of(day: str) -> list[str]:
    """这一天的数要写进哪几本周表格：它那一周的，以及趋势窗口盖到它的后面几周。"""
    out = [books.book_id(day)]
    monday = books.week_start(day)
    for weeks in range(1, TREND_DAYS // 7 + 2):
        later = (monday + dt.timedelta(days=7 * weeks)).isoformat()
        bid = books.book_id(later)
        if window(bid)[0] <= day:
            out.append(bid)
    return out


def ensure_week_tables(
    ctx: Ctx, api: feishu.Client, week: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """这本周表格里的「看板数据」「看板构成」（放进根目录的「仪表盘数据」文件夹）：没有就建（建到一半的按表名认回来），
    顺手删掉整本复制带过来的空「Dashboard」。返回 (表信息, 是不是这次才建好的)。"""
    bid = week["book_id"]
    entry = dict(week_tables(ctx).get(bid) or {})
    if week_ready(entry):
        if (
            not entry.get("blank_dropped")
            and drop_blank_dashboards(api, entry["app_token"]) is not None
        ):
            entry["blank_dropped"] = True
            _save_week(ctx, bid, entry)
        upgrade_week_tables(ctx, api, bid, entry)
        return entry, False
    app = str(week["app_token"])
    info = {"app_token": app, "url": week.get("url")}
    entry.update(app_token=app, url=week.get("url"))
    if not entry.get("folder_id"):
        entry["folder_id"] = books._folder(api, app, DATA_FOLDER)
        _save_week(ctx, bid, entry)
    names = books._tables(api, app)
    tables = entry.setdefault("tables", {})
    for kind, (name, specs, make_views) in _TABLES.items():
        if tables.get(kind):
            continue
        table_id = names.get(name)
        if table_id:
            ensure_fields(api, info, table_id, specs())
        else:
            table_id = api.call(
                "POST",
                f"/bitable/v1/apps/{app}/tables",
                json={
                    "table": {
                        "name": name,
                        "default_view_name": VIEW_ALL,
                        "fields": specs(),
                    }
                },
            )["table_id"]
        feishu_table.move_table(api, info, table_id, entry["folder_id"])
        tables[kind] = {
            "table_id": table_id,
            "views": make_views(api, info, table_id),
            "fields_version": FIELDS_VERSION,
        }
        _save_week(ctx, bid, entry)
    entry["blank_dropped"] = drop_blank_dashboards(api, app) is not None
    entry["created_at"] = now_iso()
    _save_week(ctx, bid, entry)
    with ctx.db.tx() as conn:
        log_event(
            conn,
            "dashboard",
            "dashboard_week_tables",
            {"book_id": bid, "app_token": app},
        )
    return entry, True


def upgrade_fields(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    specs: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """已建的表跟上当前的列：指标列按当前名字和说明重写一遍（RENAMED_FIELDS 里任何一版的旧列原地改名，格子里的数跟着
    走），维度的选项按 RENAMED_DIMS 原地改名，缺的列补上，DROPPED_FIELDS 删掉。别的列（名称、日期…）只补不改。
    返回 {renamed, added, dropped}。"""
    path = f"/bitable/v1/apps/{info['app_token']}/tables/{table_id}/fields"
    by_name = {f.get("field_name"): f for f in views.list_fields(api, info, table_id)}
    olds_of: dict[str, list[str]] = defaultdict(list)
    for old, new in RENAMED_FIELDS.items():
        olds_of[new].append(old)
    metric_fields = {m.field for m in METRICS}
    out: dict[str, list[str]] = {"renamed": [], "added": [], "dropped": []}
    for spec in specs:
        name = spec["field_name"]
        field = by_name.get(name) or next(
            (by_name[old] for old in olds_of[name] if old in by_name), None
        )
        if field is None:
            api.call("POST", path, json=spec)
            out["added"].append(name)
            continue
        if name == F_DIM:
            out["renamed"] += _rename_options(api, path, field, spec)
            continue
        if name not in metric_fields:
            continue
        try:
            api.call("PUT", f"{path}/{field['field_id']}", json=spec)
        except feishu.FeishuError as exc:
            # 已经是这个样子（上一次升级到一半）时飞书报 DataNotChange
            if exc.code != feishu_table.DATA_NOT_CHANGE:
                raise
        if field.get("field_name") != name:
            out["renamed"].append(f"{field.get('field_name')} → {name}")
    for name in DROPPED_FIELDS:
        field = by_name.get(name)
        if field:
            api.call("DELETE", f"{path}/{field['field_id']}")
            out["dropped"].append(name)
    return out


def _rename_options(
    api: feishu.Client, path: str, field: dict[str, Any], spec: dict[str, Any]
) -> list[str]:
    """单选列（维度）的选项跟上 spec：旧名字（RENAMED_DIMS）带着选项 id 原地改名，格子里的值跟着变；缺的选项补上。
    「更新字段」是全量覆盖：原有的选项（id、颜色）和说明原样带回。新名字已经是另一个选项时不改（旧选项留着不用）。
    返回改了哪几个。"""
    have = list((field.get("property") or {}).get("options") or [])
    taken = {o.get("name") for o in have}
    renamed: list[str] = []
    options = []
    for option in have:
        old = option.get("name")
        new = RENAMED_DIMS.get(old)
        if new and new not in taken:
            renamed.append(f"{field.get('field_name')}：{old} → {new}")
            option = {**option, "name": new}
        options.append(option)
    names = {o.get("name") for o in options}
    options += [
        {"name": o["name"]}
        for o in (spec.get("property") or {}).get("options") or []
        if o["name"] not in names
    ]
    if not renamed and len(options) == len(have):
        return []
    body: dict[str, Any] = {
        "field_name": field["field_name"],
        "type": field.get("type", spec["type"]),
        "property": {**(field.get("property") or {}), "options": options},
    }
    if field.get("description"):
        body["description"] = field["description"]
    try:
        api.call("PUT", f"{path}/{field['field_id']}", json=body)
    except feishu.FeishuError as exc:
        if exc.code != feishu_table.DATA_NOT_CHANGE:
            raise
    return renamed


def upgrade_week_tables(
    ctx: Ctx, api: feishu.Client, bid: str, entry: dict[str, Any]
) -> bool:
    """这本周表格的两张表是旧版本的列（fields_version）就升上来，视图的筛选 / 排序 / 露出的列跟着重设。返回升没升。"""
    info = {"app_token": entry["app_token"], "url": entry.get("url")}
    upgraded = {}
    for kind, (_name, specs, make_views) in _TABLES.items():
        table = entry["tables"][kind]
        if int(table.get("fields_version") or 1) >= FIELDS_VERSION:
            continue
        table_id = table["table_id"]
        upgraded[kind] = upgrade_fields(api, info, table_id, specs())
        table["views"] = make_views(api, info, table_id)
        table["fields_version"] = FIELDS_VERSION
        _save_week(ctx, bid, entry)
    if not upgraded:
        return False
    with ctx.db.tx() as conn:
        # 列的意思变了（选中、本周 / 累计），这本里记过的行下次都原地重写一遍
        conn.execute(
            "UPDATE dashboard_records SET written_hash = NULL WHERE book_id = ?", (bid,)
        )
        log_event(
            conn,
            "dashboard",
            "dashboard_week_fields_upgraded",
            {"book_id": bid, "version": FIELDS_VERSION, **upgraded},
        )
    return True


def drop_blank_dashboards(api: feishu.Client, app: str) -> list[str] | None:
    """新建 / 整本复制的多维表格自带的空「Dashboard」（没有组件的）删掉；删不了就留着，不碍事。返回删了哪几个；
    连仪表盘都列不出来（多半是还没开权限）返回 None，下一次再试。"""
    dropped: list[str] = []
    try:
        listed = api.call("GET", f"/base/v3/bases/{app}/dashboards")
    except feishu.FeishuError:
        return None
    for item in books._v3(listed).get("items") or []:
        if item.get("name") not in BLANK_DASHBOARD_NAMES:
            continue
        try:
            detail = books._v3(
                api.call(
                    "GET", f"/base/v3/bases/{app}/dashboards/{item['dashboard_id']}"
                )
            )
            if detail.get("blocks"):
                continue
            api.call(
                "DELETE", f"/base/v3/bases/{app}/dashboards/{item['dashboard_id']}"
            )
            dropped.append(str(item["dashboard_id"]))
        except feishu.FeishuError:
            continue
    return dropped


# ---------------------------------------------------------------- 每天一个仪表盘（统计图）


def dashboard_name(day: str) -> str:
    return f"{dt.date.fromisoformat(day):%m-%d} 仪表盘"


def day_ms(ctx: Ctx, day: str) -> int:
    """这一天本地零点的毫秒时间戳：「日期」列写它，图表按它筛（["ExactDate", 毫秒]）。"""
    start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), _tz(ctx))
    return int(start.timestamp() * 1000)


def _shift(day: str, days: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


def _cond(field: str, operator: str, value: Any) -> dict[str, Any]:
    return {"field_name": field, "operator": operator, "value": value}


def _and(*conditions: dict[str, Any]) -> dict[str, Any]:
    return {"conjunction": "and", "conditions": list(conditions)}


def _on_day(ctx: Ctx, day: str) -> dict[str, Any]:
    return _cond(F_DAY, "is", ["ExactDate", day_ms(ctx, day)])


def _sum(*fields: str) -> list[dict[str, str]]:
    return [{"field_name": f, "rollup": "SUM"} for f in fields]


FIELD_OF = {m.key: m.field for m in METRICS}


def _stat(key: str) -> Callable[[Ctx, str], dict[str, Any]]:
    """整体那一行的一个指标（指标卡）。"""

    def config(ctx: Ctx, day: str) -> dict[str, Any]:
        return {
            "table_name": DATA_TABLE,
            "series": _sum(FIELD_OF[key]),
            "filter": _and(_on_day(ctx, day), _cond(F_DIM, "is", DIM_OVERALL)),
            "number_format": {"formatName": "digital", "precision": 0},
        }

    return config


def _by_name(dim: str, keys: tuple[str, ...]) -> Callable[[Ctx, str], dict[str, Any]]:
    """这一维（店铺 / 人员）各对象的几个指标，按名称分组。"""

    def config(ctx: Ctx, day: str) -> dict[str, Any]:
        return {
            "table_name": DATA_TABLE,
            "series": _sum(*(FIELD_OF[k] for k in keys)),
            "group_by": [
                {
                    "field_name": F_NAME,
                    "mode": "integrated",
                    "sort": {"type": "group", "order": "asc"},
                }
            ],
            "filter": _and(_on_day(ctx, day), _cond(F_DIM, "is", dim)),
        }

    return config


def _mix(group: str) -> Callable[[Ctx, str], dict[str, Any]]:
    """「看板构成」里一个图组的各项目（按表里的先后摆）。"""

    def config(ctx: Ctx, day: str) -> dict[str, Any]:
        return {
            "table_name": MIX_TABLE,
            "series": _sum(F_VALUE),
            "group_by": [
                {
                    "field_name": F_ITEM,
                    "mode": "integrated",
                    "sort": {"type": "view", "order": "asc"},
                }
            ],
            "filter": _and(_on_day(ctx, day), _cond(F_GROUP, "is", group)),
        }

    return config


def _trend(keys: tuple[str, ...]) -> Callable[[Ctx, str], dict[str, Any]]:
    """整体那一行的几个指标，近 TREND_DAYS 天（含这一天）按日期连成线。"""

    def config(ctx: Ctx, day: str) -> dict[str, Any]:
        return {
            "table_name": DATA_TABLE,
            "series": _sum(*(FIELD_OF[k] for k in keys)),
            "group_by": [
                {
                    "field_name": F_DAY,
                    "mode": "integrated",
                    "sort": {"type": "group", "order": "asc"},
                }
            ],
            "filter": _and(
                _cond(
                    F_DAY,
                    "isGreater",
                    ["ExactDate", day_ms(ctx, _shift(day, -TREND_DAYS))],
                ),
                _cond(F_DAY, "isLess", ["ExactDate", day_ms(ctx, _shift(day, 1))]),
                _cond(F_DIM, "is", DIM_OVERALL),
            ),
        }

    return config


def _store_stat(column: str, key: str) -> Callable[[Ctx, str], dict[str, Any]]:
    """一家店那一行的一个指标（指标卡）：按维度「店铺」和名称（店铺列名，如「3店 CozWeave H」）筛。"""

    def config(ctx: Ctx, day: str) -> dict[str, Any]:
        return {
            "table_name": DATA_TABLE,
            "series": _sum(FIELD_OF[key]),
            "filter": _and(
                _on_day(ctx, day),
                _cond(F_DIM, "is", DIM_STORE),
                _cond(F_NAME, "is", column),
            ),
            "number_format": {"formatName": "digital", "precision": 0},
        }

    return config


def _text(text: str) -> Callable[[Ctx, str], dict[str, Any]]:
    """一行文字（飞书存文字组件时会去掉换行，2026-11-04 实测：只写一行）。"""

    def config(ctx: Ctx, day: str) -> dict[str, Any]:
        return {"text": text}

    return config


def _title(ctx: Ctx, day: str) -> dict[str, Any]:
    """最上面的说明一行。"""
    when = dt.date.fromisoformat(day)
    return {
        "text": (
            f"**{when:%m-%d} 周{books.WEEKDAYS[when.weekday()]} POD 每日仪表盘**　"
            "最上面是今天各店的选中：候选表里勾了店铺、过了 5 分钟犹豫期还勾着的款；"
            "套图和自动化上架按选中那天算（今天选的款之后出完套图、上了架都记回今天，前几天的数会继续涨）；"
            "人员里扔图 / 裂变按上传人，选中 / 套图 / 上架按勾的人；"
            "标「现在」的是刷新时的快照"
            f"（每 {refresh_minutes(ctx):g} 分钟刷新，第二天早上 9 点定稿），其余按发生时间算；"
            f"明细在这本「{DATA_FOLDER}」文件夹里的「{DATA_TABLE}」「{MIX_TABLE}」"
        )
    }


@dataclass(frozen=True)
class Block:
    key: str
    name: str
    type: str
    # 12 列栅格：(x, y, w, h)；h 一格约 104 像素（2026-11-04 实测 standard_position）
    position: tuple[int, int, int, int]
    config: Callable[[Ctx, str], dict[str, Any]]


def _card(key: str, x: int, y: int, h: int = 2) -> Block:
    """整体那一行一个指标的指标卡；快照指标的名字后面标「（现在）」。"""
    snap = key in SNAP_KEYS
    name = f"{FIELD_OF[key]}（现在）" if snap else FIELD_OF[key]
    return Block(
        f"{'snap' if snap else 'flow'}_{key}",
        name,
        "statistics",
        (x, y, 2, h),
        _stat(key),
    )


def _pick_cards(ctx: Ctx) -> list[Block]:
    """第一排：每家店的选中（一家一张，6 张一行）+ 合计（款），合计占这一行剩下的宽度。"""
    out = []
    for i, spec in enumerate(_store_specs(ctx)):
        out.append(
            Block(
                f"pick_{spec.key}",
                f"{spec.label}选中",
                "statistics",
                (2 * (i % 6), 1 + 2 * (i // 6), 2, 2),
                _store_stat(spec.column, "picked"),
            )
        )
    n = len(out)
    x, y = 2 * (n % 6), 1 + 2 * (n // 6)
    out.append(
        Block(
            "pick_total",
            "今天选中（款，交去做套图）",
            "statistics",
            (x, y, 12 - x, 2),
            _stat("picked"),
        )
    )
    return out


def blocks(ctx: Ctx) -> list[Block]:
    """这一天仪表盘的组件（建的先后 = 列表顺序）。2026-11-05 用户定：最前面是四家店的选中（数字 + 图），
    裂变出图 / 套图生成 / 上架（自动化 vs 精作）分段写清楚。店铺多于 5 家时选中卡片换行，下面整体往下挪。"""
    picks = _pick_cards(ctx)
    y = max(b.position[1] + b.position[3] for b in picks)
    out = [Block("title", "说明", "text", (0, 0, 12, 1), _title), *picks]

    def row(*items: Block) -> None:
        out.extend(items)

    row(
        Block(
            "pick_stores",
            "各店今天选中（款）",
            "column",
            (0, y, 8, 4),
            _by_name(DIM_STORE, ("picked",)),
        ),
        Block(
            "pick_share",
            "各店选中占比",
            "ring",
            (8, y, 4, 4),
            _by_name(DIM_STORE, ("picked",)),
        ),
    )
    y += 4
    row(
        Block(
            "sec_fission",
            "裂变出图说明",
            "text",
            (0, y, 12, 1),
            _text(
                "**裂变出图**　参考图拆解 → 策划裂变方向 → 生成裂变图（张）→ 人在候选表里选款；和下面 mooya 出的套图是两回事"
            ),
        )
    )
    y += 1
    row(
        *(
            _card(k, 2 * i, y)
            for i, k in enumerate(
                (
                    "seeds",
                    "directions",
                    "images",
                    "pending",
                    "jobs_running",
                    "images_left",
                )
            )
        )
    )
    y += 2
    row(
        Block(
            "people",
            "各人今天（扔图 / 裂变出图按上传人，选中 / 上架按勾的人）",
            "bar",
            (0, y, 6, 5),
            _by_name(DIM_PERSON, ("seeds", "images", "picked", "listed")),
        ),
        Block("directions", "裂变方向构成", "pie", (6, y, 3, 5), _mix("方向构成")),
        Block(
            "selection",
            "选款结果（选中款 / 没选张）",
            "pie",
            (9, y, 3, 5),
            _mix("选款结果"),
        ),
    )
    y += 5
    row(
        Block(
            "sec_scenes",
            "套图生成说明",
            "text",
            (0, y, 12, 1),
            _text(
                "**套图生成**　选中的款交 mooya 生成场景套图（款），出完才能上架；完成 / 失败按选中那天算"
                "（今天选的款之后出完也记回今天），生成中 / 等人工是现在的数"
            ),
        )
    )
    y += 1
    row(
        *(
            _card(k, 2 * i, y, 3)
            for i, k in enumerate(
                ("scenes_done", "scenes_active", "scenes_failed", "scenes_parked")
            )
        ),
        Block("scenes", "套图生成", "ring", (8, y, 4, 3), _mix("套图")),
    )
    y += 3
    row(
        Block(
            "sec_listing",
            "上架说明",
            "text",
            (0, y, 12, 1),
            _text(
                "**上架**　自动化上架 = 候选表勾店铺 → 套图 → mooya 全自动上架（款 × 店），按选中那天算："
                "今天选的款之后几天上的架也记回今天，所以前几天的数会继续涨；"
                "精作上架 = mooya 交付工作台人工精作的 1店 / 2店（款），不经过候选表，按上架那天算"
            ),
        )
    )
    y += 1
    row(
        *(
            _card(k, 2 * i, y)
            for i, k in enumerate(
                ("listed", "crafted", "week_listed", "week_crafted", "queue", "alerts")
            )
        )
    )
    y += 2
    row(
        Block(
            "stores",
            "各店今天上架（自动化按选中日 / 精作按上架日）",
            "column",
            (0, y, 6, 5),
            _by_name(DIM_STORE, ("listed", "crafted")),
        ),
        Block(
            "stores_week",
            "本周各店上架（自动化按选中日 / 精作按上架日）",
            "column",
            (6, y, 6, 5),
            _by_name(DIM_STORE, ("week_listed", "week_crafted")),
        ),
    )
    y += 5
    row(
        Block(
            "pipeline",
            "自动化上架流水线（现在）",
            "column",
            (0, y, 6, 5),
            _mix("上架流水线"),
        ),
        Block(
            "stores_total",
            "累计各店上架（自动化 / 精作）",
            "column",
            (6, y, 6, 5),
            _by_name(DIM_STORE, ("total_listed", "total_crafted")),
        ),
    )
    y += 5
    row(
        Block(
            "trend_images",
            f"近 {TREND_DAYS} 天裂变出图与方向",
            "line",
            (0, y, 6, 5),
            _trend(("images", "directions")),
        ),
        Block(
            "trend_listing",
            f"近 {TREND_DAYS} 天选中与上架（自动化上架按选中日）",
            "line",
            (6, y, 6, 5),
            _trend(("picked", "listed", "crafted")),
        ),
    )
    return out


def block_body(ctx: Ctx, block: Block, day: str) -> dict[str, Any]:
    x, y, w, h = block.position
    return {
        "name": block.name,
        "type": block.type,
        "data_config": block.config(ctx, day),
        "position": {"x": x, "y": y, "w": w, "h": h},
    }


def _found_id(data: Any, *keys: str) -> str:
    """Base v3 返回里的 id（顶层或包在一层对象里）。"""
    data = books._v3(data)
    for key in keys:
        if isinstance(data, dict) and data.get(key):
            return str(data[key])
    for value in data.values() if isinstance(data, dict) else ():
        if isinstance(value, dict):
            for key in keys:
                if value.get(key):
                    return str(value[key])
    raise KeyError(f"返回里没有 {keys}：{dumps(data)[:200]}")


def ensure_day_dashboard(
    ctx: Ctx,
    api: feishu.Client,
    week: dict[str, Any],
    where: dict[str, Any],
    day: str,
    info: dict[str, Any],
    save: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """这一天的「11-04 仪表盘」：建在那天所在的周表格里、挪进那天的文件夹（where = books.day_info），再按 blocks(ctx) 一个一个
    建组件（必须串行），每做完一步 save(info) 一次，断了接着做、不重复。
    info = {dashboard_id, app_token, book_id, name, url, placed, blocks: {键: block_id}, complete}。"""
    app = str(week["app_token"])
    if not info.get("dashboard_id"):
        data = api.call(
            "POST",
            f"/base/v3/bases/{app}/dashboards",
            json={"name": dashboard_name(day)},
        )
        dashboard_id = _found_id(data, "dashboard_id", "block_id", "id")
        info.update(
            dashboard_id=dashboard_id,
            app_token=app,
            book_id=week["book_id"],
            name=dashboard_name(day),
            url=views.link(week.get("url"), table_id=dashboard_id),
            placed=False,
            blocks={},
            blocks_version=BLOCKS_VERSION,
        )
        save(info)
    if not info.get("placed"):
        api.call(
            "POST",
            f"/base/v3/bases/{app}/blocks/{info['dashboard_id']}/move",
            json={"parent_id": where["folder_id"]},
        )
        info["placed"] = True
        save(info)
    made = info.setdefault("blocks", {})
    if info.get("complete"):
        # 建完的不在末尾补组件：位置是按建的时候的组件排的，补上的会压在原来的组件上（组件变了由 _stale_info 删掉重建）
        return info
    for block in blocks(ctx):
        if block.key in made:
            continue
        data = api.call(
            "POST",
            f"/base/v3/bases/{app}/dashboards/{info['dashboard_id']}/blocks",
            json=block_body(ctx, block, day),
        )
        made[block.key] = _found_id(data, "block_id", "id")
        save(info)
    if not info.get("complete"):
        info["complete"] = True
        save(info)
        with ctx.db.tx() as conn:
            log_event(
                conn,
                "dashboard",
                "dashboard_day_created",
                {"day": day, "dashboard_id": info["dashboard_id"], "blocks": len(made)},
            )
    return info


def scope_error(exc: BaseException) -> bool:
    return isinstance(exc, feishu.FeishuError) and exc.code in uploaders.NO_SCOPE_CODES


def _dashboard_error(exc: BaseException) -> str:
    if scope_error(exc):
        return f"应用没开仪表盘权限：在飞书开放平台开 {DASHBOARD_SCOPES} 并发布版本，之后 podctl dashboard sync"
    return f"仪表盘没建成：{type(exc).__name__}: {exc}"[:300]


# ---------------------------------------------------------------- 天与行


def day_row(ctx: Ctx, day: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT * FROM dashboard_days WHERE day = ?", (day,))
    if not row:
        return None
    out = dict(row)
    out["info"] = loads(out.pop("info_json"), {}) or {}
    return out


def _save_day(ctx: Ctx, day: str, **cols: Any) -> None:
    """改这一天的一行（没有就建）：cols 里的 info 存成 info_json，其余按列名写。"""
    now = now_iso()
    if "info" in cols:
        cols["info_json"] = dumps(cols.pop("info"))
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO dashboard_days(day, created_at, updated_at) VALUES(?, ?, ?)"
            " ON CONFLICT(day) DO NOTHING",
            (day, now, now),
        )
        if cols:
            sets = ", ".join(f"{k} = ?" for k in cols)
            conn.execute(
                f"UPDATE dashboard_days SET {sets}, updated_at = ? WHERE day = ?",
                (*cols.values(), now, day),
            )


def _rename_dims(ctx: Ctx) -> None:
    """维度改过名（RENAMED_DIMS）：dashboard_rows / dashboard_records 里记下的行原地改过来，飞书那一行（行号）接着用。
    新名字下已经有同一行的不动。同步、重算、查看之前都先跑一次，没有旧名字的行时只是两次查询。"""
    keys = {"dashboard_rows": ("day", "key"), "dashboard_records": ("book_id", "day", "key")}
    for old, new in RENAMED_DIMS.items():
        for table, cols in keys.items():
            if not ctx.db.scalar(f"SELECT 1 FROM {table} WHERE dim = ? LIMIT 1", (old,)):
                continue
            same = " AND ".join(f"n.{c} = {table}.{c}" for c in cols)
            with ctx.db.tx() as conn:
                conn.execute(
                    f"UPDATE {table} SET dim = ? WHERE dim = ?"
                    f" AND NOT EXISTS (SELECT 1 FROM {table} n WHERE n.dim = ? AND {same})",
                    (new, old, new),
                )


def _stored_values(
    ctx: Ctx, day: str, dims: tuple[str, ...] | None = None
) -> dict[tuple[str, str], dict[str, Any]]:
    """dashboard_rows 里这一天记下的值（各本周表格的行都按它写；快照晚定稿、重算历史时从这里取）。"""
    return {
        (r["dim"], r["key"]): {**dict(r), "values": loads(r["values_json"], {}) or {}}
        for r in ctx.db.q("SELECT * FROM dashboard_rows WHERE day = ?", (day,))
        if dims is None or r["dim"] in dims
    }


def _save_values(ctx: Ctx, day: str, rows: list[dict[str, Any]]) -> None:
    """这一天的值记进 dashboard_rows（不再有的行删掉）。"""
    keep = {(r["dim"], r["key"]) for r in rows}
    stamp = now_iso()
    with ctx.db.tx() as conn:
        for row in rows:
            conn.execute(
                "INSERT INTO dashboard_rows(day, dim, key, name, values_json, updated_at) VALUES(?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(day, dim, key) DO UPDATE SET name = excluded.name,"
                " values_json = excluded.values_json, updated_at = excluded.updated_at",
                (day, row["dim"], row["key"], row["name"], dumps(row["values"]), stamp),
            )
        for dim, key in set(_stored_values(ctx, day)) - keep:
            conn.execute(
                "DELETE FROM dashboard_rows WHERE day = ? AND dim = ? AND key = ?",
                (day, dim, key),
            )


def _records(
    ctx: Ctx, bid: str, day: str, dims: tuple[str, ...]
) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (r["dim"], r["key"]): dict(r)
        for r in ctx.db.q(
            "SELECT * FROM dashboard_records WHERE book_id = ? AND day = ?", (bid, day)
        )
        if r["dim"] in dims
    }


def _data_payload(
    ctx: Ctx, day: str, row: dict[str, Any], final: bool
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        F_NAME: row["name"],
        F_DAY: day_ms(ctx, day),
        F_DIM: row["dim"],
        F_ORDER: row["order"],
        F_FINAL: final,
        # 空的写 None：飞书按清空处理
        F_NOTE: row.get("note") or None,
    }
    for m in METRICS:
        value = row["values"].get(m.key)
        if value is not None:
            fields[m.field] = int(value)
    return fields


def _mix_payload(
    ctx: Ctx, day: str, row: dict[str, Any], final: bool
) -> dict[str, Any]:
    value = row["values"].get("value")
    return {
        F_ITEM: row["name"],
        F_DAY: day_ms(ctx, day),
        F_GROUP: row["group"],
        F_VALUE: None if value is None else int(value),
        F_ORDER: row["order"],
    }


def mix_rows(values: dict[str, Any]) -> list[dict[str, Any]]:
    """整体那一行的值换算成「看板构成」的行（值是 None 的快照项写空）。"""
    rows = []
    for group, items in MIX_GROUPS:
        for key, item in items:
            rows.append(
                {
                    "dim": DIM_MIX,
                    "key": f"{group}/{key}",
                    "name": item,
                    "group": group,
                    "order": len(rows),
                    "values": {"value": values.get(key)},
                }
            )
    return rows


def _records_path(info: dict[str, Any]) -> str:
    return f"/bitable/v1/apps/{info['app_token']}/tables/{info['table_id']}/records"


def _absent(
    api: feishu.Client, info: dict[str, Any], record_ids: list[str]
) -> set[str]:
    """这几行里飞书上已经没有的（人删了）。"""
    if not record_ids:
        return set()
    data = api.call(
        "POST", f"{_records_path(info)}/batch_get", json={"record_ids": record_ids}
    )
    return {str(r) for r in data.get("absent_record_ids") or []}


def _write(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    bid: str,
    day: str,
    rows: list[dict[str, Any]],
    *,
    dims: tuple[str, ...],
    payload: Callable[[Ctx, str, dict[str, Any], bool], dict[str, Any]],
    final: bool,
    now: dt.datetime,
    stamp_field: str | None = None,
    always: str | None = None,
) -> dict[str, int]:
    """把这一天、这几维的行写进一本周表格的一张表（行号记在 dashboard_records，按周表格分）：新行建、变了的行改（always
    那一维每次都改）、不再有的行删；人删掉的行重建。stamp_field：改到的行写上这次的时间（不算进「变没变」）。"""
    stored = _records(ctx, bid, day, dims)
    wanted = {(r["dim"], r["key"]) for r in rows}
    stamp = int(now.timestamp() * 1000)
    plan: list[tuple[dict[str, Any], dict[str, Any], str, str | None]] = []
    for row in rows:
        fields = payload(ctx, day, row, final)
        digest = sha256_text(canonical_json(fields))
        old = stored.get((row["dim"], row["key"])) or {}
        if (
            old.get("record_id")
            and old.get("written_hash") == digest
            and row["dim"] != always
        ):
            continue
        if stamp_field:
            fields = {**fields, stamp_field: stamp}
        plan.append((row, fields, digest, old.get("record_id")))
    gone = [old for key, old in stored.items() if key not in wanted]
    absent = _absent(
        api,
        info,
        [rid for *_x, rid in plan if rid]
        + [g["record_id"] for g in gone if g.get("record_id")],
    )
    creates = [
        (row, fields, digest)
        for row, fields, digest, rid in plan
        if not rid or rid in absent
    ]
    updates = [
        (row, fields, digest, rid)
        for row, fields, digest, rid in plan
        if rid and rid not in absent
    ]
    path = _records_path(info)
    made: list[str] = []
    if creates:
        data = api.call(
            "POST",
            f"{path}/batch_create",
            # 新建的行不带空值（清空只在改行时用）
            json={
                "records": [
                    {"fields": {k: v for k, v in fields.items() if v is not None}}
                    for _row, fields, _d in creates
                ]
            },
        )
        made = [str(r["record_id"]) for r in data.get("records") or []]
        if len(made) != len(creates):
            raise KeyError(f"建行返回了 {len(made)} 行，要建 {len(creates)} 行")
    if updates:
        api.call(
            "POST",
            f"{path}/batch_update",
            json={
                "records": [
                    {"record_id": rid, "fields": fields}
                    for _r, fields, _d, rid in updates
                ]
            },
        )
    dropped = [
        g["record_id"]
        for g in gone
        if g.get("record_id") and g["record_id"] not in absent
    ]
    if dropped:
        api.call("POST", f"{path}/batch_delete", json={"records": dropped})
    written = [
        *(
            (row, digest, rid)
            for (row, _f, digest), rid in zip(creates, made, strict=True)
        ),
        *((row, digest, rid) for row, _f, digest, rid in updates),
    ]
    stamp_iso = now_iso()
    with ctx.db.tx() as conn:
        for row, digest, rid in written:
            conn.execute(
                "INSERT INTO dashboard_records(book_id, day, dim, key, record_id, written_hash, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?, ?) ON CONFLICT(book_id, day, dim, key) DO UPDATE SET"
                " record_id = excluded.record_id, written_hash = excluded.written_hash,"
                " updated_at = excluded.updated_at",
                (bid, day, row["dim"], row["key"], rid, digest, stamp_iso),
            )
        for g in gone:
            conn.execute(
                "DELETE FROM dashboard_records WHERE book_id = ? AND day = ? AND dim = ? AND key = ?",
                (bid, day, g["dim"], g["key"]),
            )
    return {"created": len(creates), "updated": len(updates), "deleted": len(gone)}


def _with_previous(
    ctx: Ctx, day: str, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """不重算快照时（定稿晚了、定稿后回头重算、重算历史某天、回填）：快照列和快照时刻用上一次记下的值；上一次也没有的留空。"""
    stored = _stored_values(ctx, day, DIMS)
    for row in rows:
        old = (stored.get((row["dim"], row["key"])) or {}).get("values") or {}
        for key in SNAP_KEYS:
            if key in row["values"] and row["values"][key] is None:
                row["values"][key] = old.get(key)
        if old.get(SNAP_AT):
            row["values"].setdefault(SNAP_AT, old[SNAP_AT])
    # 只有快照里有数的人员行（重算时没算快照，这一行就不见了）：照旧留着
    seen = {(r["dim"], r["key"]) for r in rows}
    for (dim, key), old in stored.items():
        if dim == DIM_PERSON and (dim, key) not in seen:
            values = {
                m.key: (old["values"].get(m.key) if m.kind == SNAP else 0)
                for m in METRICS
                if dim in m.dims
            }
            if any(values.values()):
                rows.append(
                    {
                        "dim": dim,
                        "key": key,
                        # 记下的可能是改名前的叫法（「未登记上传人」）
                        "name": NONE_NAME if key == KEY_NONE else old["name"],
                        "order": 100 + len(rows),
                        "values": values,
                        "note": "",
                    }
                )
    return rows


def _rows_for(
    ctx: Ctx,
    api: feishu.Client,
    day: str,
    *,
    snapshot: bool,
    final: bool,
    now: dt.datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """这一天要写的行：(「看板数据」的行, 「看板构成」的行)。"""

    def name_of(open_id: str) -> str | None:
        return uploaders.name(ctx, api, open_id)

    result = metrics(ctx, day, snapshot=snapshot, names=name_of)
    rows = result["rows"] if snapshot else _with_previous(ctx, day, result["rows"])
    overall = rows[0]
    if snapshot:
        overall["values"][SNAP_AT] = iso(now)
    overall["note"] = _overall_note(ctx, day, overall["values"], final=final, now=now)
    if result["errors"]:
        overall["note"] += "；" + "；".join(result["errors"])
    return rows, mix_rows(overall["values"])


def _overall_note(
    ctx: Ctx, day: str, values: dict[str, Any], *, final: bool, now: dt.datetime
) -> str:
    """整体那一行的「说明」：快照是哪一刻的。定稿后回头重算时说明不变（快照时刻记在值里；那之前记的行没有，用定稿时刻），
    数没变就不用重写这一行。"""
    snap = _instant(values.get(SNAP_AT))
    if final:
        snap = snap or _instant((day_row(ctx, day) or {}).get("finalized_at"))
        when = f"{snap.astimezone(_tz(ctx)):%m-%d %H:%M} 的" if snap else "定稿前最后一次刷新的"
        return f"已定稿：快照列是 {when}；按选中日的列还会跟着这天选的款之后出完的套图和上的架更新"
    stamp = (snap or now).astimezone(_tz(ctx))
    return f"每 {refresh_minutes(ctx):g} 分钟刷新；快照列是 {stamp:%H:%M} 的"


def _write_day(
    ctx: Ctx,
    api: feishu.Client,
    entry: dict[str, Any],
    bid: str,
    day: str,
    rows: list[dict[str, Any]],
    mix: list[dict[str, Any]],
    *,
    final: bool,
    now: dt.datetime,
    always: str | None = DIM_OVERALL,
) -> dict[str, Any]:
    """always：这一维的行数没变也改（整体那一行的「更新时间」就是这次刷新）；已定稿的日子给 None，数没变就不碰飞书。"""
    counts = _write(
        ctx,
        api,
        table_info(entry, "data"),
        bid,
        day,
        rows,
        dims=DIMS,
        payload=_data_payload,
        final=final,
        now=now,
        stamp_field=F_UPDATED,
        always=always,
    )
    counts["mix"] = _write(
        ctx,
        api,
        table_info(entry, "mix"),
        bid,
        day,
        mix,
        dims=(DIM_MIX,),
        payload=_mix_payload,
        final=final,
        now=now,
    )
    return counts


def _backfill(
    ctx: Ctx,
    api: feishu.Client,
    entry: dict[str, Any],
    bid: str,
    skip: str,
    now: dt.datetime,
) -> list[str]:
    """刚建好两张表的周表格：把窗口里记过的别的日子（之前那几天，近 14 天趋势要用）按记下的值写进去（快照用记下的）。"""
    start, end = window(bid)
    done = []
    for r in ctx.db.q(
        "SELECT day, finalized_at FROM dashboard_days WHERE refreshed_at IS NOT NULL"
        " AND day >= ? AND day <= ? AND day <> ? ORDER BY day",
        (start, end, skip),
    ):
        rows, mix = _rows_for(
            ctx, api, r["day"], snapshot=False, final=bool(r["finalized_at"]), now=now
        )
        _write_day(
            ctx,
            api,
            entry,
            bid,
            r["day"],
            rows,
            mix,
            final=bool(r["finalized_at"]),
            now=now,
        )
        done.append(r["day"])
    return done


class _Busy(Exception):
    """表格同步正占着租约，这一轮先不建周表格 / 那天的文件夹。"""


def _place(
    ctx: Ctx, api: feishu.Client, day: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """这一天所在的周表格（那一周写满续了本的，是那天的文件夹在的那一本）和那天的文件夹（books.ensure_day）：还没有就建，
    要拿选款表同步的租约，拿不到报 _Busy。"""
    where = books.day_info(ctx, day) or {}
    week = books.book(ctx, str(where.get("book_id") or books.book_id(day))) or {}
    if where.get("table_id") and where.get("folder_id") and week.get("templates"):
        return week, where
    if not lease.take(ctx, feishu_table.LEASE_KEY, CREATE_LEASE_SECONDS):
        raise _Busy(
            "选款表正在同步（建周表格、那天的文件夹和它用同一把租约），这一轮先不建"
        )
    try:
        where = books.ensure_day(ctx, api, day)
        return books.book(ctx, where["book_id"]) or {}, where
    finally:
        lease.drop(ctx, feishu_table.LEASE_KEY)


def sync_day(
    ctx: Ctx,
    api: feishu.Client,
    day: str,
    *,
    snapshot: bool,
    final: bool,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """算好这一天，写进它那一周（和趋势窗口盖到它、已经建好两张表的后几周）的「看板数据」「看板构成」，再建好（或接着建）
    这一天的仪表盘、挪进那天的文件夹；final 时标定稿。仪表盘建不成只记在这一天的 error 上，数照样写。"""
    now = now or utcnow()
    try:
        week, where = _place(ctx, api, day)
    except _Busy as exc:
        _save_day(ctx, day, error=str(exc), failed_at=iso(now))
        return {"day": day, "waiting": str(exc)}
    home = week["book_id"]
    rows, mix = _rows_for(ctx, api, day, snapshot=snapshot, final=final, now=now)
    _save_values(ctx, day, rows + mix)
    counts: dict[str, Any] = {}
    backfilled: dict[str, list[str]] = {}
    known = week_tables(ctx)
    for bid in with_parts(ctx, books_of(day)):
        if bid != home and not week_ready(known.get(bid)):
            continue
        entry, fresh = ensure_week_tables(
            ctx, api, week if bid == home else books.book(ctx, bid) or {}
        )
        if fresh:
            backfilled[bid] = _backfill(ctx, api, entry, bid, day, now)
        written = _write_day(
            ctx,
            api,
            entry,
            bid,
            day,
            rows,
            mix,
            final=final,
            now=now,
            always=None if final else DIM_OVERALL,
        )
        if bid == home:
            counts = written
    found = day_row(ctx, day) or {}
    info = dict(found.get("info") or {})

    def save(current: dict[str, Any]) -> None:
        _save_day(
            ctx,
            day,
            info=current,
            app_token=current.get("app_token"),
            table_id=current.get("dashboard_id"),
        )

    error = None
    stale = _stale_info(info, ctx, finalized=bool(found.get("finalized_at")))
    if _in_old_base(ctx, found):
        # 仪表盘还在单独那本里：数照写，仪表盘等 dashboard migrate 搬（别的本里的仪表盘挪不进这本的文件夹）
        error = f"仪表盘还在单独那本「{BASE_TITLE}」里，等 dashboard migrate 搬进那天的文件夹"
    elif stale and not _drop_stale(api, info.get("app_token"), info["dashboard_id"]):
        # 旧版组件的仪表盘删不掉时先不建新的（不然那天的文件夹里会有两个），下一次刷新再试
        error = "旧版仪表盘没删掉，下一次刷新再删了重建"
    else:
        if stale:
            info = {}
            save(info)
        try:
            info = ensure_day_dashboard(ctx, api, week, where, day, info, save)
        except _FAILURES as exc:
            error = _dashboard_error(exc)
        else:
            # 高级权限下新建的仪表盘默认只有可管理的人能看。授过一次就记在这一天上，下次刷新不再问飞书。
            if not info.get("readers_granted"):
                try:
                    books.grant_dashboards_read(
                        api,
                        str(info.get("app_token") or week["app_token"]),
                        skip=BLANK_DASHBOARD_NAMES,
                    )
                except _FAILURES as exc:
                    error = f"仪表盘别人看不到：{type(exc).__name__}: {exc}"[:300]
                else:
                    info["readers_granted"] = True
                    save(info)
    cols: dict[str, Any] = {"refreshed_at": iso(now), "error": error, "failed_at": None}
    # 重算已定稿的那一天（rebuild / migrate）：定稿时间留第一次的
    newly = final and not (day_row(ctx, day) or {}).get("finalized_at")
    if newly:
        cols["finalized_at"] = iso(now)
    _save_day(ctx, day, **cols)
    if newly:
        with ctx.db.tx() as conn:
            log_event(
                conn,
                "dashboard",
                "dashboard_finalized",
                {"day": day, "snapshot": snapshot},
            )
    return {
        "day": day,
        "book_id": home,
        "url": info.get("url"),
        "final": final,
        **counts,
        "blocks": len(info.get("blocks") or {}),
        **({"backfilled": backfilled} if backfilled else {}),
        **({"error": error} if error else {}),
    }


def _due_past(ctx: Ctx, now: dt.datetime) -> list[str]:
    """要回头定稿的前几天：刷过、还没定稿、在 FINALIZE_DAYS 以内。"""
    current = dt.date.fromisoformat(today(ctx, now))
    floor = (current - dt.timedelta(days=FINALIZE_DAYS)).isoformat()
    return [
        r["day"]
        for r in ctx.db.q(
            "SELECT day FROM dashboard_days WHERE finalized_at IS NULL AND refreshed_at IS NOT NULL"
            " AND day < ? AND day >= ? ORDER BY day",
            (current.isoformat(), floor),
        )
    ]


def _activity_by_day(ctx: Ctx) -> dict[str, dt.datetime]:
    """按选中日记的那几列（选中、套图生成完成 / 失败、自动化上架），每个日子最近一次能改它的动作：一款的勾定下来、取消、
    上架、套图开始重出 / 出完。一款的动作算到它各店那一行定下来的每一天（最早那家店取消了，整体的选中会挪到另一家店那天）；
    没有选中记录的老套图按出完那天。别的列按发生那天算，过了那天就不会再变，不用回头。"""
    days_of: dict[str, set[str]] = defaultdict(set)
    stamps: dict[str, list[Any]] = defaultdict(list)
    for r in ctx.db.q(
        "SELECT asset_id, state, chosen_at, listed_at, created_at, updated_at FROM store_listings"
    ):
        day = _local(ctx, r["chosen_at"])
        if day:
            days_of[r["asset_id"]].add(day)
        # chosen_at 是人勾的时刻（犹豫期满后才写进来）：写进来的时刻也算一次动静，免得早于上次刷新而漏掉
        stamps[r["asset_id"]] += [r["chosen_at"], r["listed_at"], r["created_at"]]
        if r["state"] == CANCELLED:
            stamps[r["asset_id"]].append(r["updated_at"])
    for r in ctx.db.q("SELECT asset_id, created_at, finished_at FROM scene_sets"):
        stamps[r["asset_id"]] += [r["created_at"], r["finished_at"]]
        if r["asset_id"] not in days_of and (day := _local(ctx, r["finished_at"])):
            days_of[r["asset_id"]].add(day)
    latest: dict[str, dt.datetime] = {}
    for asset_id, days in days_of.items():
        moments = [when for ts in stamps[asset_id] if (when := _instant(ts))]
        if not moments:
            continue
        when = max(moments)
        for day in days:
            if day not in latest or latest[day] < when:
                latest[day] = when
    return latest


def _due_follow(ctx: Ctx, now: dt.datetime) -> list[str]:
    """已经刷过的前几天里，上次刷新之后那天选的款又有新动作的（不限天数）：按选中日的列回头重算，已定稿的快照不动。"""
    latest = _activity_by_day(ctx)
    due: list[str] = []
    for r in ctx.db.q(
        "SELECT day, refreshed_at FROM dashboard_days WHERE day < ? ORDER BY day",
        (today(ctx, now),),
    ):
        activity = latest.get(r["day"])
        refreshed = _instant(r["refreshed_at"])
        if activity and (refreshed is None or activity > refreshed):
            due.append(r["day"])
    return due


def _failed_recently(
    row: dict[str, Any] | None, now: dt.datetime, minutes: float
) -> bool:
    failed = parse_iso((row or {}).get("failed_at"))
    return bool(failed) and now - failed < dt.timedelta(minutes=minutes)


def _retry_minutes(ctx: Ctx, row: dict[str, Any] | None) -> float:
    waiting = str((row or {}).get("error") or "").startswith("选款表正在同步")
    return BUSY_RETRY_MINUTES if waiting else refresh_minutes(ctx)


def _refresh_due(ctx: Ctx, row: dict[str, Any] | None, now: dt.datetime) -> bool:
    """这天该刷了：上次失败还没过间隔就先等；否则没刷过，或距上次已过 refresh_minutes。"""
    if _failed_recently(row, now, _retry_minutes(ctx, row)):
        return False
    last = parse_iso((row or {}).get("refreshed_at"))
    return not last or now - last >= dt.timedelta(
        minutes=refresh_minutes(ctx), seconds=-30
    )


def has_work(ctx: Ctx, now: dt.datetime | None = None) -> bool:
    """开着、而且：今天、还没定稿的前一天，或那天选的款之后又有新动作的前几天该刷了（都按 refresh_minutes，上次失败的
    等一个间隔再来）。"""
    if not enabled(ctx):
        return False
    now = now or utcnow()
    for day in (*_due_past(ctx, now), *_due_follow(ctx, now)):
        if _refresh_due(ctx, day_row(ctx, day), now):
            return True
    return _refresh_due(ctx, day_row(ctx, today(ctx, now)), now)


def kick(ctx: Ctx) -> dict[str, Any] | None:
    """巡检到点时在后台跑 `dashboard sync`（没到刷新间隔、已经在跑就不拉）。"""
    if not has_work(ctx) or lease.active(ctx, LEASE_KEY):
        return None
    if any(t["kind"] == "dashboard" for t in bg.running(ctx)):
        return None
    return bg.spawn(ctx, ["dashboard", "sync"], kind="dashboard")


def _require(ctx: Ctx) -> None:
    if not enabled(ctx):
        raise StageError(
            "每日仪表盘没开：podflow.yaml 里 dashboard.enabled: true，还要开着每周选款表（table.weekly，仪表盘放在"
            "那天的文件夹里）"
        )


def run(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any]:
    """`dashboard sync`：先刷新还没定稿的前几天（到第二天 09:00 才定稿，那时连快照；再晚只定稿），再回头重算那天选的款
    之后又有新动作、到了刷新间隔的前几天（已定稿的只重算数，快照不动），最后刷新今天。"""
    _require(ctx)
    now = now or utcnow()
    if not lease.take(ctx, LEASE_KEY, LEASE_SECONDS):
        return {"skipped": "另一个看板同步正在跑"}
    out: dict[str, Any] = {"days": [], "errors": []}
    try:
        _rename_dims(ctx)
        with feishu.Client(ctx) as api:
            plan: list[tuple[str, bool, bool]] = []
            seen: set[str] = set()
            for day in _due_past(ctx, now):
                seen.add(day)
                snapshot, final = _close_plan(ctx, day, now, already=False)
                plan.append((day, snapshot, final))
            for day in _due_follow(ctx, now):
                if day in seen or not _refresh_due(ctx, day_row(ctx, day), now):
                    continue
                already = bool((day_row(ctx, day) or {}).get("finalized_at"))
                plan.append((day, *_close_plan(ctx, day, now, already=already)))
            plan.sort(key=lambda item: item[0])
            plan.append((today(ctx, now), True, False))
            for day, snapshot, final in plan:
                try:
                    out["days"].append(
                        sync_day(ctx, api, day, snapshot=snapshot, final=final, now=now)
                    )
                except (*_FAILURES, StageError) as exc:
                    error = f"{type(exc).__name__}: {exc}"[:300]
                    _save_day(ctx, day, error=error, failed_at=iso(now))
                    out["errors"].append({"day": day, "error": error})
    finally:
        lease.drop(ctx, LEASE_KEY)
    return out


def _drop_dashboard(
    api: feishu.Client, app: str | None, dashboard_id: str | None
) -> bool:
    if not (app and dashboard_id):
        return False
    try:
        api.call("DELETE", f"/base/v3/bases/{app}/dashboards/{dashboard_id}")
    except feishu.FeishuError:
        return False
    return True


def _stale_info(info: dict[str, Any], ctx: Ctx | None = None, *, finalized: bool = False) -> bool:
    """这一天的仪表盘是旧版组件建的（BLOCKS_VERSION 加过），或还没定稿、建完以后该有的组件变了（给了 ctx 时看
    _blocks_changed）。已经定稿的那天组件变了不重建：加店前的日子本来就没有这家店；也不补（ensure_day_dashboard）。"""
    if not info.get("dashboard_id"):
        return False
    if int(info.get("blocks_version") or 1) < BLOCKS_VERSION:
        return True
    return ctx is not None and not finalized and _blocks_changed(ctx, info)


def _blocks_changed(ctx: Ctx, info: dict[str, Any]) -> bool:
    """建完的仪表盘记下的组件和现在 blocks(ctx) 的不一样：加店 / 去店后店铺选中卡变了，位置跟着整体挪，只补缺的会压在原来的
    合计卡上（2026-11-13 加 5店 / 6店）。店铺配置写错了（doctor 报）不算，免得每天的仪表盘都被重建成没有店铺卡的。"""
    from . import stores  # 上架模块依赖很多模块，放到用时再导入
    from .config import ConfigError

    try:
        stores.all_stores(ctx)
    except ConfigError:
        return False
    return bool(info.get("complete")) and set(info.get("blocks") or {}) != {b.key for b in blocks(ctx)}


def _drop_stale(api: feishu.Client, app: str | None, dashboard_id: str) -> bool:
    """删旧版组件的仪表盘；删不掉时看它还在不在（读不到了就是人删掉了，也算删了）。"""
    if _drop_dashboard(api, app, dashboard_id):
        return True
    try:
        api.call("GET", f"/base/v3/bases/{app}/dashboards/{dashboard_id}")
    except feishu.FeishuError:
        return True
    return False


def rebuild(
    ctx: Ctx, day: str, *, recreate: bool = False, now: dt.datetime | None = None
) -> dict[str, Any]:
    """`dashboard rebuild --day`：重算某一天（今天和还没到第二天 09:00 的连快照；已经定稿的不再改快照）。
    recreate：那天的仪表盘重建（旧的删掉，删不了就留着）、各本周表格里那天的行原地重写一遍。"""
    _require(ctx)
    now = now or utcnow()
    current = today(ctx, now)
    if day > current:
        raise StageError(f"{day} 还没到")
    if not lease.take(ctx, LEASE_KEY, LEASE_SECONDS):
        raise StageError("另一个看板同步正在跑，等它跑完再来")
    try:
        _rename_dims(ctx)
        with feishu.Client(ctx) as api:
            found = day_row(ctx, day) or {}
            if recreate:
                info = found.get("info") or {}
                _drop_dashboard(api, info.get("app_token"), info.get("dashboard_id"))
                # 行号留着，只让每一行都重写一遍
                with ctx.db.tx() as conn:
                    conn.execute(
                        "UPDATE dashboard_records SET written_hash = NULL WHERE day = ?",
                        (day,),
                    )
                _save_day(ctx, day, info={}, table_id=None, app_token=None)
            snapshot, final = _close_plan(
                ctx, day, now, already=bool(found.get("finalized_at"))
            )
            return sync_day(
                ctx, api, day, snapshot=snapshot, final=final, now=now
            )
    finally:
        lease.drop(ctx, LEASE_KEY)


# ---------------------------------------------------------------- 迁移（2026-11-04 晚：单独那本 → 每天的文件夹）


def old_base(ctx: Ctx) -> dict[str, Any]:
    """18:02 那一版单独的「POD 每日仪表盘」那本（meta dashboard.base）；迁完删掉后清空。"""
    return loads(ctx.db.get_meta(OLD_BASE_META_KEY), {}) or {}


def _in_old_base(ctx: Ctx, found: dict[str, Any]) -> bool:
    app = old_base(ctx).get("app_token")
    return bool(app) and (
        found.get("app_token") == app
        or (found.get("info") or {}).get("app_token") == app
    )


def _delete_wiki_node(api: feishu.Client, ctx: Ctx, node_token: str) -> None:
    """删知识库节点。飞书没公开这个接口，只是试一下：2026-11-04 线上回 131005（节点明明在），删不掉就留给人删。"""
    api.call(
        "DELETE",
        f"/wiki/v2/spaces/{books._space(ctx)}/nodes/{node_token}",
        json={"obj_type": "bitable"},
    )


def _wiki_node_gone(api: feishu.Client, app: str) -> bool:
    """单独那本在知识库里已经没了（人删掉了）。查不准的时候当它还在。"""
    try:
        api.call(
            "GET",
            "/wiki/v2/spaces/get_node",
            params={"token": app, "obj_type": "bitable"},
        )
    except feishu.FeishuError as exc:
        return exc.code == 131005
    return False


def _drop_old_dashboards(api: feishu.Client, app: str, out: dict[str, Any]) -> None:
    """单独那本里还列得出的仪表盘再删一遍（按天记下的那个飞书偶尔删不掉；重跑时也只能靠这里找到它们）。"""
    try:
        listed = books._v3(api.call("GET", f"/base/v3/bases/{app}/dashboards"))
    except feishu.FeishuError:
        return
    for item in listed.get("items") or []:
        dashboard_id = str(item.get("dashboard_id") or "")
        if _drop_dashboard(api, app, dashboard_id):
            out["dropped"].append(dashboard_id)
        else:
            out["left"].append(f"{BASE_TITLE} 里的「{item.get('name')}」删不掉")


def migrate(
    ctx: Ctx, *, dry_run: bool = True, now: dt.datetime | None = None
) -> dict[str, Any]:
    """`dashboard migrate`：记过的每一天在那天所在的周表格里重写（两张表 + 仪表盘挪进那天的文件夹；定稿的照旧定稿，快照用
    记下的），删掉单独那本里的仪表盘和那本本身（删不了的列在 left 里，要人在知识库里删），再删模板表格里自带的空「Dashboard」
    （之后复制的周表格就不带它）。列（FIELDS_VERSION）或组件（BLOCKS_VERSION）改了版本时也跑它：各本周表格的列原地升上来，
    旧版组件的仪表盘删掉照新的重建。可以重跑。"""
    _require(ctx)
    now = now or utcnow()
    old = old_base(ctx)
    days = [r["day"] for r in ctx.db.q("SELECT day FROM dashboard_days ORDER BY day")]
    moving = [d for d in days if _in_old_base(ctx, day_row(ctx, d) or {})]
    plan = {
        "old_base": old.get("url"),
        "days": days,
        "move": moving,
        "upgrade_books": sorted(
            bid
            for bid, entry in week_tables(ctx).items()
            if week_ready(entry)
            and any(
                int(t.get("fields_version") or 1) < FIELDS_VERSION
                for t in entry["tables"].values()
            )
        ),
        "upgrade_days": [
            d
            for d in days
            if d not in moving
            and _stale_info(
                (day_row(ctx, d) or {}).get("info") or {},
                ctx,
                finalized=bool((day_row(ctx, d) or {}).get("finalized_at")),
            )
        ],
    }
    if dry_run:
        return {"dry_run": True, **plan}
    out: dict[str, Any] = {
        **plan,
        "synced": [],
        "dropped": [],
        "left": [],
        "errors": [],
    }
    olds: list[tuple[str, str]] = []
    for day in moving:
        info = (day_row(ctx, day) or {}).get("info") or {}
        if info.get("dashboard_id"):
            olds.append(
                (
                    str(info.get("app_token") or old.get("app_token")),
                    str(info["dashboard_id"]),
                )
            )
        _save_day(ctx, day, info={}, table_id=None, app_token=None)
    if moving:
        # 单独那本里的行号作废（各本周表格的行号记在 dashboard_records）
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE dashboard_rows SET record_id = NULL, written_hash = NULL"
            )
    for day in days:
        try:
            out["synced"].append(rebuild(ctx, day, now=now))
        except (*_FAILURES, StageError) as exc:
            out["errors"].append(
                {"day": day, "error": f"{type(exc).__name__}: {exc}"[:300]}
            )
    if out["errors"]:
        return out
    with feishu.Client(ctx) as api:
        for app, dashboard_id in olds:
            if _drop_dashboard(api, app, dashboard_id):
                out["dropped"].append(dashboard_id)
        if old.get("app_token") and _wiki_node_gone(api, str(old["app_token"])):
            out["old_base_deleted"] = True
        elif old.get("app_token"):
            _drop_old_dashboards(api, str(old["app_token"]), out)
        if old.get("node_token") and not out.get("old_base_deleted"):
            try:
                _delete_wiki_node(api, ctx, str(old["node_token"]))
                out["old_base_deleted"] = True
            except _FAILURES as exc:
                out["left"].append(
                    f"{BASE_TITLE}（{old.get('url')}）：{type(exc).__name__}: {exc}"[
                        :300
                    ]
                )
        template = books.template(ctx) or {}
        if template.get("app_token"):
            out["template_blank_dropped"] = drop_blank_dashboards(
                api, str(template["app_token"])
            )
    with ctx.db.tx() as conn:
        if out.get("old_base_deleted") or not old:
            ctx.db.del_meta(conn, OLD_BASE_META_KEY)
        else:
            ctx.db.set_meta(
                conn,
                OLD_BASE_META_KEY,
                dumps({**old, "retired_at": now_iso(), "left": out["left"]}),
            )
        log_event(
            conn,
            "dashboard",
            "dashboard_moved_to_days",
            {"days": days, "left": out["left"]},
        )
    return out


# ---------------------------------------------------------------- 查看


def _named(values: dict[str, Any]) -> dict[str, Any]:
    return {
        FIELD_OF[k]: v for k, v in values.items() if k in FIELD_OF and v is not None
    }


def show(
    ctx: Ctx, day: str | None = None, now: dt.datetime | None = None
) -> dict[str, Any]:
    """POD 对话问「今天怎么样 / 仪表盘」：今天的现算（不写表）；之前的读记下的（没有就只算当天发生的）。"""
    now = now or utcnow()
    current = today(ctx, now)
    day = day or current
    found = day_row(ctx, day) or {}
    _rename_dims(ctx)
    stored = _stored_values(ctx, day, DIMS)
    if day == current or not stored:
        rows = metrics(ctx, day, snapshot=day == current)["rows"]
        source = "现算" if day == current else "现算（只有当天发生的，快照列那天没记）"
    else:
        rows = [
            {"dim": r["dim"], "name": r["name"], "values": r["values"]}
            for r in sorted(
                stored.values(), key=lambda r: (DIMS.index(r["dim"]), r["name"])
            )
        ]
        source = "记下的" + ("（已定稿）" if found.get("finalized_at") else "")
    by_dim: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_dim[row["dim"]].append({"name": row["name"], **_named(row["values"])})
    return {
        "day": day,
        "source": source,
        "url": (found.get("info") or {}).get("url"),
        "refreshed_at": found.get("refreshed_at"),
        "finalized_at": found.get("finalized_at"),
        "overall": (by_dim.get(DIM_OVERALL) or [{}])[0],
        "stores": by_dim.get(DIM_STORE, []),
        "people": by_dim.get(DIM_PERSON, []),
    }


def today_url(ctx: Ctx) -> str | None:
    """今天的仪表盘链接（建好了才有）。"""
    if not enabled(ctx):
        return None
    return ((day_row(ctx, today(ctx)) or {}).get("info") or {}).get("url")


def status(ctx: Ctx) -> dict[str, Any]:
    rows = []
    for r in ctx.db.q(
        "SELECT day, info_json, refreshed_at, finalized_at, error FROM dashboard_days"
        " ORDER BY day DESC LIMIT 7"
    ):
        info = loads(r["info_json"], {}) or {}
        rows.append(
            {
                "day": r["day"],
                "book_id": info.get("book_id"),
                "url": info.get("url"),
                "placed": bool(info.get("placed")),
                "blocks": len(info.get("blocks") or {}),
                "refreshed_at": r["refreshed_at"],
                "finalized_at": r["finalized_at"],
                "error": r["error"],
            }
        )
    old = old_base(ctx)
    return {
        "enabled": enabled(ctx),
        "switch": bool(ctx.setting("dashboard.enabled", False)),
        "weekly": books.enabled(ctx),
        "refresh_minutes": refresh_minutes(ctx),
        "books": {
            bid: {"ready": week_ready(entry), "folder_id": entry.get("folder_id")}
            for bid, entry in sorted(week_tables(ctx).items())
        },
        "old_base": {"url": old.get("url"), "left": old.get("left")} if old else None,
        "days": rows,
        "uploaders": {
            k: v
            for k, v in uploaders.status(ctx).items()
            if k in ("backfilled_seeds", "seeds_without_uploader", "unknown_seeds")
        },
    }


def _check(name: str, ok: bool, detail: Any, *, level: str = "error") -> dict[str, Any]:
    return {"check": name, "ok": ok, "level": "ok" if ok else level, "detail": detail}


def doctor_checks(ctx: Ctx) -> list[dict[str, Any]]:
    """开关开着时：每周选款表要开着、今天的仪表盘刷过、最近几天没有报错（缺仪表盘权限照实说）、单独那本迁完删掉；
    还有没登记上传人的任务时提醒补。"""
    if not ctx.setting("dashboard.enabled", False):
        return []
    state = status(ctx)
    if not state["enabled"]:
        return [
            _check(
                "每日仪表盘：要开着每周选款表（table.weekly、知识库）",
                False,
                "dashboard.enabled 开着，但每周选款表没开，仪表盘没地方放",
            )
        ]
    errors = [d for d in state["days"] if d.get("error")]
    current = today(ctx)
    fresh = next(
        (d for d in state["days"] if d["day"] == current and d.get("refreshed_at")),
        None,
    )
    missing = state["uploaders"].get("seeds_without_uploader") or 0
    checks = [
        _check(
            "每日仪表盘：今天的刷过、最近几天没有报错（dashboard.enabled）",
            not errors,
            "；".join(f"{d['day']}：{d['error']}" for d in errors)
            or (
                f"今天 {fresh['refreshed_at']} 刷过，{fresh['blocks']} 个组件"
                if fresh
                else "今天还没刷（下一次巡检会刷）"
            ),
            level="warn",
        ),
        _check(
            "每日仪表盘：每个任务都有上传人（扔图 / 裂变按上传人统计）",
            not missing,
            (
                f"{missing} 个任务没有上传人，算在「{NONE_NAME}」：podctl seed uploaders backfill（--dry-run 先看）"
                if missing
                else "都有"
            ),
            level="warn",
        ),
    ]
    old = state["old_base"]
    if old:
        checks.append(
            _check(
                f"每日仪表盘：单独的「{BASE_TITLE}」那本已迁完删掉",
                False,
                (
                    f"已迁完，那本没删掉，要人在知识库里删：{old.get('url')}（删完跑一次 podctl dashboard migrate 清掉这条）"
                    if old.get("left")
                    else f"还没迁：podctl dashboard migrate（--dry-run 先看），那本在 {old.get('url')}"
                ),
                level="warn",
            )
        )
    return checks
