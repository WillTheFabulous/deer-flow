"""对话框查款（2026-11-12，feature-plans/pod-chat-lookup）：飞书 POD 单聊里发一个编号，回一张信息卡。

- 认得的编号（resolve）：货号（已上架的款 / 本机底账 / 领了号还没上架的 store_listings，各店前缀都认、不分大小写）、
  素材 IMG…、任务 S…、套图 SS…、批次 B…、Temu 商品 ID（9 位以上数字：「Temu 商品 ID」列、底账 monitor.platformItemId）。
  认不出的货号 / 商品 ID 多写一句：已上架的款只认 mooya 底账，妙手里人工上的要运维在 mooya 回填才有（2026-11-13）。
- 货号卡（product_view）：店、上架、Temu 状态、来源（流水线的素材和任务 / 精作款）；动销（底账 monitor 块，订单没同步的店用人填的
  销量列）；图案（「下载图案」）、规格图案；套图（流水线款最近一套的下载链接，精作款的上架图包）；所在表格（直达那一行）、候选表。
- 素材卡：只上了一家店时就是那个货号的卡；几家店时每家一行（货号、流水线环节、动销），没上架的写到哪一环了。
  任务卡：状态、出图 / 待选 / 选中 / 套图数、上传人，已上架的款各一行（货号、动销），候选表。套图、批次转到素材、任务。
- 入口：频道拦截单聊里的裸编号（`podctl lookup <编号> --card`，回复这张卡）；人设用 `--to-me`，发给沙箱里发消息的人
  （DEERFLOW_CHANNEL_USER_ID）。
- 地毯（2026-12-18，feature-plans/pod-rug）：地毯货号（地毯店前缀，如 DTA0001）照样认，货号卡标「品类：地毯」、规格图写
  「地毯规格图暂不支持」，套图是地毯素材的那一套；素材卡里原图和它扩出来的地毯款互相写一句。
"""

from __future__ import annotations

import re
from typing import Any

from . import images, labels, listed_table, notify, pattern_jpg, rug, scenes, size_packs, stores, trace
from .context import Ctx
from .util import clip, loads

SUPPORTED = "货号（如 FLR0381）、素材 IMG…、任务 S…、套图 SS…、批次 B…、Temu 商品 ID"
#: 已上架的款只认 mooya 底账：妙手里人工上的（没经 mooya「上架到 Temu」）要运维在 mooya 跑回填脚本才进来
NOT_IN_LEDGER = "还没上架、写错了，或是在妙手里人工上的、还没补进 mooya 底账（找运维在 mooya 回填）"
ASSET_RE = re.compile(r"IMG\d+", re.I)
SEED_RE = re.compile(r"S\d+", re.I)
SET_RE = re.compile(r"SS\d+", re.I)
BATCH_RE = re.compile(r"B\d+", re.I)
GOODS_RE = re.compile(r"\d{9,20}")
# 货号可以带两位店号开头（5店 / 6店精作款 05MT0001），和网关快捷查询的 _QUICK_CODE 一致
CODE_RE = re.compile(r"\d{0,2}[A-Za-z]{2,8}\d{2,8}")
# 「查 FLR0381」「查一下 IMG00325」：前面的这几个字去掉
_ASK_RE = re.compile(r"^(?:查一下|查询|查查|查|找一下|找)\s*")
# 卡片上最多几个链接按钮、任务卡最多列几款
MAX_LINKS = 6
TASK_ITEMS = 10


def token(text: str) -> str:
    """消息里的编号：去掉空白和前面的「查 / 查询 / 找」。"""
    return _ASK_RE.sub("", (text or "").strip()).strip()


def is_token(text: str) -> bool:
    """整条消息是不是一个编号（频道只拦截这种，别的话照旧交给人设）。"""
    value = token(text)
    return bool(GOODS_RE.fullmatch(value) or CODE_RE.fullmatch(value))


# ---------------------------------------------------------------- 认编号


def _one(ctx: Ctx, sql: str, value: str) -> str | None:
    row = ctx.db.q1(sql, (value,))
    return str(row[0]) if row else None


