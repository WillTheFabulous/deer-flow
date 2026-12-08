"""给人打开的「选款表」链接（2026-11-06 用户定）：开着每周选款表时，打开这周周表格里看的人最近一次上传那天的候选表——
那天有好几张时先落还有待选的里最早上传的那张，都选完了落最新上传的那张，已归档的任务不算；这周没传过图（或认不出是谁）
落今天的仪表盘；仪表盘还没建、或没开每周选款表时照旧（今天的「选中的款」/ 这周的周表格 / 旧表格，feishu_table.table_url）。

卡片上的链接在卡片发出时就定死了，所以按看卡片的人算：工作台 / 已选款卡由渠道传 --viewer（点的人）；机器人回复里给的链接
按沙箱里发消息的人（DEERFLOW_CHANNEL_USER_ID）；推送的卡片按收通知的那个人（notify.feishu.receive_id，是 chat_id 时在渠道
会话表里反查）。
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any

from .context import Ctx
from .util import now_iso, parse_iso

CHANNEL_USER_ENV = "DEERFLOW_CHANNEL_USER_ID"
KIND_CANDIDATE = "candidate"
KIND_DASHBOARD = "dashboard"
KIND_DEFAULT = "default"


def viewer_open_id(text: Any) -> str | None:
    """--viewer / 环境变量里的人：ou_… 或 feishu:ou_…；认不出返回 None（链接按认不出人给，不报错）。"""
    from . import uploaders  # 上传人模块依赖表格模块，放到用时再导入

    value = str(text or "").strip().removeprefix("feishu:")
    return value if uploaders.OPEN_ID.fullmatch(value) else None


def env_viewer() -> str | None:
    """机器人回复时发消息的人：DeerFlow 给 IM 会话里的每条命令都带上 DEERFLOW_CHANNEL_USER_ID（飞书是 open_id）。"""
    return viewer_open_id(os.getenv(CHANNEL_USER_ENV))


def notify_viewer(ctx: Ctx) -> str | None:
    """推送的卡片收通知的人：receive_id_type 是 open_id 时就是它；是 chat_id 时取渠道会话表里这个单聊记着的 open_id。"""
    from . import uploaders  # 上传人模块依赖表格模块，放到用时再导入

    conf = ctx.setting("notify.feishu", {}) or {}
    receive_id = str(conf.get("receive_id") or "").strip()
    kind = conf.get("receive_id_type", "chat_id")
    if kind == "open_id":
        return viewer_open_id(receive_id)
    if kind != "chat_id" or not receive_id:
        return None
    try:
        data = json.loads(uploaders.store_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entry = data.get(f"feishu:{receive_id}") if isinstance(data, dict) else None
    return viewer_open_id(entry.get("user_id")) if isinstance(entry, dict) else None


def _uploaded(row: dict[str, Any]) -> tuple[dt.datetime, str]:
    try:
        when = parse_iso(str(row["created_at"]))
    except ValueError:
        when = None
    if when is None:
        when = dt.datetime.min
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    return when, str(row["seed_id"])


def _pending(ctx: Ctx, seed_ids: list[str]) -> dict[str, int]:
    """这几个任务的候选表里还有几张待选。"""
    if not seed_ids:
        return {}
    marks = ",".join("?" for _ in seed_ids)
    return {
        r["seed_id"]: int(r["n"])
        for r in ctx.db.q(
            "SELECT c.seed_id, COUNT(*) AS n FROM candidate_rows c JOIN reviews r ON r.subject_type = 'asset_selection'"
            f" AND r.subject_id = c.asset_id AND r.status = 'open' WHERE c.seed_id IN ({marks}) GROUP BY c.seed_id",
            tuple(seed_ids),
        )
    }


def person_table(ctx: Ctx, open_id: str) -> dict[str, Any] | None:
    """这个人这周最近一次上传那天的候选表：{seed_id, day, url}。这周没传过、那天的表都归档了或还没建好时返回 None。"""
    from . import books, candidates, shelf  # 都依赖表格模块，放到用时再导入

    today = books.local_day(ctx, now_iso())
    if today is None:
        return None
    rows = [
        dict(r)
        for r in ctx.db.q(
            "SELECT p.seed_id, p.day, s.created_at FROM seed_places p"
            " JOIN seed_uploaders u ON u.seed_id = p.seed_id"
            " JOIN seeds s ON s.seed_id = p.seed_id"
            " JOIN candidate_tables t ON t.seed_id = p.seed_id"
            " WHERE u.open_id = ? AND p.day >= ? AND p.day <= ?",
            (open_id, books.week_start(today).isoformat(), today.isoformat()),
        )
    ]
    archived = shelf.archived_seeds(ctx)
    mine = [r for r in rows if r["seed_id"] not in archived]
    if not mine:
        return None
    day = max(r["day"] for r in mine)
    tables = sorted((r for r in mine if r["day"] == day), key=_uploaded)
    pending = _pending(ctx, [r["seed_id"] for r in tables])
    order = [r for r in tables if pending.get(r["seed_id"])] + tables[::-1]
    for row in order:
        url = candidates.table_link(ctx, row["seed_id"])
        if url:
            return {"seed_id": row["seed_id"], "day": day, "url": url}
    return None


def selection(ctx: Ctx, viewer: Any = None) -> dict[str, Any]:
    """给这个人打开的「选款表」：{url, kind（candidate / dashboard / default）, viewer, seed_id, day}。"""
    from . import books, dashboard, feishu_table  # 都依赖表格模块，放到用时再导入

    open_id = viewer_open_id(viewer)
    out: dict[str, Any] = {"viewer": open_id, "seed_id": None, "day": None}
    if books.enabled(ctx):
        found = person_table(ctx, open_id) if open_id else None
        if found:
            return {**out, **found, "kind": KIND_CANDIDATE}
        url = dashboard.today_url(ctx)
        if url:
            return {**out, "url": url, "kind": KIND_DASHBOARD}
    return {**out, "url": feishu_table.table_url(ctx), "kind": KIND_DEFAULT}


def selection_url(ctx: Ctx, viewer: Any = None) -> str | None:
    return selection(ctx, viewer)["url"]
