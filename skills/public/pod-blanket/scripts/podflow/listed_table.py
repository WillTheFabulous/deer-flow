"""已上架的款（2026-10-28）：每个上了 Temu 的（款, 店）一条，业务库 listed_products 是底账，飞书「已上架的款」是给人看、填数据的副本。

- 进账：temu.py 查到妙手采集箱状态 published 时 record() 记一条（货号为主键），记下当时的快照：标题、店铺、站点、尺码价格、
  10 张上架图（OSS 键 + 场景）、主图类型、套图、样板、妙手 ID。以后改不了的东西都在快照里。
- 飞书表（和「选中的款」同一个多维表格，第一次有已上架的款时建）：程序列（货号、主图、店铺、标题、上架日期、素材、任务、
  主图类型、图位、尺码与申报价、上架图包、妙手 ID）库 → 飞书，只在变了时写；人填列（Temu 状态、Temu 商品 ID、商品链接、
  累计销量、近 7 天销量、累计销售额、数据更新日期、备注）飞书 → 库，每 `temu.listed.read_minutes` 分钟（缺省 30）在巡检里回读。
  回读时发现程序列被改了 → 下次同步改回来；行被删了 → 下次同步按库里的程序列 + 人填列重建。表里人自己加的行不管。
- 视图：「全部」（默认）、每家店一个、「看图」（画册，封面主图）。上架图包链接快到期时跟着续签。
- 同步在表格同步进程里做（table sync，和「选中的款」共用租约），回读在巡检进程（table poll）里做。
- 2026-10-30（pod-listing-autopilot）：回读时每一格和上次读到的比，人改的记 table_cell_log（cells.py，含旧值 / 新值 /
  修改人 / 时间）；人填的数据变了（或这一天还没记过）记一条 listed_metrics（销量、销售额、Temu 状态的时间序列）。
  「上架标题」改成指令列：人改了交给 title_sync（复核、按环节同步到妙手采集箱或 Temu），程序不再改回；新加一列「标题同步」。
  开着 Temu 官方接口（temu_open）时「Temu 状态」「Temu 商品 ID」「商品链接」改由程序按接口写（人原来填的值留在日志里）。
- 每周选款表（table.weekly，books.py）：每本周表格一张「已上架的款」（从那本的「已上架的款模板」复制、挪到根目录，
  「看图」的封面效果跟着走），一条已上架的款按上架日期（timezone）归到那一周；上架日期早于 table.weekly_since、或开关打开
  之前已经写进旧表格的，留在旧表格那一张。归到哪一张在第一次写飞书时定下来（listed_books），之后不变。
- 2026-10-30 四家店统一底账（`temu.listed.source: mooya`，mooya feature-plans/temu-listing-unify）：底账在 mooya
  （`temu_listed_products`，含 1店 / 2店交付工作台上的、回填的人工款），这里按 `temu.listed.clients` 里的客户端增量拉
  （`pull`，每 `temu.listed.pull_minutes` 分钟在巡检里拉一次）镜像进 listed_rows，飞书「已上架的款」照旧按周写：
  店铺列 / 每家店的视图加上 mooya 那边的店，主图从 mooya 取（妙手图链接或带令牌的图片接口），上架图包链接由 mooya 打包、
  续签。人填的列读回后写回 mooya（`/temu/listed/<code>/human`，mooya 记改值日志与时间序列），改「上架标题」交给 mooya
  复核并同步（`/temu/listed/<code>/title`），这里不再记 listed_metrics。本机引擎上的款（`temu.engine: local`）查到已上架时
  照旧记 listed_products，再推给 mooya（`push_pending`，没推成下一轮接着推）。`source: local` 时一切照旧。
- 2026-10-31 精作款周表格（`temu.listed.crafted`，crafted.py）：mooya 上做的款（1店 / 2店）不进这里，按上架日期进「精作款」
  周表格里那一天的表（`place()` 给 `crafted:<day>`，表记录在 crafted_days）；写行、回读、视图、店铺选项都是这一套代码，
  精作款的表只有精作款那几家店，「已上架的款」不再有它们的视图。模板没锁上之前精作款的新行先不写。
- 2026-11-02 这条流水线也上 1店 / 2店（本机 `temu.stores` 配 s1 / s2，货号 FLRP / JUHP，mooya 租户 ai_temu_deerflow）：
  这些款走 deerflow 客户端，照样进「已上架的款」，1店 / 2店的选项和视图回到这里（`local_columns`）；精作款仍按客户端分到
  「精作款」。listed_rows 以货号为主键，两边的货号前缀不能一样。
- 2026-12-18 地毯（feature-plans/pod-rug）：地毯店（`temu.stores` 里 category: rug，列名「1店 地毯」）上的地毯款照样进这里，
  店铺选项和视图照旧按店自动建。开着 rug.enabled 时多一列「品类」（程序列，`category_of`：按店铺——本机配的店看它的 category，
  底账里别的客户端的店看 mooya 报的，认不出空着；精作款的表不加）。人在这里改地毯款的标题不跑本机的毛毯标题规则，原样交 mooya
  复核（`_title_to_mooya`）。
- 2026-12-24 定制款（feature-plans/pod-custom-listing，custom_follow.py）：开着 temu.custom.follow 时，有定制款的表多一列「定制进度」
  （人改的单选，程序只在第一次写「待填定制信息」），不进程序列的哈希。
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import io
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import (
    bg,
    feishu,
    feishu_table,
    http,
    images,
    labels,
    lease,
    listing,
    mooya,
    rug,
    store,
    stores,
    temu_assets,
    temu_title,
    trace,
    views,
)
from .config import ConfigError
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .util import dumps, iso, loads, now_iso, parse_iso, sha256_text, utcnow

TABLE_NAME = "已上架的款"
META_KEY = "listed_table"
READ_META_KEY = "listed_table.read_at"
PULL_META_KEY = "listed_table.pull"
PULLED_META_KEY = "listed_table.pulled_at"
# 拉底账（新动销靠它发现）：单独的后台 `temu listed pull --due`（kind pull），网关定时器每分钟看一眼、到了 pull_minutes 才拉起；
# 候选表巡检（table poll，一次要半小时）和搬单也会顺带拉。租约保证同一时刻只有一个进程在拉
PULL_KIND = "pull"
PULL_LEASE = "listed_table.pull_lease"
PULL_LEASE_SECONDS = 600
STORES_META_KEY = "listed_table.mooya_stores"
_PAGE = 500
_PULL_PAGE = 200
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError, mooya.MooyaError)
# 取主图时这几种 = 图没了，不带主图建行（别的错照常计次重试）
GONE_STATUSES = (403, 404, 410)
SOURCE_LOCAL = "local"
SOURCE_MOOYA = "mooya"
# listed_rows 里从 mooya 镜像过来的列（改了才算变）
MIRROR_COLUMNS = (
    "client",
    "store_key",
    "mooya_id",
    "asset_id",
    "seed_id",
    "title",
    "detail_id",
    "listed_at",
    "snapshot_json",
    "ledger_json",
    "temu_status",
    "temu_product_id",
    "product_url",
    "sales_total",
    "sales_7d",
    "revenue_total",
    "data_updated_on",
    "note",
    "mooya_updated_at",
)

F_CODE = "货号"
F_THUMB = "主图"
F_STORE = "店铺"
F_TITLE = "上架标题"
F_DATE = "上架日期"
F_ASSET = "素材"
F_TASK = "任务"
F_MAIN = "主图类型"
F_ORDER = "图位"
F_PRICES = "尺码与申报价"
F_PACKAGE = "上架图包"
F_DETAIL = "妙手 ID"
F_STATUS = "Temu 状态"
F_PRODUCT = "Temu 商品 ID"
F_URL = "商品链接"
F_SALES = "累计销量"
F_SALES_7D = "近 7 天销量"
F_REVENUE = "累计销售额"
F_DATA_ON = "数据更新日期"
F_NOTE = "备注"
F_TITLE_SYNC = "标题同步"
# 品类（2026-12-18，feature-plans/pod-rug）：开着 rug.enabled 时加的程序列，毛毯 / 地毯（按店铺，category_of）
F_KIND = "品类"
KIND_HELP = "程序写（按店铺）：这一款是毛毯还是地毯；店铺认不出（别的客户端的店、mooya 没报品类）时空着。手改会在下次同步时改回来。"
# 上架后监控（2026-11-07，mooya monitor.py 按妙手发布记录 / 订单算，底账 monitor 块）：程序列，排在最后
F_PUBLISHED_AT = "上架时间"
F_CATEGORY = "类目"
F_SELLER = "后台链接"
F_PUBLISH_FAIL = "发布失败"
F_FIRST_ORDER = "首单时间"
F_SALE_DAYS = "动销天数"
F_LAST_ORDER = "最近一单"
F_ORDERS = "订单数"
F_SALES_30D = "近 30 天销量"
F_AFTER_SALES = "售后件数"
F_CANCELS = "取消件数"
F_AFTER_REASONS = "售后原因"
MONITOR_COLUMNS = (
    F_PUBLISHED_AT, F_CATEGORY, F_SELLER, F_PUBLISH_FAIL, F_FIRST_ORDER, F_SALE_DAYS, F_LAST_ORDER, F_ORDERS,
    F_SALES_30D, F_AFTER_SALES, F_CANCELS, F_AFTER_REASONS,
)
# 妙手订单同步上了的店：这几列改由程序按订单写
ORDER_COLUMNS = (F_SALES, F_SALES_7D, F_REVENUE, F_DATA_ON)
# 图案下载（2026-11-09，动销后下载图案交付生产）：和「选中的款」同名的一列，程序签链接、到期前续签。这条流水线上的款
# （有 asset_id）本机签 scenes.pattern_path；精作款（mooya 交付工作台上的）问 mooya 要它签好的链接
F_PATTERN = "下载图案"
PATTERN_HELP = (
    "程序写：这一款的图案原图，动销后下载交付生产（mooya 出套图时改过拼错的字，就是改好的那张）。链接到期前程序自动续签；"
    "精作款的图案由 mooya 给，对不上图案管线任务的老款没有"
)
# 规格图案（2026-11-11，size_packs.py）：动销后按毛毯的几个规格出的三张图打成的压缩包，程序签链接、到期前续签
F_SIZES = "规格图案"
SIZES_HELP = (
    "程序写：动销后按毛毯规格出的图案（3:4 = 30x40 / 60x80 英寸、4:5 = 40x50、5:6 = 50x60，各一张 JPG 打成一个压缩包），"
    "大模型看图定拉伸还是裁切（带边框的拉伸）。链接到期前程序自动续签；还没动销、没有图案的款没有"
)
# pattern_links 里「已上架的款」一行一条（key = 货号）
PATTERN_KIND = "listed"
# mooya 说这一款没有图案：隔这么久再问；本机图案还没传上 OSS、问 mooya 出错：隔这么久再试
PATTERN_NONE_DAYS = 7
PATTERN_RETRY_MINUTES = 60
# mooya 还没上图案接口（404 没带 reason）：这个客户端隔 PATTERN_RETRY_MINUTES 再问（meta 记 {客户端: 时间}）
PATTERN_UNSUPPORTED_META_KEY = "listed_table.pattern_unsupported"
# 一次表格同步最多问 mooya 要几条图案链接
PATTERN_MOOYA_BATCH = 300
# 新动销推送里取图案原图（pattern_file）最多读这么多字节：再大就不做缩略图、也不发文件，只给「下载图案」链接
PATTERN_FILE_MAX = 64 * 1024 * 1024
# 表格视图前几列：货号、主图、下载图案、规格图案（版本记在表的 meta 里 layout，人自己挪过的列照样跟着它左边那一列；
# 2 = 加了规格图案，老表重摆一次）
FRONT = (F_CODE, F_THUMB, F_PATTERN, F_SIZES)
LAYOUT_VERSION = 2
REASONS_SHOWN = 3
TEMU_STATUSES = ("在售", "审核中", "驳回", "已下架", "已删除")
PROGRAM_HELP = "程序写，以业务库为准：手改会在下次同步时改回来。"
HUMAN_HELP = "你来填（Temu 后台看到的）；程序每隔一阵读回业务库，用来统计。"
TITLE_HELP = "可以直接改：程序按 Temu 标题规则复核，合规的同步到店铺（还在妙手采集箱的存回去，已上架的走 Temu 接口），结果看「标题同步」。"
TITLE_SYNC_HELP = "程序写：改了「上架标题」之后同步到哪了，不合规写原因。"
API_HELP = "接上 Temu 官方接口后程序按接口写（以 Temu 为准）；没接上时你来填。"
MONITOR_HELP = "程序写（按妙手发布记录 / 订单，mooya 每隔一阵同步）：手改会在下次同步时改回来。"
PRODUCT_HELP = "妙手发布记录里有的由程序写（Temu 卖家中心的商品 ID，手改会改回）；没有的你来填。"
ORDERS_HELP = (
    "妙手订单同步上了的店由程序按订单写（销量 = 没取消的件数，销售额 = 申报价 × 件数，手改会改回）；没同步的店你来填。"
)
SALE_DAYS_HELP = "程序写：首单时间 − 上架时间（天）。空着 = 还没卖出。"
AFTER_SALES_HELP = "程序写：成功的售后件数（退货退款 + 仅退款），原因见「售后原因」。"
# 人填列：飞书列名 → (库里的列, 类型)
HUMAN_COLUMNS: dict[str, tuple[str, str]] = {
    F_STATUS: ("temu_status", "text"),
    F_PRODUCT: ("temu_product_id", "text"),
    F_URL: ("product_url", "link"),
    F_SALES: ("sales_total", "int"),
    F_SALES_7D: ("sales_7d", "int"),
    F_REVENUE: ("revenue_total", "float"),
    F_DATA_ON: ("data_updated_on", "date"),
    F_NOTE: ("note", "text"),
}
# 接上 Temu 官方接口（temu_open）后改由程序写的列
API_COLUMNS = (F_STATUS, F_PRODUCT, F_URL)
# 回读时核对的程序列（人改了要改回来的）；「上架标题」2026-10-30 起是指令列（人改了就同步到店铺）
CHECKED_PROGRAM = (F_CODE, F_STORE, F_DETAIL)
# 列的版本：2 = 加了「标题同步」；3 = 加了上架后监控那几列、改了「Temu 商品 ID」和销量几列的说明；4 = 加了「下载图案」；
# 5 = 加了「规格图案」（之前建的表在同步时补上）
FIELDS_VERSION = 5
TITLE_SYNC_VERSION = 2
MONITOR_VERSION = 3
PATTERN_VERSION = 4
SIZES_VERSION = 5


def api_owned(ctx: Ctx) -> bool:
    """「Temu 状态」「Temu 商品 ID」「商品链接」由程序按 Temu 接口写（开着 temu_open）。"""
    from . import temu_open  # Temu 接口依赖本模块，用时再导入

    return temu_open.enabled(ctx)


def human_columns(ctx: Ctx) -> dict[str, tuple[str, str]]:
    """现在由人填、要回读进库的列。"""
    if api_owned(ctx):
        return {k: v for k, v in HUMAN_COLUMNS.items() if k not in API_COLUMNS}
    return dict(HUMAN_COLUMNS)


# ---------------------------------------------------------------- 底账来源（本机 / mooya）


def source_mooya(ctx: Ctx) -> bool:
    """「已上架的款」读 mooya 的四家店底账（temu.listed.source: mooya）。"""
    return str(ctx.setting("temu.listed.source") or SOURCE_LOCAL) == SOURCE_MOOYA


def _table(ctx: Ctx) -> str:
    return "listed_rows" if source_mooya(ctx) else "listed_products"


def exhausted(ctx: Ctx) -> int:
    """「已上架的款」/ 精作款里写满 feishu_table.MAX_ATTEMPTS 次停下的行数。"""
    return int(
        ctx.db.scalar(
            f"SELECT COUNT(*) FROM {_table(ctx)} WHERE attempts >= ?",
            (feishu_table.MAX_ATTEMPTS,),
        )
        or 0
    )


def reset_attempts(ctx: Ctx) -> None:
    """table sync --retry：写满次数停下的行清零，下一次同步再写。"""
    with ctx.db.tx() as conn:
        conn.execute(f"UPDATE {_table(ctx)} SET attempts = 0 WHERE attempts > 0")


def ledger_clients(ctx: Ctx) -> list[str]:
    """拉底账用哪几个 mooya 客户端（各绑一个租户：deerflow = 这条流水线上的款，四家店都有；ai_temu = 1店 / 2店的精作款）；
    没配用交套图的那个。"""
    names = [str(n) for n in ctx.setting("temu.listed.clients") or [] if n]
    return names or [mooya.submit_client(ctx)]


def mooya_stores(ctx: Ctx) -> dict[str, dict[str, Any]]:
    """上次拉底账时 mooya 报的店铺：{客户端: {店铺 key: {column, temuOpen, …}}}。"""
    return loads(ctx.db.get_meta(STORES_META_KEY), None) or {}


def local_columns(ctx: Ctx) -> list[str]:
    """本机配的店（这条流水线上架的店）的列名：这里上的款都进「已上架的款」，和精作款的店同名也照样有选项和视图。"""
    return [s.column for s in stores.all_stores(ctx)] if stores.enabled(ctx) else []


def store_columns(ctx: Ctx) -> list[str]:
    """「已上架的款」店铺列的选项（= 每家店一个视图）：本机配的店在前，mooya 那边多出来的店接在后面；开着精作款周表格时
    只有精作款客户端有的店不在这里（它们在「精作款」里）。2026-11-02 起本机也上 1店 / 2店（货号 FLRP / JUHP），这两家
    两边都有：精作款进「精作款」，这里上的进「已上架的款」（按 mooya 客户端分，见 crafted.is_crafted）。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    out = local_columns(ctx)
    if source_mooya(ctx):
        skip = set(crafted.store_columns(ctx)) if crafted.enabled(ctx) else set()
        for by_key in mooya_stores(ctx).values():
            for spec in sorted(by_key.values(), key=lambda s: str(s.get("key") or "")):
                column = str(spec.get("column") or "")
                if column and column not in out and column not in skip:
                    out.append(column)
    return out