def resolve_code(ctx: Ctx, value: str) -> str | None:
    """货号的规范写法（FLow0009 这种大小写混写的照库里的）：已上架的款、领了号的店铺记录。"""
    table = "listed_rows" if listed_table.source_mooya(ctx) else "listed_products"
    return _one(ctx, f"SELECT code FROM {table} WHERE UPPER(code) = UPPER(?)", value) or _one(
        ctx, "SELECT code FROM store_listings WHERE UPPER(code) = UPPER(?) ORDER BY updated_at DESC", value
    )


def _goods_code(ctx: Ctx, value: str) -> str | None:
    """Temu 商品 ID → 货号：「Temu 商品 ID」列，或底账 monitor 里的 platformItemId。"""
    table = "listed_rows" if listed_table.source_mooya(ctx) else "listed_products"
    found = _one(ctx, f"SELECT code FROM {table} WHERE temu_product_id = ?", value)
    if found or table != "listed_rows":
        return found
    for row in ctx.db.q("SELECT code, ledger_json FROM listed_rows WHERE ledger_json LIKE ?", (f"%{value}%",)):
        monitor = (loads(row["ledger_json"], {}) or {}).get("monitor") or {}
        if str(monitor.get("platformItemId") or "") == value:
            return str(row["code"])
    return None


def resolve(ctx: Ctx, text: str) -> dict[str, Any] | None:
    """认编号：{kind: code / asset / seed / set / batch, id}；认不出、库里没有返回 None。"""
    value = token(text)
    upper = value.upper()
    if SET_RE.fullmatch(value):
        asset_id = _one(ctx, "SELECT asset_id FROM scene_sets WHERE set_id = ?", upper)
        return {"kind": "set", "id": upper, "asset_id": asset_id} if asset_id else None
    if ASSET_RE.fullmatch(value):
        found = _one(ctx, "SELECT asset_id FROM assets WHERE asset_id = ?", upper)
        return {"kind": "asset", "id": found} if found else None
    if SEED_RE.fullmatch(value):
        found = _one(ctx, "SELECT seed_id FROM seeds WHERE seed_id = ?", upper)
        return {"kind": "seed", "id": found} if found else None
    if BATCH_RE.fullmatch(value):
        seed_id = _one(
            ctx,
            "SELECT f.seed_id FROM batches b JOIN families f"
            " ON f.family_id = b.family_id AND f.family_version = b.family_version WHERE b.batch_id = ?",
            upper,
        )
        return {"kind": "batch", "id": upper, "seed_id": seed_id} if seed_id else None
    if GOODS_RE.fullmatch(value):
        code = _goods_code(ctx, value)
        return {"kind": "code", "id": code, "goods_id": value} if code else None
    if CODE_RE.fullmatch(value):
        code = resolve_code(ctx, value)
        return {"kind": "code", "id": code} if code else None
    return None


# ---------------------------------------------------------------- 文字


def _when(ctx: Ctx, value: Any) -> str:
    from . import digest  # 时间格式和动销卡片一样，用时再导入

    return digest._clock(ctx, digest._parse_time(value))


def _num(value: Any) -> str:
    from . import digest  # 同上

    return digest._day_text(value)


def _store_label(ctx: Ctx, item: dict[str, Any]) -> str:
    from . import digest  # 同上

    name = digest._store_name(item)
    if name and name != item.get("store_key"):
        return name
    try:
        return stores.get(ctx, str(item.get("store_key"))).column
    except Exception:  # noqa: BLE001 - 配置里没有这家店（mooya 那边的店）就写 key
        return str(item.get("store_key") or "")


