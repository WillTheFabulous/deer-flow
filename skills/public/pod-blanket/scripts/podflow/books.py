"""每周选款表（table.weekly，2026-10-29）：知识库根目录放一本锁住修改权限的「POD 选款表模板（勿改）」，每周从它复制一本
「POD 选款表 W44（10.26–11.01）」；周表格里每天一个文件夹「10-26 周一」，放那天上传的任务的候选表、当天的
「10-26 选中的款」和「10-26 已归档」子文件夹；「已上架的款」每本周表格一张（按上架日期归周）。

- 归属（seed_places）：任务按上传日期（timezone）归到那一天，第一次用到时定下来，之后不变（搬家由 migrate_week 改）。
  上传日期早于 table.weekly_since（缺省 2026-10-26）的，或开关打开时旧表格里已经有它的候选表 / 选中的款的，留在旧表格
  （「POD 毛毯选款表」，feishu_table.base()）。
- 模板表格（meta books.template）：三张模板表「选中的款模板」「候选表模板」「已上架的款模板」，照程序建这三种表的样子建。
  人在画册里设封面效果、卡片样式（接口改不了：两张模板的「看图」、候选表模板的「全部画册」「已选中」「待选」和每家店的
  「N店已选」），周表格整本从它复制，这些设置跟着走。候选表模板的默认视图没跟上 candidates.VIEWS_VERSION 时，模板表格和
  各本周表格里的那一张在表格同步开头就地改（upgrade_candidate_templates，2026-10-30 视图版本 5、6，11-03 版本 7）。锁法（lock_template）：开高级
  权限，「编辑者」角色所有表只读（Base v3 advperm / roles，权限 base:app:update、base:role:read / update）；可管理的人照样能改。
- 周表格（table_books）：知识库节点复制（POST /wiki/v2/spaces/:space/nodes/:node/copy，带 title）。复制件带过来的高级权限留着
  （lock_book_templates，2026-11-04）：编辑者对三张模板表只读，其余数据表可编辑；可管理的人不受这条约束。三张模板表挪进「模板」文件夹，
  订阅这本表格的记录变更事件。人只改根目录那本模板，封面从下一本周表格开始生效；这一周的新表仍从这本「模板」文件夹复制。
  角色规则的键是表名，候选表改名后要给新表名再补一条可编辑（grant_editor_edit）。公开知识库不能再加成员，
  组织内打开链接只是阅读者：`table.share_edit` 里的 open_id 在每本周表格复制后加成可编辑（grant_share_edit）。
- 天（table_days）：「10-26 周一」文件夹 +「10-26 已归档」子文件夹（块接口 parent_id）+「10-26 选中的款」（从这本周表格的
  「选中的款模板」复制、挪进文件夹）。info_json 是那天「选中的款」的表格信息，口径同 feishu_table.base()（多了 day / book_id /
  folder_id / archive_folder_id），feishu_table 按份同步（旧表格一份 + 每天一份，scoped() 里只挑这一份的行）。
  「选中的款模板」的默认视图没跟上 feishu_table.SELECTED_VIEWS_VERSION 时，模板表格和各本周表格里的那一张在表格同步开头
  就地改（upgrade_selected_templates，2026-10-30 视图版本 2：全部 · 看图 · 待上架 · 上架中 · 已上架），新的一天复制出来
  就是这一套。
- 上传人（2026-11-03，table.uploader_folders；2026-11-05 补齐）：每天的文件夹下按上传人再分一层「张三」文件夹放他的候选表，
  旁边并排一个他自己的「张三 10-26 已归档」放归档的候选表（文件夹名带日期：同一本表格里文件夹不能重名；文件夹只能套两层，
  所以归档文件夹不放进他的文件夹里）（记在那天的 people[open_id]：folder_id / archive_folder_id）；认不出上传人的
  候选表留在当天这一层、归档进「10-26 已归档」。名字还拿不到的先放当天这一层、记进 unplaced，名字到了 _place_people 补挪；
  补登记的老任务由 queue_people 排进 unplaced。
- 每周表格里程序复制、新建的表都登记在 table_places（table_registry 按它拼接口路径）。
- 续本（2026-11-23）：一本多维表格的数据表 + 仪表盘 + 文档最多 300 个、文件夹最多 100 个（W47 写满后复制报
  BLOCK_LIMIT）。一周可以有几本：第一本 book_id 是周（2026-W47），续本 2026-W47-2「POD 选款表 W47（11.16–11.22）续 2」，
  同样整本复制、锁模板、订阅事件。新的一天放进这一周最后一本没满的（open_book：剩下的不够 table.book_limits 里一天的
  预留就标满 full_at、续开下一本）；那天的文件夹、「选中的款」都在那本里。已经建在某本里的那一天，那本写满后剩下的候选表
  进续本里的「11-20 周五（续）」（归档进它里面的「11-20 已归档（续）」），记在那一天的 parts[续本]（字段同那一天：
  app_token / url / folder_id / archive_folder_id / people / unplaced / unmoved）；当天的「选中的款」还在原来那本。
  挪表、归档、上传人文件夹都按表所在的那本找家（home / part_of_table）。「已上架的款」照旧在一周的第一本。
- 每日仪表盘（dashboard.py）：每天的文件夹里还放一个「MM-DD 仪表盘」（飞书原生仪表盘），这本周表格根目录多一个
  「仪表盘数据」文件夹放它要读的「看板数据」「看板构成」；都由 dashboard.py 建，这里只提供 ensure_day / book / _folder。
  建好后 grant_dashboards_read 给编辑者和阅读者「仅可阅读」（高级权限下不写的话只有可管理的人看得到）。
- 地毯（2026-12-18 建，12-22 并进候选表，rug_tables.py）：地毯开着时「候选表模板」带上地毯那一层（地毯店的列、地毯结果、
  标签、公式和地毯那套画册，prepare 里 rug_tables.mirror_templates），之后复制出来的候选表直接带着。12-18 起补的
  「地毯候选表模板」（RUG_TEMPLATE）不再用，留着的那几张照旧只读。
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import feishu, feishu_table, packages, store, table_registry, uploaders, views
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .util import dumps, loads, now_iso, parse_iso, utcnow

TEMPLATE_META_KEY = "books.template"
TEMPLATE_TITLE = "POD 选款表模板（勿改）"
SELECTED_TEMPLATE = "选中的款模板"
CANDIDATE_TEMPLATE = "候选表模板"
LISTED_TEMPLATE = "已上架的款模板"
TEMPLATE_NAMES = {
    "selected": SELECTED_TEMPLATE,
    "candidate": CANDIDATE_TEMPLATE,
    "listed": LISTED_TEMPLATE,
}
TEMPLATE_FOLDER = "模板"
# 地毯候选表模板（rug_tables）：不在 TEMPLATE_NAMES 里（之前的模板表格、周表格没有它，第一次要用时才补），锁法同模板表
RUG_TEMPLATE = "地毯候选表模板"
DEFAULT_SINCE = "2026-10-26"
WEEKDAYS = "一二三四五六日"
# 建模板表格 / 周表格 / 天、锁模板、订阅事件失败后隔这么久再试（table sync --retry 马上试）
RETRY_MINUTES = 60
# 搬一周的任务（maintenance migrate-week）时的租约：别的进程看到它就先不回读、不处理记录变更事件
MIGRATE_LEASE = "books.migrate"
MIGRATE_SECONDS = 3600
# 挪表时目标文件夹不在了（人删了上传人文件夹）
FOLDER_GONE = 1254004
# 这本表格写满了：「unsafe_operation_blocked: The base has reached a block count limit.」
BLOCK_LIMIT = 800080105
# table.book_limits 的缺省：单本的块（数据表 + 仪表盘 + 文档）和文件夹上限（飞书帮助中心「多维表格常见上限」），
# 新的一天开在一本里时它至少要剩下的块和文件夹（一天最多传过 105 张，一张一张候选表，加当天的「选中的款」、仪表盘、上传人文件夹）
BOOK_LIMITS = {"blocks": 300, "folders": 100, "day_blocks": 120, "day_folders": 15}
# 不占块数上限的块类型
FREE_BLOCKS = ("folder", "workflow")
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)


# ---------------------------------------------------------------- 开关与命名


def enabled(ctx: Ctx) -> bool:
    """开着每周选款表：table.weekly，还要 table.enabled 和知识库（周表格都在知识库根目录）。"""
    return feishu_table.enabled(ctx) and bool(ctx.setting("table.weekly", False)) and bool(feishu_table.wiki_space_id(ctx))


def since(ctx: Ctx) -> dt.date:
    return dt.date.fromisoformat(str(ctx.setting("table.weekly_since") or DEFAULT_SINCE))


def _tz(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))


def _date(day: str | dt.date) -> dt.date:
    return day if isinstance(day, dt.date) else dt.date.fromisoformat(str(day))


def week_start(day: str | dt.date) -> dt.date:
    """这一周的周一（一周从周一到周日）。"""
    when = _date(day)
    return when - dt.timedelta(days=when.weekday())


def book_id(day: str | dt.date) -> str:
    year, week, _ = _date(day).isocalendar()
    return f"{year}-W{week:02d}"


def week_of(bid: str) -> str:
    """这一本是哪一周的：续本 2026-W47-2 → 2026-W47，第一本就是周本身。"""
    year, rest = bid.split("-W")
    return f"{year}-W{rest.split('-')[0]}"


def part_no(bid: str) -> int:
    """这一周的第几本：2026-W47 是 1，续本 2026-W47-2 是 2。"""
    rest = bid.split("-W")[1]
    return int(rest.split("-")[1]) if "-" in rest else 1


def part_id(week: str, no: int) -> str:
    return week if no <= 1 else f"{week}-{no}"


def week_monday(bid: str) -> dt.date:
    """book_id（2026-W44，续本 2026-W44-2 也一样）那一周的周一。"""
    year, week = week_of(bid).split("-W")
    return dt.date.fromisocalendar(int(year), int(week), 1)


def book_title(day: str | dt.date, part: int = 1) -> str:
    """周表格的名字：POD 选款表 W44（10.26–11.01），续本后面加「续 2」。"""
    monday = week_start(day)
    sunday = monday + dt.timedelta(days=6)
    _, week, _ = monday.isocalendar()
    title = f"POD 选款表 W{week:02d}（{monday:%m.%d}–{sunday:%m.%d}）"
    return f"{title}续 {part}" if part > 1 else title


def folder_name(day: str | dt.date) -> str:
    when = _date(day)
    return f"{when:%m-%d} 周{WEEKDAYS[when.weekday()]}"


def selected_name(day: str | dt.date) -> str:
    return f"{_date(day):%m-%d} 选中的款"


def archive_name(day: str | dt.date) -> str:
    return f"{_date(day):%m-%d} 已归档"


def overflow_folder_name(day: str | dt.date) -> str:
    """那一天所在的那本写满后，续本里放它剩下的候选表的文件夹：11-20 周五（续）。"""
    return f"{folder_name(day)}（续）"


def overflow_archive_name(day: str | dt.date) -> str:
    return f"{archive_name(day)}（续）"


def local_day(ctx: Ctx, ts: str | None) -> dt.date | None:
    when = parse_iso(ts)
    return when.astimezone(_tz(ctx)).date() if when else None


# ---------------------------------------------------------------- 归属


def upload_day(ctx: Ctx, seed_id: str) -> dt.date | None:
    """任务（参考图）的上传日期（timezone）。"""
    row = ctx.db.q1("SELECT created_at FROM seeds WHERE seed_id = ?", (seed_id,))
    return local_day(ctx, row["created_at"]) if row else None


def _in_legacy(ctx: Ctx, seed_id: str) -> bool:
    """旧表格里已经有这个任务的候选表，或「选中的款」里已经有它的款。"""
    if ctx.db.q1("SELECT 1 FROM candidate_tables WHERE seed_id = ?", (seed_id,)):
        return True
    return bool(
        ctx.db.q1(
            "SELECT 1 FROM table_rows t JOIN assets a ON a.asset_id = t.asset_id"
            " JOIN variants v ON v.variant_id = a.variant_id"
            " JOIN families f ON f.family_id = v.family_id AND f.family_version = v.family_version"
            " WHERE f.seed_id = ? AND t.record_id IS NOT NULL LIMIT 1",
            (seed_id,),
        )
    )


def place(ctx: Ctx, seed_id: str | None) -> str | None:
    """这个任务归到哪一天（"2026-10-26"）；None = 旧表格。第一次用到时（开着每周选款表）定下来记进 seed_places。"""
    if not seed_id:
        return None
    row = ctx.db.q1("SELECT day FROM seed_places WHERE seed_id = ?", (seed_id,))
    if row:
        return row["day"]
    if not enabled(ctx):
        return None
    when = upload_day(ctx, seed_id)
    day = None
    if when and when >= since(ctx) and not _in_legacy(ctx, seed_id):
        day = when.isoformat()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_places(seed_id, day, placed_at) VALUES(?, ?, ?) ON CONFLICT(seed_id) DO NOTHING",
            (seed_id, day, now_iso()),
        )
    return place_of(ctx, seed_id)


def place_of(ctx: Ctx, seed_id: str) -> str | None:
    """只读：记下来的归属（没记过为 None）。"""
    row = ctx.db.q1("SELECT day FROM seed_places WHERE seed_id = ?", (seed_id,))
    return row["day"] if row else None


def set_place(ctx: Ctx, seed_id: str, day: str | None) -> None:
    """改归属（搬家用）。"""
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_places(seed_id, day, placed_at) VALUES(?, ?, ?) ON CONFLICT(seed_id) DO UPDATE SET day = excluded.day, placed_at = excluded.placed_at",
            (seed_id, day, now_iso()),
        )


def asset_seeds(ctx: Ctx, asset_ids: list[str] | None = None) -> dict[str, str]:
    """素材 → 任务（参考图）。"""
    sql = "SELECT a.asset_id, f.seed_id FROM assets a JOIN variants v ON v.variant_id = a.variant_id JOIN families f ON f.family_id = v.family_id AND f.family_version = v.family_version"
    if asset_ids is None:
        return {r["asset_id"]: r["seed_id"] for r in ctx.db.q(sql)}
    out: dict[str, str] = {}
    for i in range(0, len(asset_ids), 500):
        chunk = asset_ids[i : i + 500]
        marks = ",".join("?" for _ in chunk)
        for r in ctx.db.q(f"{sql} WHERE a.asset_id IN ({marks})", tuple(chunk)):
            out[r["asset_id"]] = r["seed_id"]
    return out


def asset_day(ctx: Ctx, asset_id: str) -> str | None:
    seed = asset_seeds(ctx, [asset_id]).get(asset_id)
    return place(ctx, seed) if seed else None


class SeedIndex:
    """素材归到哪一天（books.scoped 里 table_registry.mine 用）：第一次用到时把素材 → 任务、任务 → 归属各整表读一次，
    之后查内存；还没记过归属的任务照旧 place()（会补记）。逐份循环（每天一份「选中的款」）要共用一个：逐份、逐行回库查
    一次归属，一次写「选中的款」就要 50 多份 × 1.8 万行次查询，到点的勾因此卡了 5 个多小时（2026-12-22）。"""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx = ctx
        self._seeds: dict[str, str] | None = None
        self._places: dict[str, str | None] = {}
        self._days: dict[str, str | None] = {}

    def day_of(self, asset_id: str) -> str | None:
        if asset_id in self._days:
            return self._days[asset_id]
        if self._seeds is None:
            self._seeds = asset_seeds(self._ctx)
            self._places = {r["seed_id"]: r["day"] for r in self._ctx.db.q("SELECT seed_id, day FROM seed_places")}
        seed = self._seeds.get(asset_id) or asset_seeds(self._ctx, [asset_id]).get(asset_id)
        if not seed:
            day = None
        elif seed in self._places:
            day = self._places[seed]
        else:
            day = self._places[seed] = place(self._ctx, seed)
        self._days[asset_id] = day
        return day


@contextmanager
def scoped(ctx: Ctx, info: dict[str, Any] | None, index: SeedIndex | None = None) -> Iterator[None]:
    """这一份「选中的款」（旧表格，或某一天）的同步：里面 table_registry.mine(素材) 只认归到这一份的款。
    index：逐份循环时共用的那一个（缺省这一份自己建）。"""
    day = (info or {}).get("day")
    with table_registry.scope(day, (index or SeedIndex(ctx)).day_of):
        yield


# ---------------------------------------------------------------- 登记与小工具


def register(ctx: Ctx, table_id: str, app_token: str, kind: str, day: str | None = None) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO table_places(table_id, app_token, kind, day, created_at) VALUES(?, ?, ?, ?, ?) ON CONFLICT(table_id) DO UPDATE SET app_token = excluded.app_token, kind = excluded.kind, day = excluded.day",
            (table_id, app_token, kind, day, now_iso()),
        )
    table_registry.register(table_id, app_token)


def unregister(ctx: Ctx, table_id: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM table_places WHERE table_id = ?", (table_id,))
    table_registry.forget(table_id)


def _wiki_url(ctx: Ctx, node_token: str) -> str:
    return feishu_table._wiki_url((feishu_table.base(ctx) or {}).get("url"), node_token)


def _space(ctx: Ctx) -> str:
    space = feishu_table.wiki_space_id(ctx)
    if not space:
        raise StageError("每周选款表要配 table.wiki_space_id（周表格放在知识库根目录）")
    return space


def _tables(api: feishu.Client, app_token: str) -> dict[str, str]:
    """这本表格里的数据表：{表名: table_id}。"""
    out: dict[str, str] = {}
    token: str | None = None
    while True:
        params: dict[str, Any] = {"page_size": 100}
        if token:
            params["page_token"] = token
        data = api.call("GET", f"/bitable/v1/apps/{app_token}/tables", params=params)
        for item in data.get("items") or []:
            out[str(item.get("name") or "")] = item["table_id"]
        token = data.get("page_token")
        if not data.get("has_more") or not token:
            return out


def _folder(api: feishu.Client, app_token: str, name: str, parent_id: str | None = None) -> str:
    body: dict[str, Any] = {"type": "folder", "name": name}
    if parent_id:
        body["parent_id"] = parent_id
    return str(api.call("POST", f"/base/v3/bases/{app_token}/blocks", json=body)["id"])


def _copy_table(api: feishu.Client, app_token: str, table_id: str, name: str) -> tuple[str, str]:
    """复制一张表（只复制结构）：返回 (新表 id, 表名)；同名就加上时间再复制一次。"""
    path = f"/base/v3/bases/{app_token}/tables/{table_id}/copy"
    try:
        data = api.call("POST", path, json={"name": name, "range": "schema"})
    except feishu.FeishuError as exc:
        if exc.code != 800010102:
            raise
        name = f"{name} {utcnow():%m%d%H%M}"
        data = api.call("POST", path, json={"name": name, "range": "schema"})
    table = data.get("table") or {}
    if data.get("state") != "success" or not table.get("id"):
        raise KeyError(f"复制没有马上完成：{dumps(data)[:200]}")
    return str(table["id"]), str(table.get("name") or name)


def _views_by_name(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    names: dict[str, tuple[str, str]],
) -> dict[str, str]:
    """按视图名和类型找视图 id：names = {键: (视图名, 类型)}；键 gallery（「选中的款」的看图）只按类型认第一个画册。"""
    found: dict[str, str] = {}
    for view in views.list_views(api, info, table_id):
        for key, (name, kind) in names.items():
            if view.get("view_type") != kind:
                continue
            if key == "gallery":
                found.setdefault(key, view["view_id"])
            elif view.get("view_name") == name:
                found[key] = view["view_id"]
    return found


_SELECTED_VIEWS = {
    "pending": (views.TO_LIST_VIEW, "grid"),
    "in_progress": (views.IN_PROGRESS_VIEW, "grid"),
    "listed": (views.LISTED_VIEW, "grid"),
    "all": (views.ALL_VIEW, "grid"),
    "gallery": (views.GALLERY_VIEW, "gallery"),
}
# 候选表视图版本 6：表格「全部」+ 画册「全部画册」「已选中」「待选」（三个画册按名字分）；版本 7 再加每家店一个画册
_CANDIDATE_VIEWS = {
    "all": (views.ALL_VIEW, "grid"),
    "all_gallery": (views.ALL_GALLERY_VIEW, "gallery"),
    "picked": (views.PICKED_VIEW, "gallery"),
    "pending": (views.PENDING_VIEW, "gallery"),
}


def _candidate_views(ctx: Ctx) -> dict[str, tuple[str, str]]:
    """按名字认候选表（模板）视图：四个默认视图，再加配置里每家店的「N店已选」（键 store:<列名>）。"""
    from . import candidate_stores  # 店铺列依赖表格模块，放到用时再导入

    return {
        **_CANDIDATE_VIEWS,
        **{views.store_key(column): (views.store_board_name(column), "gallery") for column in candidate_stores.column_map(ctx)},
    }


# ---------------------------------------------------------------- 模板表格


def template(ctx: Ctx) -> dict[str, Any] | None:
    return loads(ctx.db.get_meta(TEMPLATE_META_KEY), None) or None


def _save_template(ctx: Ctx, meta: dict[str, Any]) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, TEMPLATE_META_KEY, dumps(meta))


def _make_selected(ctx: Ctx, api: feishu.Client, info: dict[str, Any]) -> dict[str, Any]:
    """模板里的「选中的款模板」：列和视图照「选中的款」建（上架状态、下载确认开着时带上那几列）。"""
    from . import downloads  # 下载确认依赖表格模块，放到用时再导入

    listing_on = feishu_table.listing_enabled(ctx)
    extra = (feishu_table.LISTING_FIELDS if listing_on else []) + (feishu_table.DOWNLOAD_FIELDS if downloads.enabled(ctx) else [])
    table_id = api.call(
        "POST",
        f"/bitable/v1/apps/{info['app_token']}/tables",
        json={
            "table": {
                "name": SELECTED_TEMPLATE,
                "default_view_name": views.ALL_VIEW,
                "fields": feishu_table.FIELDS + extra,
            }
        },
    )["table_id"]
    order = feishu_table.DOWNLOAD_ORDER_FIELD if downloads.enabled(ctx) else None
    ids: dict[str, str] | None = None
    if views.enabled(ctx) and listing_on:
        ids = feishu_table.build_selected_views(
            ctx,
            api,
            {**info, "table_id": table_id},
            layout=feishu_table.selected_layout(False),
            order_field=order,
        )
    else:
        api.call(
            "POST",
            f"/bitable/v1/apps/{info['app_token']}/tables/{table_id}/views",
            json={"view_name": views.GALLERY_VIEW, "view_type": "gallery"},
        )
    return {
        "table_id": table_id,
        "views": ids or {},
        "extra_fields": sorted(f["field_name"] for f in feishu_table.SCENE_FIELDS + extra),
        "views_layout": feishu_table.LAYOUT_VERSION if ids else 0,
        "views_sorted": bool(ids and order),
        "views_temu": False,
        "views_version": feishu_table.SELECTED_VIEWS_VERSION if ids else 0,
        # 照现在的 FIELDS 建的：下载链接那一列就叫「下载图案」
        "pattern_field": True,
    }


def _store_columns(ctx: Ctx) -> list[str]:
    from . import candidate_stores  # 店铺列依赖表格模块，放到用时再导入

    return [s["field_name"] for s in candidate_stores.specs(ctx)]


def _make_candidate(ctx: Ctx, api: feishu.Client, info: dict[str, Any]) -> dict[str, Any]:
    """模板里的「候选表模板」：照新建候选表的样子建（列、店铺列、默认视图：表格「全部」、画册「全部画册」「已选中」「待选」
    「N店已选」）。"""
    from . import candidates  # 候选表依赖本模块，放到用时再导入

    table_id, _ = candidates.create_fresh(ctx, api, info, CANDIDATE_TEMPLATE)
    view_set = candidates.prepare_new(ctx, api, info, table_id)
    return {
        "table_id": table_id,
        "views": view_set or {},
        "fields_version": candidates.FIELDS_VERSION,
        "package": packages.enabled(ctx),
        "stores": _store_columns(ctx),
        "views_version": candidates.VIEWS_VERSION if view_set else 0,
    }


def _make_listed(ctx: Ctx, api: feishu.Client, info: dict[str, Any]) -> dict[str, Any]:
    """模板里的「已上架的款模板」：列照「已上架的款」，视图「全部」+ 画册「看图」（封面主图）；每家店的视图到周表格里再补。"""
    from . import listed_table  # 已上架的款依赖表格模块，放到用时再导入

    specs = listed_table.field_specs(ctx)
    table_id = api.call(
        "POST",
        f"/bitable/v1/apps/{info['app_token']}/tables",
        json={
            "table": {
                "name": LISTED_TEMPLATE,
                "default_view_name": views.ALL_VIEW,
                "fields": specs,
            }
        },
    )["table_id"]
    gallery = views._create(api, info, table_id, views.GALLERY_VIEW, "gallery")
    return _adopt_listed(ctx, api, info, table_id, gallery)


def _adopt_listed(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    gallery: str | None = None,
) -> dict[str, Any]:
    """「已上架的款模板」的视图：第一个表格视图「全部」、画册「看图」（没有就建），封面设成主图。"""
    from . import listed_table  # 已上架的款依赖表格模块，放到用时再导入

    existing = views.list_views(api, info, table_id)
    first = next(v["view_id"] for v in existing if v.get("view_type") == "grid")
    gallery = gallery or next((v["view_id"] for v in existing if v.get("view_type") == "gallery"), None) or views._create(api, info, table_id, views.GALLERY_VIEW, "gallery")
    cover = next(
        (f["field_id"] for f in views.list_fields(api, info, table_id) if f.get("field_name") == listed_table.F_THUMB),
        None,
    )
    if cover:
        # 刚建的视图 v3 接口过一两秒才查得到
        _settle(lambda: views.set_cover(api, info, table_id, gallery, cover))
    return {
        "table_id": table_id,
        "views": {"all": first, "stores": {}, "gallery": gallery},
    }


NOT_FOUND = 800030501
_SETTLE_SECONDS = (1, 2, 4, 8)
# 整本复制（知识库节点复制）是异步的：复制完之前这本表格的接口报 1254036「Bitable is copying」（2026-10-29 线上实测）
COPYING = 1254036
# 再加一次可编辑：对方已经是这本表的协作者
ALREADY_MEMBER = 1063003
_COPY_WAIT_SECONDS = (2, 3, 5, 8, 10, 15, 20, 30)
_sleep = time.sleep


def _settle(fn: Any) -> Any:
    """刚建出来的视图、表，v3 接口过一会儿才查得到（800030501 not_found）：等一等再试。"""
    for delay in (*_SETTLE_SECONDS, None):
        try:
            return fn()
        except feishu.FeishuError as exc:
            if exc.code != NOT_FOUND or delay is None:
                raise
            _sleep(delay)
    return None


def _adopt(ctx: Ctx, api: feishu.Client, info: dict[str, Any], kind: str, table_id: str) -> dict[str, Any]:
    """上一次建到一半、表已经在模板表格里了：按表名认回来，补上视图 id（不再建一张）。"""
    from . import candidates, downloads  # 都依赖本模块之外的表格模块，放到用时再导入

    if kind == "listed":
        return _adopt_listed(ctx, api, info, table_id)
    if kind == "candidate":
        wanted = _candidate_views(ctx)
        found = _views_by_name(api, info, table_id, wanted)
        return {
            "table_id": table_id,
            "views": found,
            "fields_version": candidates.FIELDS_VERSION,
            "package": packages.enabled(ctx),
            "stores": _store_columns(ctx),
            # 视图没建全（比如店铺画册）的记 0，交给 upgrade_candidate_templates 补
            "views_version": candidates.VIEWS_VERSION if set(wanted) <= set(found) else 0,
        }
    listing_on = feishu_table.listing_enabled(ctx)
    extra = (feishu_table.LISTING_FIELDS if listing_on else []) + (feishu_table.DOWNLOAD_FIELDS if downloads.enabled(ctx) else [])
    ids = _views_by_name(api, info, table_id, _SELECTED_VIEWS)
    # 五个都在才算建完（只认到一部分的，之后由 upgrade_selected_templates 接着建）
    complete = len(ids) == len(_SELECTED_VIEWS)
    return {
        "table_id": table_id,
        "views": ids,
        "extra_fields": sorted(f["field_name"] for f in feishu_table.SCENE_FIELDS + extra),
        "views_layout": feishu_table.LAYOUT_VERSION if complete else 0,
        "views_sorted": complete and downloads.enabled(ctx),
        "views_temu": False,
        "views_version": feishu_table.SELECTED_VIEWS_VERSION if complete else 0,
    }


def ensure_template(ctx: Ctx, api: feishu.Client) -> dict[str, Any]:
    """模板表格：还没有就在知识库根目录建一本（三张模板表），返回 meta。做到一半失败的，下一次接着做（已经建出来的表按
    表名认回来）。建好后人要在三个「看图」里设封面效果，再 lock_template。"""
    meta = template(ctx)
    if template_ready(meta) and meta.get("cleaned"):
        # 上一次没建成时记的原因不再算数
        stale = [k for k in ("error", "failed_at") if k in meta]
        for key in stale:
            meta.pop(key)
        if stale:
            _save_template(ctx, meta)
        return meta
    if not meta or not meta.get("app_token"):
        space = _space(ctx)
        node = (
            api.call(
                "POST",
                f"/wiki/v2/spaces/{space}/nodes",
                json={
                    "obj_type": "bitable",
                    "node_type": "origin",
                    "title": TEMPLATE_TITLE,
                },
            ).get("node")
            or {}
        )
        meta = {
            "app_token": str(node["obj_token"]),
            "node_token": node["node_token"],
            "url": _wiki_url(ctx, str(node["node_token"])),
            "created_at": now_iso(),
            "tables": {},
        }
        # 先记下来：中途失败了下一次接着建，不会再建一本
        _save_template(ctx, meta)
    app_token = meta["app_token"]
    info = {"app_token": app_token, "url": meta["url"]}
    names = _tables(api, app_token)
    makers = {
        "selected": _make_selected,
        "candidate": _make_candidate,
        "listed": _make_listed,
    }
    for kind, maker in makers.items():
        if (meta["tables"] or {}).get(kind):
            continue
        name = TEMPLATE_NAMES[kind]
        meta["tables"][kind] = _adopt(ctx, api, info, kind, names[name]) if name in names else maker(ctx, api, info)
        _save_template(ctx, meta)
    if not meta.get("cleaned"):
        # 新建的多维表格自带一张空表：删掉（只在刚建好时做一次，之后人加的表不动）
        for name, table_id in _tables(api, app_token).items():
            if name not in TEMPLATE_NAMES.values():
                try:
                    api.call("DELETE", f"/bitable/v1/apps/{app_token}/tables/{table_id}")
                except feishu.FeishuError:
                    pass
        meta["cleaned"] = True
        meta.pop("error", None)
        meta.pop("failed_at", None)
        _save_template(ctx, meta)
        with ctx.db.tx() as conn:
            log_event(
                conn,
                "table",
                "book_template_created",
                {"app_token": app_token, "url": meta["url"]},
            )
    return meta


def template_ready(meta: dict[str, Any] | None) -> bool:
    return bool(meta and all((meta.get("tables") or {}).get(k) for k in TEMPLATE_NAMES))


# 只读的表权限：perm 不是 no_perm 时视图、记录、字段三条规则都要给全，少一条接口报 code 1（2026-10-29 线上实测）
READ_ONLY_RULE: dict[str, Any] = {
    "perm": "read_only",
    "view_rule": {"allow_edit": False, "visibility": {"all_visible": True}},
    "record_rule": {"record_operations": [], "other_record_all_read": True},
    "field_rule": {
        "field_perm_mode": "all_read",
        "allow_edit_and_modify_option_fields": [],
    },
}
# 周表格里除模板以外的表：编辑者要能勾选、改格子。空的 allow_edit_and_modify_option_fields 和只读规则一样要带上，
# 少了字段规则接口报 code 1（2026-10-29 线上实测）
EDIT_RULE: dict[str, Any] = {
    "perm": "edit",
    "view_rule": {"allow_edit": True, "visibility": {"all_visible": True}},
    "record_rule": {
        "record_operations": ["add", "delete"],
        "other_record_all_read": True,
    },
    "field_rule": {
        "field_perm_mode": "all_edit",
        "allow_edit_and_modify_option_fields": [],
    },
}


def _v3(data: Any) -> Any:
    """Base v3 角色接口的返回：data 是一段 JSON 字符串，列表里每一项也是 JSON 字符串（2026-10-29 线上实测）。"""
    if isinstance(data, dict) and isinstance(data.get("data"), str):
        data = loads(data["data"], {})
    if isinstance(data, str):
        data = loads(data, {})
    return data or {}


def _roles(api: feishu.Client, app: str) -> list[dict[str, Any]]:
    data = _v3(api.call("GET", f"/base/v3/bases/{app}/roles"))
    items = data.get("base_roles") or data.get("items") or []
    return [_v3(r) for r in items]


def _editor(api: feishu.Client, app: str) -> dict[str, Any]:
    """「Editor」角色（编辑者）的全部规则。"""
    found = next((r for r in _roles(api, app) if str(r.get("role_type")) == "editor"), None)
    if not found or not found.get("role_id"):
        raise KeyError("开了高级权限也没找到编辑者（Editor）角色")
    return _v3(api.call("GET", f"/base/v3/bases/{app}/roles/{found['role_id']}"))


def lock_tables(api: feishu.Client, app: str, tables: Iterable[str]) -> None:
    """开高级权限，「编辑者」角色对这几张表（连同角色里已经有规则的表）只读，改完读回来核对；没锁上报 KeyError。"""
    api.call("PUT", f"/base/v3/bases/{app}/advperm/enable", params={"enable": "true"})
    role = _editor(api, app)
    names = {*(role.get("table_rule_map") or {}), *tables}
    # 增量合并：role_name、role_type、base_rule_map 必带（照原样），只改各表的权限
    body = {
        "role_name": role.get("role_name"),
        "role_type": role.get("role_type") or "editor",
        "base_rule_map": role.get("base_rule_map") or {"copy": False, "download": False},
        "table_rule_map": {name: dict(READ_ONLY_RULE) for name in sorted(names)},
    }
    api.call("PUT", f"/base/v3/bases/{app}/roles/{role['role_id']}", json=body)
    rules = _editor(api, app).get("table_rule_map") or {}
    loose = sorted(n for n in names if (rules.get(n) or {}).get("perm") != "read_only")
    if loose:
        raise KeyError(f"编辑者对这几张表还不是只读：{'、'.join(loose)}")


def lock_template(ctx: Ctx, api: feishu.Client) -> dict[str, Any]:
    """锁模板：开高级权限，「编辑者」角色所有表只读（可管理的人照样能改），改完读回来核对。
    要 base:app:update、base:role:read / update。"""
    meta = template(ctx)
    if not template_ready(meta):
        raise StageError("模板表格还没建好：先 podctl table sync")
    app = meta["app_token"]
    try:
        lock_tables(api, app, TEMPLATE_NAMES.values())
    except _FAILURES as exc:
        meta["lock_error"] = f"{type(exc).__name__}: {exc}"[:300]
        meta["lock_failed_at"] = now_iso()
        _save_template(ctx, meta)
        return {"locked": False, "error": meta["lock_error"]}
    meta["locked_at"] = now_iso()
    meta.pop("lock_error", None)
    meta.pop("lock_failed_at", None)
    _save_template(ctx, meta)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "book_template_locked", {"app_token": app})
    return {"locked": True}


# 仪表盘权限只有「仅可阅读 / 无权限」。高级权限下没写进角色的仪表盘，编辑者和阅读者在侧边栏里看不到。
DASHBOARD_READ: dict[str, Any] = {"perm": "read_only"}


def _role_of(api: feishu.Client, app: str, role_type: str) -> dict[str, Any] | None:
    """某个系统角色的全部规则；没有这个角色返回 None。"""
    found = next((r for r in _roles(api, app) if str(r.get("role_type")) == role_type), None)
    if not found or not found.get("role_id"):
        return None
    return _v3(api.call("GET", f"/base/v3/bases/{app}/roles/{found['role_id']}"))


def grant_dashboards_read(api: feishu.Client, app: str, *, skip: Iterable[str] = ()) -> None:
    """编辑者和阅读者能看这本里的仪表盘（仅可阅读）。没开高级权限时仪表盘跟着文档权限，不用写。
    飞书按仪表盘名称做键，增量合并；已经是 read_only 的不写。skip 里的名字（空的「Dashboard」）不授。
    列角色偶发 code 1 且没有说明，隔一秒再试一次。"""
    try:
        _grant_dashboards_read(api, app, skip=skip)
    except feishu.FeishuError as exc:
        if exc.code != 1:
            raise
        _sleep(1)
        _grant_dashboards_read(api, app, skip=skip)


def _grant_dashboards_read(api: feishu.Client, app: str, *, skip: Iterable[str] = ()) -> None:
    if not _advanced(api, app):
        return
    listed = _v3(api.call("GET", f"/base/v3/bases/{app}/dashboards"))
    skipped = {str(name) for name in skip}
    names = [str(item["name"]) for item in listed.get("items") or [] if item.get("name") and str(item["name"]) not in skipped]
    if not names:
        return
    for role_type in ("editor", "reader"):
        role = _role_of(api, app, role_type)
        if role is None:
            if role_type == "editor":
                raise KeyError("开了高级权限也没找到编辑者（Editor）角色")
            continue
        rules = role.get("dashboard_rule_map") or {}
        updates = {name: dict(DASHBOARD_READ) for name in names if (rules.get(name) or {}).get("perm") != "read_only"}
        if not updates:
            continue
        api.call(
            "PUT",
            f"/base/v3/bases/{app}/roles/{role['role_id']}",
            json={
                "role_name": role.get("role_name"),
                "role_type": role.get("role_type") or role_type,
                "base_rule_map": role.get("base_rule_map") or {"copy": False, "download": False},
                "dashboard_rule_map": updates,
            },
        )
    editor = _role_of(api, app, "editor") or {}
    loose = [name for name in names if ((editor.get("dashboard_rule_map") or {}).get(name) or {}).get("perm") != "read_only"]
    if loose:
        raise KeyError(f"编辑者还看不到这些仪表盘：{'、'.join(loose)}")
    reader = _role_of(api, app, "reader")
    if reader is None:
        return
    loose = [name for name in names if ((reader.get("dashboard_rule_map") or {}).get(name) or {}).get("perm") != "read_only"]
    if loose:
        raise KeyError(f"阅读者还看不到这些仪表盘：{'、'.join(loose)}")


def _put_editor_rules(
    api: feishu.Client,
    app: str,
    role: dict[str, Any],
    updates: dict[str, dict[str, Any]],
) -> None:
    """改编辑者这几张表的权限（增量合并，别的表和仪表盘不动）。updates 的键是表名。"""
    if not updates:
        return
    api.call(
        "PUT",
        f"/base/v3/bases/{app}/roles/{role['role_id']}",
        json={
            "role_name": role.get("role_name"),
            "role_type": role.get("role_type") or "editor",
            "base_rule_map": role.get("base_rule_map") or {"copy": False, "download": False},
            "table_rule_map": updates,
        },
    )


def lock_book_templates(ctx: Ctx, api: feishu.Client, found: dict[str, Any]) -> dict[str, Any]:
    """周表格留着高级权限：编辑者对三张模板表只读，其余数据表可编辑（没有规则的补上，已经是 edit / manage 的不动）。
    可管理的人不受编辑者角色约束，仍能改「模板」文件夹。失败记在这本上，一小时后再试，不挡选款。"""
    app = found["app_token"]
    bid = found["book_id"]
    template_names = {*TEMPLATE_NAMES.values(), RUG_TEMPLATE}
    was_on: bool | None = None
    try:
        was_on = _advanced(api, app)
        api.call("PUT", f"/base/v3/bases/{app}/advperm/enable", params={"enable": "true"})
        role = _editor(api, app)
        rules = role.get("table_rule_map") or {}
        existing = [name for name in _tables(api, app) if name]
        updates: dict[str, dict[str, Any]] = {}
        for name in existing:
            perm = (rules.get(name) or {}).get("perm")
            if name in template_names:
                if perm != "read_only":
                    updates[name] = dict(READ_ONLY_RULE)
            elif perm not in ("edit", "manage"):
                updates[name] = dict(EDIT_RULE)
        if updates:
            _put_editor_rules(api, app, role, updates)
            rules = _editor(api, app).get("table_rule_map") or {}
        loose = [name for name in existing if name in template_names and (rules.get(name) or {}).get("perm") != "read_only"]
        blocked = [name for name in existing if name not in template_names and (rules.get(name) or {}).get("perm") not in ("edit", "manage")]
        if loose or blocked:
            raise KeyError(
                "编辑者权限没改好："
                + "、".join(
                    [
                        *(f"{name} 应只读" for name in loose),
                        *(f"{name} 应可编辑" for name in blocked),
                    ]
                )
            )
    except _FAILURES as exc:
        # 原先关着高级权限时，规则没写上就关回去，避免编辑者暂时打不开候选表
        if was_on is False:
            try:
                api.call("PUT", f"/bitable/v1/apps/{app}", json={"is_advanced": False})
            except _FAILURES:
                pass
        current = book(ctx, bid) or found
        current["templates_lock_error"] = _reason(exc)
        current["templates_lock_failed_at"] = now_iso()
        save_book(ctx, current)
        return {
            "locked": False,
            "book_id": bid,
            "error": current["templates_lock_error"],
        }
    current = book(ctx, bid) or found
    current["templates_locked_at"] = now_iso()
    current.pop("templates_lock_error", None)
    current.pop("templates_lock_failed_at", None)
    left = [name for name in (current.get("editor_grants") or []) if (rules.get(name) or {}).get("perm") not in ("edit", "manage")]
    if left:
        current["editor_grants"] = left
    else:
        current.pop("editor_grants", None)
        current.pop("editor_grant_error", None)
        current.pop("editor_grant_failed_at", None)
    save_book(ctx, current)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "book_templates_locked", {"book_id": bid, "app_token": app})
    return {"locked": True, "book_id": bid}


def lock_extra_template(api: feishu.Client, app: str, name: str) -> None:
    """后来补进模板表格 / 周表格的模板表（「地毯候选表模板」）：开着高级权限时编辑者对它只读（已经是的不写）；还没开的
    等 lock_template / lock_book_templates 一起锁。"""
    if not _advanced(api, app):
        return
    role = _editor(api, app)
    if ((role.get("table_rule_map") or {}).get(name) or {}).get("perm") != "read_only":
        _put_editor_rules(api, app, role, {name: dict(READ_ONLY_RULE)})


def grant_editor_edit(ctx: Ctx, api: feishu.Client, app: str, name: str) -> None:
    """编辑者对这张表可编辑。规则键是表名：候选表改名后要用新表名再补一次。
    高级权限还没开时先不动（lock_book_templates 会按当时的表一起补）。失败把表名记在这本周表格上，下一次同步再补。"""
    if not name or name in (*TEMPLATE_NAMES.values(), RUG_TEMPLATE) or book_of(ctx, app) is None:
        return
    try:
        if not _advanced(api, app):
            return
        role = _editor(api, app)
        perm = ((role.get("table_rule_map") or {}).get(name) or {}).get("perm")
        if perm not in ("edit", "manage"):
            _put_editor_rules(api, app, role, {name: dict(EDIT_RULE)})
            got = ((_editor(api, app).get("table_rule_map") or {}).get(name) or {}).get("perm")
            if got not in ("edit", "manage"):
                raise KeyError(f"编辑者对「{name}」还不是可编辑")
    except _FAILURES as exc:
        found = book_of(ctx, app)
        if found is None:
            return
        grants = list(found.get("editor_grants") or [])
        if name not in grants:
            grants.append(name)
        found["editor_grants"] = grants
        found["editor_grant_error"] = _reason(exc)
        found["editor_grant_failed_at"] = now_iso()
        save_book(ctx, found)
        return
    found = book_of(ctx, app)
    if found is None or name not in (found.get("editor_grants") or []):
        return
    grants = [item for item in found["editor_grants"] if item != name]
    if grants:
        found["editor_grants"] = grants
    else:
        found.pop("editor_grants", None)
        found.pop("editor_grant_error", None)
        found.pop("editor_grant_failed_at", None)
    save_book(ctx, found)


def retry_editor_grants(ctx: Ctx, api: feishu.Client, info: dict[str, Any]) -> dict[str, Any]:
    """补这本周表格上记下的「可编辑」（editor_grants）：读一次这本里的表和编辑者规则，表已经没有的（改名、删了：规则键是
    表名）和已经可编辑的直接划掉，剩下的合成一次写、读回来核对。没开高级权限时先不动。写失败把还没补上的留着、记下原因，
    一小时后再试。别逐个名字重试：每个名字要六次飞书调用、失败也不停，一本攒了两百多个过时的名字时一轮多花两个多小时
    （2026-12-21）。返回 {granted, dropped}（补上的、划掉的表名），出错再带 error；没事做为 {}。"""
    app = info["app_token"]
    template_names = {*TEMPLATE_NAMES.values(), RUG_TEMPLATE}
    wanted = list(info.get("editor_grants") or [])
    done = {name for name in wanted if not name or name in template_names}
    dropped: list[str] = []
    todo: list[str] = []
    error: str | None = None
    try:
        if not _advanced(api, app):
            return {}
        existing = set(_tables(api, app))
        role = _editor(api, app)
        rules = role.get("table_rule_map") or {}
        dropped = [name for name in wanted if name not in done and name not in existing]
        done.update(dropped)
        done.update(name for name in wanted if (rules.get(name) or {}).get("perm") in ("edit", "manage"))
        todo = [name for name in wanted if name not in done]
        if todo:
            _put_editor_rules(api, app, role, {name: dict(EDIT_RULE) for name in todo})
            rules = _editor(api, app).get("table_rule_map") or {}
            loose = [name for name in todo if (rules.get(name) or {}).get("perm") not in ("edit", "manage")]
            if loose:
                raise KeyError(f"编辑者对这几张表还不是可编辑：{'、'.join(loose)}")
            done.update(todo)
    except _FAILURES as exc:
        error = _reason(exc)
    # 重新读一遍再存：同一轮里改名补授权（grant_editor_edit）可能刚记上新的表名
    found = book_of(ctx, app)
    if found is None:
        return {}
    left = [name for name in found.get("editor_grants") or [] if name not in done]
    if left:
        found["editor_grants"] = left
    else:
        found.pop("editor_grants", None)
    if error is not None:
        found["editor_grant_error"] = error
        found["editor_grant_failed_at"] = now_iso()
    else:
        found.pop("editor_grant_error", None)
        found.pop("editor_grant_failed_at", None)
    save_book(ctx, found)
    out: dict[str, Any] = {"granted": [] if error else todo, "dropped": dropped}
    if error is not None:
        out["error"] = error
    return out


# ---------------------------------------------------------------- 周表格


def book(ctx: Ctx, bid: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT info_json FROM table_books WHERE book_id = ?", (bid,))
    return (loads(row["info_json"], None) or None) if row else None


def books(ctx: Ctx) -> list[dict[str, Any]]:
    return [loads(r["info_json"], {}) or {} for r in ctx.db.q("SELECT info_json FROM table_books ORDER BY book_id")]


def save_book(ctx: Ctx, info: dict[str, Any]) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO table_books(book_id, app_token, week_start, info_json, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(book_id) DO UPDATE SET"
            " app_token = excluded.app_token, info_json = excluded.info_json,"
            " updated_at = excluded.updated_at",
            (
                info["book_id"],
                info["app_token"],
                info["week_start"],
                dumps(info),
                info.get("created_at") or now,
                now,
            ),
        )


def _advanced(api: feishu.Client, app_token: str) -> bool:
    data = api.call("GET", f"/bitable/v1/apps/{app_token}")
    return bool((data.get("app") or {}).get("is_advanced"))


def _copied(api: feishu.Client, app_token: str) -> bool:
    """等整本复制完（最多一分半钟），返回复制件开没开高级权限；还没复制完报 FeishuError（下一次同步接着做）。"""
    for delay in (*_COPY_WAIT_SECONDS, None):
        try:
            return _advanced(api, app_token)
        except feishu.FeishuError as exc:
            if exc.code != COPYING or delay is None:
                raise
            _sleep(delay)
    return False


def share_edit_ids(ctx: Ctx) -> list[str]:
    """每本周表格要加成可编辑的 open_id（可带 feishu: 前缀）。公开知识库加不了普通成员时用。"""
    seen: list[str] = []
    for item in ctx.setting("table.share_edit") or []:
        open_id = str(item).strip().removeprefix("feishu:")
        if open_id and open_id not in seen:
            seen.append(open_id)
    return seen


def share_edit_pending(info: dict[str, Any], targets: list[str]) -> bool:
    granted = set(info.get("share_edit") or [])
    return any(open_id not in granted for open_id in targets)


def grant_share_edit(ctx: Ctx, api: feishu.Client, found: dict[str, Any]) -> dict[str, Any]:
    """把 table.share_edit 里的人加成这本周表格的可编辑（编辑者角色，不是可管理）。
    已经是协作者算成功。失败记在这本上，一小时后再试，不挡选款。"""
    targets = share_edit_ids(ctx)
    current = book(ctx, found.get("book_id") or "") or found
    if not targets or not current.get("app_token"):
        return {"shared": list(current.get("share_edit") or [])}
    app = current["app_token"]
    shared = list(current.get("share_edit") or [])
    problems: list[str] = []
    for open_id in targets:
        if open_id in shared:
            continue
        try:
            api.call(
                "POST",
                f"/drive/v1/permissions/{app}/members",
                params={"type": "bitable", "need_notification": "false"},
                json={"member_type": "openid", "member_id": open_id, "perm": "edit"},
            )
        except feishu.FeishuError as exc:
            if exc.code != ALREADY_MEMBER and "already" not in exc.msg.lower():
                problems.append(f"{open_id}：{exc}")
                continue
        shared.append(open_id)
    current = book(ctx, current["book_id"]) or current
    current["share_edit"] = shared
    if problems:
        current["share_edit_error"] = "；".join(problems)[:300]
        current["share_edit_failed_at"] = now_iso()
    else:
        current.pop("share_edit_error", None)
        current.pop("share_edit_failed_at", None)
    save_book(ctx, current)
    return {"shared": shared, "error": current.get("share_edit_error")}


def ensure_book(
    ctx: Ctx, api: feishu.Client, day: str | dt.date, *, bid: str | None = None
) -> dict[str, Any]:
    """这一天所在那一周的周表格（bid 给了就是这一周的那一本续本）：还没有就从模板表格复制一本到知识库根目录（高级权限
    留着，编辑者对三张模板表只读、其余表可编辑；三张模板表挪进「模板」文件夹，订阅记录变更事件）。返回周表格信息。"""
    bid = bid or book_id(day)
    found = book(ctx, bid)
    if found and found.get("templates"):
        return found
    tpl = ensure_template(ctx, api)
    if not template_ready(tpl):
        raise StageError("模板表格还没建好")
    if not found:
        space = _space(ctx)
        title = book_title(day, part_no(bid))
        node = (
            api.call(
                "POST",
                f"/wiki/v2/spaces/{space}/nodes/{tpl['node_token']}/copy",
                json={"target_space_id": space, "title": title},
            ).get("node")
            or {}
        )
        found = {
            "book_id": bid,
            "app_token": str(node["obj_token"]),
            "node_token": node["node_token"],
            "url": _wiki_url(ctx, str(node["node_token"])),
            "title": title,
            "week_start": week_start(day).isoformat(),
            "created_at": now_iso(),
        }
        # 先记下来：后面哪一步失败了，下一次接着做，不会再复制一本
        save_book(ctx, found)
        with ctx.db.tx() as conn:
            log_event(
                conn,
                "table",
                "book_created",
                {"book_id": bid, "app_token": found["app_token"], "url": found["url"]},
            )
    app = found["app_token"]
    info = {"app_token": app, "url": found["url"]}
    _copied(api, app)  # 等复制完。高级权限留着，人只改根目录那本模板
    names = _tables(api, app)
    templates: dict[str, Any] = {}
    for kind, name in TEMPLATE_NAMES.items():
        if name not in names:
            raise KeyError(f"周表格里没有「{name}」")
        templates[kind] = {**tpl["tables"][kind], "table_id": names[name]}
    templates["selected"]["views"] = _views_by_name(api, info, names[SELECTED_TEMPLATE], _SELECTED_VIEWS)
    templates["candidate"]["views"] = _views_by_name(api, info, names[CANDIDATE_TEMPLATE], _candidate_views(ctx))
    folder = found.get("template_folder_id") or _folder(api, app, TEMPLATE_FOLDER)
    found["template_folder_id"] = folder
    save_book(ctx, found)
    for kind in TEMPLATE_NAMES:
        feishu_table.move_table(api, info, templates[kind]["table_id"], folder)
    found["templates"] = templates
    save_book(ctx, found)
    if templates["candidate"].get("rug_mirror"):
        # 模板表格的「候选表模板」带着地毯镜像列（rug_tables）：这本里的那张也一样，之后升级时照这一套摆
        from . import rug_tables  # 地毯表依赖本模块，放到用时再导入

        rug_tables.mark_mirrored(ctx, templates["candidate"]["table_id"])
    from . import custom_marks  # 同上

    # 模板表格的「候选表模板」有定制那三列的，这本里的那张也有
    custom_marks.inherit(ctx, tpl["tables"]["candidate"].get("table_id"), templates["candidate"]["table_id"])
    subscribe(ctx, api, found)
    lock_book_templates(ctx, api, found)
    grant_share_edit(ctx, api, book(ctx, bid) or found)
    return book(ctx, bid) or found


def parts(ctx: Ctx, week: str) -> list[dict[str, Any]]:
    """这一周的各本（第一本 + 续本），按第几本排。"""
    found = [
        b for b in books(ctx) if b.get("book_id") and week_of(b["book_id"]) == week
    ]
    return sorted(found, key=lambda b: part_no(b["book_id"]))


def is_full(info: dict[str, Any] | None) -> bool:
    return bool((info or {}).get("full_at"))


def mark_full(ctx: Ctx, bid: str, reason: str) -> None:
    """这本标满：新的一天不再放进来，已经在这本里的那一天剩下的候选表进续本。"""
    info = book(ctx, bid)
    if not info or info.get("full_at"):
        return
    info.update(full_at=now_iso(), full_reason=reason[:300])
    save_book(ctx, info)
    with ctx.db.tx() as conn:
        log_event(
            conn, "table", "book_full", {"book_id": bid, "reason": info["full_reason"]}
        )


def limits(ctx: Ctx) -> dict[str, int]:
    """table.book_limits（缺省 BOOK_LIMITS）：blocks / folders 是单本上限，day_blocks / day_folders 是新的一天要的余量。"""
    raw = ctx.setting("table.book_limits") or {}
    if not isinstance(raw, dict):
        raw = {}
    return {key: int(raw.get(key, value)) for key, value in BOOK_LIMITS.items()}


def usage(api: feishu.Client, app_token: str) -> dict[str, int]:
    """这本表格用了多少：blocks 是占上限的块（数据表、仪表盘、文档），folders 是文件夹。块接口不传 parent_id 时列出全部块，
    文件夹里的也在（2026-11-23 线上实测）。"""
    listed = (
        api.call("POST", f"/base/v3/bases/{app_token}/blocks/list", json={}).get(
            "blocks"
        )
        or []
    )
    return {
        "blocks": sum(1 for b in listed if b.get("type") not in FREE_BLOCKS),
        "folders": sum(1 for b in listed if b.get("type") == "folder"),
    }


def has_room(ctx: Ctx, api: feishu.Client, info: dict[str, Any]) -> bool:
    """这本还放得下新的一天（剩下的块和文件夹都够 table.book_limits 里一天的余量）。"""
    limit = limits(ctx)
    used = usage(api, info["app_token"])
    return (
        used["blocks"] + limit["day_blocks"] <= limit["blocks"]
        and used["folders"] + limit["day_folders"] <= limit["folders"]
    )


def open_book(ctx: Ctx, api: feishu.Client, day: str) -> dict[str, Any]:
    """新的一天（或写满那本的那一天剩下的表）放进哪一本：这一周最后一本没标满的；它剩下的不够一天的余量就标满、续开下一本。
    数不出用量（块接口失败）时照旧用它，真满了复制时报 BLOCK_LIMIT 再续。"""
    week = book_id(day)
    have = parts(ctx, week)
    last = have[-1] if have else None
    if last and not is_full(last):
        if not last.get("templates"):
            # 复制了一半的接着做
            return ensure_book(ctx, api, day, bid=last["book_id"])
        try:
            if has_room(ctx, api, last):
                return last
        except _FAILURES:
            return last
        mark_full(ctx, last["book_id"], "剩下的块或文件夹不够新的一天")
    no = part_no(last["book_id"]) + 1 if last else 1
    return ensure_book(ctx, api, day, bid=part_id(week, no))


def subscribe(ctx: Ctx, api: feishu.Client, info: dict[str, Any]) -> dict[str, Any]:
    """订阅这本周表格的记录变更事件（勾选几秒内就处理）；失败只记原因，一小时后再试。"""
    try:
        api.call(
            "POST",
            f"/drive/v1/files/{info['app_token']}/subscribe",
            params={"file_type": "bitable"},
        )
    except _FAILURES as exc:
        info["events"] = {
            "error": feishu_table._events_failure_text(exc),
            "error_at": now_iso(),
        }
        save_book(ctx, info)
        return {"subscribed": False, "error": info["events"]["error"]}
    info["events"] = {"subscribed_at": now_iso()}
    save_book(ctx, info)
    return {"subscribed": True}


def events_pending(ctx: Ctx) -> list[dict[str, Any]]:
    """还没订阅上事件（上次失败已过冷却）的周表格。"""
    if not feishu_table.events_wanted(ctx):
        return []
    out = []
    for info in books(ctx):
        events = info.get("events") or {}
        if events.get("subscribed_at") or not info.get("templates"):
            continue
        failed = parse_iso(events.get("error_at"))
        if failed and utcnow() - failed < dt.timedelta(minutes=RETRY_MINUTES):
            continue
        out.append(info)
    return out


def book_of(ctx: Ctx, app_token: str | None) -> dict[str, Any] | None:
    """按 app_token 找周表格（记录变更事件里的 file_token）。"""
    if not app_token:
        return None
    return next((b for b in books(ctx) if b.get("app_token") == app_token), None)


# ---------------------------------------------------------------- 天


def day_info(ctx: Ctx, day: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT info_json FROM table_days WHERE day = ?", (day,))
    return (loads(row["info_json"], None) or None) if row else None


def days(ctx: Ctx) -> list[dict[str, Any]]:
    return [loads(r["info_json"], {}) or {} for r in ctx.db.q("SELECT info_json FROM table_days ORDER BY day")]


def save_day(ctx: Ctx, info: dict[str, Any]) -> None:
    """存一天的表格信息（feishu_table._save_base 遇到带 day 的 info 时转到这里）。"""
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO table_days(day, book_id, info_json, created_at, updated_at) VALUES(?, ?, ?, ?, ?) ON CONFLICT(day) DO UPDATE SET book_id = excluded.book_id, info_json = excluded.info_json, updated_at = excluded.updated_at",
            (
                info["day"],
                info["book_id"],
                dumps(info),
                info.get("created_at") or now,
                now,
            ),
        )


def ensure_day(
    ctx: Ctx, api: feishu.Client, day: str, *, again: bool = True
) -> dict[str, Any]:
    """这一天的文件夹：周表格（这一周最后一本没满的，open_book）里建「10-26 周一」文件夹、里面的「10-26 已归档」子文件夹，
    复制「10-26 选中的款」挪进去。返回那天「选中的款」的表格信息（口径同 feishu_table.base()）。做到一半失败的，下一次
    接着做；复制「选中的款」时那本写满了，就标满、把建了一半的放下（abandoned），换到续本重建一次。"""
    found = day_info(ctx, day)
    if found and found.get("table_id"):
        return found
    if not found:
        # 先记一行：建周表格、文件夹哪一步失败了，失败原因记在这一天上
        found = {"day": day, "book_id": book_id(day), "created_at": now_iso()}
        save_day(ctx, found)
    info_book = None
    if found.get("app_token"):
        # 建了一半：接着用那本；那本标满了（「选中的款」也还没复制）就放下，换一本重建
        current = book(ctx, found["book_id"])
        if (
            current
            and current.get("templates")
            and (not is_full(current) or found.get("copied_table_id"))
        ):
            info_book = current
        else:
            found = _abandon(ctx, found)
    if info_book is None:
        info_book = open_book(ctx, api, day)
    app = info_book["app_token"]
    found.update(app_token=app, url=info_book["url"], book_id=info_book["book_id"])
    if not found.get("folder_id"):
        found["folder_id"] = _folder(api, app, folder_name(day))
        save_day(ctx, found)
    if not found.get("archive_folder_id"):
        found["archive_folder_id"] = _folder(api, app, archive_name(day), parent_id=found["folder_id"])
        save_day(ctx, found)
    tpl = info_book["templates"]["selected"]
    if not found.get("copied_table_id"):
        try:
            table_id, name = _copy_table(api, app, tpl["table_id"], selected_name(day))
        except feishu.FeishuError as exc:
            if exc.code != BLOCK_LIMIT or not again:
                raise
            mark_full(ctx, info_book["book_id"], _reason(exc))
            _abandon(ctx, day_info(ctx, day) or found)
            return ensure_day(ctx, api, day, again=False)
        register(ctx, table_id, app, "selected", day)
        # 先记下来：挪文件夹失败了下一次接着挪，不会再复制一张
        found.update(copied_table_id=table_id, table_name=name)
        save_day(ctx, found)
    table_id = found["copied_table_id"]
    feishu_table.move_table(api, {"app_token": app}, table_id, found["folder_id"])
    found.update(
        table_id=table_id,
        table_name=found.get("table_name") or selected_name(day),
        # 复制件的视图 id 和模板里的一样
        views=tpl.get("views") or None,
        extra_fields=tpl.get("extra_fields") or [],
        views_layout=tpl.get("views_layout") or 0,
        views_sorted=bool(tpl.get("views_sorted")),
        views_temu=bool(tpl.get("views_temu")),
        views_version=tpl.get("views_version") or 0,
        # 模板改过名的，复制件也已经是「下载图案」；没改过的由表格同步补改（feishu_table._ensure_pattern_field）
        pattern_field=bool(tpl.get("pattern_field")),
        listing_backfilled=True,
        seed_files={},
        shared_with=[],
    )
    # 上一次没建成时记的原因不再算数
    found.pop("error", None)
    found.pop("failed_at", None)
    save_day(ctx, found)
    # 高级权限还没开时这里先跳过，prepare 末尾的 lock_book_templates 会按当时的表名补上
    grant_editor_edit(ctx, api, app, found["table_name"])
    with ctx.db.tx() as conn:
        log_event(
            conn,
            "table",
            "book_day_created",
            {"day": day, "book_id": info_book["book_id"], "table_id": table_id},
        )
    return found


def _abandon(ctx: Ctx, found: dict[str, Any]) -> dict[str, Any]:
    """这一天在写满的那本里只建了一半（文件夹有了、「选中的款」没复制成）：放下，记进 abandoned（哪本、哪几个文件夹，
    飞书里那几个空文件夹要人删），换一本重建。返回清掉之后的那一天。"""
    dropped = (
        "app_token",
        "url",
        "folder_id",
        "archive_folder_id",
        "copied_table_id",
        "table_name",
        "people",
        "error",
        "failed_at",
    )
    left = {
        k: found[k]
        for k in ("book_id", "app_token", "folder_id", "archive_folder_id")
        if found.get(k)
    }
    kept = {k: v for k, v in found.items() if k not in dropped}
    if left.get("folder_id") or left.get("archive_folder_id"):
        kept["abandoned"] = [*(found.get("abandoned") or []), {**left, "at": now_iso()}]
    kept["book_id"] = book_id(found["day"])
    save_day(ctx, kept)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "book_day_abandoned", {"day": found["day"], **left})
    return kept


def ready_day(ctx: Ctx, api: feishu.Client, day: str) -> dict[str, Any]:
    """候选表要进这一天：那天还没建好就建（ensure_day）；那天所在的那本标满了，给续本里那一天的家（overflow_home）。
    失败记在那一天上，RETRY_MINUTES 内不再试；这时报 KeyError，调用方照别的写表失败处理（这一行先跳过，下一次同步再来）。"""
    found = day_info(ctx, day) or {}
    if found.get("table_id"):
        if not is_full(book(ctx, str(found.get("book_id")))):
            return found
        if failed_recently(found, "overflow_failed_at"):
            raise KeyError(
                f"{day} 那天在续本里的文件夹上次没建成（{found.get('overflow_error')}），过一会儿再试"
            )
        try:
            where = overflow_home(ctx, api, day)
        except (*_FAILURES, StageError) as exc:
            failed = {
                **(day_info(ctx, day) or found),
                "overflow_error": _reason(exc),
                "overflow_failed_at": now_iso(),
            }
            save_day(ctx, failed)
            raise KeyError(
                f"{day} 那天在续本里的文件夹没建成：{failed['overflow_error']}"
            ) from exc
        found = day_info(ctx, day) or found
        if found.pop("overflow_failed_at", None) is not None:
            found.pop("overflow_error", None)
            save_day(ctx, found)
        return where
    if failed_recently(found):
        raise KeyError(f"{day} 那天的文件夹上次没建成（{found.get('error')}），过一会儿再试")
    try:
        return ensure_day(ctx, api, day)
    except (*_FAILURES, StageError) as exc:
        failed = {
            **(day_info(ctx, day) or {"day": day, "book_id": book_id(day)}),
            "error": _reason(exc),
            "failed_at": now_iso(),
        }
        save_day(ctx, failed)
        raise KeyError(f"{day} 那天的文件夹没建成：{failed['error']}") from exc


def home(ctx: Ctx, day: str, part: str | None = None) -> dict[str, Any]:
    """这一天在某一本里的家：part 为空是那一天本身（当天的文件夹和「选中的款」）；给了续本 id 是它在续本里的「（续）」
    文件夹（那一天的 parts[续本]，带上 day / book_id，overflow 为真）。没有为 {}。"""
    found = day_info(ctx, day) or {}
    if not part:
        return found
    entry = (found.get("parts") or {}).get(part)
    return {**entry, "day": day, "book_id": part, "overflow": True} if entry else {}


def save_home(ctx: Ctx, day: str, part: str | None, info: dict[str, Any]) -> None:
    if not part:
        save_day(ctx, info)
        return
    found = day_info(ctx, day) or {
        "day": day,
        "book_id": book_id(day),
        "created_at": now_iso(),
    }
    entries = dict(found.get("parts") or {})
    entries[part] = {k: v for k, v in info.items() if k not in ("day", "overflow")}
    found["parts"] = entries
    save_day(ctx, found)


def homes(ctx: Ctx) -> list[tuple[str, str | None, dict[str, Any]]]:
    """每一天的每个家：(那一天, 续本 id 或 None, 家)。"""
    out: list[tuple[str, str | None, dict[str, Any]]] = []
    for found in days(ctx):
        out.append((found["day"], None, found))
        for part in sorted(found.get("parts") or {}, key=part_no):
            out.append((found["day"], part, home(ctx, found["day"], part)))
    return out


def part_of_table(ctx: Ctx, day: str, table_id: str) -> str | None:
    """这张表在这一天的哪个家：在续本里的「（续）」文件夹返回续本 id；在那一天本身那本里（或认不出）返回 None。"""
    row = ctx.db.q1(
        "SELECT app_token FROM table_places WHERE table_id = ?", (table_id,)
    )
    app = row["app_token"] if row else None
    found = day_info(ctx, day) or {}
    if not app or app == found.get("app_token"):
        return None
    return next(
        (
            bid
            for bid, entry in (found.get("parts") or {}).items()
            if entry.get("app_token") == app
        ),
        None,
    )


def overflow_home(ctx: Ctx, api: feishu.Client, day: str) -> dict[str, Any]:
    """那一天所在的那本写满了：剩下的候选表放进续本里的「11-20 周五（续）」，归档的放它里面的「11-20 已归档（续）」。
    已经有、那本续本也没满就用它；没有就在这一周最后一本没满的里建（open_book，必要时续开一本）。返回那个家。"""
    found = day_info(ctx, day) or {}
    for part in sorted(found.get("parts") or {}, key=part_no, reverse=True):
        entry = found["parts"][part]
        if (
            entry.get("folder_id")
            and entry.get("archive_folder_id")
            and not is_full(book(ctx, part))
        ):
            return home(ctx, day, part)
    target = open_book(ctx, api, day)
    part = target["book_id"]
    if part == found.get("book_id"):
        raise KeyError(f"{day} 那天所在的 {part} 还没写满，不用进续本")
    app = target["app_token"]
    entry = {
        **((found.get("parts") or {}).get(part) or {"created_at": now_iso()}),
        "book_id": part,
        "app_token": app,
        "url": target["url"],
    }
    if not entry.get("folder_id"):
        entry["folder_id"] = _folder(api, app, overflow_folder_name(day))
        save_home(ctx, day, part, entry)
    if not entry.get("archive_folder_id"):
        entry["archive_folder_id"] = _folder(
            api, app, overflow_archive_name(day), parent_id=entry["folder_id"]
        )
        save_home(ctx, day, part, entry)
    with ctx.db.tx() as conn:
        log_event(
            conn,
            "table",
            "book_day_overflow",
            {"day": day, "book_id": part, "folder_id": entry["folder_id"]},
        )
    return home(ctx, day, part)


def candidate_template(ctx: Ctx, where: dict[str, Any]) -> dict[str, Any]:
    """那一天所在周表格里的「候选表模板」：table_id 是周表格里的那一张，列 / 视图的版本记的是模板表格建它时的。"""
    found = book(ctx, str(where.get("book_id"))) or {}
    tpl = (found.get("templates") or {}).get("candidate") or {}
    if not tpl.get("table_id"):
        raise KeyError(f"周表格 {where.get('book_id')} 里还没认到「{CANDIDATE_TEMPLATE}」")
    return tpl


def _candidate_stores_behind(ctx: Ctx, meta: dict[str, Any]) -> bool:
    """这张「候选表模板」还没有店铺配置里后加的店铺列（或「货号」）。"""
    return not set(_store_columns(ctx)) <= set(meta.get("stores") or [])


def _candidate_behind(ctx: Ctx, meta: dict[str, Any] | None) -> bool:
    """这张「候选表模板」（模板表格的，或某本周表格里的）列或默认视图没跟上 candidates.FIELDS_VERSION /
    VIEWS_VERSION，或缺店铺配置里后加的店铺列（失败满上限的不再试）。"""
    from . import candidates  # 候选表依赖本模块，放到用时再导入

    if not (meta and meta.get("table_id")):
        return False
    if int(meta.get("views_attempts") or 0) >= feishu_table.MAX_ATTEMPTS:
        return False
    stale_fields = int(meta.get("fields_version") or 0) < candidates.FIELDS_VERSION
    stale_views = views.enabled(ctx) and int(meta.get("views_version") or 0) < candidates.VIEWS_VERSION
    missing_boards = views.enabled(ctx) and _candidate_boards_behind(ctx, meta)
    return stale_fields or stale_views or _candidate_stores_behind(ctx, meta) or missing_boards


def _candidate_boards_behind(ctx: Ctx, meta: dict[str, Any]) -> bool:
    """这张「候选表模板」记下的店铺列里（只看现在配着的店）有、视图 id 里却没有这家店「N店已选」：补店铺列成功、建画册时
    出错（2026-11-13 W46 超时），店铺列已经记上了，要接着补画册，不然从它复制的候选表都缺这几个画册。"""
    from . import candidate_stores  # 店铺列依赖表格模块，放到用时再导入

    wanted = set(_store_columns(ctx)) & set(meta.get("stores") or [])
    wanted.discard(candidate_stores.CODE_FIELD)
    return bool(wanted - set(views.store_boards(meta.get("views") or {})))


def _candidate_templates(ctx: Ctx) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """默认视图或店铺列没跟上的「候选表模板」：[(模板表格 template / 周表格编号, 那本表格的 info, 那本表格的 meta)]。"""
    out: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    tpl = template(ctx) or {}
    if tpl.get("app_token") and _candidate_behind(ctx, (tpl.get("tables") or {}).get("candidate")):
        out.append(("template", {"app_token": tpl["app_token"], "url": tpl.get("url")}, tpl))
    for found in books(ctx):
        if _candidate_behind(ctx, (found.get("templates") or {}).get("candidate")):
            out.append(
                (
                    found["book_id"],
                    {"app_token": found["app_token"], "url": found.get("url")},
                    found,
                )
            )
    return out


def upgrade_candidate_templates(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """模板表格和各本周表格里的「候选表模板」，默认视图跟上 candidates.VIEWS_VERSION（就地改，见
    views.ensure_candidate_views：已有画册依次改名挪位置，人设过的封面效果跟着视图走，最后新建的「待选」要人在飞书里设一次）；
    店铺配置多了店时先补上店铺列和「货号」，再按新的店铺列重摆默认视图（2026-11-02，1店 / 2店）；列没跟上 FIELDS_VERSION 时
    最先升列（2026-11-04：「类型」补「原图」，「待选」的筛选要用它）。之后从它复制的候选表就是这一版。失败记次数
    （views_attempts），满上限不再试。返回改了哪几张（template / 周表格编号）。"""
    from . import (
        candidate_stores,
        candidates,
        table_template,
    )  # 都依赖本模块，放到用时再导入

    done: list[str] = []
    for label, info, holder in _candidate_templates(ctx):
        meta = holder["tables" if label == "template" else "templates"]["candidate"]
        try:
            if int(meta.get("fields_version") or 0) < candidates.FIELDS_VERSION:
                candidates.upgrade_fields(api, info, meta["table_id"])
                meta["fields_version"] = candidates.FIELDS_VERSION
            if _candidate_stores_behind(ctx, meta):
                meta["stores"] = table_template._add_store_columns(ctx, api, info, meta["table_id"])
            # 默认视图按模板里的店铺列摆（周表格里整本带过来的模板表没登记过店铺列）
            if meta.get("stores"):
                candidate_stores.mark_done(ctx, meta["table_id"], list(meta["stores"]))
            if views.enabled(ctx):
                meta["views"] = candidates.ensure_views(
                    api,
                    info,
                    meta["table_id"],
                    candidates._layout_for(ctx, meta["table_id"]),
                    resort=False,
                )
                meta["views_version"] = candidates.VIEWS_VERSION
            meta.pop("views_attempts", None)
            meta.pop("views_error", None)
            done.append(label)
        except _FAILURES as exc:
            meta["views_attempts"] = int(meta.get("views_attempts") or 0) + 1
            meta["views_error"] = _reason(exc)
            errors.append({"table": f"{label}·{CANDIDATE_TEMPLATE}", "error": meta["views_error"]})
        if label == "template":
            _save_template(ctx, holder)
        else:
            save_book(ctx, holder)
    if done:
        with ctx.db.tx() as conn:
            log_event(
                conn,
                "table",
                "candidate_templates_upgraded",
                {
                    "tables": done,
                    "views_version": candidates.VIEWS_VERSION,
                    "stores": _store_columns(ctx),
                },
            )
    return done


def _selected_views_behind(ctx: Ctx, meta: dict[str, Any] | None) -> bool:
    """这张「选中的款模板」（模板表格的，或某本周表格里的）默认视图没跟上 feishu_table.SELECTED_VIEWS_VERSION（要开着默认
    视图、模板里有上架状态那一列；失败满上限的不再试）。"""
    return bool(
        meta
        and meta.get("table_id")
        and views.enabled(ctx)
        and feishu_table.listing_enabled(ctx)
        and feishu_table.listing_ready(meta)
        and int(meta.get("views_version") or 0) < feishu_table.SELECTED_VIEWS_VERSION
        and int(meta.get("views_attempts") or 0) < feishu_table.MAX_ATTEMPTS
    )


def _selected_templates(ctx: Ctx) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """默认视图没跟上的「选中的款模板」：[(模板表格 template / 周表格编号, 那本表格的 info, 那本表格的 meta)]。"""
    out: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    tpl = template(ctx) or {}
    if tpl.get("app_token") and _selected_views_behind(ctx, (tpl.get("tables") or {}).get("selected")):
        out.append(("template", {"app_token": tpl["app_token"], "url": tpl.get("url")}, tpl))
    for found in books(ctx):
        if _selected_views_behind(ctx, (found.get("templates") or {}).get("selected")):
            out.append(
                (
                    found["book_id"],
                    {"app_token": found["app_token"], "url": found.get("url")},
                    found,
                )
            )
    return out


def upgrade_selected_templates(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """模板表格和各本周表格里的「选中的款模板」，默认视图跟上 feishu_table.SELECTED_VIEWS_VERSION（就地改，见
    views.ensure_selected_views：画册「看图」留着、人设的封面效果在；先给上架状态补齐五个选项）；之后从它复制的「选中的款」
    就是这一版。失败记次数（views_attempts），满上限不再试。返回改了哪几张（template / 周表格编号）。"""
    from . import downloads  # 下载确认依赖表格模块，放到用时再导入

    done: list[str] = []
    for label, info, holder in _selected_templates(ctx):
        meta = holder["tables" if label == "template" else "templates"]["selected"]
        has_order = feishu_table.DOWNLOAD_ORDER_FIELD in (meta.get("extra_fields") or [])
        order = feishu_table.DOWNLOAD_ORDER_FIELD if downloads.enabled(ctx) and has_order else None
        try:
            meta["views"] = feishu_table.build_selected_views(
                ctx,
                api,
                {**info, "table_id": meta["table_id"]},
                layout=feishu_table.selected_layout(False),
                order_field=order,
                resort=not meta.get("views_sorted"),
            )
            meta.update(
                views_version=feishu_table.SELECTED_VIEWS_VERSION,
                views_layout=feishu_table.LAYOUT_VERSION,
                views_sorted=bool(order),
            )
            meta.pop("views_attempts", None)
            meta.pop("views_error", None)
            done.append(label)
        except _FAILURES as exc:
            meta["views_attempts"] = int(meta.get("views_attempts") or 0) + 1
            meta["views_error"] = _reason(exc)
            errors.append({"table": f"{label}·{SELECTED_TEMPLATE}", "error": meta["views_error"]})
        if label == "template":
            _save_template(ctx, holder)
        else:
            save_book(ctx, holder)
    if done:
        with ctx.db.tx() as conn:
            log_event(
                conn,
                "table",
                "selected_templates_upgraded",
                {"tables": done, "views_version": feishu_table.SELECTED_VIEWS_VERSION},
            )
    return done


def rename_selected_templates(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """模板表格和各本周表格里的「选中的款模板」：「下载原图」原地改名「下载图案」（feishu_table.rename_link_field，一次，
    记 pattern_field），之后复制出来的「选中的款」就是新名字。失败记次数（pattern_attempts），满上限不再试（复制出来的
    表由表格同步各自补改）。返回改了哪几张（template / 周表格编号）。"""
    holders: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    tpl = template(ctx) or {}
    if tpl.get("app_token"):
        holders.append(("template", {"app_token": tpl["app_token"], "url": tpl.get("url")}, tpl))
    for found in books(ctx):
        holders.append((found["book_id"], {"app_token": found["app_token"], "url": found.get("url")}, found))
    done: list[str] = []
    for label, info, holder in holders:
        meta = (holder.get("tables" if label == "template" else "templates") or {}).get("selected")
        if (
            not meta
            or not meta.get("table_id")
            or meta.get("pattern_field")
            or int(meta.get("pattern_attempts") or 0) >= feishu_table.MAX_ATTEMPTS
        ):
            continue
        try:
            feishu_table.rename_link_field(api, {**info, "table_id": meta["table_id"]})
            meta["pattern_field"] = True
            meta.pop("pattern_attempts", None)
            meta.pop("pattern_error", None)
            done.append(label)
        except _FAILURES as exc:
            meta["pattern_attempts"] = int(meta.get("pattern_attempts") or 0) + 1
            meta["pattern_error"] = _reason(exc)
            errors.append({"table": f"{label}·{SELECTED_TEMPLATE}", "error": meta["pattern_error"]})
        if label == "template":
            _save_template(ctx, holder)
        else:
            save_book(ctx, holder)
    if done:
        with ctx.db.tx() as conn:
            log_event(conn, "table", "selected_templates_pattern_field", {"tables": done})
    return done


def copy_candidate(
    ctx: Ctx,
    api: feishu.Client,
    where: dict[str, Any],
    tpl: dict[str, Any],
    name: str,
    seed_id: str | None = None,
    *,
    kind: str = "candidate",
) -> tuple[str, str]:
    """从周表格的「候选表模板」复制一张候选表（复制件落在「模板」文件夹里）、登记，挪进它在那一天的家（move_home：
    上传人的文件夹或当天文件夹；where 是续本里的家时进「（续）」那一层）；挪不成的记在那个家的 unmoved 上，下一次同步
    再挪（表已经能用）。编辑者对这张表可编辑（规则键是表名）。返回 (table_id, 表名)。那本写满了照原样抛 FeishuError
    （code 是 BLOCK_LIMIT），调用方标满后换续本再来。地毯候选表也这样从「地毯候选表模板」复制（kind=rug）。"""
    app = where["app_token"]
    table_id, name = _copy_table(api, app, tpl["table_id"], name)
    register(ctx, table_id, app, kind, where["day"])
    grant_editor_edit(ctx, api, app, name)
    try:
        move_home(ctx, api, where["day"], table_id, seed_id)
    except _FAILURES:
        part = part_of_table(ctx, where["day"], table_id)
        found = home(ctx, where["day"], part) or dict(where)
        found["unmoved"] = sorted({*(found.get("unmoved") or []), table_id})
        save_home(ctx, where["day"], part, found)
    return table_id, name


def _move_unmoved(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """把上次没挪成的候选表挪进它在那一天的家（续本里的也一样）。"""
    moved = []
    for day, part, found in homes(ctx):
        left = list(found.get("unmoved") or [])
        if not left:
            continue
        for table_id in list(left):
            try:
                move_home(ctx, api, day, table_id, _table_seed(ctx, table_id))
            except _FAILURES as exc:
                errors.append({"day": day, "error": _reason(exc)})
                continue
            left.remove(table_id)
            moved.append(table_id)
        # move_home 会改那个家的 people / unplaced：重读后再写 unmoved
        found = home(ctx, day, part) or found
        found["unmoved"] = left
        if not left:
            found.pop("unmoved")
        save_home(ctx, day, part, found)
    return moved


# ---------------------------------------------------------------- 上传人文件夹（2026-11-03，uploaders.py）


def _table_seed(ctx: Ctx, table_id: str) -> str | None:
    """这张候选表（毛毯表，或地毯候选表）是哪个任务的。"""
    row = ctx.db.q1("SELECT seed_id FROM candidate_tables WHERE table_id = ?", (table_id,))
    if not row:
        row = ctx.db.q1("SELECT seed_id FROM rug_tables WHERE table_id = ?", (table_id,))
    return row["seed_id"] if row else None


def person_folder(
    ctx: Ctx, api: feishu.Client, day: str, open_id: str, part: str | None = None
) -> str | None:
    """这一天里这个上传人的文件夹（建在当天文件夹下，记在那天的 people 上；part 是续本时建在「（续）」文件夹下，记在
    续本那个家上）；名字还拿不到时返回 None。"""
    found = home(ctx, day, part)
    people = dict(found.get("people") or {})
    known = people.get(open_id) or {}
    if known.get("folder_id"):
        return str(known["folder_id"])
    name = uploaders.name(ctx, api, open_id)
    if not name:
        return None
    label = uploaders.folder_label(
        name, open_id, {str(p.get("name")): oid for oid, p in people.items()}
    )
    folder_name = person_folder_name(label, day)
    folder_id = _folder(
        api, found["app_token"], folder_name, parent_id=found["folder_id"]
    )
    found = home(ctx, day, part) or found
    people = dict(found.get("people") or {})
    people[open_id] = {
        **(people.get(open_id) or {}),
        "folder_id": folder_id,
        "name": label,
        "folder_name": folder_name,
        "created_at": now_iso(),
    }
    found["people"] = people
    found.pop("people_error", None)
    save_home(ctx, day, part, found)
    with ctx.db.tx() as conn:
        log_event(
            conn,
            "table",
            "book_person_folder",
            {
                "day": day,
                "open_id": open_id,
                "name": folder_name,
                "folder_id": folder_id,
                **({"book_id": part} if part else {}),
            },
        )
    return folder_id


def person_folder_name(label: str, day: str | dt.date) -> str:
    """上传人文件夹名「张三 10-26」：同一本表格里文件夹不能重名（2026-11-05 线上实测，重名建文件夹报 800010106
    validation_error），一周里同一个人每天一个，所以带上日期。2026-11-05 之前建的几个没带日期（飞书改不了文件夹名）。"""
    return f"{label} {_date(day):%m-%d}"


def person_archive_folder(
    ctx: Ctx, api: feishu.Client, day: str, open_id: str, part: str | None = None
) -> str | None:
    """这一天这个上传人自己的「张三 10-26 已归档」：和他的「张三 10-26」并排放在当天文件夹里（2026-11-05 用户定：每个人有
    自己的归档；飞书文件夹只能套两层，建在他的文件夹里报 800010107）。id 记在那天 people[open_id].archive_folder_id
    （part 是续本时在「（续）」文件夹里、记在续本那个家上）；名字还拿不到时返回 None。只要归档文件夹时不顺带建他的文件夹
    （那天他只有归档的表时不留一个空文件夹）。"""
    found = home(ctx, day, part)
    people = dict(found.get("people") or {})
    known = people.get(open_id) or {}
    if known.get("archive_folder_id"):
        return str(known["archive_folder_id"])
    label = known.get("name")
    if not label:
        name = uploaders.name(ctx, api, open_id)
        if not name:
            return None
        label = uploaders.folder_label(
            name, open_id, {str(p.get("name")): oid for oid, p in people.items()}
        )
    name = person_archive_name(str(label), day)
    archive_id = _folder(api, found["app_token"], name, parent_id=found["folder_id"])
    found = home(ctx, day, part) or found
    people = dict(found.get("people") or {})
    people[open_id] = {
        **(people.get(open_id) or {}),
        "name": label,
        "archive_folder_id": archive_id,
    }
    found["people"] = people
    save_home(ctx, day, part, found)
    with ctx.db.tx() as conn:
        log_event(
            conn,
            "table",
            "book_person_archive_folder",
            {
                "day": day,
                "open_id": open_id,
                "name": name,
                "folder_id": archive_id,
                **({"book_id": part} if part else {}),
            },
        )
    return archive_id


def person_archive_name(label: str, day: str | dt.date) -> str:
    """上传人自己的归档文件夹名「张三 10-26 已归档」（同一本表格里不能重名，见 person_folder_name）。"""
    return f"{person_folder_name(label, day)} 已归档"


def home_folder(
    ctx: Ctx,
    api: feishu.Client,
    day: str,
    seed_id: str | None,
    *,
    archived: bool = False,
    part: str | None = None,
) -> tuple[str, bool]:
    """这个任务的候选表在这一天里该放的文件夹，以及是不是还在等上传人的名字：按上传人分（开关开着、认得出人）、名字拿得到
    → 他的文件夹；名字还拿不到或文件夹没建成 → 当天文件夹、等着（之后补挪）；不分上传人 → 当天文件夹。
    archived：归档了的放哪——他自己的「张三 10-26 已归档」（和他的文件夹并排），认不出人 / 等名字时是当天的「10-26 已归档」。
    part 是续本时都在续本那个家里找（「（续）」文件夹和它里面的）。"""
    found = home(ctx, day, part)
    day_folder = str(found["archive_folder_id" if archived else "folder_id"])
    open_id = uploaders.open_id_of(ctx, seed_id)
    if not open_id:
        return day_folder, False
    try:
        folder = (person_archive_folder if archived else person_folder)(
            ctx, api, day, open_id, part
        )
    except _FAILURES as exc:
        found = home(ctx, day, part) or found
        found["people_error"] = _reason(exc)
        save_home(ctx, day, part, found)
        folder = None
    return (folder, False) if folder else (day_folder, True)


def _set_unplaced(
    ctx: Ctx, day: str, table_id: str, waiting: bool, part: str | None = None
) -> None:
    found = home(ctx, day, part)
    left = set(found.get("unplaced") or [])
    if (table_id in left) == waiting:
        return
    left = left | {table_id} if waiting else left - {table_id}
    if left:
        found["unplaced"] = sorted(left)
    else:
        found.pop("unplaced", None)
    save_home(ctx, day, part, found)


def _forget_person(ctx: Ctx, day: str, folder_id: str, part: str | None = None) -> None:
    """人把上传人文件夹（或他的「张三 10-26 已归档」）删了：只忘掉删了的那一个（两个是并排的，另一个还在、记着它，
    不然下次再建同名的会撞名），下一次挪表时重建。两个都没了就整个忘掉。"""
    found = home(ctx, day, part)
    people = {}
    for oid, p in (found.get("people") or {}).items():
        if p.get("folder_id") == folder_id:
            p = {k: v for k, v in p.items() if k not in ("folder_id", "folder_name")}
        if p.get("archive_folder_id") == folder_id:
            p = {k: v for k, v in p.items() if k != "archive_folder_id"}
        if p.get("folder_id") or p.get("archive_folder_id"):
            people[oid] = p
    found["people"] = people
    save_home(ctx, day, part, found)


def move_home(
    ctx: Ctx,
    api: feishu.Client,
    day: str,
    table_id: str,
    seed_id: str | None,
    *,
    only_personal: bool = False,
    archived: bool = False,
) -> bool:
    """把候选表挪进它在这一天的家（home_folder；archived 时是归档的家：他的「张三 10-26 已归档」）；还在等上传人名字的记进那天的
    unplaced（之后 _place_people 补挪），进了上传人文件夹的从 unplaced 去掉。上传人文件夹被人删了（挪的时候报找不到）
    就忘掉它，抛错留给下一次重建。only_personal：名字还拿不到时不挪（表已经在当天这一层）。返回是不是进了上传人的
    文件夹；挪不成照常抛错。表在续本里时（part_of_table）家是续本里那天的「（续）」文件夹：文件夹只能挪进同一本里的。"""
    part = part_of_table(ctx, day, table_id)
    target, waiting = home_folder(ctx, api, day, seed_id, archived=archived, part=part)
    if waiting and only_personal:
        return False
    found = home(ctx, day, part)
    personal = target not in (found.get("folder_id"), found.get("archive_folder_id"))
    try:
        feishu_table.move_table(api, found, table_id, target)
    except feishu.FeishuError as exc:
        if personal and exc.code == FOLDER_GONE:
            _forget_person(ctx, day, target, part)
        raise
    _set_unplaced(ctx, day, table_id, waiting, part)
    return personal


def move_archive(
    ctx: Ctx, api: feishu.Client, day: str, table_id: str, seed_id: str | None
) -> bool:
    """归档：候选表挪进上传人自己的「张三 10-26 已归档」（当天文件夹里、和他的文件夹并排）（认不出人的进当天的「10-26 已归档」；名字还拿不到时先进当天的、
    记进 unplaced，名字到了 _place_people 再挪）。"""
    return move_home(ctx, api, day, table_id, seed_id, archived=True)


def queue_people(
    ctx: Ctx,
    seed_ids: list[str] | None = None,
    *,
    dry_run: bool = False,
    assigned: bool = False,
) -> list[str]:
    """把这些任务（None = 全部）在周表格里的候选表排进那一天的 unplaced，下一次表格同步时 _place_people 挪进上传人的
    文件夹（已归档的进他的「张三 10-26 已归档」）。补登记完、或第一次把老表按人放时用（2026-11-05 用户定）。表现在在哪个
    文件夹没记，所以认得出上传人的照排——挪到它已经在的文件夹飞书照样返回成功（11-05 线上实测）。认不出上传人的、
    旧表格里的不排。assigned：seed_ids 是刚补登记（dry-run 时是将要补登记）上传人的，不再查它们认不认得出人。
    返回排了的表。"""
    if not (enabled(ctx) and uploaders.enabled(ctx)):
        return []
    wanted = None if seed_ids is None else set(seed_ids)
    out = []
    for r in ctx.db.q("SELECT c.seed_id, c.table_id, p.day FROM candidate_tables c JOIN table_places p ON p.table_id = c.table_id WHERE p.day IS NOT NULL ORDER BY p.day, c.seed_id"):
        if wanted is not None and r["seed_id"] not in wanted:
            continue
        if not (assigned or uploaders.open_id_of(ctx, r["seed_id"])):
            continue
        if not day_info(ctx, r["day"]):
            continue
        out.append(r["table_id"])
        if not dry_run:
            _set_unplaced(
                ctx,
                r["day"],
                r["table_id"],
                True,
                part_of_table(ctx, r["day"], r["table_id"]),
            )
    return out


def _placeable(ctx: Ctx, found: dict[str, Any]) -> list[str]:
    """这一天等着进上传人文件夹、这会儿能去挪的候选表（上传人的文件夹已经有了，或名字能去取了）。"""
    out = []
    people = found.get("people") or {}
    for table_id in found.get("unplaced") or []:
        open_id = uploaders.open_id_of(ctx, _table_seed(ctx, table_id))
        if not open_id or open_id in people or uploaders.waiting(ctx, open_id):
            out.append(table_id)
    return out


def _place_people(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """等着进上传人文件夹的候选表（先放在当天这一层的、补登记 / table people 排上的），名字拿得到就挪进他的文件夹；
    归档了的挪进他的「张三 10-26 已归档」。认不出人 / 不再分上传人的（开关关了）从等着的里去掉。返回挪了的表。"""
    from . import shelf  # 归档依赖表格模块，放到用时再导入

    moved = []
    for day, part, found in homes(ctx):
        for table_id in _placeable(ctx, found):
            seed_id = _table_seed(ctx, table_id)
            if not uploaders.open_id_of(ctx, seed_id):
                _set_unplaced(ctx, day, table_id, False, part)
                continue
            try:
                if move_home(
                    ctx,
                    api,
                    day,
                    table_id,
                    seed_id,
                    only_personal=True,
                    archived=shelf.is_archived(ctx, seed_id),
                ):
                    moved.append(table_id)
            except _FAILURES as exc:
                errors.append({"day": day, "table_id": table_id, "error": _reason(exc)})
    return moved


def table_day(ctx: Ctx, table_id: str | None) -> dict[str, Any] | None:
    """每周表格里的这张表归哪一天、在那天的哪个家（续本里的表给续本那个家：app_token / url 是续本的）；旧表格里的表为 None。"""
    if not table_id:
        return None
    row = ctx.db.q1("SELECT day FROM table_places WHERE table_id = ?", (table_id,))
    if not (row and row["day"]):
        return None
    return home(ctx, row["day"], part_of_table(ctx, row["day"], table_id)) or day_info(
        ctx, row["day"]
    )


def scopes(ctx: Ctx) -> list[dict[str, Any]]:
    """「选中的款」的每一份：旧表格（建好了的话）+ 每天建好了的。"""
    out = []
    legacy = feishu_table.base(ctx)
    if legacy:
        out.append(legacy)
    out += [d for d in days(ctx) if d.get("table_id")]
    return out


def scope_of_table(ctx: Ctx, table_id: str | None) -> dict[str, Any] | None:
    """这张表是哪一份「选中的款」（旧表格的或某一天的）；不是「选中的款」返回 None。"""
    if not table_id:
        return None
    return next((s for s in scopes(ctx) if s.get("table_id") == table_id), None)


def scope_of_asset(ctx: Ctx, asset_id: str) -> dict[str, Any] | None:
    """这一款的「选中的款」在哪一份（旧表格或它那一天的）；那天还没建时返回 None。"""
    day = asset_day(ctx, asset_id)
    return day_info(ctx, day) if day else feishu_table.base(ctx)


def needed_days(ctx: Ctx) -> list[str]:
    """有款要进「选中的款」、归到的那一天还没建的。"""
    if not enabled(ctx):
        return []
    rows = ctx.db.q("SELECT a.asset_id FROM assets a LEFT JOIN table_rows t ON t.asset_id = a.asset_id WHERE a.human_decision = 'approved' AND t.record_id IS NULL")
    seeds = asset_seeds(ctx, [r["asset_id"] for r in rows])
    out = set()
    for seed in set(seeds.values()):
        day = place(ctx, seed)
        if day and not (day_info(ctx, day) or {}).get("table_id"):
            out.add(day)
    return sorted(out)


def failed_recently(info: dict[str, Any], key: str = "failed_at") -> bool:
    failed = parse_iso(info.get(key))
    return bool(failed) and utcnow() - failed < dt.timedelta(minutes=RETRY_MINUTES)


def _reason(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


def prepare(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> dict[str, Any]:
    """表格同步开头调（持有选款表的同步租约）：开着每周选款表时，备好模板表格（并锁上），有款要进的那一天还没建就建
    （周表格、文件夹、当天的「选中的款」），补订阅没订上的周表格。出错只记下来、这一天的款这一轮先不写，一小时后再试。
    返回这次做了什么，没事做为 {}。"""
    if not enabled(ctx):
        return {}
    out: dict[str, Any] = {}
    tpl = template(ctx) or {}
    if not (template_ready(tpl) and tpl.get("cleaned")):
        if failed_recently(tpl):
            return {}
        try:
            tpl = ensure_template(ctx, api)
            out["template"] = tpl.get("url")
        except _FAILURES as exc:
            tpl = {
                **(template(ctx) or {}),
                "error": _reason(exc),
                "failed_at": now_iso(),
            }
            _save_template(ctx, tpl)
            errors.append({"table": TEMPLATE_TITLE, "error": tpl["error"]})
            return {"template_error": tpl["error"]}
    if not tpl.get("locked_at") and not failed_recently(tpl, "lock_failed_at"):
        locked = lock_template(ctx, api)
        out["template_lock"] = locked
    # 新的一天 / 新的一周从模板复制之前，先让「候选表模板」的默认视图和店铺列跟上这一版
    upgraded = upgrade_candidate_templates(ctx, api, errors)
    if upgraded:
        out["candidate_templates"] = upgraded
    # 地毯开着时「候选表模板」带上「地毯已选」「店铺键」（之后从它复制的毛毯表就带着，rug_tables）
    from . import rug_tables  # 地毯表依赖本模块，放到用时再导入

    mirrored = rug_tables.mirror_templates(ctx, api, errors)
    if mirrored:
        out["rug_mirror_templates"] = mirrored
    # 开着定制标记时「候选表模板」补上「定制提示」「定制款」「不是定制」（只给之后复制的表）
    from . import custom_marks  # 同上

    customized = custom_marks.upgrade_templates(ctx, api, errors)
    if customized:
        out["custom_mark_templates"] = customized
    # 「选中的款模板」也一样（新的一天从它复制「选中的款」）
    selected = upgrade_selected_templates(ctx, api, errors)
    if selected:
        out["selected_templates"] = selected
    renamed = rename_selected_templates(ctx, api, errors)
    if renamed:
        out["selected_pattern_field"] = renamed
    made = []
    for day in needed_days(ctx):
        if failed_recently(day_info(ctx, day) or {}):
            continue
        try:
            ready_day(ctx, api, day)
            made.append(day)
        except KeyError:
            errors.append({"day": day, "error": (day_info(ctx, day) or {}).get("error") or ""})
    if made:
        out["days"] = made
    moved = _move_unmoved(ctx, api, errors)
    if moved:
        out["moved"] = moved
    placed = _place_people(ctx, api, errors)
    if placed:
        out["placed"] = placed
    for info in events_pending(ctx):
        subscribe(ctx, api, info)
    # 已有的周表格（高级权限当初关掉的）补锁；这一轮新建的天表已经在上面建出来，锁的时候一起给可编辑
    locked = []
    for info in books(ctx):
        if not info.get("templates") or info.get("templates_locked_at"):
            continue
        if failed_recently(info, "templates_lock_failed_at"):
            continue
        result = lock_book_templates(ctx, api, info)
        if result.get("locked"):
            locked.append(info["book_id"])
        else:
            errors.append({"book_id": info["book_id"], "error": result.get("error") or ""})
    if locked:
        out["book_template_locks"] = locked
    grants: dict[str, Any] = {}
    for info in books(ctx):
        if not info.get("editor_grants") or failed_recently(info, "editor_grant_failed_at"):
            continue
        result = retry_editor_grants(ctx, api, info)
        if result:
            grants[info["book_id"]] = result
    if grants:
        out["editor_grants"] = grants
    # 配置里要可编辑、但这本还没加上的人（含复制之前就有的周表格）：下一次同步补
    editors = share_edit_ids(ctx)
    for info in books(ctx):
        if not info.get("app_token") or not share_edit_pending(info, editors):
            continue
        if failed_recently(info, "share_edit_failed_at"):
            continue
        result = grant_share_edit(ctx, api, info)
        if result.get("error"):
            errors.append({"book_id": info["book_id"], "error": result["error"]})
    return out


def has_work(ctx: Ctx) -> bool:
    """模板表格还没建好 / 没锁上，「候选表模板」「选中的款模板」的默认视图没跟上（候选表模板还看店铺列），有款要进的
    那一天还没建，周表格的模板副本还没锁上（或有表名的编辑权限没补上、share_edit 的人还没加上），或有周表格没订阅上事件
    （失败后一小时内不算）。"""
    if not enabled(ctx):
        return False
    tpl = template(ctx) or {}
    if not (template_ready(tpl) and tpl.get("cleaned")):
        return not failed_recently(tpl)
    if not tpl.get("locked_at") and not failed_recently(tpl, "lock_failed_at"):
        return True
    if _candidate_templates(ctx):
        return True
    from . import rug_tables  # 地毯表依赖本模块，放到用时再导入

    if rug_tables.mirror_templates_pending(ctx):
        return True
    from . import custom_marks  # 同上

    if custom_marks.templates_pending(ctx):
        return True
    if _selected_templates(ctx):
        return True
    if any(not failed_recently(day_info(ctx, d) or {}) for d in needed_days(ctx)):
        return True
    if any(h.get("unmoved") or _placeable(ctx, h) for _, _, h in homes(ctx)):
        return True
    for info in books(ctx):
        if not info.get("templates"):
            continue
        if not info.get("templates_locked_at") and not failed_recently(info, "templates_lock_failed_at"):
            return True
        if info.get("editor_grants") and not failed_recently(info, "editor_grant_failed_at"):
            return True
        if share_edit_pending(info, share_edit_ids(ctx)) and not failed_recently(info, "share_edit_failed_at"):
            return True
    return bool(events_pending(ctx))


def reset_attempts(ctx: Ctx) -> None:
    """table sync --retry：模板、各天、各本周表格的失败都不等那一小时，「选中的款模板」改视图的失败次数清零，
    没取到的上传人名字马上再取。"""
    uploaders.reset_attempts(ctx)
    tpl = template(ctx)
    if tpl:
        failed = tpl.pop("failed_at", None)
        lock_failed = tpl.pop("lock_failed_at", None)
        selected = (tpl.get("tables") or {}).get("selected") or {}
        views_failed = selected.pop("views_attempts", None) is not None
        pattern_failed = selected.pop("pattern_attempts", None) is not None
        if failed or lock_failed or views_failed or pattern_failed:
            _save_template(ctx, tpl)
    for info in days(ctx):
        overflow = info.pop("overflow_failed_at", None) is not None
        if (
            info.pop("failed_at", None) is not None
            or info.get("views_attempts")
            or info.get("listing_attempts")
            or info.get("pattern_attempts")
        ):
            info["views_attempts"] = info["listing_attempts"] = info["pattern_attempts"] = 0
            save_day(ctx, info)
        elif overflow:
            save_day(ctx, info)
    for info in books(ctx):
        events = info.get("events") or {}
        selected = (info.get("templates") or {}).get("selected") or {}
        changed = selected.pop("views_attempts", None) is not None
        changed = selected.pop("pattern_attempts", None) is not None or changed
        if events.pop("error_at", None) is not None:
            info["events"] = events
            changed = True
        if info.pop("templates_lock_failed_at", None) is not None:
            changed = True
        if info.pop("editor_grant_failed_at", None) is not None:
            changed = True
        if info.pop("share_edit_failed_at", None) is not None:
            changed = True
        if changed:
            save_book(ctx, info)


def migrating(ctx: Ctx) -> bool:
    """别的进程正在搬一周的任务（持有 MIGRATE_LEASE）：巡检回读、记录变更事件先不处理，搬完再来。"""
    held = loads(ctx.db.get_meta(MIGRATE_LEASE), {}) or {}
    until = parse_iso(held.get("until"))
    return bool(until and until > utcnow() and held.get("owner") != ctx.owner)


def this_week(ctx: Ctx) -> str:
    """这一周的 book_id（timezone 里的今天）。"""
    return book_id(utcnow().astimezone(_tz(ctx)).date())


def current_book(ctx: Ctx) -> dict[str, Any] | None:
    """这一周的周表格（第一本；还没建为 None）。"""
    return book(ctx, this_week(ctx))


def status(ctx: Ctx) -> dict[str, Any]:
    """给 table status：开关、模板表格（链接、锁没锁）、各本周表格和各天。"""
    tpl = template(ctx) or {}
    return {
        "enabled": enabled(ctx),
        "since": since(ctx).isoformat(),
        "template": {
            "url": tpl.get("url"),
            "ready": template_ready(tpl),
            "error": tpl.get("error"),
            "locked_at": tpl.get("locked_at"),
            "lock_error": tpl.get("lock_error"),
        },
        "books": [
            {
                "book_id": b["book_id"],
                "url": b.get("url"),
                "events": b.get("events"),
                "error": b.get("error"),
                **({"templates_locked_at": b["templates_locked_at"]} if b.get("templates_locked_at") else {}),
                **({"templates_lock_error": b["templates_lock_error"]} if b.get("templates_lock_error") else {}),
                **({"editor_grant_error": b["editor_grant_error"]} if b.get("editor_grant_error") else {}),
                **({"share_edit_error": b["share_edit_error"]} if b.get("share_edit_error") else {}),
                # 写满了（新的一天不再放进来）的标满时刻
                **({"full_at": b["full_at"]} if b.get("full_at") else {}),
            }
            for b in books(ctx)
        ],
        "days": [
            {
                "day": d["day"],
                "book_id": d.get("book_id"),
                "table_id": d.get("table_id"),
                "error": d.get("error"),
                # 上传人文件夹（有了才列）：名字；还在等上传人名字、先放在当天文件夹的候选表几张
                **({"people": sorted(p.get("name") or "" for p in d["people"].values())} if d.get("people") else {}),
                **({"unplaced": len(d["unplaced"])} if d.get("unplaced") else {}),
                **({"people_error": d["people_error"]} if d.get("people_error") else {}),
                # 那本写满后这一天在续本里的「（续）」文件夹：续本 id；在写满的那本里建了一半放下的（要人删空文件夹）
                **(
                    {"parts": sorted(d["parts"], key=part_no)} if d.get("parts") else {}
                ),
                **({"abandoned": d["abandoned"]} if d.get("abandoned") else {}),
                **(
                    {"overflow_error": d["overflow_error"]}
                    if d.get("overflow_error")
                    else {}
                ),
            }
            for d in days(ctx)
        ],
        "uploaders": uploaders.status(ctx),
    }