def _label(bid: str | None) -> str:
    """报错时这一张表叫什么：已上架的款 / 已上架的款（2026-W44）/ 精作款（2026-10-26）。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    if crafted.is_key(bid):
        return f"{crafted.ROOT_TITLE}（{crafted.day_of(str(bid))}）"
    return TABLE_NAME if not bid else f"{TABLE_NAME}（{bid}）"


def _columns_for(ctx: Ctx, bid: str | None) -> list[str]:
    """这一张表的店铺列选项：精作款的表只有精作款那几家，「已上架的款」是别的店。"""
    from . import crafted  # 同上

    return crafted.store_columns(ctx) if crafted.is_key(bid) else store_columns(ctx)


def _api_owned_row(ctx: Ctx, item: dict[str, Any]) -> bool:
    """这一行的 Temu 状态 / 商品 ID / 链接由程序按 Temu 接口写：本机看 temu_open，mooya 底账看 mooya 那家店接没接接口。"""
    if not source_mooya(ctx):
        return api_owned(ctx)
    spec = (mooya_stores(ctx).get(item.get("client") or "") or {}).get(item.get("store_key") or "") or {}
    return bool(spec.get("temuOpen"))


def monitor_of(item: dict[str, Any]) -> dict[str, Any]:
    """这一行的上架后监控（mooya 底账的 monitor 块）；本机底账、mooya 还没算过的为空。"""
    return dict((item.get("ledger") or {}).get("monitor") or {})


def program_owned(ctx: Ctx, item: dict[str, Any]) -> tuple[str, ...]:
    """这一行原来由人填、现在改由程序写的列：开着 Temu 接口的三列；妙手发布记录有商品 ID 时的「Temu 商品 ID」；
    妙手订单同步上了的店的销量几列（ORDER_COLUMNS）。人再改这些列只记日志、下次同步改回。"""
    owned = list(API_COLUMNS) if _api_owned_row(ctx, item) else []
    monitor = monitor_of(item)
    if monitor.get("platformItemId") and F_PRODUCT not in owned:
        owned.append(F_PRODUCT)
    if monitor.get("ordersSynced"):
        owned += [c for c in ORDER_COLUMNS if c not in owned]
    return tuple(owned)


def _human_columns_row(ctx: Ctx, item: dict[str, Any]) -> dict[str, tuple[str, str]]:
    owned = set(program_owned(ctx, item))
    return {k: v for k, v in HUMAN_COLUMNS.items() if k not in owned}


def _help(text: str) -> dict[str, Any]:
    return {"disable_sync": True, "text": text}


def enabled(ctx: Ctx) -> bool:
    if not (feishu_table.enabled(ctx) and bool(ctx.setting("temu.listed.enabled", True))):
        return False
    # 读 mooya 底账时本机没开上架（没配店）也照样写四家店的表
    return stores.enabled(ctx) or source_mooya(ctx)


def field_specs(ctx: Ctx) -> list[dict[str, Any]]:
    """「已上架的款」的列（第一列货号是主键）；开着地毯时店铺后面多一列「品类」。"""
    program = _help(PROGRAM_HELP)
    human = _help(HUMAN_HELP)
    return [
        {"field_name": F_CODE, "type": 1},
        {"field_name": F_THUMB, "type": 17, "description": program},
        pattern_spec(),
        sizes_spec(),
        {
            "field_name": F_STORE,
            "type": 3,
            "property": {"options": [{"name": c} for c in store_columns(ctx)]},
            "description": program,
        },
        *([kind_spec()] if rug.enabled(ctx) else []),
        {"field_name": F_TITLE, "type": 1, "description": _help(TITLE_HELP)},
        {"field_name": F_DATE, "type": 5, "property": {"date_formatter": "yyyy/MM/dd"}, "description": program},
        {"field_name": F_ASSET, "type": 1, "description": program},
        {"field_name": F_TASK, "type": 1, "description": program},
        {
            "field_name": F_MAIN,
            "type": 3,
            "property": {"options": [{"name": n} for n in (*temu_assets.MAIN_KINDS.values(), "其他")]},
            "description": program,
        },
        {"field_name": F_ORDER, "type": 1, "description": program},
        {"field_name": F_PRICES, "type": 1, "description": program},
        {"field_name": F_PACKAGE, "type": 15, "description": program},
        {"field_name": F_DETAIL, "type": 1, "description": program},
        {
            "field_name": F_STATUS,
            "type": 3,
            "property": {"options": [{"name": n} for n in TEMU_STATUSES]},
            "description": human,
        },
        {"field_name": F_PRODUCT, "type": 1, "description": _help(PRODUCT_HELP)},
        {"field_name": F_URL, "type": 15, "description": human},
        {"field_name": F_SALES, "type": 2, "property": {"formatter": "0"}, "description": _help(ORDERS_HELP)},
        {"field_name": F_SALES_7D, "type": 2, "property": {"formatter": "0"}, "description": _help(ORDERS_HELP)},
        {"field_name": F_REVENUE, "type": 2, "property": {"formatter": "0.00"}, "description": _help(ORDERS_HELP)},
        {
            "field_name": F_DATA_ON,
            "type": 5,
            "property": {"date_formatter": "yyyy/MM/dd"},
            "description": _help(ORDERS_HELP),
        },
        {"field_name": F_NOTE, "type": 1, "description": human},
        {"field_name": F_TITLE_SYNC, "type": 1, "description": _help(TITLE_SYNC_HELP)},
        *monitor_specs(),
    ]


def pattern_spec() -> dict[str, Any]:
    return {"field_name": F_PATTERN, "type": 15, "description": _help(PATTERN_HELP)}


def sizes_spec() -> dict[str, Any]:
    return {"field_name": F_SIZES, "type": 15, "description": _help(SIZES_HELP)}


def kind_spec() -> dict[str, Any]:
    return {
        "field_name": F_KIND,
        "type": 3,
        "property": {"options": [{"name": name} for name in stores.CATEGORY_LABELS.values()]},
        "description": _help(KIND_HELP),
    }


# ---------------------------------------------------------------- 品类（毛毯 / 地毯）


def _local_stores(ctx: Ctx) -> list[stores.Store]:
    try:
        return stores.all_stores(ctx)
    except ConfigError:
        return []


def _mooya_category(spec: dict[str, Any]) -> str | None:
    """mooya /temu/stores 报的一家店是哪个品类：category，没报看 titleRules（地毯店是 rug）。"""
    for key in ("category", "titleRules"):
        value = str(spec.get(key) or "").strip()
        if value in stores.CATEGORIES:
            return value
    return None


def category_of(ctx: Ctx, item: dict[str, Any]) -> str | None:
    """这一条已上架的款（或领了号的 store_listings 那一行）是毛毯还是地毯（stores.CATEGORY_*）：按店铺——本机配的店（key 对上，
    或快照里的店铺列名对上）看它的 category，底账里别的客户端的店看 mooya 报的；店铺认不出、素材是地毯款的也算地毯；
    都认不出为 None。"""
    local = _local_stores(ctx)
    key = str(item.get("store_key") or "")
    found = next((s for s in local if s.key == key), None)
    if found is None:
        column = str((item.get("snapshot") or {}).get("store") or "")
        found = next((s for s in local if column and s.column == column), None)
    if found is not None:
        return found.category
    spec = (mooya_stores(ctx).get(item.get("client") or "") or {}).get(key) or {}
    named = _mooya_category(spec)
    if named:
        return named
    if item.get("asset_id") and rug.is_rug_asset(ctx, item["asset_id"]):
        return stores.CATEGORY_RUG
    return None


def code_category(ctx: Ctx, code: str) -> str | None:
    """货号是毛毯还是地毯（category_of 的口径）：先看已上架的款那一行，不在底账的看领了这个号的店铺记录（store_listings）。"""
    row = ctx.db.q1(f"SELECT * FROM {_table(ctx)} WHERE code = ?", (code,))
    if row:
        item = dict(row)
        item["snapshot"] = loads(item.pop("snapshot_json", None), {}) or {}
        return category_of(ctx, item)
    listing = ctx.db.q1(
        "SELECT asset_id, store_key FROM store_listings WHERE code = ? ORDER BY updated_at DESC", (code,)
    )
    return category_of(ctx, dict(listing)) if listing else None


def is_rug_code(ctx: Ctx, code: str) -> bool:
    """地毯货号（地毯店的、或挂在地毯素材上的）：毛毯规格图、定制都不做。"""
    return code_category(ctx, code) == stores.CATEGORY_RUG


# 版本 3 改了说明的老列（老表在 _ensure_fields 里改一次）
RETOLD_V3 = (F_PRODUCT, F_SALES, F_SALES_7D, F_REVENUE, F_DATA_ON)


def monitor_specs() -> list[dict[str, Any]]:
    """上架后监控那几列（版本 3 加的，都是程序写）。"""
    monitor = _help(MONITOR_HELP)
    stamp = {"date_formatter": "yyyy/MM/dd HH:mm"}
    count = {"formatter": "0"}
    return [
        {"field_name": F_PUBLISHED_AT, "type": 5, "property": stamp, "description": monitor},
        {"field_name": F_CATEGORY, "type": 1, "description": monitor},
        {"field_name": F_SELLER, "type": 15, "description": monitor},
        {"field_name": F_PUBLISH_FAIL, "type": 1, "description": monitor},
        {"field_name": F_FIRST_ORDER, "type": 5, "property": stamp, "description": monitor},
        {"field_name": F_SALE_DAYS, "type": 2, "property": {"formatter": "0.0"}, "description": _help(SALE_DAYS_HELP)},
        {"field_name": F_LAST_ORDER, "type": 5, "property": stamp, "description": monitor},
        {"field_name": F_ORDERS, "type": 2, "property": count, "description": monitor},
        {"field_name": F_SALES_30D, "type": 2, "property": count, "description": monitor},
        {"field_name": F_AFTER_SALES, "type": 2, "property": count, "description": _help(AFTER_SALES_HELP)},
        {"field_name": F_CANCELS, "type": 2, "property": count, "description": monitor},
        {"field_name": F_AFTER_REASONS, "type": 1, "description": monitor},
    ]


def _meta(ctx: Ctx, bid: str | None = None) -> dict[str, Any]:
    """「已上架的款」那张表的记录：旧表格的在 meta listed_table，周表格的在那本周表格的 listed 里；
    `crafted:<day>` 是精作款那一天的表（crafted_days）。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    if crafted.is_key(bid):
        return crafted.table_meta(ctx, str(bid))
    if bid:
        from . import books  # 每周选款表依赖表格模块，放到用时再导入

        return dict((books.book(ctx, bid) or {}).get("listed") or {})
    return loads(ctx.db.get_meta(META_KEY), None) or {}