def sales_lines(ctx: Ctx, item: dict[str, Any]) -> list[str]:
    """动销几行：订单同步上了的店按底账 monitor 写，没同步的写人填的销量列，都没有写一句没有数据。"""
    monitor = listed_table.monitor_of(item)
    if monitor.get("ordersSynced"):
        if not monitor.get("firstOrderAt"):
            return ["- 动销：还没出单"]
        bits = [f"首单 {_when(ctx, monitor['firstOrderAt'])}"]
        if monitor.get("firstSaleDays") is not None:
            bits.append(f"上架后 {_num(monitor['firstSaleDays'])} 天")
        if monitor.get("lastOrderAt"):
            bits.append(f"最近一单 {_when(ctx, monitor['lastOrderAt'])}")
        lines = ["- 动销：" + "，".join(bits)]
        sold = []
        if monitor.get("unitsTotal") is not None:
            sold.append(f"累计 {int(monitor['unitsTotal'])} 件" + (
                f" / {int(monitor['ordersTotal'])} 单" if monitor.get("ordersTotal") is not None else ""
            ))
        for key, label in (("units7d", "近 7 天"), ("units30d", "近 30 天")):
            if monitor.get(key) is not None:
                sold.append(f"{label} {int(monitor[key])} 件")
        if monitor.get("revenue") is not None:
            sold.append(f"销售额 {float(monitor['revenue']):.2f}")
        if sold:
            lines.append("- 销量：" + "，".join(sold))
        after = int(monitor.get("afterSalesUnits") or 0)
        cancels = int(monitor.get("cancelUnits") or 0)
        if after or cancels:
            reasons = listed_table._reasons_text(monitor.get("reasons"))
            lines.append(f"- 售后 {after} 件" + (f"（{reasons}）" if reasons else "") + f"，取消 {cancels} 件")
        return lines
    human = [
        f"{label} {item[key]}{unit}"
        for key, label, unit in (
            ("sales_total", "累计", " 件"),
            ("sales_7d", "近 7 天", " 件"),
            ("revenue_total", "销售额", ""),
        )
        if item.get(key) not in (None, "")
    ]
    if human:
        on = f"（{item['data_updated_on']} 填）" if item.get("data_updated_on") else ""
        return ["- 销量（人填）：" + "，".join(human) + on]
    return ["- 动销：这家店的订单还没同步，没有数据"]


def sales_brief(ctx: Ctx, item: dict[str, Any]) -> str:
    """任务卡、素材卡里每款一句的动销。"""
    monitor = listed_table.monitor_of(item)
    if monitor.get("ordersSynced"):
        if not monitor.get("firstOrderAt"):
            return "还没出单"
        units = monitor.get("unitsTotal")
        return f"首单 {_when(ctx, monitor['firstOrderAt'])}" + (f"，累计 {int(units)} 件" if units is not None else "")
    if item.get("sales_total") not in (None, ""):
        return f"累计 {item['sales_total']} 件（人填）"
    return "订单没同步"


def _pack_line(code: str, pack: dict[str, Any] | None, *, rug_code: bool = False) -> str:
    state = (pack or {}).get("state")
    if rug_code or state == size_packs.SKIPPED:
        return f"- 规格图：{size_packs.RUG_REASON if rug_code else (pack or {}).get('last_error') or size_packs.RUG_REASON}"
    if state == "ok":
        return f"- 规格图：{size_packs.method_text(pack)}"
    if state in size_packs.PENDING_STATES:
        return "- 规格图：在做"
    if state == "gave_up":
        return f"- 规格图：没做成（{clip((pack or {}).get('last_error') or '', 40)}）；发「规格图 {code}」再试"
    if state == "none":
        return "- 规格图：这款没有图案，做不了"
    return f"- 规格图：还没做；发「规格图 {code}」做一份"


def _scene_line(ctx: Ctx, asset_id: str, links: list[tuple[str, str, str]]) -> str:
    row = scenes.latest_sets(ctx, [asset_id]).get(asset_id)
    if not row:
        return "- 套图：还没出"
    text = scenes.STATUS_LABELS.get(row["status"], row["status"])
    if row["status"] in scenes.OK_FINAL and row.get("actual"):
        text += f" {row['actual']} 张"
    if row["status"] in scenes.OK_FINAL and row.get("export_url"):
        links.append(("下载套图", row["export_url"], "default"))
    return f"- 套图：{text}（{row['set_id']}）"


def _pattern_line(item: dict[str, Any], links: list[tuple[str, str, str]]) -> str:
    link = item.get("pattern") or {}
    if link.get("state") == "ok" and link.get("url"):
        links.append(("下载图案", link["url"], "primary"))
        return "- 图案：有，点「下载图案」"
    if link.get("state") == "none":
        return "- 图案：没有（对不上图案管线任务的老款）"
    return "- 图案：链接还没签好（下一次表格同步就有）"


# ---------------------------------------------------------------- 各种卡


