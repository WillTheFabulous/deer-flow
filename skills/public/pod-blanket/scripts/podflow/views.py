"""多维表格的默认视图：候选表打开看待选的图，选中的款打开只看待上架；程序给的链接带 view= 直接打开这个视图。

- 候选表（视图版本 6，2026-10-30 用户定）：从左到右是表格「全部」（不筛选，表顶的按钮行、交付包行、套图行和「未生成」
  「没出成」的行也只在这里）、画册「全部画册」（所有有图的原图行：选款结果是待选 / 已选中 / 没选中 / 已修改 / 已清出，
  不放套图行和表顶几行）、画册「已选中」（卡片上有店铺勾和货号）、画册「待选」；四个视图都按隐藏的「排序」列升序排。
  飞书开放接口不能调视图的先后（新建的总在最后），所以已有的画册按表里的先后依次改名、改筛选成这三个，缺的在最后补建
  （封面效果跟着视图走：之前的「看图」/「已选中」变成「全部画册」，之前的「待选」变成「已选中」，新建的是「待选」）；
  之前那一套最后的表格「全部」先删掉、第一个表格改名「全部」（candidates 的 meta candidates.views 记下四个视图的 id 和
  这套设置的版本）。2026-10-30 实测：PATCH 视图时 filter_info 给 null 会被忽略，要给空条件
  {"conjunction": "and", "conditions": []} 才去掉筛选；删掉一个视图后马上把别的视图改成它的名字、改掉名字后马上建同名
  视图都没撞上 1254020（照旧留着重试）。
- 候选表视图版本 7（2026-11-03 用户定）：上面四个之后，每家店一个画册「1店已选」「2店已选」…（ensure_store_boards）：
  只放这家店那一列勾着、选款结果是已选中的原图行，卡片上只有这家店的勾（主键「素材」总在卡片上，去不掉），人在这里
  取消勾就是把这一款从这家店去掉。按表里有的店铺列建，以后新加的店补一个；id 记在 {"store:<列名>": view_id}。
  2026-11-03 实测：勾选框「是」的 value 写 "true"（读回来是 "[true]"），和单选「是」用「且」连能筛出来。
- 候选表视图版本 8（2026-11-04 用户定）：画册「待选」除了选款结果是待选的行，还放「类型」是「原图」的原图案行（表顶下面
  那一行，缩略图是这个任务的原图案，「排序」在所有候选行前面，所以是「待选」第一张）：筛选是两列各一个「是」用「或」连
  （pending_filter）；别的画册不放它（它的选款结果是空的）。版本 6、7 的表只改「待选」的筛选（set_pending_filter）。
- 候选表视图版本 9（2026-11-04 用户定）：「已选中」「N店已选」按勾筛，勾上马上出现（不等犹豫期过了程序写选款结果）。
  「已选中」要的是「选款结果 = 已选中，或 选款结果 = 待选且勾了任意一家店」，v1 / v3 筛选都不支持条件组（v3 报 800010535
  Nested filters are not supported），所以每张表加一列程序管的公式列（Layout.pick_field，ensure_pick_field）由飞书
  当场算这一行算不算已选（「是」/ 空），「已选中」筛它为「是」，「N店已选」筛它为「是」且这家店勾着；「待选」不变（犹豫期里
  两边都在）。筛选用 Base v3 PUT …/views/:view/filter {"logic": "and", "conditions": [[列名, "==", 值]]}（set_filter；
  勾选框值写 true、文本写 "是"），v1 改名不会冲掉它。公式里的列写成 bitable::$table[表].$field[列]，表名写死在里面：
  从模板复制来的表要按自己的表 id 重写一遍（candidates.repair_pick_field）。新加的列会自己出现在表格视图里，由
  Layout.hidden 藏起来；不会自己上画册卡片。
- 候选表视图版本 11（2026-11-10 用户定）：公式里的勾选框直接当条件（OR(列, 列…)）。2026-11-10 实测 `勾选框=TRUE`、
  `=TRUE()` 都永远不成立，版本 9 的公式在犹豫期里一直是空的，勾上要等程序写了「已选中」才出现。「N店已选」不再看公式列，
  直接按勾选框筛：这家店那一列勾着、且选款结果不为空（v3 写 [列, "non_empty"]，读回来是 [列, "non_empty", null]）。
  套图行和表顶几行的选款结果是空的，所以不在里面。「已选中」要「（已选中，或待选且勾了店）且不是套图行」，一层筛选写不出来，
  仍筛公式列。同一次把人手改过的这两种筛选改回来（set_filter 不一样就写）。
- 候选表视图版本 12（2026-11-11 用户定）：「N店已选」的卡片在这家店的勾后面再放「2D 标签」（Layout.beside，和店铺一起勾的列），
  其余不变；表里没有这一列的老表照旧只有主键和这家店的勾。版本 11 起的表重摆时不再重写已有画册的筛选（人手改过的不改回，
  2026-11-11 用户定；candidates._FILTERS_SINCE、ensure_store_boards(refilter=)）。
- 毛毯 / 地毯同一张候选表（2026-12-18 建，12-22 并成一张表，feature-plans/pod-rug，rug_tables.py）：要地毯的任务的候选表
  多两列程序写的标签（「地毯已选」给毛毯画册、「毛毯已选」给地毯画册，值如「1店 3店」）和两列隐藏的公式「店铺键」「地毯店铺键」
  （Layout.key_field，key_formula：`CONCATENATE(IF(AND(NOT(ISBLANK(状态列)),N店列),"N店 ",""),…,标签列)`，毛毯的按「选款结果」
  和毛毯店的列、地毯的按「地毯结果」和地毯店的列，套图行、表顶几行是空的），「N店已选」/「N店地毯已选」按各自的店铺键筛
  `[店铺键, "contains", "N店"]`（key_conditions；v3 读回来写成 intersects，set_filter 比较时当同一个）：这一品类这家店勾着、
  或另一品类已选这家店的款都在里面；卡片在这家店的勾（和 beside）后面再放标签（Layout.mirror）。地毯那一套画册（「地毯待选」
  「地毯已选中」「N店地毯已选」）由 ensure_galleries 按名字建，毛毯这边按先后分名字时跳过「地毯…」。没有 key_field 的 Layout
  （没要地毯的任务）照旧按勾选框筛。
  2026-12-29 起「地毯店铺键」不接「毛毯已选」标签，改成直接看同一行上毛毯店的勾（Layout.mirror_stores / mirror_state：
  `IF(AND(NOT(ISBLANK(选款结果)),毛毯 N店列),"N店 ","")`）：标签要等表格同步写，勾上马上就算（飞书探针：勾上 / 取消几秒内
  画册跟上，已有的公式列原地改、按它筛的画册不受影响）。
- 选中的款（视图版本 2，2026-10-30 用户定）：从左到右是表格「全部」（第一个，不筛选，「不上了」的款只在这里）、画册
  「看图」、表格「待上架」（上架状态是待上架、上架失败或为空）、「上架中」「已上架」；「看图」和「待上架」一样筛。新建的表
  建表时就这样建；之前那一套（第一个表格「待上架」+ 画册「看图」+ 表格「已上架」「全部」）在表格同步时就地改：先删掉后面的
  「已上架」「全部」，第一个表格改名「全部」、去掉筛选，「看图」留着（人设的封面效果在），再依次建「待上架」「上架中」
  「已上架」（新建的总在最后，接口调不了先后）。五个 id 记在 feishu_table 表格信息的 views 里。
- 列的先后与画册卡片（Layout，2026-10-27）：表格视图开头放人最常点的几列（勾选框、下载链接），其余列照原来的先后，
  人藏起来的列照旧藏着，人自己加的列跟着它左边那一列走；画册卡片上只放定好的几个字段，封面是缩略图。
- 开关 table.views（缺省 true）；同一个开关也管候选表表名前面的出图 / 选款进度（【未出完】【已出完·已选N张】
  【已出完·选款完成】【未出完·有新图】…，见 candidates.mark_for）。
- 飞书「更新视图」（PATCH /bitable/v1/apps/:app/tables/:table/views/:view，权限 bitable:app）2026-10-25 实测只认这种写法：
  单选「是」的 value 写选项 id 列表的 JSON 字符串，「为空」不带 value；改名和筛选可以一次提交，画册视图也能筛。
- 刚改掉的视图名飞书要过一会儿才放开：紧接着建同名视图会报 1254020 ViewNameDuplicated（2026-10-25 线上 13 张表都碰上），
  所以先筛画册、最后建「全部」，撞上了等几秒再试。
- 排序、可见列、画册封面用 Base v3（/base/v3/bases/:app/tables/:table/views/:view/…，权限 base:view:read /
  base:view:write_only）：PUT …/sort {"sort_config": [{"field": 列名, "desc": false}]}；GET / PUT …/visible_fields
  {"visible_fields": [列名…]}：列表就是看得见的列和先后，没列出的藏起来（和 v1 的 hidden_fields 是同一份设置），
  画册视图里就是卡片上的字段，主键列总在第一个；GET 给的是列名（不是字段 id），PUT 认列名也认字段 id；
  GET / PUT …/card {"cover_field": 附件列 id}：画册封面（给的是字段 id），和卡片上放不放这一列无关。
  2026-10-26 / 10-27 实测：单选「是」的 value 里放两个选项 id 只认第一个，要几个选项就拆成几个「是」用「或」连；
  v1 改筛选 / 隐藏列不会冲掉 v3 的排序，写可见列也不动排序和筛选；画册视图不认 v1 的 hidden_fields（1254019），
  可见列接口认；带 view_id 列记录时按视图排好的顺序返回；写进去的和现在一样不报错；只改先后也马上生效（写完不到一秒
  就读偶尔还是旧的）；设过可见列之后新加的列在表格视图里看得见、排在最后，不会自己上画册卡片；三个写接口都有频率限制
  （800004135，连着写约每秒只放一两次）。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from . import feishu, table_registry
from .context import Ctx

# 建视图撞上「名字刚被改掉、还没放开」时，隔这么久再试
NAME_RETRY_SECONDS = (1.0, 2.0, 4.0)
_NAME_DUPLICATED = 1254020
# v3 设排序 / 可见列 / 卡片都有频率限制，同一个错误码（2026-10-26 线上连着设二十来个视图的排序后报 800004135
# OpenAPIUpdateViewSort limited，10-27 连写可见列报 OpenAPISetVisibleFields limited）：等一等再试
V3_RETRY_SECONDS = (2.0, 5.0, 10.0, 20.0)
_V3_LIMITED = 800004135
# 刚建出来的视图 v3 接口过一两秒才查得到（800030501 not_found）：同样等一等再试
_V3_NOT_FOUND = 800030501
_sleep = time.sleep

PENDING_VIEW = "待选"
ALL_VIEW = "全部"
GALLERY_VIEW = "看图"
PICKED_VIEW = "已选中"
ALL_GALLERY_VIEW = "全部画册"
# 候选表的三个画册，按表里从左到右的先后（视图版本 6）；认作候选表画册的名字还有之前那一套的「看图」
CANDIDATE_BOARDS = (ALL_GALLERY_VIEW, PICKED_VIEW, PENDING_VIEW)
_BOARD_NAMES = frozenset({GALLERY_VIEW, *CANDIDATE_BOARDS})
# 去掉视图筛选（filter_info 给 null 飞书不理）
NO_FILTER: dict[str, Any] = {"conjunction": "and", "conditions": []}
# 候选表每家店一个画册（视图版本 7）：画册名是店铺列名的第一段（店铺的 label）加这个后缀，id 的键是前缀加列名
STORE_BOARD_SUFFIX = "已选"
STORE_KEY_PREFIX = "store:"
# 候选表上地毯那一套画册（rug_tables：「地毯待选」「地毯已选中」）的名字开头；毛毯这边按先后分名字时不碰它们
RUG_BOARD_PREFIX = "地毯"
# 公式列（视图版本 9）算出来的「算已选」
PICK_YES = "是"
# Base v3 筛选「不为空」：写两项 [列, "non_empty"]，读回来是三项（第三项 null）；写 isNotEmpty 也认，notEmpty、!= "" 报错
NON_EMPTY = "non_empty"
# Base v3 筛选「包含」（店铺键，2026-12-18 探针）：写 contains，读回来是 intersects
CONTAINS = "contains"
_CONTAINS_READBACK = "intersects"
_FORMULA = 20
KEY_HELP = (
    "程序建的公式列，不用填也别删：这一行在哪几家店已选（本表勾着的店，加上另一品类已经选了的店），"
    "画册「N店已选」按它筛"
)
TO_LIST_VIEW = "待上架"
IN_PROGRESS_VIEW = "上架中"
LISTED_VIEW = "已上架"


def enabled(ctx: Ctx) -> bool:
    from . import feishu_table  # 选款表模块依赖本模块，放到用时再导入

    return feishu_table.enabled(ctx) and bool(ctx.setting("table.views", True))


def _views_path(info: dict[str, Any], table_id: str) -> str:
    return f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/views"


def _paged(api: feishu.Client, path: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        params: dict[str, Any] = {"page_size": 100}
        if token:
            params["page_token"] = token
        data = api.call("GET", path, params=params)
        items += data.get("items") or []
        token = data.get("page_token")
        if not data.get("has_more") or not token:
            return items


def list_views(
    api: feishu.Client, info: dict[str, Any], table_id: str
) -> list[dict[str, Any]]:
    return _paged(api, _views_path(info, table_id))


def list_fields(
    api: feishu.Client, info: dict[str, Any], table_id: str
) -> list[dict[str, Any]]:
    return _paged(
        api,
        f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields",
    )


def _field(fields: list[dict[str, Any]], name: str) -> dict[str, Any]:
    found = next((f for f in fields if f.get("field_name") == name), None)
    if not found:
        raise KeyError(f"表里没有「{name}」列")
    return found


def _option(field: dict[str, Any], name: str) -> str:
    for option in (field.get("property") or {}).get("options") or []:
        if option.get("name") == name and option.get("id"):
            return str(option["id"])
    raise KeyError(f"「{field.get('field_name')}」列没有选项「{name}」")


def any_or_empty(field: dict[str, Any], options: list[str]) -> dict[str, Any]:
    """单选是这几个选项之一或为空：每个选项一个「是」（一个「是」里放几个 id 只认第一个），用「或」连。"""
    conditions: list[dict[str, Any]] = [
        {
            "field_id": field["field_id"],
            "operator": "is",
            "value": json.dumps([_option(field, option)]),
        }
        for option in options
    ]
    conditions.append({"field_id": field["field_id"], "operator": "isEmpty"})
    return {"conjunction": "or", "conditions": conditions}


def is_or_empty(field: dict[str, Any], option: str) -> dict[str, Any]:
    """单选「是 option」或为空。"""
    return any_or_empty(field, [option])


def is_option(field: dict[str, Any], option: str) -> dict[str, Any]:
    """单选「是 option」。"""
    return {
        "conjunction": "and",
        "conditions": [
            {
                "field_id": field["field_id"],
                "operator": "is",
                "value": json.dumps([_option(field, option)]),
            }
        ],
    }


def store_label(column: str) -> str:
    """店铺列「3店 CozWeave H」的店名前缀「3店」（画册名、店铺键里都用它）。"""
    return column.split(" ", 1)[0]


def store_board_name(column: str) -> str:
    """店铺列「3店 CozWeave H」的画册名「3店已选」。"""
    return f"{store_label(column)}{STORE_BOARD_SUFFIX}"


def store_key(column: str) -> str:
    return f"{STORE_KEY_PREFIX}{column}"


def store_boards(ids: dict[str, str]) -> dict[str, str]:
    """视图 id 里的店铺画册：{店铺列名: view_id}（按记下的先后）。"""
    return {
        key.removeprefix(STORE_KEY_PREFIX): view_id
        for key, view_id in ids.items()
        if key.startswith(STORE_KEY_PREFIX)
    }


def either_option(pairs: list[tuple[dict[str, Any], str]]) -> dict[str, Any]:
    """几列单选各「是」一个选项，满足其一就行：[(列, 选项)…] 每对一个「是」，用「或」连。"""
    return {
        "conjunction": "or",
        "conditions": [
            {
                "field_id": field["field_id"],
                "operator": "is",
                "value": json.dumps([_option(field, option)]),
            }
            for field, option in pairs
        ],
    }


def pending_filter(
    fields: list[dict[str, Any]],
    *,
    state_field: str,
    pending_option: str,
    original: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """候选表画册「待选」的筛选：选款结果是 pending_option；给了 original（(列名, 选项)）时，这一列是这个选项的行
    （原图案行）也放进来。列或选项还没有时报 KeyError（要等列先跟上）。"""
    state = _field(fields, state_field)
    if not original:
        return is_option(state, pending_option)
    column, option = original
    return either_option([(state, pending_option), (_field(fields, column), option)])


def any_option(field: dict[str, Any], options: list[str]) -> dict[str, Any]:
    """单选是这几个选项之一（不含为空）：每个选项一个「是」，用「或」连；只有一个时同 is_option。"""
    if len(options) == 1:
        return is_option(field, options[0])
    return {
        "conjunction": "or",
        "conditions": [
            {
                "field_id": field["field_id"],
                "operator": "is",
                "value": json.dumps([_option(field, option)]),
            }
            for option in options
        ],
    }


def _patch(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    view_id: str,
    *,
    name: str | None = None,
    filter_info: dict[str, Any] | None = None,
) -> None:
    """改名 / 改筛选（filter_info 给 NO_FILTER 是去掉筛选）；改名撞上「名字刚被改掉、还没放开」时等几秒再试。"""
    body: dict[str, Any] = {}
    if name:
        body["view_name"] = name
    if filter_info:
        body["property"] = {"filter_info": filter_info}
    if not body:
        return
    delays = iter(NAME_RETRY_SECONDS)
    while True:
        try:
            api.call("PATCH", f"{_views_path(info, table_id)}/{view_id}", json=body)
            return
        except feishu.FeishuError as exc:
            delay = next(delays, None)
            if not name or exc.code != _NAME_DUPLICATED or delay is None:
                raise
            _sleep(delay)


def _delete(
    api: feishu.Client, info: dict[str, Any], table_id: str, view_id: str
) -> None:
    api.call("DELETE", f"{_views_path(info, table_id)}/{view_id}")


def _v3_view(info: dict[str, Any], table_id: str, view_id: str) -> str:
    return f"/base/v3/bases/{table_registry.app_for(info, table_id)}/tables/{table_id}/views/{view_id}"


def _v3_call(
    api: feishu.Client, method: str, path: str, body: dict[str, Any] | None = None
) -> Any:
    """Base v3 读 / 改视图设置（排序 / 可见列 / 卡片）；撞上频率限制、或视图刚建还查不到时等一等再试。"""
    delays = iter(V3_RETRY_SECONDS)
    while True:
        try:
            if body is None:
                return api.call(method, path)
            return api.call(method, path, json=body)
        except feishu.FeishuError as exc:
            delay = next(delays, None)
            if exc.code not in (_V3_LIMITED, _V3_NOT_FOUND) or delay is None:
                raise
            _sleep(delay)


def _v3_put(api: feishu.Client, path: str, body: dict[str, Any]) -> Any:
    return _v3_call(api, "PUT", path, body)


def set_sort(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    view_id: str,
    field_name: str,
) -> None:
    """视图按这一列升序排（覆盖视图原来的排序）。"""
    _v3_put(
        api,
        f"{_v3_view(info, table_id, view_id)}/sort",
        {"sort_config": [{"field": field_name, "desc": False}]},
    )


@dataclass(frozen=True)
class Layout:
    """视图里列的先后与画册卡片。

    front：表格视图开头的几列（列名，按这个先后）；其余看得见的列照原来的先后，人藏起来的列照旧藏着。
    known：程序建的列名；不在里面的是人自己加的列，跟着它左边那一列走。
    hidden：表格视图里藏起来的列（「排序」）。
    gallery / cover：画册卡片上的字段（主键列总在第一个）和封面（附件列）；gallery 为 None 时画册不动。
    picked / whole：候选表画册「已选中」「全部画册」的卡片字段（None = 同 gallery，gallery 是画册「待选」的）。
    stores：候选表每家店一个画册的店铺列（按先后），卡片上放主键、这一列和 beside。
    beside：紧跟店铺列的列（「2D 标签」：和店铺一起勾），「N店已选」的卡片上也放；不进 picks。
    pick_field / picks：候选表「算已选」的公式列和算它时看的勾选框（「选中」和店铺列）；pick_field 为 None 时
    「已选中」照旧按选款结果筛（「N店已选」都直接按勾选框筛）。
    key_field / mirror：有地毯表的任务的候选表（rug_tables）：公式列「店铺键」（按 stores 和 mirror 的第一列算，
    key_formula）和程序写的镜像列；给了 key_field 时「N店已选」按它筛（key_conditions），卡片再放 mirror。
    mirror_stores / mirror_state：另一品类在同一行上的店铺列和它的结果列：给了就直接看那边的勾（当场就有），店铺键不再接
    mirror 那一列标签（要等表格同步写）；卡片照旧放 mirror。
    """

    front: tuple[str, ...]
    known: frozenset[str]
    hidden: tuple[str, ...] = ()
    gallery: tuple[str, ...] | None = None
    cover: str | None = None
    picked: tuple[str, ...] | None = None
    whole: tuple[str, ...] | None = None
    stores: tuple[str, ...] = ()
    beside: tuple[str, ...] = ()
    pick_field: str | None = None
    picks: tuple[str, ...] = ()
    key_field: str | None = None
    mirror: tuple[str, ...] = ()
    mirror_stores: tuple[str, ...] = ()
    mirror_state: str | None = None

    def boards(self) -> tuple[tuple[str, ...] | None, ...]:
        """候选表三个画册（CANDIDATE_BOARDS 的先后）各自的卡片字段。"""
        return (
            self.whole if self.whole is not None else self.gallery,
            self.picked if self.picked is not None else self.gallery,
            self.gallery,
        )

    def store_cards(self, column: str) -> tuple[str, ...]:
        """店铺画册的卡片字段：主键（画册卡片上去不掉）、这家店那一列和紧跟店铺列的列（beside，如「2D 标签」），
        有镜像列时最后是它（另一品类已选的店）。"""
        return (*(self.gallery or ())[:1], column, *self.beside, *self.mirror)

    def store_galleries(self, ids: dict[str, str]) -> dict[str, tuple[str, ...]]:
        """{店铺画册 id: 卡片字段}（ids 是视图 id，只认 stores 里的列）。"""
        found = store_boards(ids)
        return {found[c]: self.store_cards(c) for c in self.stores if c in found}


def arrange(current: list[str], layout: Layout) -> list[str]:
    """表格视图新的可见列（列名，按先后）。current 是现在看得见的列：人加的列（不在 known 里）和它左边那一列算一组，
    front 里的组按 front 的先后排在最前，其余组照原来的先后；hidden 里的列去掉。"""
    groups: list[list[str]] = []
    for name in current:
        if name in layout.hidden:
            continue
        if groups and name not in layout.known:
            groups[-1].append(name)
        else:
            groups.append([name])
    rank = {name: i for i, name in enumerate(layout.front)}
    ahead = sorted((g for g in groups if g[0] in rank), key=lambda g: rank[g[0]])
    rest = [g for g in groups if g[0] not in rank]
    return [name for group in (*ahead, *rest) for name in group]


def card_fields(
    current: list[str],
    present: set[str],
    layout: Layout,
    cards: tuple[str, ...] | None = None,
) -> list[str]:
    """画册卡片上的字段（列名）：cards（缺省 layout.gallery）里表中有的（present 是表里全部列名，按 cards 的先后），
    再加上人自己放到卡片上的列。"""
    wanted = [
        name for name in (layout.gallery if cards is None else cards) or () if name in present
    ]
    return wanted + [
        name for name in current if name not in layout.known and name not in wanted
    ]


def visible_fields(
    api: feishu.Client, info: dict[str, Any], table_id: str, view_id: str
) -> list[str]:
    """视图现在看得见的列（列名，按先后；画册是卡片上的字段）。"""
    data = _v3_call(api, "GET", f"{_v3_view(info, table_id, view_id)}/visible_fields")
    # 接口的 data 就是列名列表（不是字段 id），空列表被 feishu.Client 换成了 {}
    return list(data) if isinstance(data, list) else []


def set_visible_fields(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    view_id: str,
    names: list[str],
) -> None:
    """视图里看得见哪些列（列名）、什么先后（没列出的藏起来；画册视图是卡片上的字段）。"""
    _v3_put(
        api,
        f"{_v3_view(info, table_id, view_id)}/visible_fields",
        {"visible_fields": names},
    )


def set_filter(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    view_id: str,
    conditions: list[list[Any]],
) -> bool:
    """Base v3 写视图筛选（全「且」）：conditions = [[列名, "==", 值]…]，勾选框值写 true、文本写字符串，「不为空」写
    [列名, NON_EMPTY]、「包含」写 [列名, CONTAINS, 文字]；已经是这样的不写（v3 写接口有频率限制）。返回写了没有。"""
    path = f"{_v3_view(info, table_id, view_id)}/filter"
    body = {"logic": "and", "conditions": conditions}
    current = _v3_call(api, "GET", path) or {}
    if current.get("logic") == body["logic"] and _padded(current.get("conditions") or []) == _padded(conditions):
        return False
    _v3_put(api, path, body)
    return True


def _padded(conditions: list[list[Any]]) -> list[list[Any]]:
    """v3 读回来的条件都是三项（「不为空」这种没有值的第三项是 null）：比较前补齐。「包含」写的是 contains、读回来是
    intersects（值可能套成列表）：当成同一个，免得每次同步都重写。"""
    out = []
    for c in conditions:
        item = [*c, *([None] * (3 - len(c)))]
        if item[1] in (CONTAINS, _CONTAINS_READBACK):
            value = item[2]
            item[1:3] = [CONTAINS, tuple(str(v) for v in value) if isinstance(value, list) else (str(value),)]
        out.append(item)
    return out


def pick_formula(
    table_id: str,
    fields: list[dict[str, Any]],
    *,
    state_field: str,
    picked_option: str,
    pending_option: str,
    picks: tuple[str, ...],
) -> str:
    """「算已选」的公式：选款结果是 picked_option，或是 pending_option 且 picks 里有一个勾着 → 「是」，否则空。
    勾选框直接当条件（`列=TRUE` / `列=TRUE()` 在飞书里永远不成立，2026-11-10 实测）；表里还没有的勾选框不算。"""
    by_name = {f["field_name"]: f for f in fields}

    def ref(name: str) -> str:
        return f"bitable::$table[{table_id}].$field[{by_name[name]['field_id']}]"

    state = ref(state_field)
    cond = f'{state}="{picked_option}"'
    ticks = [ref(c) for c in picks if c in by_name]
    if ticks:
        cond = f'OR({cond},AND({state}="{pending_option}",OR({",".join(ticks)})))'
    return f'IF({cond},"{PICK_YES}","")'


def key_formula(
    table_id: str,
    fields: list[dict[str, Any]],
    *,
    state_field: str,
    columns: tuple[str, ...],
    mirror: str | None = None,
    mirror_stores: tuple[str, ...] = (),
    mirror_state: str | None = None,
) -> str:
    """「店铺键」的公式（2026-12-18 飞书探针实测）：选款结果不为空（候选行）且这家店勾着 → 「N店 」，几家店连起来，最后接上
    镜像列（另一品类已选的店，程序写的「1店 3店」）；套图行、表顶几行的选款结果是空的，算出来是空。表里还没有的列不算。
    mirror_stores / mirror_state：另一品类的店铺列和它的结果列，同样「结果不为空且勾着」才算（不等程序写镜像列）。"""
    by_name = {f["field_name"]: f for f in fields}

    def ref(name: str) -> str:
        return f"bitable::$table[{table_id}].$field[{by_name[name]['field_id']}]"

    parts = [
        f'IF(AND(NOT(ISBLANK({ref(state)})),{ref(c)}),"{store_label(c)} ","")'
        for state, names in ((state_field, columns), (mirror_state, mirror_stores))
        for c in names
        if c in by_name and state in by_name
    ]
    if mirror and mirror in by_name:
        parts.append(ref(mirror))
    return f"CONCATENATE({','.join(parts)})" if parts else '""'


def _ensure_formula(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    fields: list[dict[str, Any]],
    name: str,
    want: str,
    help_text: str = "",
) -> list[dict[str, Any]]:
    """公式列 name 建好或改对成 want（没有就建，不一样就改）。返回表里现在的列（写过就重新列一遍）。"""
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
    body: dict[str, Any] = {"field_name": name, "type": _FORMULA, "property": {"formula_expression": want}}
    if help_text:
        body["description"] = {"disable_sync": True, "text": help_text}
    found = next((f for f in fields if f.get("field_name") == name), None)
    if found is None:
        api.call("POST", path, json=body)
    elif (found.get("property") or {}).get("formula_expression") != want:
        api.call("PUT", f"{path}/{found['field_id']}", json=body)
    else:
        return fields
    return list_fields(api, info, table_id)


def ensure_pick_field(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    *,
    fields: list[dict[str, Any]],
    state_field: str,
    picked_option: str,
    pending_option: str,
    layout: Layout,
    help_text: str = "",
) -> list[dict[str, Any]]:
    """建好或改对 layout.pick_field 这一列公式（没有就建，公式不一样就改：店铺列变了、从模板复制来的表引用的还是模板）；
    layout 带「店铺键」（key_field）时它也一样建好 / 改对。返回表里现在的列（写过就重新列一遍）。"""
    name = layout.pick_field
    if name:
        want = pick_formula(
            table_id,
            fields,
            state_field=state_field,
            picked_option=picked_option,
            pending_option=pending_option,
            picks=layout.picks,
        )
        fields = _ensure_formula(api, info, table_id, fields, name, want, help_text)
    if layout.key_field:
        want = key_formula(
            table_id,
            fields,
            state_field=state_field,
            columns=layout.stores,
            mirror=layout.mirror[0] if layout.mirror and not layout.mirror_stores else None,
            mirror_stores=layout.mirror_stores,
            mirror_state=layout.mirror_state,
        )
        fields = _ensure_formula(api, info, table_id, fields, layout.key_field, want, KEY_HELP)
    return fields


def picked_conditions(layout: Layout) -> list[list[Any]]:
    """画册「已选中」：公式列算出来是「是」。"""
    return [[layout.pick_field, "==", PICK_YES]]


def store_conditions(column: str, state_field: str) -> list[list[Any]]:
    """画册「N店已选」（视图版本 11）：这家店那一列勾着，且选款结果不为空（套图行、表顶几行是空的）。直接看勾选框，
    勾上立刻出现。"""
    return [[column, "==", True], [state_field, NON_EMPTY]]


def key_conditions(key_field: str, column: str) -> list[list[Any]]:
    """有地毯表的任务的「N店已选」：店铺键里有「N店」（本表这家店勾着的候选行，或另一品类已选这家店的）。"""
    return [[key_field, CONTAINS, store_label(column)]]


def board_conditions(layout: Layout, column: str, state_field: str) -> list[list[Any]]:
    """「N店已选」该写的筛选：带店铺键的按它筛，否则按勾选框筛。"""
    if layout.key_field:
        return key_conditions(layout.key_field, column)
    return store_conditions(column, state_field)


def set_cover(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    view_id: str,
    field_id: str,
) -> bool:
    """画册封面用这一列（附件列）；已经是就不写。返回写了没有。"""
    path = f"{_v3_view(info, table_id, view_id)}/card"
    if (_v3_call(api, "GET", path) or {}).get("cover_field") == field_id:
        return False
    _v3_put(api, path, {"cover_field": field_id})
    return True


def apply_layout(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    layout: Layout,
    *,
    grids: tuple[str, ...],
    gallery: str | None = None,
    galleries: dict[str, tuple[str, ...] | None] | None = None,
    fields: list[dict[str, Any]] | None = None,
) -> int:
    """按 layout 摆这几个表格视图的列，以及画册的卡片字段和封面：gallery 用 layout.gallery，galleries 是
    {画册 id: 卡片字段}（候选表的「全部画册」「已选中」「待选」）；和现在一样的不写。fields 是表里的列（刚列过就传进来，
    省一次调用）。返回写了几处。"""
    if fields is None:
        fields = list_fields(api, info, table_id)
    present = {f["field_name"] for f in fields}
    boards = {k: v for k, v in (galleries or {}).items() if v is not None}
    if gallery and layout.gallery is not None:
        boards.setdefault(gallery, layout.gallery)
    views: list[tuple[str, tuple[str, ...] | None]] = [(v, None) for v in grids]
    views += list(boards.items())
    written = 0
    for view_id, cards in views:
        current = visible_fields(api, info, table_id, view_id)
        wanted = (
            card_fields(current, present, layout, cards)
            if cards is not None
            else arrange(current, layout)
        )
        if wanted != current:
            set_visible_fields(api, info, table_id, view_id, wanted)
            written += 1
    # 卡片接口的封面给的是字段 id
    cover = next(
        (f["field_id"] for f in fields if f["field_name"] == layout.cover), None
    )
    for view_id in boards:
        if cover and set_cover(api, info, table_id, view_id, cover):
            written += 1
    return written


def _create(
    api: feishu.Client, info: dict[str, Any], table_id: str, name: str, view_type: str
) -> str:
    delays = iter(NAME_RETRY_SECONDS)
    while True:
        try:
            data = api.call(
                "POST",
                _views_path(info, table_id),
                json={"view_name": name, "view_type": view_type},
            )
            return str((data.get("view") or {})["view_id"])
        except feishu.FeishuError as exc:
            delay = next(delays, None)
            if exc.code != _NAME_DUPLICATED or delay is None:
                raise
            _sleep(delay)


def _first_grid(views: list[dict[str, Any]]) -> dict[str, Any]:
    found = next((v for v in views if v.get("view_type") == "grid"), None)
    if not found:
        raise KeyError("表里没有表格视图")
    return found


def _rename(view: dict[str, Any], name: str) -> str | None:
    """已经叫这个名字就不改名（重试、新表建表时就叫这个名字）。"""
    return None if view.get("view_name") == name else name


def _named(
    views: list[dict[str, Any]], view_type: str, name: str, skip: str | None = None
) -> str | None:
    return next(
        (
            v["view_id"]
            for v in views
            if v.get("view_type") == view_type
            and v.get("view_name") == name
            and v["view_id"] != skip
        ),
        None,
    )


def _gallery(views: list[dict[str, Any]]) -> str | None:
    """「看图」画册视图；没有叫这个名字的就用第一个画册视图。"""
    return _named(views, "gallery", GALLERY_VIEW) or next(
        (v["view_id"] for v in views if v.get("view_type") == "gallery"), None
    )


def _candidate_boards(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """候选表里程序管的画册（按表里的先后）：叫「看图」「全部画册」「已选中」「待选」的；一个都没有时用第一个画册
    （关着默认视图时建的「看图」被人改过名），店铺画册「N店已选」和地毯那一套（「地毯…」，rug_tables）不算。"""
    boards = [
        v
        for v in views
        if v.get("view_type") == "gallery"
        and not str(v.get("view_name") or "").endswith(STORE_BOARD_SUFFIX)
        and not str(v.get("view_name") or "").startswith(RUG_BOARD_PREFIX)
    ]
    named = [v for v in boards if v.get("view_name") in _BOARD_NAMES]
    return named or boards[:1]


def _rename_boards(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    plan: list[tuple[dict[str, Any], str]],
    filters: dict[str, dict[str, Any] | None],
) -> None:
    """已有的画册按 plan [(视图, 目标名字)] 的先后依次改名、改成 filters 里那个名字的筛选（None 只改名）：前一个让出的名字正好给
    后一个（之前的「已选中」改成「全部画册」，之前的「待选」改成「已选中」）。目标名字被排在后面、还没改的画册占着时
    （人在飞书里拖过视图的先后）依次改不过去：先都改成临时名字，再改成目标名字。"""
    held = {view.get("view_name"): i for i, (view, _name) in enumerate(plan)}
    if any(held.get(name, -1) > i for i, (_view, name) in enumerate(plan)):
        for i, (view, name) in enumerate(plan):
            if view.get("view_name") != name:
                temp = f"{name}（调整中 {i + 1}）"
                _patch(api, info, table_id, view["view_id"], name=temp)
                view["view_name"] = temp
    for view, name in plan:
        _patch(
            api,
            info,
            table_id,
            view["view_id"],
            name=_rename(view, name),
            filter_info=filters[name],
        )
        view["view_name"] = name


def ensure_store_boards(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    *,
    state_field: str,
    layout: Layout,
    order_field: str | None = None,
    resort: bool = False,
    fields: list[dict[str, Any]] | None = None,
    existing: list[dict[str, Any]] | None = None,
    refilter: bool = True,
) -> dict[str, str]:
    """layout.stores 里每家店一个画册「N店已选」（视图版本 7）：按名字认已有的、没有就在最后建，筛选写成这家店那一列
    勾着且选款结果不为空（视图版本 11，store_conditions，不看公式列；layout 带店铺键时写成店铺键包含「N店」，
    key_conditions）；refilter=False 时已有的画册不重写筛选（人手改过的不改回），只给新建的写；给了 order_field 时新建的
    按它升序排（resort 时都重设）。卡片和封面不在这里摆（交给 apply_layout，见 Layout.store_galleries）。表里还没有的
    店铺列跳过。返回 {"store:<列名>": view_id}。"""
    if not layout.stores:
        return {}
    if fields is None:
        fields = list_fields(api, info, table_id)
    if existing is None:
        existing = list_views(api, info, table_id)
    # 没有选款结果这一列时 KeyError（什么都没动）
    _field(fields, state_field)
    by_name = {f["field_name"]: f for f in fields}
    out: dict[str, str] = {}
    for column in layout.stores:
        if column not in by_name:
            continue
        name = store_board_name(column)
        view_id = _named(existing, "gallery", name)
        created = view_id is None
        if view_id is None:
            view_id = _create(api, info, table_id, name, "gallery")
            existing.append({"view_id": view_id, "view_name": name, "view_type": "gallery"})
        if created or refilter:
            set_filter(api, info, table_id, view_id, board_conditions(layout, column, state_field))
        if order_field and (resort or created):
            set_sort(api, info, table_id, view_id, order_field)
        out[store_key(column)] = view_id
    return out


def ensure_galleries(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    wanted: list[tuple[str, str, dict[str, Any] | None, list[list[Any]] | None]],
    *,
    order_field: str | None = None,
) -> dict[str, str]:
    """按名字认这几个画册，没有就在最后建：wanted = [(id 的键, 画册名, v1 筛选 filter_info 或 None, v3 筛选条件或 None)]。
    新建的写上筛选、按 order_field 升序排；已有的不重写筛选（人手改过的不改回，同店铺画册 refilter=False）。卡片和封面
    不在这里摆（交给 apply_layout）。返回 {键: view_id}。"""
    existing = list_views(api, info, table_id)
    out: dict[str, str] = {}
    for key, name, filter_info, conditions in wanted:
        view_id = _named(existing, "gallery", name)
        if view_id is None:
            view_id = _create(api, info, table_id, name, "gallery")
            existing.append({"view_id": view_id, "view_name": name, "view_type": "gallery"})
            if filter_info is not None:
                _patch(api, info, table_id, view_id, filter_info=filter_info)
            if conditions is not None:
                set_filter(api, info, table_id, view_id, conditions)
            if order_field:
                set_sort(api, info, table_id, view_id, order_field)
        out[key] = view_id
    return out


def ensure_candidate_views(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    *,
    state_field: str,
    all_options: list[str],
    picked_option: str,
    pending_option: str,
    layout: Layout,
    order_field: str | None = None,
    resort: bool = True,
    original: tuple[str, str] | None = None,
    pick_help: str = "",
) -> dict[str, str]:
    """候选表的默认视图（视图版本 9）：第一个表格视图「全部」（去掉筛选），画册「全部画册」（选款结果是 all_options 之一）、
    「已选中」（公式列算已选，picked_conditions；没有公式列时是 picked_option）、「待选」（pending_option，给了 original
    时再加上原图案行，见 pending_filter），按这个先后排：有公式列的先建好 / 改对它（ensure_pick_field，pick_help 是
    列说明）。已有的画册按表里的先后依次分给这三个名字、
    就地改名改筛选，缺的在最后补建（见模块说明）；之前那一套最后的表格「全部」先删掉。再按 layout.stores 每家店一个
    画册（ensure_store_boards）。给了 order_field 时新建的视图都按它升序排，resort 为真时都重设（已经按「排序」排好的
    不用）；最后按 layout 摆「全部」的列（「排序」列由 layout.hidden 藏起来）、画册的卡片（layout.boards() /
    store_cards）和封面。返回 {all, all_gallery, picked, pending, "store:<列名>"…}。
    可以重复执行，做到一半失败的下一次照同样的分配接着做。"""
    fields = ensure_pick_field(
        api,
        info,
        table_id,
        fields=list_fields(api, info, table_id),
        state_field=state_field,
        picked_option=picked_option,
        pending_option=pending_option,
        layout=layout,
        help_text=pick_help,
    )
    state = _field(fields, state_field)
    views = list_views(api, info, table_id)
    grid = _first_grid(views)
    first = grid["view_id"]
    # 之前那一套最后的表格「全部」：第一个表格要叫这个名字，先删掉它
    for view in views:
        if (
            view["view_id"] != first
            and view.get("view_type") == "grid"
            and view.get("view_name") == ALL_VIEW
        ):
            _delete(api, info, table_id, view["view_id"])
    _patch(
        api, info, table_id, first, name=_rename(grid, ALL_VIEW), filter_info=NO_FILTER
    )
    # 有公式列时「已选中」在 v1 里只改名，筛选另用 v3 写（v1 写不了公式列的条件）
    filters: dict[str, dict[str, Any] | None] = {
        ALL_GALLERY_VIEW: any_option(state, all_options),
        PICKED_VIEW: None if layout.pick_field else is_option(state, picked_option),
        PENDING_VIEW: pending_filter(
            fields,
            state_field=state_field,
            pending_option=pending_option,
            original=original,
        ),
    }
    plan = list(zip(_candidate_boards(views), CANDIDATE_BOARDS))
    _rename_boards(api, info, table_id, plan, filters)
    ids = {name: view["view_id"] for view, name in plan}
    created: set[str] = set()
    for name in CANDIDATE_BOARDS[len(plan) :]:
        ids[name] = _create(api, info, table_id, name, "gallery")
        created.add(ids[name])
        _patch(api, info, table_id, ids[name], filter_info=filters[name])
    if layout.pick_field:
        set_filter(api, info, table_id, ids[PICKED_VIEW], picked_conditions(layout))
    if order_field:
        for view_id in (first, *(ids[name] for name in CANDIDATE_BOARDS)):
            if resort or view_id in created:
                set_sort(api, info, table_id, view_id, order_field)
    stores = ensure_store_boards(
        api,
        info,
        table_id,
        state_field=state_field,
        layout=layout,
        order_field=order_field,
        resort=resort,
        fields=fields,
        existing=views,
    )
    apply_layout(
        api,
        info,
        table_id,
        layout,
        grids=(first,),
        galleries={
            **dict(zip((ids[name] for name in CANDIDATE_BOARDS), layout.boards())),
            **layout.store_galleries(stores),
        },
        fields=fields,
    )
    return {
        "all": first,
        "all_gallery": ids[ALL_GALLERY_VIEW],
        "picked": ids[PICKED_VIEW],
        "pending": ids[PENDING_VIEW],
        **stores,
    }


def set_pending_filter(
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    view_id: str,
    *,
    state_field: str,
    pending_option: str,
    original: tuple[str, str] | None = None,
    fields: list[dict[str, Any]] | None = None,
) -> None:
    """只改候选表画册「待选」的筛选（视图版本 6、7 的表升到 8：带上原图案行，见 pending_filter）。"""
    if fields is None:
        fields = list_fields(api, info, table_id)
    _patch(
        api,
        info,
        table_id,
        view_id,
        filter_info=pending_filter(
            fields,
            state_field=state_field,
            pending_option=pending_option,
            original=original,
        ),
    )


# 「选中的款」之前那一套里排在画册后面的两个表格视图：升级时删掉，三个状态视图要排在画册后面重建
_OLD_SELECTED_GRIDS = (LISTED_VIEW, ALL_VIEW)


def ensure_selected_views(
    api: feishu.Client,
    info: dict[str, Any],
    *,
    state_field: str,
    pending_options: list[str],
    in_progress_option: str,
    listed_option: str,
    layout: Layout,
    order_field: str | None = None,
    resort: bool = True,
) -> dict[str, str]:
    """「选中的款」五个视图（视图版本 2）：第一个表格视图「全部」（去掉筛选）、画册「看图」、表格「待上架」（上架状态是
    pending_options 之一或为空，「看图」也这样筛）、「上架中」（in_progress_option）、「已上架」（listed_option），按这个
    先后排；之前那一套就地改（见模块说明）。三个选项表里都要有，没有的报 KeyError（什么都还没改）。给了 order_field 时
    三个状态视图和新建的画册都按它升序排，resort 为真时五个都重设（之前那一套已经排好的不用）；最后按 layout 摆四个表格
    视图的列（「排序」列由 layout.hidden 藏起来），画册的卡片不动。返回 {all, gallery, pending, in_progress, listed}。
    可以重复执行，做到一半失败的下一次接着做。"""
    table_id = info["table_id"]
    fields = list_fields(api, info, table_id)
    state = _field(fields, state_field)
    filters = {
        TO_LIST_VIEW: any_or_empty(state, pending_options),
        IN_PROGRESS_VIEW: is_option(state, in_progress_option),
        LISTED_VIEW: is_option(state, listed_option),
    }
    views = list_views(api, info, table_id)
    grid = _first_grid(views)
    first = grid["view_id"]
    if grid.get("view_name") != ALL_VIEW:
        # 之前那一套：先删掉后面的「已上架」「全部」（删在第一个表格改名之前，做到一半失败的下一次还认得出来）
        stale = [
            v
            for v in views
            if v["view_id"] != first
            and v.get("view_type") == "grid"
            and v.get("view_name") in _OLD_SELECTED_GRIDS
        ]
        for view in stale:
            _delete(api, info, table_id, view["view_id"])
        views = [v for v in views if v not in stale]
    _patch(
        api, info, table_id, first, name=_rename(grid, ALL_VIEW), filter_info=NO_FILTER
    )
    created: set[str] = set()
    gallery = _gallery(views)
    if not gallery:
        gallery = _create(api, info, table_id, GALLERY_VIEW, "gallery")
        created.add(gallery)
    _patch(api, info, table_id, gallery, filter_info=filters[TO_LIST_VIEW])
    ids = {"all": first, "gallery": gallery}
    for key, name in (
        ("pending", TO_LIST_VIEW),
        ("in_progress", IN_PROGRESS_VIEW),
        ("listed", LISTED_VIEW),
    ):
        view_id = _named(views, "grid", name, skip=first)
        if not view_id:
            view_id = _create(api, info, table_id, name, "grid")
        # 三个状态视图都当新的排（上一次建了、没来得及设排序的也补上）
        created.add(view_id)
        _patch(api, info, table_id, view_id, filter_info=filters[name])
        ids[key] = view_id
    if order_field:
        for view_id in ids.values():
            if resort or view_id in created:
                set_sort(api, info, table_id, view_id, order_field)
    apply_layout(
        api,
        info,
        table_id,
        layout,
        grids=(first, ids["pending"], ids["in_progress"], ids["listed"]),
        fields=fields,
    )
    return ids


def link(
    url: str | None, *, table_id: str | None = None, view_id: str | None = None
) -> str | None:
    """表格链接加上 table= / view=（已经带着 table= 时只补 view=）。"""
    if not url:
        return url
    parts = []
    if table_id and "table=" not in url:
        parts.append(f"table={table_id}")
    if view_id:
        parts.append(f"view={view_id}")
    if not parts:
        return url
    return url + ("&" if "?" in url else "?") + "&".join(parts)