def _save_meta(ctx: Ctx, meta: dict[str, Any], bid: str | None = None) -> None:
    from . import crafted  # 同上

    if crafted.is_key(bid):
        crafted.save_table_meta(ctx, meta, str(bid))
        return
    if bid:
        from . import books  # 同上

        found = books.book(ctx, bid) or {}
        found["listed"] = meta
        books.save_book(ctx, found)
        return
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, META_KEY, dumps(meta))


def _places(ctx: Ctx) -> list[tuple[str | None, dict[str, Any], dict[str, Any]]]:
    """建好了的每一张「已上架的款」：[(book_id 或 None = 旧表格, 表格信息, 表的记录)]；还有精作款每一天的表（crafted:<day>）。"""
    from . import books, crafted  # 同上

    out: list[tuple[str | None, dict[str, Any], dict[str, Any]]] = []
    info = feishu_table.base(ctx)
    meta = _meta(ctx)
    if info and meta.get("table_id"):
        out.append((None, info, meta))
    for found in books.books(ctx):
        listed = found.get("listed") or {}
        if listed.get("table_id"):
            out.append(
                (found["book_id"], {"app_token": found["app_token"], "url": found.get("url")}, listed)
            )
    out += crafted.places(ctx)
    return out


def table_url(ctx: Ctx) -> str | None:
    """「已上架的款」的链接：开着每周选款表时是这一周周表格里的那一张（还没建时是旧表格的）。"""
    from . import books  # 同上

    current = (books.current_book(ctx) if books.enabled(ctx) else None) or {}
    meta = current.get("listed") or {}
    url = current.get("url")
    if not meta.get("table_id"):
        meta = _meta(ctx)
        url = (feishu_table.base(ctx) or {}).get("url")
    if not meta.get("table_id") or not url:
        return None
    return views.link(url, table_id=meta["table_id"], view_id=(meta.get("views") or {}).get("all"))


def place(ctx: Ctx, item: dict[str, Any], *, freeze: bool = True) -> str | None:
    """这条已上架的款写进哪一张「已上架的款」：周表格的 book_id，None = 旧表格那一张。开着每周选款表时第一次用到就定下来
    （listed_books，旧表格记空串），之后不变；已经写进旧表格的（有 record_id、没记过）留在旧表格。
    开着精作款周表格时精作款的行是 `crafted:<day>`（crafted.place）；还在「已上架的款」里、没迁过的照旧在那边。"""
    from . import books, crafted  # 同上

    if crafted.is_crafted(ctx, item):
        found = crafted.place(ctx, item, freeze=freeze)
        if found:
            return found
    row = ctx.db.q1("SELECT book_id FROM listed_books WHERE code = ?", (item["code"],))
    if row:
        return row["book_id"] or None
    if item.get("record_id") or not books.enabled(ctx):
        return None
    day = books.local_day(ctx, item.get("listed_at"))
    bid = books.book_id(day) if day and day >= books.since(ctx) else None
    if freeze:
        with ctx.db.tx() as conn:
            conn.execute(
                "INSERT INTO listed_books(code, book_id, placed_at) VALUES(?, ?, ?)"
                " ON CONFLICT(code) DO NOTHING",
                (item["code"], bid or "", now_iso()),
            )
    return bid


def _tz(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))


def _day_ms(ctx: Ctx, ts: str | None) -> int | None:
    at = parse_iso(ts)
    if not at:
        return None
    local = at.astimezone(_tz(ctx))
    return int(dt.datetime(local.year, local.month, local.day, tzinfo=_tz(ctx)).timestamp() * 1000)


# ---------------------------------------------------------------- 进账


def record(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any]:
    """一个（款, 店）上了 Temu：记进 listed_products（已有就只更新快照，人填的不动）。row 是 store_listings 那一行。"""
    from . import temu  # 上架模块依赖本模块，放到用时再导入

    store_ = stores.get(ctx, row["store_key"])
    item = temu_assets.get(ctx, row["asset_id"], row["set_id"]) if row.get("set_id") else None
    item = item or temu_assets.current(ctx, row["asset_id"]) or {}
    title = row.get("title") or (temu_title.get(ctx, row["asset_id"]) or {}).get("title")
    tpl = temu.cached_template(ctx, store_)
    old = ctx.db.q1("SELECT snapshot_json FROM listed_products WHERE code = ?", (row["code"],))
    snapshot = {
        "label": labels.asset(ctx, row["asset_id"]),
        "task": labels.task(ctx, row["seed_id"]) or row["seed_id"],
        "store": store_.column,
        "store_name": store_.name,
        "shop_id": row.get("shop_id") or store_.shop_id,
        "sites": next(iter(temu.shop_sites(store_, tpl).values()), []) if tpl else [],
        "prices": temu.prices(tpl) if tpl else [],
        "set_id": row.get("set_id") or item.get("set_id"),
        "fingerprint": item.get("fingerprint"),
        "images": [
            {"n": f["n"], "plan_id": f.get("plan_id"), "title": f.get("title"), "key": f.get("key"), "path": f.get("path")}
            for f in item.get("files") or []
        ],
        "main_kind": temu_assets.main_kind(item) if item else None,
        "image_order": temu_assets.image_order_text(item) if item else None,
        "detail_id": row.get("detail_id"),
        "template_detail_id": row.get("template_detail_id"),
        "title_source": (temu_title.get(ctx, row["asset_id"]) or {}).get("source"),
        "package": (loads(old["snapshot_json"], {}) or {}).get("package") if old else None,
    }
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO listed_products(code, asset_id, store_key, seed_id, title, detail_id, listed_at, snapshot_json,"
            " attempts, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)"
            " ON CONFLICT(code) DO UPDATE SET title = excluded.title, detail_id = excluded.detail_id,"
            " listed_at = excluded.listed_at, snapshot_json = excluded.snapshot_json, written_hash = NULL,"
            " updated_at = excluded.updated_at",
            (
                row["code"],
                row["asset_id"],
                row["store_key"],
                row["seed_id"],
                title,
                row.get("detail_id"),
                row.get("listed_at") or now,
                dumps(snapshot),
                now,
                now,
            ),
        )
        log_event(conn, row["asset_id"], "listed_product_recorded", {"code": row["code"], "store": row["store_key"]})
        trace.record(
            conn,
            row["asset_id"],
            "listed",
            to="recorded",
            store=row["store_key"],
            code=row["code"],
            payload={"detail_id": row.get("detail_id"), "title": title},
        )
    if source_mooya(ctx):
        # 底账在 mooya：本机引擎上的款也推过去（没推成的 push_pending 下一轮接着推）
        push_pending(ctx, codes=[row["code"]])
    return snapshot


def rows(ctx: Ctx, *, store_key: str | None = None, code: str | None = None) -> list[dict[str, Any]]:
    """要写飞书的那些行：本机底账 listed_products，或读 mooya 底账时的镜像 listed_rows（多 client / ledger）。"""
    sql = f"SELECT * FROM {_table(ctx)}"
    params: tuple = ()
    if store_key:
        sql += " WHERE store_key = ?"
        params = (store_key,)
    elif code:
        sql += " WHERE code = ?"
        params = (code,)
    from . import size_packs  # 规格图案依赖本模块，用时再导入

    out = []
    links = {
        r["key"]: dict(r)
        for r in ctx.db.q("SELECT * FROM pattern_links WHERE kind = ?", (PATTERN_KIND,))
    }
    packs = size_packs.links(ctx)
    for r in ctx.db.q(sql + " ORDER BY listed_at, code", params):
        item = dict(r)
        item["snapshot"] = loads(item.pop("snapshot_json"), {}) or {}
        if "ledger_json" in item:
            item["ledger"] = loads(item.pop("ledger_json"), {}) or {}
        # 「下载图案」现在签好的链接（pattern_links，没有为 None）；「规格图案」的包（size_packs，没有为 None）
        item["pattern"] = links.get(item["code"])
        item["sizes"] = packs.get(item["code"])
        out.append(item)
    return out


# ---------------------------------------------------------------- mooya 底账（temu.listed.source: mooya）


def pull_due(ctx: Ctx) -> bool:
    if not source_mooya(ctx) or not enabled(ctx):
        return False
    last = parse_iso(ctx.db.get_meta(PULLED_META_KEY))
    minutes = float(ctx.setting("temu.listed.pull_minutes", 2) or 0)
    return last is None or utcnow() - last >= dt.timedelta(minutes=minutes, seconds=-15)


def _mirror_values(client: str, item: dict[str, Any]) -> dict[str, Any]:
    """mooya 底账的一行 → listed_rows 的镜像列（快照里补上店铺列名与上架图包，program_cells 照旧用它们）。"""
    snap = dict(item.get("snapshot") or {})
    store_ = item.get("store") or {}
    snap["store"] = snap.get("store") or store_.get("column") or store_.get("key")
    package = item.get("package") or None
    if package and package.get("url"):
        snap["package"] = {"url": package["url"], "expires_at": package.get("expiresAt"), "filename": package.get("filename")}
    else:
        snap.pop("package", None)
    origin = snap.get("origin") or {}
    human = item.get("human") or {}
    ledger = {
        k: item.get(k)
        for k in (
            "id", "tenant", "store", "source", "listingId", "packageId", "mainImage", "package", "titleSync",
            "temuGoods", "monitor", "humanUpdatedAt", "humanUpdatedBy", "updatedAt",
        )
    }
    return {
        "client": client,
        "store_key": str(store_.get("key") or ""),
        "mooya_id": item.get("id"),
        "asset_id": origin.get("asset_id") or None,
        "seed_id": origin.get("seed_id") or None,
        "title": item.get("title"),
        "detail_id": item.get("detailId"),
        "listed_at": item.get("listedAt") or item.get("updatedAt") or now_iso(),
        "snapshot_json": dumps(snap),
        "ledger_json": dumps(ledger),
        **{column: human.get(column) for column, _kind in HUMAN_COLUMNS.values()},
        "mooya_updated_at": item.get("updatedAt"),
    }


def _mirror(ctx: Ctx, client: str, item: dict[str, Any]) -> bool:
    """镜像一行；新行如果本机旧底账（listed_products）已经写过飞书，接着用那一行（不重建）。返回镜像列有没有变。"""
    values = _mirror_values(client, item)
    code = str(item["code"])
    old = ctx.db.q1("SELECT * FROM listed_rows WHERE code = ?", (code,))
    now = now_iso()
    with ctx.db.tx() as conn:
        if old:
            if all(old[c] == values[c] for c in MIRROR_COLUMNS):
                return False
            sets = ", ".join(f"{c} = ?" for c in MIRROR_COLUMNS)
            conn.execute(
                f"UPDATE listed_rows SET {sets}, updated_at = ? WHERE code = ?",
                (*(values[c] for c in MIRROR_COLUMNS), now, code),
            )
            return True
        legacy = conn.execute("SELECT record_id FROM listed_products WHERE code = ?", (code,)).fetchone()
        cols = ", ".join(MIRROR_COLUMNS)
        marks = ", ".join("?" for _ in MIRROR_COLUMNS)
        conn.execute(
            f"INSERT INTO listed_rows(code, {cols}, record_id, attempts, created_at, updated_at)"
            f" VALUES(?, {marks}, ?, 0, ?, ?)",
            (code, *(values[c] for c in MIRROR_COLUMNS), legacy["record_id"] if legacy else None, now, now),
        )
    return True