def product_view(ctx: Ctx, code: str) -> dict[str, Any]:
    """货号卡（已上架的款）；领了号还没上架的转素材卡。"""
    from . import candidates  # 候选表依赖本模块的上游，用时再导入

    found = listed_table.rows(ctx, code=code)
    if not found:
        listing = ctx.db.q1("SELECT asset_id FROM store_listings WHERE code = ?", (code,))
        if listing:
            return asset_view(ctx, listing["asset_id"], focus=code)
        return missing(code)
    item = found[0]
    store = _store_label(ctx, item)
    rug_code = listed_table.category_of(ctx, item) == stores.CATEGORY_RUG
    links: list[tuple[str, str, str]] = []
    head = [f"店：{store}"]
    if item.get("listed_at"):
        head.append(f"上架 {_when(ctx, item['listed_at'])}")
    if item.get("temu_status"):
        head.append(f"Temu {item['temu_status']}")
    goods = item.get("temu_product_id") or listed_table.monitor_of(item).get("platformItemId")
    if goods:
        head.append(f"商品 ID {goods}")
    lines = ["- " + "，".join(head)]
    if rug_code:
        lines.append(f"- 品类：{stores.CATEGORY_LABELS[stores.CATEGORY_RUG]}")
    if item.get("title"):
        lines.append(f"- 标题：{clip(item['title'], 80)}")
    asset_id = item.get("asset_id")
    if asset_id:
        task = labels.task(ctx, asset_id)
        lines.append(f"- 素材：{labels.asset(ctx, asset_id)}" + (f"（{task}）" if task else ""))
    else:
        lines.append("- 精作款（mooya 交付工作台上做的）")
    lines += sales_lines(ctx, item)
    lines.append(_pattern_line(item, links))
    pack = item.get("sizes") or size_packs.get(ctx, code)
    lines.append(_pack_line(code, pack, rug_code=rug_code))
    if not rug_code and (pack or {}).get("state") == "ok" and pack.get("url"):
        links.append(("规格图案", pack["url"], "default"))
    if asset_id:
        lines.append(_scene_line(ctx, asset_id, links))
    else:
        package = (item.get("snapshot") or {}).get("package") or {}
        if package.get("url"):
            links.append(("上架图包", package["url"], "default"))
            lines.append("- 上架图包：有，点「上架图包」")
    try:
        table = listed_table.table_link(ctx, item)
    except Exception:  # noqa: BLE001 - 表格链接拿不到就不放
        table = None
    if table:
        lines.append(f"- 所在表格：{table[0]}")
        links.append(("打开表格", table[1], "default"))
    seed_id = item.get("seed_id") or (labels.seed_of(ctx, asset_id) if asset_id else None)
    if seed_id:
        candidate = candidates.table_link(ctx, seed_id)
        if candidate:
            links.append(("候选表", candidate, "default"))
    return {
        "found": True,
        "kind": "code",
        "id": code,
        "title": f"{code}｜{store}",
        "lines": lines,
        "links": links,
        "_thumb": ("row", item),
    }


