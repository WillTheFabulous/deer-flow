"""精简通知（notify.style: brief，2026-11-10）：飞书里只推动销，不再汇报每个任务怎么样了。

- 新动销（`flush_first_sales`）：底账里某款的 `monitor.firstOrderAt` 从空变成有，且首单时间在
  `notify.sales.fresh_hours`（缺省 36）小时以内。每款一张卡（店、首单、动销天数、件数，所在表格，图案缩略图，
  规格图怎么做的，「下载图案」「规格图案」「打开表格」按钮），随后一条图案原图文件（JPG）、一个规格图案压缩包。
  更早的历史回填不发。2026-11-11 起开着 temu.listed.sizes 时卡片先等规格图案包（size_packs，最多 wait_minutes），
  等不到就先发卡片，包做好了单独补一张「规格图案｜货号」和压缩包。
- 发给谁（2026-11-11）：`notify.sales.receivers` 里的每个人各收一份（按 open_id 发到他和机器人的单聊）；没配就是
  `notify.feishu` 那一个。2026-11-20 起配了推送群（`notify.push_group`）就只发到群里一份（五个人共用，单聊只喂图、
  查款），receivers 留着回退用。图片、文件只传一次，各人按 file_key 发。每款每人的发送进度记在 meta `sales_pending` 的
  `to` 里：卡片没发出去下一分钟重来，文件、压缩包没发出去只补它们，一个人失败满 _FILE_TRIES 次不再给他发，
  过了新鲜窗口整款丢掉。动销报告也逐人发。
- 动销报告（`sales_view` / `digest_view`）：`schedule.digest_at` 的每个时刻一次（错过了补发最近的那一个）。
  两节：上次报告以来第一次出单 / 今天还有单。两节都空则不发。工作台「日报」、`report digest`、brief 时的
  `report daily` 都给它。
- 不再发：每小时待办、人发起的事做完的一行、改图一行、失败红卡（出图 / 套图 / 上架）、异常提醒。
  `report todo` 仍可手动看待办和上架要你看的。
- 按定制卖的款（2026-12-24，feature-plans/pod-custom-listing）：图上是示例名字，新动销卡片写明按订单出图，不带「下载图案」、
  不发图案原图和规格图（custom_follow.code_is_custom）。
- 地毯（2026-12-18，feature-plans/pod-rug）：地毯货号的新动销卡片照发，规格图那一行写「地毯规格图暂不支持」（size_packs 记
  skipped，不等包、不发压缩包）；`report todo` 的待挑选只算毛毯的待选，地毯的待选另起一段（有才写，链接打开候选表的「地毯待选」）。
- 调度（`run_schedule`）：网关定时器每分钟的 `tick --auto` 调；先试着把没发完的新动销补发，再到点发报告。
  报告时刻记在 meta（先记再发，发失败不重试）。第一次打开时只记下最近一个时刻、不补发。最后调每日销量
  （`daily_sales.run_schedule`，2026-11-13；11-17 起等昨天的单在妙手里到齐再推「昨日销量」，最晚 10:00）
  和停单提醒（`orders_watch.run_schedule`，2026-11-27：订单停了 / 恢复了在推送群说一声，补单入完账后补发更正卡与新动销汇总；
  停单期间的首单 `fresh_first_sale` 不逐款推）。
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from zoneinfo import ZoneInfo

from . import (
    bg,
    candidates,
    feishu_table,
    images,
    labels,
    lease,
    notify,
    packages,
    scenes,
    tasks,
    ui,
)
from .config import ConfigError
from .context import Ctx
from .stages.common import subject_label, task_label
from .util import (
    canonical_json,
    clip,
    dumps,
    iso,
    loads,
    parse_iso,
    sha256_text,
    utcnow,
)

# notify.style：full = 每个后台任务、套图、归档、巡检都发卡片，每天一张日报；brief = 本模块的精简通知
STYLES = ("full", "brief")
# listing（2026-10-30）：上架这一路要人看的（没上成、货号 / 品牌、卡太久、链接、标题、Temu 驳回），见 temu.alerts
TODO_KINDS = ("pick", "download", "parked", "listing")
DEFAULT_DIGEST_AT = ("10:00", "15:00", "21:00")
DEFAULT_ACTIVE_HOURS = "09:00-21:00"
DEFAULT_INTERVAL_MINUTES = 60
# 每类待办、每节最多列几条，其余合成一行
SHOWN = 6
# 卡片上最多几个「B… 已下载」按钮（再多就去任务列表点）
DOWNLOAD_BUTTONS = 2
# 程序自己推进的后台任务：成功不发；失败按原因去重
AUTO_KINDS = frozenset(
    {"worker", "scenes", "sync", "table", "controls", "temu", "ticks", "dashboard", "sizes", "patterns-jpg", "pull", "dna"}
)
META_DIGEST_SLOT = "last_digest_slot"
META_TODO_AT = "last_todo_at"
META_TODO_SIGNATURE = "last_todo_signature"
META_SALES_PENDING = "sales_pending"
# 一款新动销的发送进度（记在 sales_pending 里，同一货号再进队时留着）：进队时间、各人的进度、传好的图片 / 文件 key
_SALE_PROGRESS = ("queued_at", "to", "keys")
# 2026-11-10 那一版只发一个人时的进度键（升级时丢掉，按新的逐人重发）
_LEGACY_PROGRESS = ("card_sent", "file_done", "file_tries", "file_error")
# 一个人的卡片、文件、压缩包读不到 / 下不来 / 发不出，累计最多试几次
_FILE_TRIES = 10
# notify.sales.receivers 每一项认的 id 类型（飞书 receive_id_type）
RECEIVER_ID_TYPES = ("open_id", "chat_id", "user_id", "union_id", "email")
# 发新动销的租约：拉底账和每分钟的定时器都会调 flush_first_sales，同一时刻只让一个进程在发
SALES_LEASE = "digest.sales_push"
SALES_LEASE_SECONDS = 600
# 首单时间比现在超前这么多仍算「刚出单」（对账两边的时钟）
_SALE_SKEW = dt.timedelta(minutes=5)
DEFAULT_FRESH_HOURS = 36
QUIET = "精简通知：不单独发，写进动销报告"
_ERROR_CHARS = 90
_FAILURE_HINTS = {
    "analyze": "在 POD 对话里说「{subject} 重新拆解」，或问原因",
    "revise": "在 POD 对话里重新说一遍修改意见，或问原因",
    "plan": "在任务列表点「继续裂变」再试，或在 POD 对话里问原因",
    "extract": "在 POD 对话里说「{subject} 重新提取图案」，或问原因",
    "describe": "在 POD 对话里说「{subject} 重新写画面描述」，或问原因",
    "accept": "在候选表最上面再勾一次「▶ 选款完成」，或在 POD 对话里问原因",
    "dispatch": "在候选表里再提交一次，或在 POD 对话里问原因",
    "fix": "原图还在选款里；在 POD 对话里重新说修改意见，或问原因",
    "worker": "下一轮巡检会接着出；一直这样就在 POD 对话里问原因",
    "scenes": "下一轮巡检会接着查；一直这样就在 POD 对话里问原因",
}


def _local(ctx: Ctx, now: dt.datetime) -> dt.datetime:
    return now.astimezone(ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai"))))


# ---------------------------------------------------------------- 配置


def style(ctx: Ctx) -> str:
    return str(ctx.setting("notify.style", "full") or "full").strip()


def enabled(ctx: Ctx) -> bool:
    """notify.style 为 brief：只发新动销和每天几次动销报告，任务进度和失败红卡都不发。"""
    return style(ctx) == "brief"


def _hhmm(value: Any) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(value))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ConfigError(f"时刻要写成 HH:MM（00:00–23:59）：{value!r}")
    return int(m[1]), int(m[2])


def digest_times(ctx: Ctx) -> list[tuple[int, int]]:
    """动销报告的时刻（schedule.digest_at，按 timezone 的本地时间）；留空 = 不发报告。"""
    raw = ctx.setting("schedule.digest_at", list(DEFAULT_DIGEST_AT))
    if raw in (None, "", []):
        return []
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,，\s]+", raw) if part]
    if not isinstance(raw, list | tuple):
        raise ConfigError(f"schedule.digest_at 要写成时刻列表：{raw!r}")
    return sorted({_hhmm(v) for v in raw})


def todo_settings(ctx: Ctx) -> dict[str, Any]:
    """待办提醒的设置（notify.todo）：间隔（0 = 不单独提醒）、时段（None = 全天）、提醒哪几类、和上次一样要不要发。"""
    conf = ctx.setting("notify.todo", {}) or {}
    if not isinstance(conf, dict):
        raise ConfigError(f"notify.todo 要写成一组设置：{conf!r}")
    try:
        interval = float(conf.get("interval_minutes", DEFAULT_INTERVAL_MINUTES) or 0)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"notify.todo.interval_minutes 要写分钟数：{conf.get('interval_minutes')!r}") from exc
    hours = conf.get("active_hours", DEFAULT_ACTIVE_HOURS)
    window = None
    if hours not in (None, ""):
        parts = str(hours).split("-")
        if len(parts) != 2:
            raise ConfigError(f"notify.todo.active_hours 要写成 HH:MM-HH:MM：{hours!r}")
        window = (_hhmm(parts[0]), _hhmm(parts[1]))
    kinds = conf.get("kinds")
    if kinds is None:
        kinds = list(TODO_KINDS)
    if not isinstance(kinds, list | tuple) or any(k not in TODO_KINDS for k in kinds):
        raise ConfigError(f"notify.todo.kinds 只能从 {list(TODO_KINDS)} 里挑：{kinds!r}")
    return {
        "interval_minutes": max(0.0, interval),
        "active_hours": window,
        "kinds": [k for k in TODO_KINDS if k in kinds],
        "skip_unchanged": bool(conf.get("skip_unchanged", False)),
    }


def _in_window(local: dt.datetime, window: Any) -> bool:
    """本地时间在不在提醒时段里：开始含、结束不含；结束早于开始时跨午夜；开始等于结束算全天。"""
    if not window:
        return True
    (sh, sm), (eh, em) = window
    start, end, now = sh * 60 + sm, eh * 60 + em, local.hour * 60 + local.minute
    if start == end:
        return True
    if start < end:
        return start <= now < end
    return now >= start or now < end


def sales_settings(ctx: Ctx) -> dict[str, float]:
    """动销推送（notify.sales）：新鲜首单的小时数（0 = 不马上推）。2026-11-09 那一版的 unsold_days 已不用，写着也不管。"""
    conf = ctx.setting("notify.sales", {}) or {}
    if not isinstance(conf, dict):
        raise ConfigError(f"notify.sales 要写成一组设置：{conf!r}")
    try:
        fresh = float(conf.get("fresh_hours", DEFAULT_FRESH_HOURS) or 0)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"notify.sales.fresh_hours 要写小时数：{conf.get('fresh_hours')!r}") from exc
    if fresh < 0:
        raise ConfigError(f"notify.sales.fresh_hours 不能是负数：{fresh:g}")
    return {"fresh_hours": fresh}


def receivers(ctx: Ctx) -> list[dict[str, Any]]:
    """新动销和动销报告发给谁：[{key, to: (receive_id_type, id) | None, name}]。配了推送群（notify.push_group）只有群这一个
    （带 group: True）；否则是 notify.sales.receivers 的每个人，没配时是 notify.feishu 那一个（key default，to None）。"""
    people = _people(ctx)
    group = notify.push_group(ctx)
    if group:
        return [
            {
                "key": group["chat_id"],
                "to": ("chat_id", group["chat_id"]),
                "name": group["name"],
                "group": True,
            }
        ]
    return people or [{"key": "default", "to": None, "name": ""}]


def receiver_open_ids(ctx: Ctx) -> list[str]:
    """notify.sales.receivers 里按 open_id 写的人（建推送群时的默认成员）。"""
    return [p["to"][1] for p in _people(ctx) if p["to"][0] == "open_id"]


def _people(ctx: Ctx) -> list[dict[str, Any]]:
    """notify.sales.receivers（2026-11-11）：每一项写 {name, open_id}（也认 chat_id 等，只写字符串当 open_id），重复的只留一个。
    配了推送群时也照样核对，回退时直接能用。"""
    raw = (ctx.setting("notify.sales", {}) or {}).get("receivers") or []
    if not isinstance(raw, list | tuple):
        raise ConfigError(f"notify.sales.receivers 要写成列表：{raw!r}")
    out: dict[str, dict[str, Any]] = {}
    for item in raw:
        entry = {"open_id": item} if isinstance(item, str) else item
        if not isinstance(entry, dict):
            raise ConfigError(f"notify.sales.receivers 里每一项写 {{name, open_id}}：{item!r}")
        id_type = next((t for t in RECEIVER_ID_TYPES if str(entry.get(t) or "").strip()), None)
        if id_type is None:
            raise ConfigError(f"notify.sales.receivers 里这一项没有 open_id（或 chat_id）：{item!r}")
        rid = str(entry[id_type]).strip()
        out.setdefault(rid, {"key": rid, "to": (id_type, rid), "name": str(entry.get("name") or "").strip()})
    return list(out.values())


def _who_text(target: dict[str, Any]) -> str:
    return target["name"] or (target["to"][1][:12] if target["to"] else "通知单聊")


def settings_text(ctx: Ctx) -> str:
    """doctor 和命令输出里的一句话：现在按什么节奏发、发给谁。"""
    from . import (
        daily_sales,
        queue_view,
        size_packs,
    )  # 规格图案依赖已上架的款、每日销量与排队依赖本模块，放到用时再导入

    times = digest_times(ctx)
    sales = sales_settings(ctx)
    digest_part = "动销报告 " + " / ".join(f"{h:02d}:{m:02d}" for h, m in times) if times else "不发动销报告"
    extra = "图案原图、规格图案" if size_packs.enabled(ctx) else "图案原图"
    fresh = (
        f"第一次出单 {sales['fresh_hours']:g} 小时内马上推（带{extra}）" if sales["fresh_hours"] else "不马上推第一次出单"
    )
    targets = receivers(ctx)
    if targets[0].get("group"):
        who = f"发到推送群「{targets[0]['name']}」（大家共用，每条一份；单聊只回本人的请求）"
    elif targets[0]["to"] is None:
        who = "发到 notify.feishu 那个单聊"
    else:
        who = f"发给 {'、'.join(_who_text(t) for t in targets)}（{len(targets)} 人，各收一份）"
    daily = (
        f"{daily_sales.settings_text(ctx)}；"
        if daily_sales.settings(ctx)["enabled"]
        else ""
    )
    queue = (
        f"{queue_view.settings_text(ctx)}；"
        if queue_view.report_settings(ctx)["enabled"]
        else ""
    )
    return f"{digest_part}；{fresh}；{daily}{queue}{who}"


GROUP_DESCRIPTION = "POD 机器人的主动推送：新动销、动销报告、每日销量。喂图、查款请在和机器人的单聊里发。"


def group_welcome(ctx: Ctx) -> str:
    """建推送群后发进群里的第一条：这个群收什么、喂图和查款去哪。按现在的设置写。"""
    from . import daily_sales, size_packs  # 同 settings_text

    extra = (
        "卡片 + 图案原图 + 规格图压缩包"
        if size_packs.enabled(ctx)
        else "卡片 + 图案原图"
    )
    parts = [f"有款第一次出单时的「新动销」（{extra}）"]
    times = digest_times(ctx)
    if times:
        parts.append(
            f"每天 {' / '.join(f'{h:02d}:{m:02d}' for h, m in times)} 的动销报告"
        )
    if daily_sales.settings(ctx)["enabled"]:
        parts.append("每天早上的昨日销量")
    return (
        f"这个群收 POD 机器人的主动推送：{'、'.join(parts)}。\n"
        "喂图、查款、要规格图 / 销量，请在和机器人的单聊里发；群里发的消息机器人收不到。"
    )


# ---------------------------------------------------------------- 待办


def _task_label(task: dict[str, Any]) -> str:
    return f"{task['seed_id']} {task['name']}" if task.get("name") else task["seed_id"]


def _table_link(ctx: Ctx, seed_id: str) -> str | None:
    if not feishu_table.enabled(ctx):
        return None
    try:
        return candidates.table_link(ctx, seed_id)
    except Exception:  # noqa: BLE001 - 链接拿不到就不放，不挡提醒
        return None


def _rug_table_link(ctx: Ctx, seed_id: str) -> str | None:
    """这个任务候选表的地毯链接（打开「地毯待选」；还没加地毯列为 None）。"""
    if not feishu_table.enabled(ctx):
        return None
    from . import rug_tables  # 地毯这一层依赖候选表模块，用时再导入

    try:
        return rug_tables.table_link(ctx, seed_id)
    except Exception:  # noqa: BLE001 - 链接拿不到就不放，不挡提醒
        return None


def _parked(ctx: Ctx) -> list[dict[str, Any]]:
    """停在 mooya 等人工 / 已暂停的款（同一款只看最近一套）。"""
    if not scenes.enabled(ctx):
        return []
    marks = ",".join("?" for _ in scenes.PARKED)
    rows = [
        dict(r)
        for r in ctx.db.q(
            f"SELECT set_id, seed_id, asset_id, status, step_label, mooya_job_id FROM scene_sets WHERE status IN ({marks}) ORDER BY seed_id, set_id",
            scenes.PARKED,
        )
    ]
    if not rows:
        return []
    latest = scenes.latest_sets(ctx, [r["asset_id"] for r in rows])
    rows = [r for r in rows if latest.get(r["asset_id"], {}).get("set_id") == r["set_id"]]
    names = labels.assets(ctx, [r["asset_id"] for r in rows])
    return [
        {
            "seed_id": r["seed_id"],
            "set_id": r["set_id"],
            "asset_id": r["asset_id"],
            "task": task_label(ctx, r["seed_id"]),
            "asset": names.get(r["asset_id"], {}).get("label") or r["asset_id"],
            # mooya 的步骤名后面常带一段括号里的处理说明（标题里已经写了去哪处理），只留步骤名
            "step": re.split(
                r"[（(]",
                r["step_label"] or scenes.STATUS_LABELS.get(r["status"], r["status"]),
            )[0].strip(),
            "mooya_job_id": r["mooya_job_id"],
        }
        for r in rows
    ]


def todo_items(
    ctx: Ctx,
    *,
    kinds: list[str] | tuple[str, ...] = TODO_KINDS,
    task_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """现在的待办：{pick: [...], rug_pick: [...], download: [...], parked: [...], count, signature}。task_list 可传已查好的
    任务列表。pick 是毛毯的待选（裂变图，计数不含地毯款）；rug_pick 是地毯的待选（任务计数 rug_pending）。"""
    items = task_list if task_list is not None else tasks.summaries(ctx)
    pick: list[dict[str, Any]] = []
    rug_pick: list[dict[str, Any]] = []
    download: list[dict[str, Any]] = []
    for task in items:
        if task.get("archived"):
            continue
        counts = task.get("counts") or {}
        pending = int(counts.get("pending_selection") or 0)
        if "pick" in kinds and pending:
            pick.append(
                {
                    "seed_id": task["seed_id"],
                    "label": _task_label(task),
                    "pending": pending,
                    "unfinished": int(counts.get("jobs_unfinished") or 0),
                    "url": _table_link(ctx, task["seed_id"]),
                }
            )
        rug_pending = int(counts.get("rug_pending") or 0)
        if "pick" in kinds and rug_pending:
            rug_pick.append(
                {
                    "seed_id": task["seed_id"],
                    "label": _task_label(task),
                    "pending": rug_pending,
                    "url": _rug_table_link(ctx, task["seed_id"]),
                }
            )
        if "download" in kinds:
            for view in task.get("packages") or []:
                if not ui._downloadable(view):
                    continue
                download.append(
                    {
                        "seed_id": task["seed_id"],
                        "batch_id": view["batch_id"],
                        "label": _task_label(task),
                        "items": view["items"],
                        "size": packages.size_text(view["bytes"]),
                        "url": view["url"],
                        "outdated": bool(view.get("download_outdated")),
                    }
                )
    pick.sort(key=lambda p: (-p["pending"], p["seed_id"]))
    rug_pick.sort(key=lambda p: (-p["pending"], p["seed_id"]))
    parked = _parked(ctx) if "parked" in kinds else []
    listing_items = _listing_alerts(ctx) if "listing" in kinds else []
    shape: dict[str, Any] = {
        "pick": [[p["seed_id"], p["pending"]] for p in pick],
        "download": [[d["seed_id"], d["batch_id"], d["items"]] for d in download],
        "parked": [p["set_id"] for p in parked],
        "listing": [[x["asset_id"], x["store"], x["kind"]] for x in listing_items],
    }
    if rug_pick:
        # 没有地毯待选时签名和以前一样（不因为加了这一项就重发一次待办）
        shape["rug_pick"] = [[p["seed_id"], p["pending"]] for p in rug_pick]
    signature = sha256_text(canonical_json(shape))[:16]
    return {
        "pick": pick,
        "rug_pick": rug_pick,
        "download": download,
        "parked": parked,
        "listing": listing_items,
        "count": len(pick) + len(rug_pick) + len(download) + len(parked) + len(listing_items),
        "signature": signature,
    }


def _listing_alerts(ctx: Ctx) -> list[dict[str, Any]]:
    """上架这一路要人看的（temu.alerts），带上款的名字。"""
    from . import temu  # 上架模块依赖很多模块，放到用时再导入

    try:
        items = temu.alerts(ctx)
    except Exception:  # noqa: BLE001 - 上架那边出错不挡别的待办
        return []
    names = labels.assets(ctx, sorted({x["asset_id"] for x in items}))
    out = [{**x, "asset": (names.get(x["asset_id"]) or {}).get("label") or x["asset_id"]} for x in items]
    try:
        out += store_alerts(ctx)
    except Exception:  # noqa: BLE001 - 店铺信息读不出来不挡别的待办
        pass
    return out


def store_alerts(ctx: Ctx, now: dt.datetime | None = None) -> list[dict[str, Any]]:
    """店铺级的（mooya /temu/stores，拉底账时记下的）：妙手授权剩不到 temu.listed.auth_warn_days 天（缺省 14）；
    订单同步开着、这家店有过订单、却 temu.listed.orders_quiet_days 天（缺省 3）没有新订单（订单 Token 可能被 Temu 回收）。
    同一个妙手店铺在两个客户端各报一次的只算一条。"""
    from . import listed_table  # 已上架的款依赖本模块的上游，放到用时再导入

    if not listed_table.source_mooya(ctx):
        return []
    now = now or utcnow()
    warn_days = float(ctx.setting("temu.listed.auth_warn_days", 14) or 0)
    quiet_days = float(ctx.setting("temu.listed.orders_quiet_days", 3) or 0)
    tz = ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai")))
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(label: str, kind: str, text: str) -> None:
        if (label, kind) in seen:
            return
        seen.add((label, kind))
        out.append(
            {
                "asset_id": None,
                "asset": "店铺",
                "store": label,
                "code": None,
                "kind": kind,
                "text": text[:120],
            }
        )

    for by_key in listed_table.mooya_stores(ctx).values():
        for spec in sorted(by_key.values(), key=lambda s: str(s.get("key") or "")):
            label = str(spec.get("label") or spec.get("key") or "")
            expires = parse_iso((spec.get("auth") or {}).get("expiresAt"))
            if warn_days > 0 and expires and expires - now <= dt.timedelta(days=warn_days):
                day = expires.astimezone(tz).strftime("%m-%d")
                left = (expires - now).days
                if expires <= now:
                    add(
                        label,
                        "auth",
                        f"妙手授权 {day} 已过期：去妙手「授权 → Temu 半托管」重新授权，不然上架和订单同步都停了",
                    )
                else:
                    add(
                        label,
                        "auth",
                        f"妙手授权 {day} 到期（还剩 {left} 天）：到期前去妙手「授权 → Temu 半托管」重新授权",
                    )
            orders = spec.get("orders") or {}
            last = parse_iso(orders.get("lastOrderAt"))
            if quiet_days > 0 and orders.get("enabled") and last and now - last >= dt.timedelta(days=quiet_days):
                when = last.astimezone(tz).strftime("%m-%d %H:%M")
                add(
                    label,
                    "orders",
                    f"{(now - last).days} 天没有新订单（最近一单 {when}）：去妙手看这家店的订单 Token 是不是被回收了",
                )
    return out


def _todo_lines(todo: dict[str, Any], *, bold: bool = True) -> list[str]:
    def head(text: str) -> str:
        return f"**{text}**" if bold else text

    lines: list[str] = []
    pick = todo["pick"]
    if pick:
        total = sum(p["pending"] for p in pick)
        lines.append(head(f"待挑选 {len(pick)} 个任务 · {total} 张"))
        for p in pick[:SHOWN]:
            state = f"还在出，剩 {p['unfinished']} 个方向" if p["unfinished"] else "已出完"
            link = f" [候选表]({p['url']})" if p["url"] else ""
            lines.append(f"- {p['label']}：{p['pending']} 张（{state}）{link}")
        rest = pick[SHOWN:]
        if rest:
            lines.append(f"- 另 {len(rest)} 个任务共 {sum(p['pending'] for p in rest)} 张：在任务列表里看")
    rug_pick = todo.get("rug_pick") or []
    if rug_pick:
        total = sum(p["pending"] for p in rug_pick)
        lines.append(head(f"地毯待挑选 {len(rug_pick)} 个任务 · {total} 张"))
        for p in rug_pick[:SHOWN]:
            link = f" [候选表（地毯）]({p['url']})" if p["url"] else ""
            lines.append(f"- {p['label']}：{p['pending']} 张{link}")
        rest = rug_pick[SHOWN:]
        if rest:
            lines.append(f"- 另 {len(rest)} 个任务共 {sum(p['pending'] for p in rest)} 张：在任务列表里看")
    download = todo["download"]
    if download:
        lines.append(head(f"待下载 {len(download)} 个交付包") + "（下载后点「已下载」，任务才会归档）")
        for d in download[:SHOWN]:
            link = f" [下载]({d['url']})" if d["url"] else ""
            again = "，重打过，下载新包" if d["outdated"] else ""
            lines.append(f"- {d['label']} · {d['batch_id']}：{d['items']} 款 · {d['size']}{again}{link}")
        if len(download) > SHOWN:
            lines.append(f"- 另 {len(download) - SHOWN} 个：在任务列表里看")
    parked = todo["parked"]
    if parked:
        lines.append(head(f"套图等人工 {len(parked)} 款") + "（去 mooya「图案管线」处理，这边会自动接着拉）")
        for x in parked[:SHOWN]:
            lines.append(f"- {x['task']}：{x['asset']}（{x['step']}）")
        if len(parked) > SHOWN:
            lines.append(f"- 另 {len(parked) - SHOWN} 款：在任务列表里看")
    listing_items = todo.get("listing") or []
    if listing_items:
        lines.append(head(f"上架要你看 {len(listing_items)} 个") + "（详情在「选中的款」的上架备注 / 当前环节；POD 对话问「IMG… 走到哪了」）")
        for x in listing_items[:SHOWN]:
            code = f" {x['code']}" if x.get("code") else ""
            lines.append(f"- {x['asset']} {x['store']}{code}：{x['text']}")
        if len(listing_items) > SHOWN:
            lines.append(f"- 另 {len(listing_items) - SHOWN} 个：`podctl temu status` 里看")
    return lines


def _download_buttons(todo: dict[str, Any]) -> list[tuple[str, dict[str, Any], str]]:
    return [
        (
            f"{d['batch_id']} 已下载",
            {
                "action": ui.ACTION_DOWNLOADED,
                "seed": d["seed_id"],
                "batch": d["batch_id"],
            },
            "default",
        )
        for d in todo["download"][:DOWNLOAD_BUTTONS]
    ]


def todo_view(
    ctx: Ctx,
    now: dt.datetime | None = None,
    *,
    kinds: list[str] | tuple[str, ...] = TODO_KINDS,
    task_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """待办提醒：标题、markdown 行和结构化的待办（`report todo` 原样输出给人设）。"""
    local = _local(ctx, now or utcnow())
    todo = todo_items(ctx, kinds=kinds, task_list=task_list)
    lines = _todo_lines(todo) or ["现在没有要你处理的事"]
    return {
        "title": f"POD 待办｜{local:%H:%M}",
        "lines": lines,
        "time": f"{local:%m-%d %H:%M}",
        **todo,
    }


def todo_card(view: dict[str, Any]) -> dict[str, Any]:
    return notify.pod_card(
        view["title"],
        view["lines"],
        buttons=[
            ("任务列表", {"action": ui.ACTION_TASKS}, "primary"),
            *_download_buttons(view),
        ],
    )


# ---------------------------------------------------------------- 动销报告


def _parse_time(value: Any) -> dt.datetime | None:
    """底账里的时间（UTC，末尾可能是 Z）→ 带时区的时刻。"""
    if not isinstance(value, str) or not value:
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = parse_iso(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed


def _day_text(value: float | int | None) -> str:
    if value is None:
        return ""
    number = float(value)
    return str(int(number)) if number == int(number) else f"{number:.1f}"


def _clock(ctx: Ctx, when: dt.datetime | None) -> str:
    if when is None:
        return ""
    return _local(ctx, when).strftime("%m-%d %H:%M")


def _store_name(row: dict[str, Any]) -> str:
    store = (row.get("ledger") or {}).get("store") or {}
    if isinstance(store, dict):
        return str(store.get("column") or store.get("label") or store.get("key") or row.get("store_key") or "")
    return str(row.get("store_key") or "")


def _who(code: str, store: str) -> str:
    return f"{code} {store}".strip()


def _sales_rows(ctx: Ctx) -> list[dict[str, Any]]:
    """已镜像的底账行（mooya）。读不到就当没有，不挡报告。"""
    from . import listed_table  # 已上架的款依赖本模块的上游，放到用时再导入

    if not listed_table.source_mooya(ctx):
        return []
    try:
        return listed_table.rows(ctx)
    except Exception:  # noqa: BLE001 - 底账读不出来就这一节空着
        return []


def _previous_digest_at(ctx: Ctx, now: dt.datetime) -> dt.datetime | None:
    """now 之前最近一个总结时刻（UTC）。今天还没到第一个时刻时是昨天的最后一个。"""
    times = digest_times(ctx)
    if not times:
        return None
    local = _local(ctx, now).replace(second=0, microsecond=0)
    best: dt.datetime | None = None
    for delta in (0, 1):
        day = local - dt.timedelta(days=delta)
        for hour, minute in times:
            slot = day.replace(hour=hour, minute=minute)
            if slot < local and (best is None or slot > best):
                best = slot
    return best.astimezone(dt.UTC) if best else None


def _parse_slot(ctx: Ctx, text: str | None) -> dt.datetime | None:
    """meta 里的「2026-11-09 15:00」→ UTC。第一次打开记下的「… 开始」不是时刻。"""
    if not text or text.endswith("开始"):
        return None
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2})", text.strip())
    if not match:
        return None
    local = dt.datetime(
        int(match[1][:4]),
        int(match[1][5:7]),
        int(match[1][8:10]),
        int(match[2]),
        int(match[3]),
        tzinfo=ZoneInfo(str(ctx.setting("timezone", "Asia/Shanghai"))),
    )
    return local.astimezone(dt.UTC)


def _slot_since(ctx: Ctx, recorded: str | None, now: dt.datetime) -> dt.datetime | None:
    """这一张报告从什么时候算起：上一张记下的时刻；记的不是时刻就退回「现在之前最近一个」。"""
    return _parse_slot(ctx, recorded) or _previous_digest_at(ctx, now)


def _classify_sales(ctx: Ctx, now: dt.datetime, since: dt.datetime | None) -> dict[str, list[dict[str, Any]]]:
    """新动销（since 之后的首单）、今天还有单（今天有单、但不是这段新动销）。"""
    local = _local(ctx, now)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.UTC)
    latest = now + _SALE_SKEW
    first: list[dict[str, Any]] = []
    repeat: list[dict[str, Any]] = []
    for row in _sales_rows(ctx):
        monitor = (row.get("ledger") or {}).get("monitor") or {}
        if not isinstance(monitor, dict):
            continue
        first_at = _parse_time(monitor.get("firstOrderAt"))
        last_at = _parse_time(monitor.get("lastOrderAt"))
        item = {
            "code": str(row.get("code") or ""),
            "store": _store_name(row),
            "firstOrderAt": monitor.get("firstOrderAt"),
            "lastOrderAt": monitor.get("lastOrderAt"),
            "saleDays": monitor.get("firstSaleDays"),
            "units": monitor.get("unitsTotal"),
        }
        if first_at and since and since <= first_at <= latest:
            first.append(item)
        elif last_at and day_start <= last_at <= latest:
            repeat.append(item)
    return {"first": first, "repeat": repeat}


def _first_line(ctx: Ctx, item: dict[str, Any]) -> str:
    bits = [f"首单 {_clock(ctx, _parse_time(item.get('firstOrderAt')))}"]
    days = _day_text(item.get("saleDays"))
    if days:
        bits.append(f"动销 {days} 天")
    if item.get("units") is not None:
        bits.append(f"{int(item['units'])} 件")
    return f"- {_who(item['code'], item['store'])}：" + "，".join(bit for bit in bits if bit.strip("， "))


def _repeat_line(ctx: Ctx, item: dict[str, Any]) -> str:
    bits = [f"最近一单 {_clock(ctx, _parse_time(item.get('lastOrderAt')))}"]
    if item.get("units") is not None:
        bits.append(f"累计 {int(item['units'])} 件")
    return f"- {_who(item['code'], item['store'])}：" + "，".join(bits)


def _section(title: str, lines: list[str], *, more: int = 0) -> list[str]:
    body = lines[:SHOWN]
    if more > 0 or len(lines) > SHOWN:
        rest = more or len(lines) - SHOWN
        body.append(f"- 另 {rest} 款")
    return [title, *body]


def sales_view(ctx: Ctx, now: dt.datetime | None = None, *, since: dt.datetime | None = None) -> dict[str, Any]:
    """动销报告：新动销 / 今天还有单。since 是上一张报告的时刻，不传就用现在之前最近一个总结时刻。"""
    now = now or utcnow()
    local = _local(ctx, now)
    if since is None:
        since = _previous_digest_at(ctx, now)
    classified = _classify_sales(ctx, now, since)
    lines: list[str] = []
    if classified["first"]:
        start = _local(ctx, since).strftime("%H:%M") if since else ""
        head = "**新动销**" + (f"（自 {start} 起）" if start else "")
        lines += _section(head, [_first_line(ctx, item) for item in classified["first"]])
    if classified["repeat"]:
        if lines:
            lines.append("")
        lines += _section("**今天还有单**", [_repeat_line(ctx, item) for item in classified["repeat"]])
    empty = not (classified["first"] or classified["repeat"])
    if empty:
        lines = ["这段时间没有新的动销"]
    return {
        "title": f"POD 动销｜{local:%m-%d %H:%M}",
        "lines": lines,
        "time": f"{local:%m-%d %H:%M}",
        "first": classified["first"],
        "repeat": classified["repeat"],
        "empty": empty,
        "dashboard_url": _dashboard_url(ctx),
        "since": iso(since) if since else None,
    }


def digest_view(ctx: Ctx, now: dt.datetime | None = None, *, since: dt.datetime | None = None) -> dict[str, Any]:
    """动销报告（`report digest`、工作台「日报」按钮、定时推送共用）。"""
    return sales_view(ctx, now, since=since)


def _dashboard_url(ctx: Ctx) -> str | None:
    """今天的每日仪表盘（开着、建好了才有）。"""
    from . import dashboard  # 看板依赖表格模块，放到用时再导入

    try:
        return dashboard.today_url(ctx)
    except Exception:  # noqa: BLE001 - 链接拿不到就不放，不挡动销报告
        return None


def digest_card(view: dict[str, Any]) -> dict[str, Any]:
    return notify.pod_card(
        view["title"],
        view["lines"],
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "primary")],
        links=([("今日仪表盘", view["dashboard_url"], "default")] if view.get("dashboard_url") else None),
    )


# ---------------------------------------------------------------- 发送与调度


def _send(ctx: Ctx, card: dict[str, Any], *, to: tuple[str, str] | None = None) -> dict[str, Any]:
    fallback = "\n".join(
        [card["header"]["title"]["content"], *(e["content"] for e in card["elements"][:1] if e.get("content"))]
    )
    try:
        return notify.send_pod_card(ctx, card, fallback, to=to)
    except notify.NotifyError as exc:
        return {"sent": False, "error": str(exc)}


def _send_all(ctx: Ctx, card: dict[str, Any]) -> dict[str, Any]:
    """发给每个动销接收人（receivers）：{sent: 有人收到, receivers: 几个人收到, errors?}。"""
    got = 0
    errors = []
    reason = None
    for target in receivers(ctx):
        result = _send(ctx, card, to=target["to"])
        if result.get("sent"):
            got += 1
        elif result.get("error"):
            errors.append({"to": _who_text(target), "error": result["error"][:200]})
        else:
            reason = result.get("reason")
    out: dict[str, Any] = {"sent": bool(got), "receivers": got}
    if errors:
        out["errors"] = errors[:5]
    if not got and reason:
        out["reason"] = reason
    return out


def send_digest(
    ctx: Ctx,
    now: dt.datetime | None = None,
    *,
    view: dict[str, Any] | None = None,
    since: dt.datetime | None = None,
) -> dict[str, Any]:
    """发一次动销报告（两节都空时不发），每个接收人一份；view 可传已算好的 digest_view。"""
    view = view or digest_view(ctx, now, since=since)
    if view["empty"]:
        return {"sent": False, "reason": "没有新的动销"}
    return _send_all(ctx, digest_card(view))


def send_todo(
    ctx: Ctx,
    now: dt.datetime | None = None,
    *,
    settings: dict[str, Any] | None = None,
    view: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """发一次待办提醒（没有待办不发；skip_unchanged 时和上次一样不发，force 时照发）。
    view 可传已算好的 todo_view（手动 `report todo --notify` 列全部三类）。"""
    if view is None:
        settings = settings or todo_settings(ctx)
        view = todo_view(ctx, now, kinds=settings["kinds"])
    if not view["count"]:
        return {"sent": False, "reason": "没有待办"}
    if not force:
        settings = settings or todo_settings(ctx)
        if settings["skip_unchanged"] and ctx.db.get_meta(META_TODO_SIGNATURE) == view["signature"]:
            return {"sent": False, "reason": "和上次提醒的一样"}
    sent = _send(ctx, todo_card(view))
    if sent.get("sent"):
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, META_TODO_SIGNATURE, view["signature"])
    return sent


def _latest_slot(ctx: Ctx, now: dt.datetime) -> str | None:
    """今天已经过了的最近一个总结时刻（「2026-10-26 15:00」）；今天还没到第一个时刻时为 None。"""
    local = _local(ctx, now)
    past = [(h, m) for h, m in digest_times(ctx) if (h, m) <= (local.hour, local.minute)]
    if not past:
        return None
    h, m = max(past)
    return f"{local:%Y-%m-%d} {h:02d}:{m:02d}"


def fresh_first_sale(
    ctx: Ctx,
    old_ledger_json: str | None,
    item: dict[str, Any],
    now: dt.datetime | None = None,
) -> dict[str, Any] | None:
    """旧镜像没有首单、新底账有，且首单在新鲜窗口内：返回一条待推送。历史回填、已经有首单的，返回 None。"""
    if not enabled(ctx):
        return None
    now = now or utcnow()
    hours = sales_settings(ctx)["fresh_hours"]
    if hours <= 0:
        return None
    old = loads(old_ledger_json, {}) or {}
    old_monitor = old.get("monitor") if isinstance(old, dict) else None
    if not isinstance(old_monitor, dict):
        old_monitor = {}
    new = item.get("monitor") or {}
    if not isinstance(new, dict):
        return None
    new_at = new.get("firstOrderAt") or None
    if not new_at or old_monitor.get("firstOrderAt"):
        return None
    when = _parse_time(new_at)
    if when is None or now - when > dt.timedelta(hours=hours) or when > now + _SALE_SKEW:
        return None
    from . import orders_watch  # 停单提醒依赖本模块，用时再导入

    if orders_watch.in_gap(ctx, when):
        # 停单期间的单是补进来的：不逐款推，单回来后汇总成一张（规格图案包照样由 size_packs.reconcile 补做）
        return None
    store = item.get("store") or {}
    label = ""
    if isinstance(store, dict):
        label = str(store.get("column") or store.get("label") or store.get("key") or "")
    return {
        "code": str(item.get("code") or ""),
        "store": label,
        "firstOrderAt": new_at,
        "lastOrderAt": new.get("lastOrderAt"),
        "saleDays": new.get("firstSaleDays"),
        "units": new.get("unitsTotal"),
    }


def queue_first_sales(ctx: Ctx, events: list[dict[str, Any]]) -> None:
    """记下要推的新动销（同一货号再来一次时更新数字，已经发过的进度留着，不重发），顺带把规格图案包排进队、拉起后台；
    之前没做成、没有图案的包重新排（比如进底账前有人手动要过，记成了「不在已上架的款里」），卡片等这一次的结果。"""
    from . import size_packs  # 规格图案依赖已上架的款，放到用时再导入

    if not events:
        return
    pending = loads(ctx.db.get_meta(META_SALES_PENDING), []) or []
    by_code = {str(item.get("code")): item for item in pending if item.get("code")}
    now = iso(utcnow())
    for event in events:
        code = str(event.get("code") or "")
        if not code:
            continue
        old = by_code.get(code) or {}
        by_code[code] = {"queued_at": now, **event, **{k: old[k] for k in _SALE_PROGRESS if k in old}}
    _save_sales(ctx, list(by_code.values()))
    try:
        if size_packs.enqueue(ctx, [str(e.get("code") or "") for e in events], retry_failed=True):
            size_packs.kick(ctx)
    except Exception:  # noqa: BLE001 - 排不进规格图案不挡推送；定时器每分钟还会补排、补拉
        pass


def _save_sales(ctx: Ctx, events: list[dict[str, Any]]) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, META_SALES_PENDING, dumps(events))


def _sale_fresh(event: dict[str, Any], now: dt.datetime, hours: float) -> bool:
    when = _parse_time(event.get("firstOrderAt"))
    return bool(when and hours > 0 and now - when <= dt.timedelta(hours=hours) and when <= now + _SALE_SKEW)


def _sale_detail(ctx: Ctx, event: dict[str, Any]) -> dict[str, Any]:
    """推一款新动销要带的东西：图案原图的 JPG（pattern_jpg.file_for_row）、「下载图案」链接、所在表格（table_link）。
    「下载图案」还没签到链接的先补签一次（精作款问 mooya，一次只问这一款）；JPG 当场做好了就把链接也换成 JPG。
    哪样拿不到就空着，不挡推送。"""
    from . import custom_follow, listed_table, pattern_jpg  # 都依赖本模块的上游，放到用时再导入

    out: dict[str, Any] = {"pattern": None, "pattern_url": None, "no_pattern": False, "error": None, "table": None}
    rows = listed_table.rows(ctx, code=event["code"])
    if not rows:
        return out
    row = rows[0]
    # 按定制卖的款：卡片写明按订单出图，不带「下载图案」、不发原图
    out["custom"] = custom_follow.is_custom(row)

    def resign() -> None:
        nonlocal row
        try:
            listed_table.refresh_patterns(ctx, items=[row], limit=1)
        except Exception as exc:  # noqa: BLE001 - 补签不成照样推，文件下一分钟再试
            out["error"] = f"{type(exc).__name__}: {exc}"[:200]
        row = (listed_table.rows(ctx, code=event["code"]) or [row])[0]

    if (row.get("pattern") or {}).get("state") != "ok":
        resign()
    try:
        out["pattern"] = pattern_jpg.file_for_row(ctx, row)
    except Exception as exc:  # noqa: BLE001 - 读不到、下不来：卡片照发，文件下一分钟再试
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
    else:
        if out["pattern"] is not None and pattern_jpg.enabled(ctx):
            resign()
    link = row.get("pattern") or {}
    out["pattern_url"] = link.get("url") if link.get("state") == "ok" else None
    out["no_pattern"] = link.get("state") == "none"
    try:
        out["table"] = listed_table.table_link(ctx, row)
    except Exception:  # noqa: BLE001 - 表格链接拿不到就不放这个按钮
        out["table"] = None
    return out


def _file_fits(pattern: dict[str, Any] | None) -> bool:
    return bool(pattern and pattern.get("data") is not None and len(pattern["data"]) <= notify.FILE_MAX_BYTES)


def _size_text(size: int) -> str:
    return f"{size / 1024 / 1024:.1f}MB"


def _pattern_thumb(ctx: Ctx, event: dict[str, Any], pattern: dict[str, Any] | None) -> list[tuple[str, str]] | None:
    """卡片上的图案缩略图（传成飞书消息图片，image_key 记在这一款的 keys 里，各人、各次重试共用）；
    没有原图、图打不开或上传失败时不放。"""
    code = event["code"]
    keys = event.setdefault("keys", {})
    if keys.get("thumb"):
        return [(keys["thumb"], f"图案 {code}")]
    if not pattern or pattern.get("data") is None:
        return None
    try:
        thumb = images.thumbnail_jpeg(pattern["data"])
    except Exception:  # noqa: BLE001 - 图打不开就不放缩略图
        return None
    key = notify.upload_image(ctx, thumb, f"{code}.jpg")
    if not key:
        return None
    keys["thumb"] = key
    return [(key, f"图案 {code}")]


def _pack_of(ctx: Ctx, event: dict[str, Any]) -> dict[str, Any] | None:
    """这一款的规格图案包（size_packs 那一行；没开 temu.listed.sizes 时为 None）。开着却还没进队的补排进队。"""
    from . import size_packs  # 规格图案依赖已上架的款，放到用时再导入

    if not size_packs.enabled(ctx):
        return None
    pack = size_packs.get(ctx, event["code"])
    if pack is None:
        size_packs.enqueue(ctx, [event["code"]])
        size_packs.kick(ctx)
        pack = size_packs.get(ctx, event["code"]) or {"code": event["code"], "state": "queued"}
    return pack


def _pack_waiting(ctx: Ctx, event: dict[str, Any], pack: dict[str, Any] | None, now: dt.datetime) -> bool:
    """卡片还要不要等规格图案包：包还在做、进队还不到 wait_minutes。"""
    from . import size_packs  # 同上

    if pack is None or pack.get("state") not in size_packs.PENDING_STATES:
        return False
    queued = parse_iso(event.get("queued_at"))
    return queued is not None and now - queued < dt.timedelta(minutes=size_packs.wait_minutes(ctx))


def _pack_lines(ctx: Ctx, pack: dict[str, Any] | None) -> list[str]:
    """卡片上规格图那一两行：做好了写拉伸还是裁切、为什么；还在做、没做成各一句；地毯货号、定制款写不做的原因；
    没开、没有图案不写。"""
    from . import size_packs  # 同上

    state = (pack or {}).get("state")
    if state == size_packs.SKIPPED:
        return [f"- {(pack or {}).get('last_error') or size_packs.RUG_REASON}"]
    if pack is None or state == "none":
        return []
    if state == "ok":
        lines = [f"- 规格图（{size_packs.pack_label(pack)}）：{size_packs.method_text(pack)}"]
        if int(pack.get("bytes") or 0) > notify.FILE_MAX_BYTES:
            lines.append(f"- 规格图包 {_size_text(int(pack['bytes']))}，超过飞书文件上限不直接发，点「规格图案」下载")
        return lines
    if state == "gave_up":
        return [
            f"- 规格图没做成：{clip(pack.get('last_error') or '', 60)}"
            f"（在 POD 对话里说「{pack.get('code')} 重做规格图」）"
        ]
    return ["- 规格图还在做，做好了单独发"]


def _first_sale_card(
    ctx: Ctx, event: dict[str, Any], detail: dict[str, Any], pack: dict[str, Any] | None = None
) -> dict[str, Any]:
    """一款新动销一张卡：店、首单、动销天数、件数，所在表格，图案缩略图，规格图怎么做的；
    按钮「下载图案」「规格图案」「打开表格」「打开工作台」。按定制卖的款换成一句「按订单出图」，不带前两个按钮。"""
    from . import custom_follow  # 定制款的跟进依赖本模块的上游，用时再导入

    lines = [_first_line(ctx, event)]
    table = detail.get("table")
    if table:
        lines.append(f"- 所在表格：{table[0]}")
    pattern = detail.get("pattern")
    if detail.get("custom"):
        lines.append(f"- {custom_follow.PRINT_NOTE}")
    elif pattern and not _file_fits(pattern):
        lines.append(f"- 图案原图 {_size_text(pattern['bytes'])}，超过飞书文件上限不直接发，点「下载图案」下载")
    elif not pattern and detail.get("no_pattern"):
        lines.append("- 这款对不上图案管线任务（回填的老款），没有图案")
    elif not pattern:
        lines.append("- 图案还没拿到，拿到后单独发原图")
    if not detail.get("custom"):
        lines += _pack_lines(ctx, pack)
    links = []
    if detail.get("pattern_url") and not detail.get("custom"):
        links.append(("下载图案", detail["pattern_url"], "primary"))
    if pack and pack.get("state") == "ok" and pack.get("url"):
        links.append(("规格图案", pack["url"], "default"))
    if table:
        links.append(("打开表格", table[1], "default"))
    return _card(
        f"新动销｜{event['code']}",
        lines,
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
        links=links or None,
        images=_pattern_thumb(ctx, event, pattern),
    )


def _pack_card(ctx: Ctx, event: dict[str, Any], pack: dict[str, Any]) -> dict[str, Any]:
    """新动销卡片发出去时规格图还没做好，做好（或没做成）后补的那张「规格图案｜货号」；地毯货号（对话框里要的）写不做的原因。"""
    from . import size_packs  # 规格图案依赖已上架的款，放到用时再导入

    who = _who(event["code"], event.get("store") or "")
    ok = pack.get("state") == "ok"
    if pack.get("state") == size_packs.SKIPPED:
        reason = pack.get("last_error") or size_packs.RUG_REASON
        lines = [f"- {who} 是地毯款：{reason}" if reason == size_packs.RUG_REASON else f"- {who}：{reason}"]
    else:
        lines = [f"- {who} 的规格图{'做好了' if ok else '没做成'}", *_pack_lines(ctx, pack)]
    if pack.get("state") == "none":
        lines.append(f"- {clip(pack.get('last_error') or '这款没有图案', 80)}")
    return _card(
        f"规格图案｜{event['code']}",
        lines,
        buttons=[("打开工作台", {"action": notify.CARD_ACTION_DASHBOARD}, "default")],
        links=[("规格图案", pack["url"], "primary")] if ok and pack.get("url") else None,
    )


def _pattern_payload(ctx: Ctx, event: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
    """卡片后面那条图案原图（JPG）文件发什么：{key} 传好了（file_key 记在 keys 里，各人共用）；{done: 原因} 这一款不发
    文件；{retry: 原因, counts: 算不算一次失败} 下一分钟再试。"""
    keys = event.setdefault("keys", {})
    if keys.get("file"):
        return {"key": keys["file"]}
    if detail.get("custom"):
        # 图上是示例名字，照着印就错了：只发卡片
        return {"done": "custom"}
    pattern = detail.get("pattern")
    if pattern is None:
        if detail.get("no_pattern"):
            return {"done": "no_pattern"}
        # 还没拿到图案（链接没签到、文件还没传好）不算失败，一直等到新鲜窗口过去；读不到、下不来才算一次
        return {"retry": detail.get("error") or "图案还没拿到", "counts": bool(detail.get("error"))}
    if not _file_fits(pattern):
        return {"done": notify.TOO_LARGE}
    try:
        keys["file"] = notify.upload_file(ctx, pattern["data"], pattern["filename"])
    except notify.NotifyError as exc:
        return {"retry": str(exc)[:200], "counts": True}
    return {"key": keys["file"]}


def _zip_payload(ctx: Ctx, event: dict[str, Any], pack: dict[str, Any]) -> dict[str, Any]:
    """规格图案压缩包发什么（口径同 _pattern_payload）：超过飞书文件上限的不发（卡片上有「规格图案」按钮）。"""
    from . import size_packs  # 同上

    keys = event.setdefault("keys", {})
    if keys.get("pack") and keys.get("pack_path") == pack.get("path"):
        return {"key": keys["pack"]}
    if int(pack.get("bytes") or 0) > notify.FILE_MAX_BYTES:
        return {"done": notify.TOO_LARGE}
    try:
        data = size_packs.read_zip(ctx, pack)
        key = notify.upload_file(ctx, data, size_packs.zip_filename(event["code"]))
    except Exception as exc:  # noqa: BLE001 - 读不回、传不上：下一分钟再试，算一次失败
        return {"retry": f"{type(exc).__name__}: {exc}"[:200], "counts": True}
    keys.update(pack=key, pack_path=pack.get("path"))
    return {"key": key}


def flush_first_sales(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any]:
    """把记下的新动销一款一款、一人一人发出去：卡片（开着规格图时先等包，最多 wait_minutes）→ 图案原图 JPG → 规格图案
    压缩包（卡片发出时包还没好，好了先补一张卡）。哪一步没发出去下一分钟只补那一步，一个人失败满 _FILE_TRIES 次不再给他发；
    过了新鲜窗口的丢掉。拉底账和定时器两个入口都会调，靠 SALES_LEASE 只让一个在发。"""
    if not enabled(ctx):
        return {"sent": False, "reason": "不是精简通知"}
    if not (ctx.setting("notify.feishu", {}) or {}).get("enabled"):
        return {"sent": False, "reason": "notify.feishu.enabled 为 false"}
    if not loads(ctx.db.get_meta(META_SALES_PENDING), []):
        return {"sent": False, "reason": "没有新动销"}
    if not lease.take(ctx, SALES_LEASE, SALES_LEASE_SECONDS):
        return {"sent": False, "reason": "另一个进程正在发新动销"}
    try:
        return _flush_sales(ctx, now or utcnow())
    finally:
        lease.drop(ctx, SALES_LEASE)


def _sale_done(event: dict[str, Any], targets: list[dict[str, Any]]) -> bool:
    progress = event.get("to") or {}
    return all((progress.get(t["key"]) or {}).get("done") for t in targets)


def _flush_sales(ctx: Ctx, now: dt.datetime) -> dict[str, Any]:
    hours = sales_settings(ctx)["fresh_hours"]
    targets = receivers(ctx)
    events = [e for e in loads(ctx.db.get_meta(META_SALES_PENDING), []) or [] if _sale_fresh(e, now, hours)]
    counts = {"cards": 0, "files": 0, "packs": 0}
    errors: list[dict[str, Any]] = []

    def save() -> None:
        _save_sales(ctx, [e for e in events if not _sale_done(e, targets)])

    save()
    for event in events:
        lease.take(ctx, SALES_LEASE, SALES_LEASE_SECONDS)
        for key in _LEGACY_PROGRESS:
            event.pop(key, None)
        progress = event.setdefault("to", {})
        todo = [t for t in targets if not (progress.get(t["key"]) or {}).get("done")]
        if not todo:
            continue
        pack = _pack_of(ctx, event)
        if not any(p.get("card") for p in progress.values()) and _pack_waiting(ctx, event, pack, now):
            continue
        # 这一款这一分钟各人共用的：详情（图案、链接、表格）、卡片、文件 key，用到才算
        shared: dict[str, Any] = {}
        for target in todo:
            mine = progress.setdefault(target["key"], {})
            result = _deliver(ctx, event, target, mine, pack, shared)
            for name in counts:
                counts[name] += result.get(name, 0)
            if result.get("error"):
                errors.append({"code": event["code"], "to": _who_text(target), "error": result["error"]})
            save()
    out: dict[str, Any] = {
        "sent": bool(sum(counts.values())),
        "count": counts["cards"],
        "files": counts["files"],
        "packs": counts["packs"],
    }
    if errors:
        out["errors"] = errors[:5]
    if not events:
        out["reason"] = "没有新动销"
    return out


def _deliver(
    ctx: Ctx,
    event: dict[str, Any],
    target: dict[str, Any],
    mine: dict[str, Any],
    pack: dict[str, Any] | None,
    shared: dict[str, Any],
) -> dict[str, Any]:
    """给一个人发这一款还没发的：卡片 → 图案原图 → 规格图案（卡片发出时包还没好的，好了先补一张卡）。
    mine 是这个人的进度：card（with_pack / no_pack）、file、follow、pack、fails、error、done。返回这一次发出去几样。"""
    from . import size_packs  # 规格图案依赖已上架的款，放到用时再导入

    out: dict[str, Any] = {}
    to = target["to"]

    def detail() -> dict[str, Any]:
        if "detail" not in shared:
            shared["detail"] = _sale_detail(ctx, event)
        return shared["detail"]

    def failed(error: str, counts: bool = True) -> dict[str, Any]:
        mine["error"] = error[:200]
        if counts:
            mine["fails"] = int(mine.get("fails") or 0) + 1
            if mine["fails"] >= _FILE_TRIES:
                mine["done"] = "gave_up"
        out["error"] = error[:200]
        return out

    if not mine.get("card"):
        if "card" not in shared:
            shared["card"] = _first_sale_card(ctx, event, detail(), pack)
        sent = _send(ctx, shared["card"], to=to)
        if not sent.get("sent"):
            return failed(str(sent.get("error") or sent.get("reason") or "卡片没发出去"))
        mine["card"] = "with_pack" if pack is None or pack.get("state") in size_packs.FINAL_STATES else "no_pack"
        out["cards"] = 1
    if not mine.get("file"):
        if "file" not in shared:
            shared["file"] = _pattern_payload(ctx, event, detail())
        payload = shared["file"]
        if "retry" in payload:
            return failed(payload["retry"], payload["counts"])
        if "done" in payload:
            mine["file"] = payload["done"]
        else:
            try:
                notify.send_file_key(ctx, payload["key"], to=to)
            except notify.NotifyError as exc:
                return failed(str(exc))
            mine["file"] = "sent"
            out["files"] = 1
    if not mine.get("pack"):
        state = (pack or {}).get("state")
        if pack is None:
            mine["pack"] = "skipped"
        elif state in size_packs.PENDING_STATES:
            # 包还在做：这个人先停在这一步，下一分钟再看
            return out
        else:
            if mine.get("card") == "no_pack" and state in ("ok", "gave_up") and not mine.get("follow"):
                if "pack_card" not in shared:
                    shared["pack_card"] = _pack_card(ctx, event, pack)
                sent = _send(ctx, shared["pack_card"], to=to)
                if not sent.get("sent"):
                    return failed(str(sent.get("error") or sent.get("reason") or "卡片没发出去"))
                mine["follow"] = True
            if state != "ok":
                mine["pack"] = state
            else:
                if "zip" not in shared:
                    shared["zip"] = _zip_payload(ctx, event, pack)
                payload = shared["zip"]
                if "retry" in payload:
                    return failed(payload["retry"], payload["counts"])
                if "done" in payload:
                    mine["pack"] = payload["done"]
                else:
                    try:
                        notify.send_file_key(ctx, payload["key"], to=to)
                    except notify.NotifyError as exc:
                        return failed(str(exc))
                    mine["pack"] = "sent"
                    out["packs"] = 1
    if mine.get("card") and mine.get("file") and mine.get("pack"):
        mine["done"] = True
        mine.pop("error", None)
    return out


def send_pack(ctx: Ctx, code: str, targets: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """发一张「规格图案｜货号」和压缩包：人手动重出后发给每个接收人（`temu listed sizes <货号> --notify`）；
    targets（receivers 那样的 [{key, to, name}]）给了就只发给这些人（对话框里谁要的发给谁）。没做成、没有图案的发说明。"""
    from . import listed_table, size_packs  # 已上架的款、规格图案依赖本模块的上游，放到用时再导入

    pack = size_packs.get(ctx, code)
    if not pack or pack.get("state") not in ("ok", "gave_up", "none", size_packs.SKIPPED):
        return {"sent": False, "reason": "规格图案包还没做好"}
    found = listed_table.rows(ctx, code=code)
    event: dict[str, Any] = {"code": code, "store": _store_name(found[0]) if found else ""}
    payload = _zip_payload(ctx, event, pack) if pack["state"] == "ok" else {"done": pack["state"]}
    card = _pack_card(ctx, event, pack)
    got = 0
    errors = []
    for target in receivers(ctx) if targets is None else targets:
        sent = _send(ctx, card, to=target["to"])
        if not sent.get("sent"):
            errors.append({"to": _who_text(target), "error": str(sent.get("error") or sent.get("reason"))[:200]})
            continue
        got += 1
        if "key" in payload:
            try:
                notify.send_file_key(ctx, payload["key"], to=target["to"])
            except notify.NotifyError as exc:
                errors.append({"to": _who_text(target), "error": str(exc)[:200]})
    out: dict[str, Any] = {"sent": bool(got), "receivers": got}
    if "retry" in payload:
        out["zip_error"] = payload["retry"]
    if errors:
        out["errors"] = errors[:5]
    return out


def run_schedule(ctx: Ctx, now: dt.datetime | None = None) -> dict[str, Any]:
    """网关定时器每分钟调一次（tick --auto，brief 时）：先补发没发出去的新动销，再到了报告时刻发动销报告，最后看每日销量、
    停单提醒和排队卡。没到点、也没有待发的新动销时返回空 dict。待办不再自动发。"""
    now = now or utcnow()
    out: dict[str, Any] = {}
    try:
        sales = flush_first_sales(ctx, now)
    except Exception as exc:  # noqa: BLE001 - 补发失败不挡这一分钟的报告
        out["sales_error"] = f"{type(exc).__name__}: {exc}"[:300]
    else:
        if sales.get("sent"):
            out["sales"] = {
                "sent": True,
                "count": sales.get("count"),
                "files": sales.get("files"),
                "packs": sales.get("packs"),
            }
    slot = _latest_slot(ctx, now)
    recorded = ctx.db.get_meta(META_DIGEST_SLOT)
    if recorded is None:
        # 第一次打开：只记下现在，从下一个总结时刻开始发（不补发打开之前的时刻）
        with ctx.db.tx() as conn:
            ctx.db.set_meta(
                conn,
                META_DIGEST_SLOT,
                slot or f"{_local(ctx, now):%Y-%m-%d %H:%M} 开始",
            )
    elif slot and recorded != slot:
        # 先记再发：发不出去也不在之后每分钟重试刷屏
        since = _slot_since(ctx, recorded, now)
        with ctx.db.tx() as conn:
            ctx.db.set_meta(conn, META_DIGEST_SLOT, slot)
        out["digest"] = {"slot": slot, **send_digest(ctx, now, since=since)}
    from . import (
        daily_sales,
        orders_watch,
        queue_view,
    )  # 每日销量、停单提醒、排队视图依赖本模块，放到用时再导入

    try:
        out.update(daily_sales.run_schedule(ctx, now))
    except Exception as exc:  # noqa: BLE001 - 每日销量出错不挡别的推送
        out["daily_sales_error"] = f"{type(exc).__name__}: {exc}"[:300]
    try:
        out.update(orders_watch.run_schedule(ctx, now))
    except Exception as exc:  # noqa: BLE001 - 停单提醒出错不挡别的推送
        out["orders_watch_error"] = f"{type(exc).__name__}: {exc}"[:300]
    try:
        out.update(queue_view.run_schedule(ctx, now))
    except Exception as exc:  # noqa: BLE001 - 排队卡出错不挡别的推送
        out["queue_report_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return out


# ---------------------------------------------------------------- 后台任务的回执与红卡


def _auto_text(auto: dict[str, Any]) -> str:
    if auto.get("started"):
        return "开始出图"
    if auto.get("backlog"):
        return "先排着：待审积压满了，选款处理一些后接着出"
    if auto.get("reason"):
        return f"先排着：{clip(auto['reason'], 30)}"
    if auto.get("queued"):
        return "排在正在出的图后面"
    return "等巡检接着出"


def _card(
    title: str,
    lines: list[str],
    *,
    level: str = "normal",
    buttons: list[tuple[str, dict[str, Any], str]] | None = None,
    links: list[tuple[str, str, str]] | None = None,
    images: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    return notify.pod_card(
        title,
        [line for line in lines if line],
        level=level,
        buttons=buttons or [("任务列表", {"action": ui.ACTION_TASKS}, "default")],
        links=links,
        images=images,
    )


def _plan_card(ctx: Ctx, plan: dict[str, Any], title: str, family: str | None, *, note: str = "") -> dict[str, Any]:
    """策划结果：自动确认了就一行「n 个方向、约 m 张图，开始出图」；要人挑、没策划出方向时两行。"""
    accepted = int(plan.get("accepted") or 0)
    auto = plan.get("auto")
    if accepted and auto:
        line = f"{auto.get('picked') or accepted} 个方向、约 {auto.get('images') or 0} 张图，{_auto_text(auto)}{note}"
        return _card(title, [line])
    if accepted:
        reason = f"自动确认没成功：{clip(plan['auto_error'], 60)}" if plan.get("auto_error") else "自动确认关着：点「去挑选」勾要出图的方向"
        return _card(
            title,
            [f"{accepted} 个方向等你挑选{note}", reason],
            level="attention",
            buttons=[
                (
                    "去挑选",
                    {"action": ui.ACTION_PLAN_VIEW, "batch": plan.get("batch_id")},
                    "primary",
                )
            ],
        )
    why = "这一轮没有通过去重与范围校验的方向"
    if plan.get("exhausted"):
        why = "探索空间已耗尽，要新方向或新参考图"
    elif plan.get("failed_groups"):
        why = "这几块没策划出来：" + "、".join(plan["failed_groups"][:3])
    buttons = [("任务明细", {"action": ui.ACTION_HISTORY, "family": family}, "primary")] if family else None
    return _card(
        f"没有策划出新方向｜{subject_label(ctx, family)}".rstrip("｜") if family else title,
        [f"{why}{note}", "在任务明细里写一句想要的方向再策划"],
        level="attention",
        buttons=buttons,
    )


def _family_card(ctx: Ctx, kind: str, subject: str, summary: dict[str, Any]) -> dict[str, Any]:
    """拆解 / 修订做完：带着自动策划的结果一行说完；没策划成时写原因、给「重新策划」。"""
    family = summary.get("family_id")
    task = task_label(ctx, subject)
    if kind == "analyze":
        if not family:
            return _card(
                f"拆解没做完｜{task}",
                [
                    f"停在 {summary.get('stopped_at') or '母版阶段'}（{summary.get('status') or '未知'}）",
                    f"在 POD 对话里问原因，或说「{subject} 重新拆解」",
                ],
                level="attention",
            )
        title = f"拆解完成｜{task}"
    else:
        version = summary.get("family_version")
        title = f"系列已修订｜{subject_label(ctx, family)}" + (f" v{version}" if version else "")
    plan = summary.get("plan") or {}
    notes = [
        text
        for key, text in (
            ("pattern_error", "图案提取被拒，改用原图"),
            ("description_error", "画面描述没写成，策划先按拆解写"),
        )
        if summary.get(key)
    ]
    note = f"（{'；'.join(notes)}）" if notes else ""
    if plan.get("accepted"):
        return _plan_card(ctx, plan, title, family, note=note)
    if summary.get("plan_error") or plan:
        reason = summary.get("plan_error") or "这一轮没有通过去重与范围校验的方向"
        return _card(
            title,
            [
                f"策划裂变方向没成功：{clip(reason, _ERROR_CHARS)}{note}",
                "点「重新策划」再试一次",
            ],
            level="attention",
            buttons=[("重新策划", {"action": "pod_plan", "family_id": family}, "primary")] if family else None,
        )
    return _card(
        title,
        [f"系列规则 {family} 待你批准{note}", "要改就在 POD 对话里说修改意见"],
        level="attention",
        buttons=[
            (
                "查看待批准的系列",
                {"action": notify.CARD_ACTION_REVIEWS, "type": "family"},
                "primary",
            )
        ],
    )


def _fix_card(ctx: Ctx, asset_id: str) -> dict[str, Any]:
    """选款里要求的修改跑完：新图回到选款，或原图放回选款并写明原因。"""
    child = ctx.db.q1(
        "SELECT asset_id FROM assets WHERE parent_asset_id = ? ORDER BY asset_id DESC LIMIT 1",
        (asset_id,),
    )
    asset = ctx.db.q1("SELECT status, qc_json FROM assets WHERE asset_id = ?", (asset_id,))
    failed = (loads(asset["qc_json"], {}) or {}).get("fix_failed") if asset else None
    name = labels.asset(ctx, asset_id)
    if child:
        return _card(
            f"修改完成｜{name}",
            [f"新图 {labels.asset(ctx, child['asset_id'])} 已回到候选表，等你挑"],
        )
    if failed:
        return _card(
            f"修改没成功｜{name}",
            [
                f"原图放回选款：{clip(failed, _ERROR_CHARS)}",
                "在 POD 对话里重新说修改意见",
            ],
            level="attention",
        )
    return _card(f"修改还没完成｜{name}", ["下一轮出图会接着做"])


def _accept_card(ctx: Ctx, kind: str, seed_id: str, summary: dict[str, Any]) -> dict[str, Any]:
    """选款完成 / 先出套图：选中几张、没选几张、几款开始出套图，一行说完；套图没开始时两行。"""
    task = task_label(ctx, seed_id)
    info = summary.get("scenes") or {}
    links = [("候选表", summary["table_url"], "default")] if summary.get("table_url") else None
    if kind == "accept":
        title = f"选款完成｜{task}"
        line = f"选中 {summary.get('approved', 0)} · 没选 {summary.get('rejected', 0)}"
        later = int(summary.get("fresh") or 0) + int(summary.get("waiting") or 0)
        if later:
            line += f" · {later} 张新图留到下次"
    else:
        title = f"先出套图｜{task}"
        line = f"定为选中 {summary.get('approved', 0)} 张" if summary.get("picked") else "候选表里没有勾上、出了图的款"
    if info.get("error"):
        return _card(
            title,
            [line, f"套图没开始：{clip(info['error'], _ERROR_CHARS)}"],
            level="attention",
            links=links,
        )
    if info.get("queued"):
        line += f"，{info['queued']} 款开始出套图"
    return _card(title, [line], links=links)


def _describe_card(ctx: Ctx, subject: str, summary: dict[str, Any]) -> dict[str, Any]:
    if "described" in summary:
        done = summary.get("described") or []
        failed = summary.get("failed") or []
        line = f"补写了 {len(done)} 张" + (f"，{len(failed)} 张没写成" if failed else "")
        return _card("画面描述已补写", [line], level="attention" if failed else "normal")
    task = task_label(ctx, subject)
    if summary.get("skipped"):
        return _card(f"画面描述｜{task}", [clip(summary["skipped"], _ERROR_CHARS)])
    units = summary.get("units") or []
    line = "之后的策划和出图指令照它写"
    if units:
        line = f"可改的主体 {len(units)} 个；{line}"
    return _card(f"画面描述已写好｜{task}", [line])


def _done_card(ctx: Ctx, task: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any] | None:
    kind, subject = task["kind"], task.get("subject") or ""
    if kind in AUTO_KINDS:
        return None
    if kind in ("analyze", "revise"):
        return _family_card(ctx, kind, subject, summary)
    if kind == "plan":
        title = f"策划完成｜{subject_label(ctx, summary.get('batch_id') or subject)}"
        return _plan_card(ctx, summary, title, summary.get("family_id") or subject or None)
    if kind == "derive":
        plans = summary.get("plans") or []
        if not plans:
            reasons = "；".join(str(s.get("reason") or "") for s in summary.get("skipped") or [])
            return _card(
                f"二次大变化没策划出来｜{labels.ref(ctx, subject)}".rstrip("｜"),
                [clip(reasons, _ERROR_CHARS) or "没有该派生的批次"],
                level="attention",
            )
        plan = plans[0]
        title = f"二次大变化策划完成｜{subject_label(ctx, plan.get('batch_id') or subject)}"
        return _plan_card(ctx, plan, title, plan.get("family_id"))
    if kind == "fix":
        # 多工位的 worker 每改完一张就回过一行（fix_cards，见 fix_finished），这里不再重复
        if "fix_cards" in summary:
            return None
        return _fix_card(ctx, subject)
    if kind in ("accept", "dispatch"):
        return _accept_card(ctx, kind, subject, summary)
    if kind == "extract":
        line = "之后的图生图按新图案出" + (f"（{summary['model']}）" if summary.get("model") else "")
        return _card(
            f"图案已重新提取｜{task_label(ctx, subject)}",
            [line],
            images=notify._seed_images(ctx, subject) or None,
        )
    if kind == "describe":
        return _describe_card(ctx, subject, summary)
    label = bg.KIND_LABELS.get(kind, kind)
    return _card(f"{label}完成｜{labels.ref(ctx, subject)}".rstrip("｜"), ["做完了"])


def _failure_card(ctx: Ctx, task: dict[str, Any], summary: dict[str, Any]) -> dict[str, Any]:
    """两行红卡：出了什么错、该怎么办。"""
    kind, subject = task["kind"], task.get("subject") or ""
    label = bg.KIND_LABELS.get(kind, kind)
    error = str(summary.get("error") or "未知错误")
    detail = str(summary.get("detail") or "")
    reason = clip(f"{error}：{detail}" if detail and detail not in error else error, _ERROR_CHARS)
    hint = _FAILURE_HINTS.get(kind, "").format(subject=subject)
    if not hint:
        hint = "在 POD 对话里问原因" + (f"（{task['task_id']}）" if task.get("task_id") else "")
    return _card(
        f"{label}失败｜{labels.ref(ctx, subject)}".rstrip("｜"),
        [reason, hint],
        level="alert",
    )


def brief_bg_card(ctx: Ctx, task: dict[str, Any], summary: dict[str, Any], *, ok: bool) -> dict[str, Any] | None:
    """后台任务结束时的卡片（精简）：人发起的回一行，要人接着处理的和失败两行；程序自己推进的成功时为 None。"""
    if not ok:
        return _failure_card(ctx, task, summary)
    return _done_card(ctx, task, summary)


def bg_finished(ctx: Ctx, task: dict[str, Any], summary: dict[str, Any], *, ok: bool) -> dict[str, Any]:
    """后台任务结束（精简通知时由 notify.bg_finished 转来）：不发。失败留在下一张动销报告的异常里。"""
    del task, summary, ok
    return {"sent": False, "reason": QUIET}


def fix_finished(ctx: Ctx, asset_id: str) -> dict[str, Any]:
    """worker 的工位改完一张选款里要求修改的图：精简通知时不发。"""
    del asset_id
    return {"sent": False, "reason": QUIET}


def failed_sets_card(ctx: Ctx, seed_id: str, sets: list[dict[str, Any]]) -> dict[str, Any] | None:
    """精简通知时不发套图红卡：还停在失败的写进动销报告。"""
    del ctx, seed_id, sets
    return None


# ---------------------------------------------------------------- 自检


def doctor_checks(ctx: Ctx) -> list[dict[str, Any]]:
    """doctor 里的一项：通知方式；精简时再核对总结时刻与提醒设置写得对不对。"""
    current = style(ctx)
    if current not in STYLES:
        return [
            {
                "check": "通知方式（notify.style）",
                "ok": False,
                "level": "warn",
                "detail": f"只认 {list(STYLES)}，现在写的是 {current!r}：按 full 发",
            }
        ]
    if current != "brief":
        return [
            {
                "check": "通知方式（notify.style）",
                "ok": True,
                "level": "ok",
                "detail": "full：每个后台任务、套图、归档、巡检都发卡片，每天按 daily_report_at 发日报",
            }
        ]
    try:
        detail = "brief：" + settings_text(ctx)
    except ConfigError as exc:
        return [
            {
                "check": "通知方式（notify.style）",
                "ok": False,
                "level": "error",
                "detail": f"brief 的设置写错了：{exc}",
            }
        ]
    return [
        {
            "check": "通知方式（notify.style）",
            "ok": True,
            "level": "ok",
            "detail": detail,
        }
    ]