def pull(ctx: Ctx) -> dict[str, Any]:
    """按客户端把 mooya 底账增量拉进 listed_rows（按 (updated_at, id) 翻页，游标记在 meta），顺带记下 mooya 报的店铺，
    再把本机引擎上、还没进 mooya 的推过去。有变化就拉起表格同步。"""
    out: dict[str, Any] = {"pulled": 0, "changed": [], "errors": []}
    if not source_mooya(ctx):
        return {**out, "skipped": "temu.listed.source 不是 mooya"}
    from . import digest  # 新动销的判定在通知模块；这里只在镜像有变化时问一句

    fresh: list[dict[str, Any]] = []
    seen_at = utcnow()
    cursors = loads(ctx.db.get_meta(PULL_META_KEY), None) or {}
    known = mooya_stores(ctx)
    stores_changed = False
    with mooya.Pool(ctx) as pool:
        for client in ledger_clients(ctx):
            try:
                api = pool.get(client)
                found = {str(s["key"]): s for s in (api.temu_stores().get("stores") or []) if s.get("key")}
                if found != known.get(client):
                    known[client] = found
                    stores_changed = True
                cur = dict(cursors.get(client) or {})
                while True:
                    page = api.temu_listed(
                        changed_since=cur.get("changed_since"), after_id=int(cur.get("after_id") or 0), limit=_PULL_PAGE
                    )
                    items = page.get("items") or []
                    for item in items:
                        out["pulled"] += 1
                        code = str(item["code"])
                        old = ctx.db.q1("SELECT ledger_json FROM listed_rows WHERE code = ?", (code,))
                        if _mirror(ctx, client, item):
                            out["changed"].append(item["code"])
                            event = digest.fresh_first_sale(ctx, old["ledger_json"] if old else None, item, seen_at)
                            if event:
                                fresh.append(event)
                    if items:
                        cur = {"changed_since": items[-1]["updatedAt"], "after_id": int(items[-1]["id"])}
                    if not page.get("next") or not items:
                        break
                cursors[client] = cur
            except mooya.MooyaError as exc:
                out["errors"].append({"client": client, "error": str(exc)[:300]})
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, PULL_META_KEY, dumps(cursors))
        ctx.db.set_meta(conn, PULLED_META_KEY, now_iso())
        if stores_changed:
            ctx.db.set_meta(conn, STORES_META_KEY, dumps(known))
    pushed = push_pending(ctx)
    if pushed.get("pushed"):
        out["pushed"] = pushed["pushed"]
    if pushed.get("errors"):
        out["errors"] += pushed["errors"]
    if out["changed"] or stores_changed:
        feishu_table.kick(ctx)
    if fresh:
        try:
            digest.queue_first_sales(ctx, fresh)
            out["sales"] = digest.flush_first_sales(ctx, seen_at)
        except Exception as exc:  # noqa: BLE001 - 推送失败不挡底账拉取，下一分钟再试
            out["sales_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return out


def pull_now(ctx: Ctx) -> dict[str, Any] | None:
    """到点才拉（拉底账的后台、候选表巡检、搬单里调）；别的进程正在拉时跳过；拉不成只记原因。"""
    if not pull_due(ctx) or not lease.take(ctx, PULL_LEASE, PULL_LEASE_SECONDS):
        return None
    try:
        return pull(ctx)
    except _FAILURES as exc:
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, PULLED_META_KEY, now_iso())
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        lease.drop(ctx, PULL_LEASE)


def kick_pull(ctx: Ctx) -> dict[str, Any] | None:
    """读 mooya 底账时网关定时器每分钟调：到了 temu.listed.pull_minutes、又没有进程在拉，就拉起 `temu listed pull --due`。"""
    if not pull_due(ctx) or lease.active(ctx, PULL_LEASE):
        return None
    if any(t["kind"] == PULL_KIND for t in bg.running(ctx)):
        return None
    return bg.spawn(ctx, ["temu", "listed", "pull", "--due"], kind=PULL_KIND)


def push_pending(ctx: Ctx, codes: list[str] | None = None) -> dict[str, Any]:
    """本机底账（listed_products）里有、mooya 镜像里还没有的款推给 mooya（`/temu/listings/import`，同一 ref 不重复建）。
    推成功的下一次拉底账就会出现在 listed_rows 里。"""
    from . import mooya_listing  # 搬单要读上架的很多表，用时再导入

    if not source_mooya(ctx):
        return {}
    sql = "SELECT p.code FROM listed_products p LEFT JOIN listed_rows r ON r.code = p.code WHERE r.code IS NULL"
    pending = [r["code"] for r in ctx.db.q(sql)]
    if codes is not None:
        pending = [c for c in pending if c in set(codes)]
    if not pending:
        return {}
    try:
        return mooya_listing.export(ctx, codes=pending, listed_only=True)
    except (mooya.MooyaError, StageError) as exc:
        return {"errors": [{"push": f"{type(exc).__name__}: {exc}"[:300]}]}


# ---------------------------------------------------------------- 程序列


def _package(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any] | None:
    """上架图包（没有或快到期时打 / 续签），记在快照里。读 mooya 底账时由 mooya 打包、续签，这里只用它给的链接。"""
    if source_mooya(ctx):
        return item["snapshot"].get("package") or None
    snap = item["snapshot"]
    pkg = snap.get("package") or {}
    expires = parse_iso(pkg.get("expires_at"))
    refresh = utcnow() + dt.timedelta(days=int(ctx.setting("table.link_refresh_days", 15)))
    if pkg.get("url") and expires and expires > refresh:
        return pkg
    filename = f"{item['code']}_上架图包.zip"
    if pkg.get("key"):
        fresh = temu_assets.resign(ctx, pkg["key"], filename=filename, fallback=f"{item['code']}.zip")
        pkg = {**pkg, **fresh}
    else:
        listing_item = temu_assets.get(ctx, item["asset_id"], snap.get("set_id") or "")
        if not listing_item or not listing_item.get("files"):
            return None
        pkg = temu_assets.package(ctx, listing_item, item["code"])
    snap["package"] = pkg
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE listed_products SET snapshot_json = ?, updated_at = ? WHERE code = ?",
            (dumps(snap), now_iso(), item["code"]),
        )
    return pkg


# ---------------------------------------------------------------- 下载图案


def pattern_filename(code: str, path: str | None) -> str:
    """下载下来的文件名，也是格子里显示的字：「FLow0123_图案.png」（后缀照签的那个文件）。"""
    return f"{code}_图案{Path(path or '').suffix or '.png'}"


def _pattern_targets(ctx: Ctx, items: list[dict[str, Any]]) -> dict[str, str]:
    """这条流水线上的款（有 asset_id）现在该签的文件：{货号: 存储路径}（scenes.pattern_path 的口径：mooya 改过字的那张，
    否则是这张裂变图）。"""
    from . import scenes  # 套图依赖表格模块，用时再导入

    asset_ids = sorted({i["asset_id"] for i in items if i.get("asset_id")})
    fixed = scenes.pattern_paths(ctx, asset_ids)
    paths: dict[str, str] = {}
    for start in range(0, len(asset_ids), _PAGE):
        chunk = asset_ids[start : start + _PAGE]
        marks = ",".join("?" for _ in chunk)
        paths.update(
            {r["asset_id"]: r["path"] for r in ctx.db.q(f"SELECT asset_id, path FROM assets WHERE asset_id IN ({marks})", tuple(chunk))}
        )
    out = {}
    for item in items:
        target = fixed.get(item.get("asset_id") or "") or paths.get(item.get("asset_id") or "")
        if target:
            out[item["code"]] = target
    return out


def _unsupported_clients(ctx: Ctx, now: dt.datetime) -> set[str]:
    """最近问过、mooya 还没有图案接口的客户端（隔 PATTERN_RETRY_MINUTES 再问）。"""
    marks = loads(ctx.db.get_meta(PATTERN_UNSUPPORTED_META_KEY), None) or {}
    return {
        client
        for client, at in marks.items()
        if (seen := parse_iso(at)) and now - seen < dt.timedelta(minutes=PATTERN_RETRY_MINUTES)
    }


def _waited(link: dict[str, Any], now: dt.datetime, minutes: float) -> bool:
    checked = parse_iso(link.get("checked_at"))
    return checked is None or now - checked >= dt.timedelta(minutes=minutes)


def _sign_targets(ctx: Ctx, items: list[dict[str, Any]]) -> tuple[dict[str, str], dict[str, str]]:
    """「下载图案」该签的文件（2026-11-11 起 JPG 做好了就签 JPG，见 pattern_jpg）：
    (这条流水线上的款 {货号: JPG 或原文件}, 精作款 {货号: 做好的 JPG})。"""
    from . import pattern_jpg  # JPG 依赖本模块，用时再导入

    targets = _pattern_targets(ctx, items)
    mooya_codes = [i["code"] for i in items if not i.get("asset_id")]
    jpgs = pattern_jpg.jpg_paths(ctx, [*targets.values(), *(pattern_jpg.mooya_source(c) for c in mooya_codes)])
    signs = {code: jpgs.get(target) or target for code, target in targets.items()}
    mooya_jpgs = {c: jpgs[pattern_jpg.mooya_source(c)] for c in mooya_codes if pattern_jpg.mooya_source(c) in jpgs}
    return signs, mooya_jpgs


def _pattern_due(
    item: dict[str, Any],
    target: str | None,
    now: dt.datetime,
    refresh: dt.datetime,
    unsupported: set[str],
    jpg: str | None = None,
) -> bool:
    """这一行的「下载图案」要不要补 / 续签 / 重签：本机签的还看签的文件换没换（含换成 JPG）；精作款 JPG 做好了按本机签的算，
    没做好的问 mooya：没有图案隔一周再问、出错隔一小时。"""
    link = item.get("pattern")
    if item.get("asset_id") or jpg:
        target = target if item.get("asset_id") else jpg
        if not target:
            return False
        if link is None:
            return True
        if link["state"] == "ok":
            expires = parse_iso(link.get("expires_at"))
            return link.get("path") != target or expires is None or expires < refresh
        return _waited(link, now, PATTERN_RETRY_MINUTES)
    if not item.get("mooya_id") or not item.get("client") or item["client"] in unsupported:
        return False
    if link is None:
        return True
    if link["state"] == "ok":
        expires = parse_iso(link.get("expires_at"))
        return expires is None or expires < refresh
    if link["state"] == "none" or int(link.get("attempts") or 0) >= feishu_table.MAX_ATTEMPTS:
        return _waited(link, now, PATTERN_NONE_DAYS * 24 * 60)
    return _waited(link, now, PATTERN_RETRY_MINUTES)