def asset_view(ctx: Ctx, asset_id: str, *, focus: str | None = None) -> dict[str, Any]:
    """素材卡：只有一个上架了的货号时就是它的货号卡；否则每家店一行，加图案、套图、候选表。"""
    from . import candidates  # 同上

    table = "listed_rows" if listed_table.source_mooya(ctx) else "listed_products"
    listed = {r["code"]: dict(r) for r in ctx.db.q(f"SELECT code FROM {table} WHERE asset_id = ?", (asset_id,))}
    listings = stores.rows(ctx, asset_ids=[asset_id], active=False)
    if len(listed) == 1 and not focus and len(listings) <= 1:
        return product_view(ctx, next(iter(listed)))
    task = labels.task(ctx, asset_id)
    decision = _one(ctx, "SELECT human_decision FROM assets WHERE asset_id = ?", asset_id)
    lines = [
        f"- 任务：{task or '查不到'}",
        "- 选款：" + {"approved": "选中了", "rejected": "没选中", "needs_changes": "要修改"}.get(decision or "", "还没定"),
    ]
    lines += _rug_lines(ctx, asset_id)
    stages = {r["store_key"]: r for r in trace.rows(ctx, asset_id)}
    items = {code: (listed_table.rows(ctx, code=code) or [None])[0] for code in listed}
    for listing in listings:
        code = listing.get("code")
        store = _store_label(ctx, {"store_key": listing["store_key"]})
        item = items.get(code) if code else None
        if item:
            text = f"{code}，{sales_brief(ctx, item)}"
        else:
            stage = stages.get(listing["store_key"])
            where = trace.LABELS.get(stage["stage"], stage["stage"]) if stage else listing["state"]
            text = f"{code or '还没领号'}，{where}"
        lines.append(f"- {store}：{text}")
    links: list[tuple[str, str, str]] = []
    # 「下载图案」：「选中的款」那一行签的；没签到用已上架那几行的（同一张图）
    selected = ctx.db.q1("SELECT url FROM pattern_links WHERE kind = 'selected' AND key = ? AND state = 'ok'", (asset_id,))
    pattern_url = selected["url"] if selected else None
    for item in items.values():
        link = (item or {}).get("pattern") or {}
        if not pattern_url and link.get("state") == "ok":
            pattern_url = link.get("url")
    if pattern_url:
        links.append(("下载图案", pattern_url, "primary"))
    lines.append(_scene_line(ctx, asset_id, links))
    for code, item in items.items():
        if item is None:
            continue
        try:
            found = listed_table.table_link(ctx, item)
        except Exception:  # noqa: BLE001 - 同上
            found = None
        if found:
            links.append((f"打开表格 {code}", found[1], "default"))
    seed_id = labels.seed_of(ctx, asset_id)
    candidate = candidates.table_link(ctx, seed_id) if seed_id else None
    if candidate:
        links.append(("候选表", candidate, "default"))
    return {
        "found": True,
        "kind": "asset",
        "id": asset_id,
        "title": f"{focus}｜{labels.asset(ctx, asset_id)}" if focus else labels.asset(ctx, asset_id),
        "lines": lines,
        "links": links,
        "_thumb": ("asset", asset_id),
    }


def _rug_lines(ctx: Ctx, asset_id: str) -> list[str]:
    """素材卡上原图和地毯款互相指一句：地毯素材写它从哪张原图扩出来的，原图写它扩出来的地毯款（撤掉了的注明）。"""
    if rug.is_rug_asset(ctx, asset_id):
        source = rug.source_of(ctx, asset_id)
        return [f"- 品类：地毯（从 {labels.asset(ctx, source)} 扩成 2:3）"] if source else ["- 品类：地毯"]
    made = rug.rug_asset_of(ctx, asset_id)
    if not made:
        return []
    revoked = _one(ctx, "SELECT human_decision FROM assets WHERE asset_id = ?", made) == "rejected"
    return [f"- 地毯款：{labels.asset(ctx, made)}" + ("（已撤掉）" if revoked else f"（发 {made} 看）")]


def task_view(ctx: Ctx, seed_id: str, *, via: str | None = None) -> dict[str, Any]:
    """任务卡：状态、出图 / 待选 / 选中 / 套图、上传人；已上架的款每款一行（最多 TASK_ITEMS 款）；候选表。"""
    from . import candidates, tasks  # 任务列表、候选表依赖本模块的上游，用时再导入

    summary = next((t for t in tasks.summaries(ctx, view="all", query=seed_id) if t["seed_id"] == seed_id), None) or {}
    counts = summary.get("counts") or {}
    lines = []
    if via:
        lines.append(f"- {via} 是这个任务的")
    if summary.get("status_label"):
        lines.append(f"- 状态：{summary['status_label']}")
    if counts:
        lines.append(
            f"- 出图 {counts.get('images', 0)} 张，待选 {counts.get('pending_selection', 0)}，"
            f"选中 {counts.get('approved', 0)}，套图出完 {counts.get('scenes_done', 0)} 款"
        )
    uploader = ctx.db.q1(
        "SELECT u.name FROM seed_uploaders s JOIN uploaders u ON u.open_id = s.open_id WHERE s.seed_id = ?", (seed_id,)
    )
    if uploader and uploader["name"]:
        lines.append(f"- 上传：{uploader['name']}")
    table = "listed_rows" if listed_table.source_mooya(ctx) else "listed_products"
    codes = [r["code"] for r in ctx.db.q(f"SELECT code FROM {table} WHERE seed_id = ? ORDER BY listed_at", (seed_id,))]
    if codes:
        lines.append(f"- 已上架 {len(codes)} 款：")
        for code in codes[:TASK_ITEMS]:
            item = (listed_table.rows(ctx, code=code) or [None])[0]
            if item:
                lines.append(f"  - {code} {_store_label(ctx, item)}：{sales_brief(ctx, item)}")
        if len(codes) > TASK_ITEMS:
            lines.append(f"  - 另 {len(codes) - TASK_ITEMS} 款，发货号看每一款")
    else:
        lines.append("- 还没有上架的款")
    links: list[tuple[str, str, str]] = []
    candidate = candidates.table_link(ctx, seed_id)
    if candidate:
        links.append(("候选表", candidate, "primary"))
    return {
        "found": True,
        "kind": "seed",
        "id": seed_id,
        "title": labels.task(ctx, seed_id) or seed_id,
        "lines": lines,
        "links": links,
    }