def _patterns_due(ctx: Ctx, items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """要补 / 续签 / 重签「下载图案」的行（只看库，不调网络）。"""
    items = rows(ctx) if items is None else items
    now = utcnow()
    refresh = now + dt.timedelta(days=int(ctx.setting("table.link_refresh_days", 15)))
    unsupported = _unsupported_clients(ctx, now)
    signs, mooya_jpgs = _sign_targets(ctx, items)
    return [
        i
        for i in items
        if _pattern_due(i, signs.get(i["code"]), now, refresh, unsupported, jpg=mooya_jpgs.get(i["code"]))
    ]


def _save_link(ctx: Ctx, code: str, *, source: str, state: str, path: str | None = None,
               url: str | None = None, expires_at: str | None = None, error: str | None = None) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO pattern_links(kind, key, source, path, url, expires_at, state, attempts, last_error, checked_at,"
            " updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(kind, key) DO UPDATE SET source = excluded.source, path = COALESCE(excluded.path, pattern_links.path),"
            " url = COALESCE(excluded.url, pattern_links.url),"
            " expires_at = COALESCE(excluded.expires_at, pattern_links.expires_at), state = excluded.state,"
            " attempts = CASE WHEN excluded.state = 'error' THEN pattern_links.attempts + 1 ELSE 0 END,"
            " last_error = excluded.last_error, checked_at = excluded.checked_at, updated_at = excluded.updated_at",
            (PATTERN_KIND, code, source, path, url, expires_at, state, 1 if state == "error" else 0, error, now, now),
        )


def refresh_patterns(
    ctx: Ctx, *, items: list[dict[str, Any]] | None = None, limit: int | None = None
) -> dict[str, int]:
    """补 / 续签 / 重签「下载图案」的链接，记进 pattern_links（program_cells 带上它，哈希变了的行这次同步就写）。这条流水线
    上的款本机签 OSS 链接（不调网络，全做）；精作款问 mooya（`/temu/listed/<id>/pattern`，一次最多 limit 条）：没有图案
    记 none、隔一周再问，mooya 还没上这个接口的客户端这一轮不再问。返回各做了几条。"""
    items = rows(ctx) if items is None else items
    now = utcnow()
    refresh = now + dt.timedelta(days=int(ctx.setting("table.link_refresh_days", 15)))
    unsupported = _unsupported_clients(ctx, now)
    signs, mooya_jpgs = _sign_targets(ctx, items)
    budget = PATTERN_MOOYA_BATCH if limit is None else int(limit)
    out = {"local": 0, "waiting": 0, "mooya": 0, "jpg": 0, "none": 0, "errors": 0, "unsupported": 0}
    pool: mooya.Pool | None = None
    try:
        for item in items:
            code = item["code"]
            target = signs.get(code)
            jpg = mooya_jpgs.get(code)
            if not _pattern_due(item, target, now, refresh, unsupported, jpg=jpg):
                continue
            if item.get("asset_id") or jpg:
                # 这条流水线上的款、精作款做好了 JPG 的：本机签（JPG 做好了签 JPG）
                target = target if item.get("asset_id") else jpg
                source = "local" if item.get("asset_id") else "jpg"
                signed = feishu_table.sign_link(ctx, target, pattern_filename(code, target))
                if signed is None:
                    # 改好的那张还没传上 OSS（或本机存储）：隔一阵再看
                    _save_link(ctx, code, source=source, state="waiting", path=target)
                    out["waiting"] += 1
                    continue
                url, expires = signed
                _save_link(ctx, code, source=source, state="ok", path=target, url=url, expires_at=iso(expires))
                out["local" if item.get("asset_id") else "jpg"] += 1
                continue
            if item["client"] in unsupported:
                continue
            if budget <= 0:
                continue
            budget -= 1
            pool = pool or mooya.Pool(ctx)
            try:
                found = pool.get(item["client"]).temu_listed_pattern(int(item["mooya_id"]))
            except mooya.MooyaError as exc:
                if mooya.no_pattern(exc):
                    _save_link(ctx, code, source="mooya", state="none", error=str(exc)[:300])
                    out["none"] += 1
                elif mooya.unsupported(exc):
                    unsupported.add(item["client"])
                    marks = loads(ctx.db.get_meta(PATTERN_UNSUPPORTED_META_KEY), None) or {}
                    marks[item["client"]] = now_iso()
                    with ctx.db.tx() as conn:
                        ctx.db.set_meta(conn, PATTERN_UNSUPPORTED_META_KEY, dumps(marks))
                    out["unsupported"] += 1
                else:
                    _save_link(ctx, code, source="mooya", state="error", error=str(exc)[:300])
                    out["errors"] += 1
                continue
            if not found.get("url"):
                _save_link(ctx, code, source="mooya", state="none", error="mooya 没给链接")
                out["none"] += 1
                continue
            _save_link(
                ctx,
                code,
                source="mooya",
                state="ok",
                path=found.get("filename") or None,
                url=found["url"],
                expires_at=found.get("expiresAt"),
            )
            out["mooya"] += 1
    finally:
        if pool is not None:
            pool.close()
    return {k: v for k, v in out.items() if v}


def _mooya_pattern_link(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any] | None:
    """精作款原图案的链接：pattern_links 里还是 mooya 签的就用它；已经换成我们自己签的 JPG（2026-11-11 起）时问 mooya 要一份新的。"""
    link = item.get("pattern") or {}
    if link.get("state") == "ok" and link.get("source") == "mooya" and link.get("url"):
        return {"url": link["url"], "filename": link.get("path")}
    if link.get("source") != "jpg" or not item.get("mooya_id") or not item.get("client"):
        return None
    with mooya.Pool(ctx) as pool:
        found = pool.get(item["client"]).temu_listed_pattern(int(item["mooya_id"]))
    return {"url": found["url"], "filename": found.get("filename")} if found.get("url") else None


def pattern_file(ctx: Ctx, item: dict[str, Any], *, original: bool = False) -> dict[str, Any] | None:
    """这一款「下载图案」的原文件（规格图从它出；推送用的 JPG 见 pattern_jpg.file_for_row）：{data, filename, bytes, origin}；
    超过 PATTERN_FILE_MAX 时 data 为 None。这条流水线上的款按 pattern_path 读存储（本机没有时从 OSS 拉回），精作款按 mooya
    签的链接下载（original 时链接已换成 JPG 的也回去问 mooya 要原文件）。没有图案（对不上图案管线任务的老款、还没签到链接）
    返回 None；读不到、下不来抛 _FAILURES 里的错，调用方下次再试。"""
    from . import pattern_jpg  # JPG 依赖本模块，用时再导入

    code = item["code"]
    if item.get("asset_id"):
        target = _pattern_targets(ctx, [item]).get(code)
        if not target:
            return None
        data = pattern_jpg.read_stored(ctx, target)
        size = len(data)
        return {
            "data": data if size <= PATTERN_FILE_MAX else None,
            "filename": pattern_filename(code, target),
            "bytes": size,
            "origin": None,
        }
    link = _mooya_pattern_link(ctx, item) if original else None
    if link is None:
        current = item.get("pattern") or {}
        if current.get("state") != "ok" or not current.get("url"):
            return None
        link = {"url": current["url"], "filename": current.get("path")}
    data = pattern_jpg.download(link["url"], PATTERN_FILE_MAX)
    filename = pattern_filename(code, link.get("filename"))
    origin = pattern_jpg.origin_of(link["url"])
    if data is None:
        return {"data": None, "filename": filename, "bytes": PATTERN_FILE_MAX + 1, "origin": origin}
    return {"data": data, "filename": filename, "bytes": len(data), "origin": origin}


def table_link(
    ctx: Ctx, item: dict[str, Any], *, share: bool = True
) -> tuple[str, str] | None:
    """这一款所在的那张表（「已上架的款」或精作款那一天的表）：(表名, 链接)。这一行已经写进飞书时给记录分享链接
    （点开就是这一行），拿不到时给整张表「全部」视图的链接；那张表还没建时返回 None。share 为假时不问飞书要记录链接、
    只给整张表的（一张卡里列几十款时用，每款问一次太慢）。"""
    bid = place(ctx, item, freeze=False)
    found = next(((info, meta) for b, info, meta in _places(ctx) if b == bid), None)
    if found is None:
        return None
    info, meta = found
    url = views.link(info.get("url"), table_id=meta["table_id"], view_id=(meta.get("views") or {}).get("all"))
    record_id = item.get("record_id")
    if share and record_id and info.get("app_token"):
        try:
            with feishu.Client(ctx) as api:
                data = api.call(
                    "POST",
                    f"/bitable/v1/apps/{info['app_token']}/tables/{meta['table_id']}/records/batch_get",
                    json={"record_ids": [record_id], "with_shared_url": True},
                )
        except _FAILURES:
            data = {}
        shared = next((r.get("shared_url") for r in data.get("records") or [] if r.get("record_id") == record_id), None)
        url = shared or url
    return (_label(bid), url) if url else None


def program_cells(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any]:
    """一条已上架的款在飞书里的程序列（不含主图附件：附件只在建行时传一次）。开着 Temu 接口时连 Temu 状态等三列。"""
    from . import title_sync  # 标题同步依赖本模块，用时再导入

    snap = item["snapshot"]
    pkg = snap.get("package") or {}
    prices = "；".join(
        f"{p['sku']} {p['price']}{(' ' + p['currency']) if p.get('currency') else ''}".strip()
        for p in snap.get("prices") or []
    )
    cells: dict[str, Any] = {
        F_CODE: item["code"],
        F_STORE: snap.get("store"),
        F_TITLE: item.get("title"),
        F_DATE: _day_ms(ctx, item["listed_at"]),
        F_ASSET: snap.get("label"),
        F_TASK: snap.get("task"),
        F_MAIN: snap.get("main_kind"),
        F_ORDER: snap.get("image_order"),
        F_PRICES: prices or None,
        F_DETAIL: item.get("detail_id"),
    }
    if pkg.get("url"):
        cells[F_PACKAGE] = {"link": pkg["url"], "text": f"{item['code']}_上架图包.zip"}
    meta = _item_meta(ctx, item)
    version = int(meta.get("fields_version") or 1)
    if meta.get("kind_field"):
        kind = category_of(ctx, item)
        cells[F_KIND] = stores.CATEGORY_LABELS[kind] if kind else None
    if version >= TITLE_SYNC_VERSION:
        if source_mooya(ctx):
            cells[F_TITLE_SYNC] = ((item.get("ledger") or {}).get("titleSync") or {}).get("text")
        else:
            cells[F_TITLE_SYNC] = title_sync.cell_text(ctx, item["asset_id"])
    if version >= MONITOR_VERSION:
        cells.update(monitor_cells(ctx, item))
    link = item.get("pattern") or {}
    if version >= PATTERN_VERSION and link.get("state") == "ok" and link.get("url"):
        cells[F_PATTERN] = {"link": link["url"], "text": pattern_filename(item["code"], link.get("path"))}
    if version >= SIZES_VERSION and _has_sizes(item):
        cells[F_SIZES] = {"link": item["sizes"]["url"], "text": f"{item['code']}_规格图案.zip"}
    if _api_owned_row(ctx, item):
        cells[F_STATUS] = item.get("temu_status")
        cells[F_PRODUCT] = item.get("temu_product_id")
        if item.get("product_url"):
            cells[F_URL] = {"link": item["product_url"], "text": item["product_url"]}
    return {k: v for k, v in cells.items() if v not in (None, "")}


def _item_meta(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any]:
    """这一条所在那张表的记录（_meta；还没定下放哪张表时是它会进的那张）。"""
    return _meta(ctx, place(ctx, item, freeze=False)) or {}


def _table_version(ctx: Ctx, item: dict[str, Any]) -> int:
    """这一条的表的列版本（新建的表建表时就是最新，旧表在同步时补列、补完记版本）。"""
    return int(_item_meta(ctx, item).get("fields_version") or 1)


def _stamp_ms(ts: Any) -> int | None:
    at = parse_iso(ts)
    return int(at.timestamp() * 1000) if at else None


def _category_text(path: Any) -> str | None:
    """类目只写最后两级（毯子、盖毯>小盖毯、午休毯），全路径在 mooya 库里。"""
    parts = [p.strip() for p in str(path or "").split(">") if p.strip()]
    return ">".join(parts[-2:]) or None


def _reasons_text(reasons: Any) -> str | None:
    """售后原因前三：投递失败 2、描述不准确 1。"""
    if not isinstance(reasons, dict) or not reasons:
        return None
    top = sorted(reasons.items(), key=lambda kv: (-int(kv[1] or 0), str(kv[0])))[:REASONS_SHOWN]
    return "、".join(f"{name} {count}" for name, count in top)


def monitor_cells(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any]:
    """上架后监控的格子（mooya 底账 monitor 块）：发布记录那几列总写；订单那几列只在这家店订单同步上了才写
    （那时「累计销量」「近 7 天销量」「累计销售额」「数据更新日期」也改由程序写）。"""
    monitor = monitor_of(item)
    if not monitor:
        return {}
    failures = int(monitor.get("publishFailures") or 0)
    cells: dict[str, Any] = {
        F_PUBLISHED_AT: _stamp_ms(monitor.get("publishedAt")),
        F_CATEGORY: _category_text(monitor.get("category")),
        F_PUBLISH_FAIL: (
            f"{failures} 次：{monitor.get('lastPublishError') or '没写原因'}"[:200] if failures else None
        ),
    }
    if monitor.get("sellerUrl"):
        cells[F_SELLER] = {"link": monitor["sellerUrl"], "text": f"卖家中心 {monitor.get('platformItemId') or ''}".strip()}
    if monitor.get("platformItemId"):
        cells[F_PRODUCT] = monitor["platformItemId"]
    if monitor.get("ordersSynced"):
        cells.update({
            F_FIRST_ORDER: _stamp_ms(monitor.get("firstOrderAt")),
            F_SALE_DAYS: monitor.get("firstSaleDays"),
            F_LAST_ORDER: _stamp_ms(monitor.get("lastOrderAt")),
            F_ORDERS: monitor.get("ordersTotal"),
            F_SALES_30D: monitor.get("units30d"),
            F_AFTER_SALES: monitor.get("afterSalesUnits"),
            F_CANCELS: monitor.get("cancelUnits"),
            F_AFTER_REASONS: _reasons_text(monitor.get("reasons")),
            F_SALES: monitor.get("unitsTotal"),
            F_SALES_7D: monitor.get("units7d"),
            F_REVENUE: monitor.get("revenue"),
            F_DATA_ON: _day_ms(ctx, monitor.get("at")),
        })
    return cells


def _hash(cells: dict[str, Any]) -> str:
    return sha256_text(dumps(cells))[:16]


def _human_cells(item: dict[str, Any], columns: dict[str, tuple[str, str]] | None = None) -> dict[str, Any]:
    """重建被删掉的行时把人填过的值一起写回去。"""
    out: dict[str, Any] = {}
    for name, (column, kind) in (columns or HUMAN_COLUMNS).items():
        value = item.get(column)
        if value in (None, ""):
            continue
        if kind == "link":
            out[name] = {"link": value, "text": value}
        elif kind == "date":
            try:
                local = dt.datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            except ValueError:
                continue
            out[name] = int(local.timestamp() * 1000)
        else:
            out[name] = value
    return out


# ---------------------------------------------------------------- 飞书表


def _ensure_table(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], bid: str | None = None
) -> dict[str, Any]:
    """「已上架的款」数据表，还没有就建（同一个多维表格里），建好视图：全部 / 每家店 / 看图。
    周表格的从那本的「已上架的款模板」复制（复制件落在「模板」文件夹里，挪回根目录）。
    精作款那一天的表由 crafted.ready_day 建（sync_table 先建好再进来）。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    meta = _meta(ctx, bid)
    if meta.get("table_id"):
        if meta.get("unmoved"):
            feishu_table.move_table(api, info, meta["table_id"], None)
            meta.pop("unmoved")
            _save_meta(ctx, meta, bid)
        return meta
    if crafted.is_key(bid):
        raise KeyError(f"精作款 {crafted.day_of(str(bid))} 那天的表还没建好")
    if bid:
        return _copy_table(ctx, api, info, bid)
    path = f"/bitable/v1/apps/{info['app_token']}/tables"
    body = {"table": {"name": TABLE_NAME, "default_view_name": "全部", "fields": field_specs(ctx)}}
    try:
        table_id = api.call("POST", path, json=body)["table_id"]
    except feishu.FeishuError:
        # 多半是同名的表已经有了（库重建过）：换个名字另建一张
        body["table"]["name"] = f"{TABLE_NAME} {utcnow():%m%d%H%M}"
        table_id = api.call("POST", path, json=body)["table_id"]
    meta = {
        "table_id": table_id,
        "name": body["table"]["name"],
        "created_at": now_iso(),
        "fields_version": FIELDS_VERSION,
        # 开着地毯时建表就带「品类」（field_specs）
        "kind_field": rug.enabled(ctx),
    }
    _save_meta(ctx, meta)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "listed_table_created", {"table_id": table_id})
    return meta


def _ensure_fields(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], meta: dict[str, Any], bid: str | None = None
) -> dict[str, Any]:
    """之前建的表（或从模板复制的）补上新版本加的列（「标题同步」、上架后监控那几列），从版本 3 之前升上来的
    顺带把 RETOLD_V3 那几列的说明改成现在的（「Temu 商品 ID」、销量几列改由程序写的说法）；补过记 fields_version。"""
    version = int(meta.get("fields_version") or 1)
    if version >= FIELDS_VERSION:
        return meta
    path = f"/bitable/v1/apps/{info['app_token']}/tables/{meta['table_id']}/fields"
    fields = {f.get("field_name"): f for f in views.list_fields(api, info, meta["table_id"])}
    added = []
    retold = []
    for spec in field_specs(ctx):
        name = spec["field_name"]
        field = fields.get(name)
        if field is None:
            api.call("POST", path, json=spec)
            added.append(name)
        elif version < MONITOR_VERSION and name in RETOLD_V3:
            current = field.get("description")
            if (current.get("text") if isinstance(current, dict) else current) == spec["description"]["text"]:
                continue
            body: dict[str, Any] = {"field_name": name, "type": field["type"], "description": spec["description"]}
            if field.get("property"):
                body["property"] = copy.deepcopy(field["property"])
            api.call("PUT", f"{path}/{field['field_id']}", json=body)
            retold.append(name)
    meta["fields_version"] = FIELDS_VERSION
    _save_meta(ctx, meta, bid)
    if added or retold:
        with ctx.db.tx() as conn:
            log_event(
                conn, "table", "listed_table_fields_added",
                {"table_id": meta["table_id"], "added": added, "retold": retold},
            )
    return meta


def _kind_due(ctx: Ctx, meta: dict[str, Any], bid: str | None) -> bool:
    """开着地毯、这张「已上架的款」（精作款的表不算）还没记下「品类」列（失败满上限的不再试）。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    return (
        rug.enabled(ctx)
        and bool(meta.get("table_id"))
        and not meta.get("kind_field")
        and not crafted.is_key(bid)
        and int(meta.get("kind_attempts") or 0) < feishu_table.MAX_ATTEMPTS
    )


def _ensure_kind(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    meta: dict[str, Any],
    bid: str | None,
    errors: list[dict[str, str]],
) -> dict[str, Any]:
    """开着地毯时给这张「已上架的款」补「品类」列（从模板复制来、已经有的只记下），记 kind_field：之后这张表的行程序列带上
    品类，哈希变了的成批重写。不升 FIELDS_VERSION（关着地毯的表不加这一列）。失败记次数（kind_attempts），满上限不再试。"""
    if not _kind_due(ctx, meta, bid):
        return meta
    try:
        names = {f.get("field_name") for f in views.list_fields(api, info, meta["table_id"])}
        added = F_KIND not in names
        if added:
            api.call(
                "POST",
                f"/bitable/v1/apps/{info['app_token']}/tables/{meta['table_id']}/fields",
                json=kind_spec(),
            )
    except _FAILURES as exc:
        meta["kind_attempts"] = int(meta.get("kind_attempts") or 0) + 1
        meta["kind_error"] = f"{type(exc).__name__}: {exc}"[:300]
        _save_meta(ctx, meta, bid)
        errors.append({"table": _label(bid), "error": meta["kind_error"]})
        return meta
    meta["kind_field"] = True
    meta.pop("kind_error", None)
    meta.pop("kind_attempts", None)
    _save_meta(ctx, meta, bid)
    if added:
        with ctx.db.tx() as conn:
            log_event(
                conn, "table", "listed_table_fields_added", {"table_id": meta["table_id"], "added": [F_KIND]}
            )
    return meta


def _copy_table(ctx: Ctx, api: feishu.Client, info: dict[str, Any], bid: str) -> dict[str, Any]:
    from . import books  # 每周选款表依赖表格模块，放到用时再导入

    tpl = ((books.book(ctx, bid) or {}).get("templates") or {}).get("listed") or {}
    if not tpl.get("table_id"):
        raise KeyError(f"周表格 {bid} 里还没认到「{books.LISTED_TEMPLATE}」")
    table_id, name = books._copy_table(api, info["app_token"], tpl["table_id"], TABLE_NAME)
    books.register(ctx, table_id, info["app_token"], "listed")
    books.grant_editor_edit(ctx, api, info["app_token"], name)
    # 复制件的视图 id 和模板里的一样（全部 / 看图；每家店的视图后面补）
    meta = {
        "table_id": table_id,
        "name": name,
        "created_at": now_iso(),
        "views": dict(tpl.get("views") or {}),
        "unmoved": True,
    }
    _save_meta(ctx, meta, bid)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "listed_table_created", {"table_id": table_id, "book_id": bid})
    feishu_table.move_table(api, info, table_id, None)
    meta.pop("unmoved")
    _save_meta(ctx, meta, bid)
    return meta


def _ensure_views(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    meta: dict[str, Any],
    bid: str | None = None,
) -> dict[str, Any]:
    """每家店一个表格视图（按店铺筛）、画册「看图」（封面主图）；新加的店补一个视图。表格视图把货号、主图、下载图案摆在
    最前（_arrange）。"""
    table_id = meta["table_id"]
    want = _columns_for(ctx, bid)
    have = meta.get("views") or {}
    if have.get("all") and all(c in (have.get("stores") or {}) for c in want) and have.get("gallery"):
        return _arrange(ctx, api, info, meta, bid)
    fields = views.list_fields(api, info, table_id)
    existing = views.list_views(api, info, table_id)
    # 记下的视图 id 以表里现在有的为准（整本复制过来的表，模板里记的 id 可能对不上）
    present = {v["view_id"] for v in existing}
    first = next(v for v in existing if v.get("view_type") == "grid")["view_id"]
    store_field = next(f for f in fields if f.get("field_name") == F_STORE)
    by_store = {c: v for c, v in (have.get("stores") or {}).items() if v in present}
    for column in want:
        if column in by_store:
            continue
        view_id = next(
            (v["view_id"] for v in existing if v.get("view_type") == "grid" and v.get("view_name") == column),
            None,
        ) or views._create(api, info, table_id, column, "grid")
        views._patch(api, info, table_id, view_id, filter_info=views.is_option(store_field, column))
        by_store[column] = view_id
    gallery = (have.get("gallery") if have.get("gallery") in present else None) or next(
        (v["view_id"] for v in existing if v.get("view_type") == "gallery"), None
    ) or views._create(api, info, table_id, views.GALLERY_VIEW, "gallery")
    cover = next((f["field_id"] for f in fields if f.get("field_name") == F_THUMB), None)
    if cover:
        views.set_cover(api, info, table_id, gallery, cover)
    meta["views"] = {"all": first, "stores": by_store, "gallery": gallery}
    _save_meta(ctx, meta, bid)
    return _arrange(ctx, api, info, meta, bid)


def _arrange(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], meta: dict[str, Any], bid: str | None = None
) -> dict[str, Any]:
    """表格视图（全部、每家店）把货号、主图、下载图案、规格图案摆在最前，其余照原来的先后（人加的列跟着它左边那一列）；
    表要先有这几列（列版本 ≥ SIZES_VERSION）。摆一次，记 meta 的 layout。"""
    ids = meta.get("views") or {}
    if (
        int(meta.get("layout") or 0) >= LAYOUT_VERSION
        or int(meta.get("fields_version") or 1) < SIZES_VERSION
        or not ids.get("all")
    ):
        return meta
    grids = (ids["all"], *(ids.get("stores") or {}).values())
    known = frozenset(spec["field_name"] for spec in field_specs(ctx))
    views.apply_layout(api, info, meta["table_id"], views.Layout(front=FRONT, known=known), grids=grids)
    meta["layout"] = LAYOUT_VERSION
    _save_meta(ctx, meta, bid)
    with ctx.db.tx() as conn:
        log_event(conn, "table", "listed_table_arranged", {"table_id": meta["table_id"], "views": len(grids)})
    return meta


def _sync_options(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    meta: dict[str, Any],
    bid: str | None = None,
) -> None:
    """店铺列补上新加的店铺（全量覆盖：原有选项带 id 回写）；读 mooya 底账时连 mooya 那边的店（1店 / 2店）。"""
    columns = _columns_for(ctx, bid)
    if meta.get("store_options") == columns:
        return
    table_id = meta["table_id"]
    field = next(f for f in views.list_fields(api, info, table_id) if f.get("field_name") == F_STORE)
    current = list((field.get("property") or {}).get("options") or [])
    have = {o.get("name") for o in current}
    missing = [c for c in columns if c not in have]
    if missing:
        api.call(
            "PUT",
            f"/bitable/v1/apps/{info['app_token']}/tables/{table_id}/fields/{field['field_id']}",
            json={
                "field_name": F_STORE,
                "type": field["type"],
                "property": {
                    **(field.get("property") or {}),
                    "options": [{k: o[k] for k in ("id", "name", "color") if k in o} for o in current]
                    + [{"name": c} for c in missing],
                },
                "description": _help(PROGRAM_HELP),
            },
        )
    meta["store_options"] = columns
    _save_meta(ctx, meta, bid)