def missing(text: str, *, what: str | None = None) -> dict[str, Any]:
    """没找到：what 是「货号」/「商品 ID」时多写一句为什么已上架的款里会没有（只认 mooya 底账）。"""
    lines = [f"没找到「{text}」。可以发：{SUPPORTED}"]
    if what:
        lines.append(f"- 已上架的款（mooya 底账）里没有这个{what}：{NOT_IN_LEDGER}")
    return {
        "found": False,
        "kind": None,
        "id": text,
        "title": "没找到",
        "lines": lines,
        "links": [],
    }


def _listed_kind(value: str) -> str | None:
    """认不出的编号是不是货号 / Temu 商品 ID（IMG、SS 那几种不算）。"""
    if GOODS_RE.fullmatch(value):
        return "商品 ID"
    if CODE_RE.fullmatch(value) and not (SET_RE.fullmatch(value) or ASSET_RE.fullmatch(value)):
        return "货号"
    return None


def find(ctx: Ctx, text: str) -> dict[str, Any]:
    """查一个编号：认出来按类型出卡（套图、批次转到素材、任务），认不出给提示。"""
    hit = resolve(ctx, text)
    if hit is None:
        value = token(text)
        return missing(value, what=_listed_kind(value))
    if hit["kind"] == "code":
        return product_view(ctx, hit["id"])
    if hit["kind"] in ("asset", "set"):
        return asset_view(ctx, hit.get("asset_id") or hit["id"])
    if hit["kind"] == "batch":
        return task_view(ctx, hit["seed_id"], via=hit["id"])
    return task_view(ctx, hit["id"])


# ---------------------------------------------------------------- 卡片与发送


def _thumb(ctx: Ctx, view: dict[str, Any]) -> list[tuple[str, str]] | None:
    """卡片上的图案缩略图（JPG 做好了读 JPG）；读不到、传不上就不放。"""
    kind, ref = view.get("_thumb") or (None, None)
    try:
        if kind == "row":
            made = pattern_jpg.file_for_row(ctx, ref)
            data = made["data"] if made else None
        elif kind == "asset":
            data = pattern_jpg.read_stored(ctx, pattern_jpg.sign_target(ctx, scenes.pattern_path(ctx, ref)))
        else:
            data = None
        if not data:
            return None
        key = notify.upload_image(ctx, images.thumbnail_jpeg(data), f"{view['id']}.jpg")
    except Exception:  # noqa: BLE001 - 缩略图拿不到不挡卡片
        return None
    return [(key, f"图案 {view['id']}")] if key else None


def card(ctx: Ctx, view: dict[str, Any]) -> dict[str, Any]:
    return notify.pod_card(
        view["title"],
        view["lines"],
        level="normal" if view.get("found") else "attention",
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
        links=view["links"][:MAX_LINKS] or None,
        images=_thumb(ctx, view) if view.get("found") else None,
    )


def public(view: dict[str, Any]) -> dict[str, Any]:
    """命令输出：去掉内部用的键，链接写成 {label, url}。"""
    out = {k: v for k, v in view.items() if not k.startswith("_") and k != "links"}
    out["links"] = [{"label": label, "url": url} for label, url, _kind in view.get("links") or []]
    return out


def send(ctx: Ctx, view: dict[str, Any], open_id: str) -> dict[str, Any]:
    """把这张卡发到这个人和机器人的单聊（人设 --to-me / 运维 --send-to）。"""
    built = card(ctx, view)
    fallback = "\n".join([view["title"], *view["lines"]])
    return notify.send_pod_card(ctx, built, fallback, to=("open_id", open_id))