def _pending(ctx: Ctx) -> list[dict[str, Any]]:
    """要写飞书的：还没有行（或行被删了）、程序列变了、上架图包链接快到期。
    读 mooya 底账时上架图包由 mooya 打包续签（链接换了程序列就变了），人工款没有图包也不算要写。
    精作款模板还没锁上时，要进精作款的行先不写（哪里都不写）。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    mooya_mode = source_mooya(ctx)
    hold_crafted = crafted.enabled(ctx) and not crafted.ready(ctx)
    refresh = utcnow() + dt.timedelta(days=int(ctx.setting("table.link_refresh_days", 15)))
    out = []
    for item in rows(ctx):
        if int(item["attempts"] or 0) >= feishu_table.MAX_ATTEMPTS:
            continue
        if hold_crafted and crafted.is_crafted(ctx, item) and crafted.place(ctx, item, freeze=False):
            continue
        # 老表（列版本低于现在）缺的列里这一行有内容（监控数据、签好的图案链接、做好的规格图案）也要写：老表的程序格子
        # 不含这些列、哈希不变，不这样永远补不上新列
        behind = (monitor_of(item) or _has_pattern(item) or _has_sizes(item)) and _behind(ctx, item)
        if mooya_mode:
            if (
                not item["record_id"]
                or item["written_hash"] != _hash(program_cells(ctx, item))
                or behind
            ):
                out.append(item)
            continue
        pkg = item["snapshot"].get("package") or {}
        expires = parse_iso(pkg.get("expires_at"))
        if (
            not item["record_id"]
            or item["written_hash"] != _hash(program_cells(ctx, item))
            or behind
            or not pkg.get("url")
            or (expires and expires < refresh)
        ):
            out.append(item)
    return out


def _has_pattern(item: dict[str, Any]) -> bool:
    link = item.get("pattern") or {}
    return link.get("state") == "ok" and bool(link.get("url"))


def _has_sizes(item: dict[str, Any]) -> bool:
    pack = item.get("sizes") or {}
    return pack.get("state") == "ok" and bool(pack.get("url"))


def _behind(ctx: Ctx, item: dict[str, Any]) -> bool:
    """这一行所在的老表缺的列里，这一行有要写的内容（只缺「规格图案」的老表，没做规格图的行不用整行重写）。"""
    version = _table_version(ctx, item)
    return version < FIELDS_VERSION and (
        (version < MONITOR_VERSION and bool(monitor_of(item)))
        or (version < PATTERN_VERSION and _has_pattern(item))
        or (version < SIZES_VERSION and _has_sizes(item))
    )


def has_work(ctx: Ctx) -> bool:
    from . import crafted, custom_follow, size_packs  # 精作款、定制款跟进、规格图案依赖本模块，用时再导入

    if not enabled(ctx) or not feishu_table.base(ctx):
        return False
    return (
        bool(_pending(ctx))
        or custom_follow.progress_due(ctx)
        or crafted.has_work(ctx)
        or bool(_patterns_due(ctx))
        or size_packs.links_due(ctx)
        or (rug.enabled(ctx) and any(_kind_due(ctx, meta, bid) for bid, _info, meta in _places(ctx)))
    )


def sync_table(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    errors: list[dict[str, str]],
    *,
    batch: int | None = None,
) -> dict[str, Any]:
    """表格同步时把已上架的款写进飞书（调用方持有选款表的同步租约）：建表、补视图和店铺选项、建行（带主图）、改程序列。
    info 是旧表格的；归到周表格的写进那本周表格的「已上架的款」（那本还没有就先建），精作款写进那一天的表（那天还没有就先建）。
    batch 是这一次最多写几行（缺省 temu.listed.sync_batch）。"""
    from . import books, crafted, size_packs  # 每周选款表、精作款、规格图案依赖表格模块，放到用时再导入

    if not enabled(ctx) or not info:
        return {}
    prepared = crafted.prepare(ctx, api, errors)
    # 开着地毯时已经建好的表先补「品类」列：补上后各行程序列带上品类，下面按哈希一起重写
    if rug.enabled(ctx):
        for bid, where, meta in _places(ctx):
            _ensure_kind(ctx, api, where, meta, bid, errors)
    # 「下载图案」「规格图案」的链接先补 / 续签好，下面按程序列的哈希一起写
    patterns = refresh_patterns(ctx)
    size_links = size_packs.refresh_links(ctx)
    from . import custom_follow  # 定制款的跟进依赖本模块，用时再导入

    pending = _pending(ctx)
    if not pending:
        done = {"crafted": prepared} if prepared else {}
        progress = custom_follow.sync_progress(ctx, api, errors)
        if progress:
            done["custom_progress"] = progress
        if size_links:
            done["size_links"] = size_links
        return {**done, "patterns": patterns} if patterns else done
    if source_mooya(ctx):
        # 第一次补 1店 / 2店上千款：每次同步只建一批新行（按上架时间），剩下的下次接着建；已有行的改动成批写
        # （batch_update 一页 _PAGE 行），一次最多 temu.listed.update_batch 行
        size = int(batch if batch is not None else ctx.setting("temu.listed.sync_batch", 80) or 0)
        cap = int(ctx.setting("temu.listed.update_batch", 1000) or 0)
        updates = [i for i in pending if i["record_id"]]
        creates = sorted((i for i in pending if not i["record_id"]), key=lambda i: i["listed_at"] or "")
        pending = (updates[:cap] if cap > 0 else updates) + (creates[:size] if size > 0 else creates)
    groups: dict[str | None, list[dict[str, Any]]] = {}
    for item in pending:
        groups.setdefault(place(ctx, item), []).append(item)
    out: dict[str, Any] = {"created": 0, "updated": 0}
    if prepared:
        out["crafted"] = prepared
    if patterns:
        out["patterns"] = patterns
    if size_links:
        out["size_links"] = size_links
    for bid in sorted(groups, key=lambda b: b or ""):
        where = info
        if crafted.is_key(bid):
            day = crafted.day_of(str(bid))
            try:
                found = crafted.ready_day(ctx, api, day)
            except KeyError as exc:
                reason = str(exc)[:300]
                errors.append({"table": f"精作款（{day}）", "error": reason})
                out["error"] = reason
                continue
            where = {"app_token": found["app_token"], "url": found.get("url")}
        elif bid:
            try:
                found = books.ensure_book(ctx, api, books.week_monday(bid))
            except (*_FAILURES, StageError) as exc:
                reason = f"{type(exc).__name__}: {exc}"[:300]
                errors.append({"table": f"{TABLE_NAME}（{bid}）", "error": reason})
                out["error"] = reason
                continue
            where = {"app_token": found["app_token"], "url": found.get("url")}
        part = _sync_place(ctx, api, where, bid, groups[bid], errors)
        out["created"] += part.get("created", 0)
        out["updated"] += part.get("updated", 0)
        if part.get("error"):
            out["error"] = part["error"]
    # 按定制卖的款：行都写好了，补「定制进度」列、写初始进度
    progress = custom_follow.sync_progress(ctx, api, errors)
    if progress:
        out["custom_progress"] = progress
    return out


def _sync_place(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    bid: str | None,
    pending: list[dict[str, Any]],
    errors: list[dict[str, str]],
) -> dict[str, Any]:
    out = {"created": 0, "updated": 0}
    try:
        meta = _ensure_table(ctx, api, info, bid)
        meta = _ensure_fields(ctx, api, info, meta, bid)
        meta = _ensure_kind(ctx, api, info, meta, bid, errors)
        _sync_options(ctx, api, info, meta, bid)
        _ensure_views(ctx, api, info, meta, bid)
    except _FAILURES as exc:
        reason = f"{type(exc).__name__}: {exc}"[:300]
        errors.append({"table": _label(bid), "error": reason})
        return {"error": reason}
    path = f"/bitable/v1/apps/{info['app_token']}/tables/{meta['table_id']}/records"
    table = _table(ctx)
    mooya_mode = source_mooya(ctx)
    updates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for item in pending:
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
        try:
            if not mooya_mode:
                # 本机底账：上架图包没有或快到期时先打 / 续签（记进快照），再按库里的那一行算程序列
                _package(ctx, item)
                item = rows(ctx, code=item["code"])[0]
            cells = program_cells(ctx, item)
            if item["record_id"]:
                # 已有的行攒起来成批改
                updates.append((item, cells))
                continue
            fields = {**cells, **_human_cells(item, _human_columns_row(ctx, item))}
            data = _main_image(ctx, item)
            if data:
                fields[F_THUMB] = [
                    {"file_token": feishu_table.upload_image(api, info["app_token"], f"{item['code']}.jpg", data)}
                ]
            record_id = api.call("POST", path, params={"user_id_type": "open_id"}, json={"fields": fields})[
                "record"
            ]["record_id"]
            out["created"] += 1
        except _FAILURES as exc:
            _note_row_failure(ctx, table, item, exc, errors)
            continue
        _row_written(ctx, table, item["code"], record_id, cells)
    out["updated"] += _write_updates(ctx, api, path, table, updates, errors)
    return out


def _note_row_failure(
    ctx: Ctx, table: str, item: dict[str, Any], exc: BaseException, errors: list[dict[str, str]]
) -> None:
    reason = f"{type(exc).__name__}: {exc}"[:300]
    errors.append({"code": item["code"], "error": reason})
    with ctx.db.tx() as conn:
        conn.execute(
            f"UPDATE {table} SET attempts = attempts + 1, last_error = ?, updated_at = ? WHERE code = ?",
            (reason, now_iso(), item["code"]),
        )


def _row_written(ctx: Ctx, table: str, code: str, record_id: str, cells: dict[str, Any]) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            f"UPDATE {table} SET record_id = ?, written_hash = ?, attempts = 0, last_error = NULL,"
            " updated_at = ? WHERE code = ?",
            (record_id, _hash(cells), now_iso(), code),
        )


def _write_updates(
    ctx: Ctx,
    api: feishu.Client,
    path: str,
    table: str,
    updates: list[tuple[dict[str, Any], dict[str, Any]]],
    errors: list[dict[str, str]],
) -> int:
    """已有行的程序列成批改（batch_update 一页 _PAGE 行；单条写一行要 3–4 秒，补一列上千行只能成批）。整页报错（多半是
    哪一行被人删了）再逐行写，写不进的那一行记失败次数。返回改了几行。"""
    params = {"user_id_type": "open_id"}
    done = 0
    for start in range(0, len(updates), _PAGE):
        page = updates[start : start + _PAGE]
        lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS)
        try:
            api.call(
                "POST",
                f"{path}/batch_update",
                params=params,
                json={"records": [{"record_id": item["record_id"], "fields": cells} for item, cells in page]},
            )
            written = page
        except _FAILURES:
            written = []
            for item, cells in page:
                try:
                    api.call("PUT", f"{path}/{item['record_id']}", params=params, json={"fields": cells})
                    written.append((item, cells))
                except _FAILURES as exc:
                    _note_row_failure(ctx, table, item, exc, errors)
        for item, cells in written:
            _row_written(ctx, table, item["code"], item["record_id"], cells)
        done += len(written)
    return done


def _main_image(ctx: Ctx, item: dict[str, Any]) -> bytes | None:
    """建行时传一次的主图缩略图：本机底账用本机的上架图；mooya 底账要么是妙手图链接（人工款），要么走带令牌的图片接口。"""
    if not source_mooya(ctx):
        first = (item["snapshot"].get("images") or [{}])[0]
        return feishu_table.thumb_bytes(ctx, None, first["path"]) if first.get("path") else None
    data = _ledger_main_image(ctx, item)
    return images.thumbnail_jpeg(data) if data is not None else None


def main_image(ctx: Ctx, item: dict[str, Any]) -> bytes | None:
    """商品主图原图（定制订单的效果图拿它当底图）：本机底账读本机的上架图，mooya 底账同 _main_image；图没了返回 None。"""
    if not source_mooya(ctx):
        from . import pattern_jpg  # JPG 依赖本模块，用时再导入

        first = (item["snapshot"].get("images") or [{}])[0]
        return pattern_jpg.read_stored(ctx, first["path"]) if first.get("path") else None
    return _ledger_main_image(ctx, item)


def _ledger_main_image(ctx: Ctx, item: dict[str, Any]) -> bytes | None:
    found = (item.get("ledger") or {}).get("mainImage") or {}
    # 图没了（妙手会清图片空间，人工款的链接大多 404；mooya 也可能找不到）就不带主图建行，网络错照常重试
    if found.get("url"):
        with http.make_client(30) as client:
            resp = client.get(found["url"])
            if resp.status_code in GONE_STATUSES:
                return None
            resp.raise_for_status()
            data = resp.content
    elif found.get("path"):
        try:
            with mooya.Client(ctx, client=item["client"]) as api:
                data = api.temu_listed_image(int(item["mooya_id"]))
        except mooya.MooyaError as exc:
            if exc.status in GONE_STATUSES:
                return None
            raise
    else:
        return None
    return data


def sync_now(ctx: Ctx, *, batch: int | None = None) -> dict[str, Any]:
    """刚记了已上架的款：拿选款表的同步租约当场写（拿不到就交给下一次表格同步）。batch 是这一次最多写几行。"""
    if not enabled(ctx):
        return {}
    info = feishu_table.base(ctx)
    if not info:
        return {}
    if not lease.take(ctx, feishu_table.LEASE_KEY, feishu_table.LEASE_SECONDS):
        feishu_table.kick(ctx)
        return {"deferred": "表格正在同步"}
    errors: list[dict[str, str]] = []
    try:
        with feishu.Client(ctx) as api:
            out = sync_table(ctx, api, info, errors, batch=batch)
    except _FAILURES as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        lease.drop(ctx, feishu_table.LEASE_KEY)
    return {**out, "errors": errors[:5]} if errors else out


# ---------------------------------------------------------------- 回读人填的列


def _number_of(cell: Any) -> float | None:
    if isinstance(cell, bool):
        return None
    if isinstance(cell, (int, float)):
        return float(cell)
    text = listing._text(cell)
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


def _same_cell(cell: Any, want: Any) -> bool:
    """飞书里的格子和程序要写的一样不一样：数字 / 日期按数值比（飞书把 1018.0 回成 1018），其余按文字比。"""
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        number = _number_of(cell)
        return number is not None and abs(number - float(want)) < 1e-6
    return listing._text(cell) == listing._text(want)


def _value(kind: str, cell: Any, ctx: Ctx) -> Any:
    if cell in (None, "", []):
        return None
    if kind == "link":
        if isinstance(cell, dict):
            return (cell.get("link") or cell.get("text") or "").strip() or None
        return listing._text(cell)
    if kind in ("int", "float"):
        try:
            number = float(listing._text(cell) if not isinstance(cell, (int, float)) else cell)
        except (TypeError, ValueError):
            return None
        return int(number) if kind == "int" else round(number, 2)
    if kind == "date":
        return listing._day(ctx, cell)
    return listing._text(cell)


def read_back(ctx: Ctx, api: feishu.Client | None = None) -> dict[str, Any]:
    """回读「已上架的款」：人填列写进库（变了才写）；程序列被改了、行被删了的标记下次同步改回 / 重建。
    旧表格和各本周表格的「已上架的款」、精作款每一天的表各读各的，每张只认归到它的那些条。"""
    places = _places(ctx)
    if not places:
        return {"skipped": "还没有「已上架的款」表"}
    if api is None:
        with feishu.Client(ctx) as client:
            return read_back(ctx, client)
    out: dict[str, Any] = {
        "read": 0, "changed": [], "restore": [], "rewrite": [], "unknown_rows": 0, "edits": 0, "titles": []
    }
    items = rows(ctx)
    # 每条归到哪一张只算一次（精作款几十张表，按表逐条算太慢）
    by_place: dict[str | None, list[dict[str, Any]]] = {}
    for item in items:
        by_place.setdefault(place(ctx, item, freeze=False), []).append(item)
    for bid, info, meta in places:
        part = _read_place(ctx, api, info, meta, by_place.get(bid) or [])
        for key in ("read", "unknown_rows", "edits", "changed", "restore", "rewrite", "titles"):
            out[key] += part[key]
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, READ_META_KEY, now_iso())
    if out["titles"]:
        from . import temu  # 上架模块依赖本模块，用时再导入

        # 「选中的款」的上架标题、两张表的「标题同步」马上跟着写
        temu.write_now(ctx, sorted({t["asset_id"] for t in out["titles"]}))
    if out["restore"] or out["rewrite"] or out["titles"]:
        feishu_table.kick(ctx)
    return out


def _read_place(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    meta: dict[str, Any],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    from . import cells as cellmod, custom_follow, title_sync  # 都依赖本模块之外的很多表，用时再导入

    records = cellmod.read_table(api, info, meta["table_id"])
    if meta.get("custom_field"):
        custom_follow.read_progress(ctx, items, records)
    changed: list[str] = []
    restore: list[str] = []
    rewrite: list[str] = []
    by_code = {listing._text(r["fields"].get(F_CODE)): rid for rid, r in records.items()}
    known = set()
    now = now_iso()
    mooya_mode = source_mooya(ctx)
    table = _table(ctx)
    refs: dict[str, dict[str, Any]] = {}
    wants: dict[str, dict[str, Any]] = {}
    metrics: list[dict[str, Any]] = []
    # 读 mooya 底账时人填的值不直接写本机，先攒着、按货号写回 mooya（回来的那一行再镜像）
    human_pushes: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    row_columns: dict[str, dict[str, tuple[str, str]]] = {}
    # 这一行原来人填、现在程序写的列（program_owned）：程序自己写进去的值不算人改
    owned_rows: dict[str, set[str]] = {}
    with ctx.db.tx() as conn:
        for item in items:
            record_id = item["record_id"]
            if record_id not in records:
                # 行被删了（或换了 id：按货号找回来）
                found = by_code.get(item["code"])
                if found:
                    conn.execute(
                        f"UPDATE {table} SET record_id = ?, written_hash = NULL, updated_at = ? WHERE code = ?",
                        (found, now, item["code"]),
                    )
                    record_id = found
                elif record_id:
                    conn.execute(
                        f"UPDATE {table} SET record_id = NULL, written_hash = NULL, updated_at = ? WHERE code = ?",
                        (now, item["code"]),
                    )
                    restore.append(item["code"])
                    continue
                else:
                    continue
            known.add(record_id)
            refs[record_id] = {"asset_id": item["asset_id"], "code": item["code"]}
            cells = records[record_id]["fields"]
            columns = _human_columns_row(ctx, item)
            row_columns[record_id] = columns
            owned_rows[record_id] = set(program_owned(ctx, item))
            checked = (
                *CHECKED_PROGRAM,
                *program_owned(ctx, item),
                *(MONITOR_COLUMNS if _table_version(ctx, item) >= MONITOR_VERSION else ()),
            )
            values = {column: _value(kind, cells.get(name), ctx) for name, (column, kind) in columns.items()}
            diff = {c: v for c, v in values.items() if v != item.get(c)}
            if diff:
                if mooya_mode:
                    human_pushes[item["code"]] = (item, diff)
                else:
                    sets = ", ".join(f"{c} = ?" for c in values)
                    conn.execute(
                        f"UPDATE listed_products SET {sets}, human_read_at = ?, updated_at = ? WHERE code = ?",
                        (*values.values(), now, now, item["code"]),
                    )
                changed.append(item["code"])
            # 每天一条（值变了另记一条）：人填的销量 / 状态的时间序列（读 mooya 底账时由 mooya 记）
            if not mooya_mode:
                metrics.append({**item, **values})
            want = program_cells(ctx, item)
            wants[record_id] = want
            if F_KIND in want:
                # 「品类」只在这张表有这一列、认得出品类时才核对（空着的不核对，免得人填了就每次都重写）
                checked = (*checked, F_KIND)
            if any(not _same_cell(cells.get(name), want.get(name)) for name in checked):
                conn.execute(
                    f"UPDATE {table} SET written_hash = NULL, updated_at = ? WHERE code = ?",
                    (now, item["code"]),
                )
                rewrite.append(item["code"])
        if changed or restore or rewrite:
            log_event(
                conn, "table", "listed_table_read", {"changed": changed[:20], "restore": restore, "rewrite": rewrite}
            )
    for item in metrics:
        record_metrics(ctx, item, source="human")
    # 人改的每一格记日志；「上架标题」是指令列：交给 title_sync（读 mooya 底账时交给 mooya）
    columns = human_columns(ctx) if not mooya_mode else dict(HUMAN_COLUMNS)
    program_names = set(want_names()) - set(columns)

    def program(record_id: str, name: str) -> Any:
        want = wants.get(record_id) or {}
        if name in program_names or name in owned_rows.get(record_id, ()):
            return want.get(name)
        return cellmod.MISSING

    edits = cellmod.observe(
        ctx,
        kind=cellmod.KIND_LISTED,
        table_id=meta["table_id"],
        records=records,
        refs=refs,
        ignore=(F_THUMB, F_PACKAGE, F_PATTERN, F_SIZES, F_TITLE_SYNC, custom_follow.F_PROGRESS),
        program=program,
        revert=set(program_names) - {F_TITLE},
        full=True,
    )
    pushed_errors: list[dict[str, str]] = []
    if mooya_mode and human_pushes:
        by_code_edit: dict[str, dict[str, Any]] = {}
        for edit in edits:
            if edit.get("code") and edit["field"] in columns:
                by_code_edit[edit["code"]] = edit
        pushed_errors = _push_human(ctx, human_pushes, by_code_edit)
    titles = []
    for edit in edits:
        if edit["field"] != F_TITLE:
            continue
        if mooya_mode:
            item = next((i for i in items if i["code"] == edit["code"]), None)
            if item is None:
                continue
            result = _title_to_mooya(ctx, item, str(edit["new"] or ""), by=edit["by"] or "feishu:已上架的款")
        elif not edit["asset_id"]:
            continue
        else:
            result = title_sync.handle_edit(
                ctx, edit["asset_id"], str(edit["new"] or ""), by=edit["by"] or "feishu:已上架的款", via=cellmod.KIND_LISTED
            )
        if result.get("same"):
            continue
        cellmod.set_outcome(
            ctx, edit["log_id"], cellmod.OUTCOME_REJECTED if result.get("rejected") else cellmod.OUTCOME_ACCEPTED, result.get("rejected")
        )
        titles.append({"asset_id": edit["asset_id"], "code": edit["code"], **result})
        if not result.get("rejected") and not mooya_mode:
            _retitle(ctx, edit["asset_id"])
    out = {
        "read": len(records),
        "changed": changed,
        "restore": restore,
        "rewrite": rewrite,
        "unknown_rows": len(set(records) - known),
        "edits": len(edits),
        "titles": titles,
    }
    if pushed_errors:
        out["push_errors"] = pushed_errors
    return out


def _push_human(
    ctx: Ctx,
    pushes: dict[str, tuple[dict[str, Any], dict[str, Any]]],
    edits: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """人在飞书改的人填列写回 mooya（修改人 / 时间取这一行最近一次改动的那一格），回来的那一行镜像进 listed_rows。
    没写成的不动本机镜像：下次回读还是对不上，接着写。"""
    errors = []
    with mooya.Pool(ctx) as pool:
        for code, (item, diff) in pushes.items():
            edit = edits.get(code) or {}
            try:
                result = pool.get(item["client"]).temu_listed_human(
                    code, diff, editor=edit.get("by") or "feishu:已上架的款", edited_at=edit.get("at"),
                    via="feishu", store=item.get("store_key"),
                )
            except mooya.MooyaError as exc:
                errors.append({"code": code, "error": str(exc)[:300]})
                continue
            if result.get("item"):
                _mirror(ctx, item["client"], result["item"])
            with ctx.db.tx() as conn:
                conn.execute("UPDATE listed_rows SET human_read_at = ? WHERE code = ?", (now_iso(), code))
    return errors


def _title_to_mooya(ctx: Ctx, item: dict[str, Any], title: str, *, by: str) -> dict[str, Any]:
    """「已上架的款」改了上架标题（读 mooya 底账时）：交 mooya 复核并同步（没接 Temu 接口时记「要人去 Temu 改」），本机不先查
    （地毯款按地毯规则，只有 mooya 会查；不合规时 mooya 回 409，原因写回）。合规的、这一款是本机的（有 asset_id）也记进本机
    标题，「选中的款」跟着换：毛毯款照旧按本机规则存，地毯款原样存（title_sync.save_human_title）；
    返回 {same | rejected | saved, state}。"""
    from . import title_sync  # 标题同步依赖本模块，用时再导入

    text = (title or "").strip()
    if not text or text == (item.get("title") or "").strip():
        return {"same": True}
    try:
        with mooya.Client(ctx, client=item["client"]) as api:
            result = api.temu_listed_title(item["code"], text, editor=by, via="feishu", store=item.get("store_key"))
    except mooya.MooyaError as exc:
        if exc.status == 409 and isinstance(exc.body, dict):
            if exc.body.get("item"):
                _mirror(ctx, item["client"], exc.body["item"])
            return {"rejected": "；".join(exc.problems[:4]) or str(exc), "state": exc.body.get("state")}
        return {"rejected": f"没交给 mooya：{exc}"[:300]}
    if result.get("item"):
        _mirror(ctx, item["client"], result["item"])
    if result.get("same"):
        return {"same": True}
    asset_id = item.get("asset_id")
    if asset_id:
        try:
            title_sync.save_human_title(ctx, asset_id, text, by=by, via="listed")
        except StageError:
            pass
    return {"saved": True, "state": result.get("state")}


def want_names() -> tuple[str, ...]:
    """程序会写的列名（主图、上架图包、下载图案这种附件 / 链接列除外）。"""
    return (
        F_CODE, F_STORE, F_KIND, F_TITLE, F_DATE, F_ASSET, F_TASK, F_MAIN, F_ORDER, F_PRICES, F_DETAIL, F_STATUS, F_PRODUCT,
        F_URL, *MONITOR_COLUMNS,
    )


def _retitle(ctx: Ctx, asset_id: str) -> None:
    """人在「已上架的款」改的标题存下之后：这一款各店的已上架记录跟着换标题（下次同步写回飞书两张表）。
    读 mooya 底账时标题以 mooya 为准（改标题交给 mooya，拉回来就是新的），这里不改。"""
    if source_mooya(ctx):
        return
    title = (temu_title.get(ctx, asset_id) or {}).get("title")
    if not title:
        return
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE listed_products SET title = ?, written_hash = NULL, updated_at = ? WHERE asset_id = ?",
            (title, now_iso(), asset_id),
        )


def record_metrics(ctx: Ctx, item: dict[str, Any], *, source: str, extra: dict[str, Any] | None = None) -> bool:
    """记一条已上架的款的数据（时间序列）：和上一条一样、又是同一天的不记。返回记了没有。
    读 mooya 底账时数据的时间序列在 mooya（人改的值写回 mooya 时记），本机不再记。"""
    if source_mooya(ctx):
        return False
    day = listing._day(ctx, int(utcnow().timestamp() * 1000))
    values = (
        item.get("temu_status"),
        item.get("sales_total"),
        item.get("sales_7d"),
        item.get("revenue_total"),
    )
    last = ctx.db.q1(
        "SELECT * FROM listed_metrics WHERE code = ? AND source = ? ORDER BY metric_id DESC LIMIT 1",
        (item["code"], source),
    )
    if last and last["observed_on"] == day and (
        last["temu_status"],
        last["sales_total"],
        last["sales_7d"],
        last["revenue_total"],
    ) == values:
        return False
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO listed_metrics(code, store_key, observed_on, temu_status, sales_total, sales_7d, revenue_total,"
            " extra_json, source, read_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item["code"], item.get("store_key"), day, *values, dumps(extra) if extra else None, source, now_iso()),
        )
    return True


def metrics(ctx: Ctx, code: str) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in ctx.db.q("SELECT * FROM listed_metrics WHERE code = ? ORDER BY metric_id", (code,))
    ]


def due(ctx: Ctx) -> bool:
    if not enabled(ctx) or not _places(ctx):
        return False
    last = parse_iso(ctx.db.get_meta(READ_META_KEY))
    minutes = float(ctx.setting("temu.listed.read_minutes", 30))
    return last is None or utcnow() - last >= dt.timedelta(minutes=minutes, seconds=-30)


def read_due(ctx: Ctx) -> dict[str, Any] | None:
    """巡检兜底（table poll）用：读 mooya 底账时先到点拉一次底账；到点才回读，读不成只记原因，下一次巡检再试（不每分钟重试）。
    精作款正在迁移（那边的行正在删）时先不回读，迁完再来。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    pulled = pull_now(ctx)
    if not due(ctx) or crafted.migrating(ctx):
        return {"pull": pulled} if pulled else None
    try:
        out = read_back(ctx)
    except _FAILURES as exc:
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, READ_META_KEY, now_iso())
        out = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    return {**out, "pull": pulled} if pulled else out


# ---------------------------------------------------------------- 状态、核对、导出


def status(ctx: Ctx) -> dict[str, Any]:
    from . import crafted  # 精作款依赖本模块，用时再导入

    items = rows(ctx)
    by_store: dict[str, int] = {}
    for item in items:
        # 读 mooya 底账时同一个店铺 key 两个客户端都有（1店 / 2店的精作款和这里上的），按「客户端/店铺」分开数
        key = f"{item['client']}/{item['store_key']}" if item.get("client") else item["store_key"]
        by_store[key] = by_store.get(key, 0) + 1
    extra = {"crafted": crafted.status(ctx)} if crafted.enabled(ctx) else {}
    # 「下载图案」：每种来源 / 状态各几行（ok 有链接、none mooya 说没有图案、waiting 本机图案还没传上 OSS、error 问出错了）
    patterns: dict[str, int] = {}
    for item in items:
        link = item.get("pattern")
        key = f"{link['source']}/{link['state']}" if link else "missing"
        patterns[key] = patterns.get(key, 0) + 1
    return {
        **extra,
        "enabled": enabled(ctx),
        "source": SOURCE_MOOYA if source_mooya(ctx) else SOURCE_LOCAL,
        "url": table_url(ctx),
        "rows": len(items),
        "by_store": by_store,
        "patterns": patterns,
        "patterns_due": len(_patterns_due(ctx, items)) if enabled(ctx) else 0,
        "pending": len(_pending(ctx)) if enabled(ctx) else 0,
        "read_at": ctx.db.get_meta(READ_META_KEY),
        "pulled_at": ctx.db.get_meta(PULLED_META_KEY) if source_mooya(ctx) else None,
        "not_pushed": [
            r["code"] for r in ctx.db.q(
                "SELECT p.code FROM listed_products p LEFT JOIN listed_rows r ON r.code = p.code WHERE r.code IS NULL"
            )
        ] if source_mooya(ctx) else [],
        "failed": [
            {"code": i["code"], "error": i["last_error"]}
            for i in items
            if int(i["attempts"] or 0) >= feishu_table.MAX_ATTEMPTS
        ],
    }


def check(ctx: Ctx) -> dict[str, Any]:
    """核对库和飞书：业务库里有、上架记录（store_listings）却不是 listed 的，上架了却没进库的，飞书里少的行；
    开着精作款时还有还在「已上架的款」里、没迁过去的精作款。"""
    from . import crafted  # 精作款依赖本模块，用时再导入

    listed = {
        r["code"]: r
        for r in stores.rows(ctx, active=False)
        if r["state"] == "listed" and r["code"]
    }
    items = {r["code"]: r for r in rows(ctx)}
    mine = {c: r for c, r in items.items() if not source_mooya(ctx) or r.get("asset_id")}
    out = {
        "missing_in_db": sorted(set(listed) - set(items)),
        "not_listed_anymore": sorted(set(mine) - set(listed)),
        "without_record": sorted(c for c, r in items.items() if not r["record_id"]),
    }
    if crafted.enabled(ctx):
        out["crafted_not_migrated"] = sorted(i["code"] for i in crafted.not_migrated(ctx))
    out["ok"] = not any(out.values())
    return out


EXPORT_COLUMNS = (
    "code",
    "store_key",
    "asset_id",
    "seed_id",
    "title",
    "listed_at",
    "detail_id",
    "temu_status",
    "temu_product_id",
    "product_url",
    "sales_total",
    "sales_7d",
    "revenue_total",
    "data_updated_on",
    "note",
)


def export_csv(ctx: Ctx, path: Path | None = None) -> dict[str, Any]:
    """导出全部已上架的款（含主图类型、图位、尺码价格），给统计分析用。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([*EXPORT_COLUMNS, "store", "main_kind", "image_order", "prices", "package_url"])
    items = rows(ctx)
    for item in items:
        snap = item["snapshot"]
        writer.writerow(
            [
                *(item.get(c) for c in EXPORT_COLUMNS),
                snap.get("store"),
                snap.get("main_kind"),
                snap.get("image_order"),
                dumps(snap.get("prices") or []),
                (snap.get("package") or {}).get("url"),
            ]
        )
    target = path or ctx.home / "exports" / f"listed-{utcnow():%Y%m%d%H%M}.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(buf.getvalue(), encoding="utf-8-sig")
    return {"path": str(target), "rows": len(items)}


def backfill(ctx: Ctx) -> dict[str, Any]:
    """已经 listed、还没进 listed_products 的补记（record 当时失败、或老版本没记）；读 mooya 底账时再把没推过去的推给 mooya。"""
    if not stores.enabled(ctx):
        raise StageError("上架没打开")
    if source_mooya(ctx):
        local = {r["code"] for r in ctx.db.q("SELECT code FROM listed_products")}
        missing = sorted(
            r["code"] for r in stores.rows(ctx, active=False) if r["state"] == "listed" and r["code"] and r["code"] not in local
        )
    else:
        missing = check(ctx)["missing_in_db"]
    done = []
    for row in stores.rows(ctx, active=False):
        if row["code"] in missing:
            record(ctx, row)
            done.append(row["code"])
    out: dict[str, Any] = {"recorded": done}
    if source_mooya(ctx):
        pushed = push_pending(ctx)
        if pushed:
            out["pushed"] = pushed
    if done:
        feishu_table.kick(ctx)
    return out
