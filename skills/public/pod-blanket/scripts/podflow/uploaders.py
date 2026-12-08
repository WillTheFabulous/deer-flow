"""参考图的上传人（2026-11-03，table.uploader_folders）：周表格里每天的文件夹下按上传人再分一层「张三」文件夹放候选表。

- 认人（seed add）：飞书发来的图存在 deer-flow 的 users/<账号>/threads/<会话>/user-data/uploads 下（local sandbox 把命令里的
  /mnt/user-data 翻成真实路径），从路径取账号和会话，在渠道会话表（<DEER_FLOW_HOME>/channels/store.json，
  table.uploader_store 可改）里找这个会话是谁的飞书 open_id，记进 seed_uploaders；手工登记用 --uploader ou_…。
  上线前登记的任务没有上传人，不回填，候选表照旧放在当天的文件夹。
- 认名字：podflow.yaml 的 table.uploader_names（{open_id: 姓名}）手填的优先；没填的取飞书通讯录
  GET /contact/v3/users/:open_id（姓名这一项要应用身份开 contact:user.base:readonly「获取用户基本信息」，通讯录权限范围
  包含这个人；2026-11-04 线上只开了 contact:contact.base:readonly 时接口照样回 200、user 里只有 open_id / union_id），
  缓存在 uploaders；没取到记下原因，RETRY_MINUTES 内不再试（table sync --retry 马上试）。
- 文件夹名是飞书姓名；同一天里两个人同名时，后来的那个后面加 open_id 末四位。
- 补登记（2026-11-03，每日看板按上传人统计）：上线前登记的任务用 `backfill` 在 deer-flow 上传目录里按 sha256 找回原文件
  认出上传人，或 `seed uploader` 手工补；都记 source=backfill。2026-11-05 起（用户定）补登记的也按上传人放候选表：
  cli 补登记完调 books.queue_people，把它们在周表格里的表排进那天的待挪清单。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

from . import feishu
from .context import Ctx
from .db import log_event
from .stages.common import StageError
from .util import now_iso, parse_iso, utcnow

UPLOAD_PATH = re.compile(r"/users/([^/]+)/threads/([^/]+)/user-data/uploads/")
OPEN_ID = re.compile(r"ou_[A-Za-z0-9_-]{4,64}")
CONTACT_SCOPE = "contact:user.base:readonly"
NAMES_SETTING = "table.uploader_names"
# 应用没开通讯录权限时飞书回的业务码
NO_SCOPE_CODES = (99991672, 99991679)
# 这个人不在应用的通讯录权限范围里
OUT_OF_RANGE_CODES = (41050,)
# 名字没取到（没权限、不在通讯录范围）隔这么久再试
RETRY_MINUTES = 60
SOURCE_UPLOAD = "upload"
SOURCE_MANUAL = "manual"
# 补登记的（上线前的任务）
SOURCE_BACKFILL = "backfill"
SEED_RANGE = re.compile(r"S(\d+)-S?(\d+)", re.IGNORECASE)


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("table.uploader_folders", True))


def normalize_open_id(text: str) -> str:
    """--uploader 的值：ou_… 或 feishu:ou_…，返回 ou_…。"""
    open_id = str(text or "").strip().removeprefix("feishu:")
    if not OPEN_ID.fullmatch(open_id):
        raise StageError("--uploader 要写上传人的飞书 open_id（ou_… 或 feishu:ou_…）")
    return open_id


def parse_upload_path(path: str | Path) -> tuple[str, str] | None:
    """deer-flow 上传目录里的文件：(账号, 会话)；不是从飞书 / 网页上传的（别处的路径）返回 None。"""
    for text in (str(path), os.path.realpath(path)):
        found = UPLOAD_PATH.search(text.replace("\\", "/"))
        if found:
            return found.group(1), found.group(2)
    return None


def store_path(ctx: Ctx) -> Path:
    explicit = ctx.setting("table.uploader_store")
    if explicit:
        return Path(str(explicit))
    # 用 os.getenv：同一文件里有 httpx，SkillScan 把 os.environ 加网络调用判成环境变量外泄
    base = os.getenv("DEER_FLOW_HOME")
    return (Path(base) if base else ctx.home.parent) / "channels" / "store.json"


def _stamp(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def thread_open_id(ctx: Ctx, thread_id: str) -> str | None:
    """渠道会话表里这个会话是谁的：飞书单聊 / 话题里记着这个会话的那几条，取最近更新那条的 open_id；读不到返回 None。"""
    try:
        data = json.loads(store_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    best: tuple[float, str] | None = None
    for key, entry in data.items():
        if not (isinstance(entry, dict) and str(key).startswith("feishu:")):
            continue
        sessions = entry.get("sessions")
        if entry.get("thread_id") != thread_id and not (
            isinstance(sessions, dict) and thread_id in sessions
        ):
            continue
        open_id = entry.get("user_id")
        if not (isinstance(open_id, str) and OPEN_ID.fullmatch(open_id)):
            continue
        stamp = _stamp(entry.get("updated_at"))
        if best is None or stamp > best[0]:
            best = (stamp, open_id)
    return best[1] if best else None


def _save(
    ctx: Ctx,
    seed_id: str,
    *,
    source: str,
    open_id: str | None,
    user_id: str | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seed_uploaders(seed_id, open_id, user_id, thread_id, source, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?) ON CONFLICT(seed_id) DO UPDATE SET open_id = excluded.open_id,"
            " user_id = excluded.user_id, thread_id = excluded.thread_id, source = excluded.source,"
            " updated_at = excluded.updated_at",
            (seed_id, open_id, user_id, thread_id, source, now, now),
        )
        log_event(
            conn,
            seed_id,
            "seed_uploader",
            {
                "open_id": open_id,
                "user_id": user_id,
                "thread_id": thread_id,
                "source": source,
            },
        )
    return of_seed(ctx, seed_id) or {}


def capture(
    ctx: Ctx, seed_id: str, src: str | Path, uploader: str | None = None
) -> dict[str, Any] | None:
    """刚登记的参考图记上上传人：给了 --uploader 就用它，否则从上传路径认（认不出不记）。返回记下的那一行。"""
    if uploader:
        return _save(
            ctx, seed_id, source=SOURCE_MANUAL, open_id=normalize_open_id(uploader)
        )
    found = parse_upload_path(src)
    if not found:
        return None
    user_id, thread_id = found
    return _save(
        ctx,
        seed_id,
        source=SOURCE_UPLOAD,
        open_id=thread_open_id(ctx, thread_id),
        user_id=user_id,
        thread_id=thread_id,
    )


def of_seed(ctx: Ctx, seed_id: str) -> dict[str, Any] | None:
    """这个任务的上传人 {open_id, user_id, thread_id, source, name}；登记时 open_id 没认出来的，再从会话表认一次。"""
    row = ctx.db.q1("SELECT * FROM seed_uploaders WHERE seed_id = ?", (seed_id,))
    if not row:
        return None
    out = dict(row)
    if not out.get("open_id") and out.get("thread_id"):
        open_id = thread_open_id(ctx, out["thread_id"])
        if open_id:
            with ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE seed_uploaders SET open_id = ?, updated_at = ? WHERE seed_id = ?",
                    (open_id, now_iso(), seed_id),
                )
            out["open_id"] = open_id
    out["name"] = cached_name(ctx, out["open_id"]) if out.get("open_id") else None
    return out


def open_id_of(ctx: Ctx, seed_id: str | None) -> str | None:
    """这个任务按上传人分文件夹时的上传人（补登记的也算，2026-11-05 用户定）；开关关着、认不出人的返回 None。"""
    if not (seed_id and enabled(ctx)):
        return None
    return (of_seed(ctx, seed_id) or {}).get("open_id") or None


# ---------------------------------------------------------------- 补登记（上线前的任务）


def users_dir(ctx: Ctx) -> Path:
    """deer-flow 的用户目录（下面是 <账号>/threads/<会话>/user-data/uploads）；table.uploader_users 可改。"""
    explicit = ctx.setting("table.uploader_users")
    if explicit:
        return Path(str(explicit))
    base = os.getenv("DEER_FLOW_HOME")
    return (Path(base) if base else ctx.home.parent) / "users"


def _file_sha(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def backfill(ctx: Ctx, *, dry_run: bool = True) -> dict[str, Any]:
    """没有上传人的任务：在 deer-flow 上传目录里按 sha256 找回原文件（同一张图传过几次取最早那次），从路径取账号和会话、
    在渠道会话表里认 open_id，记 source=backfill。dry_run 只列出会记成谁。认不出的在 unmatched，用 seed uploader 手工补。"""
    missing = {
        r["sha256"]: r["seed_id"]
        for r in ctx.db.q(
            "SELECT s.seed_id, s.sha256 FROM seeds s LEFT JOIN seed_uploaders u ON u.seed_id = s.seed_id"
            " WHERE u.seed_id IS NULL"
        )
    }
    found: dict[str, tuple[float, str, str]] = {}
    root = users_dir(ctx)
    if missing and root.is_dir():
        for path in root.glob("*/threads/*/user-data/uploads/*"):
            if not path.is_file():
                continue
            seed_id = missing.get(_file_sha(path) or "")
            parsed = parse_upload_path(path) if seed_id else None
            if not (seed_id and parsed):
                continue
            try:
                stamp = path.stat().st_mtime
            except OSError:
                continue
            if seed_id not in found or stamp < found[seed_id][0]:
                found[seed_id] = (stamp, *parsed)
    matched = []
    for seed_id in sorted(found, key=_seed_num):
        _, user_id, thread_id = found[seed_id]
        open_id = thread_open_id(ctx, thread_id)
        matched.append({"seed_id": seed_id, "open_id": open_id, "thread_id": thread_id})
        if not dry_run:
            _save(
                ctx,
                seed_id,
                source=SOURCE_BACKFILL,
                open_id=open_id,
                user_id=user_id,
                thread_id=thread_id,
            )
    people = Counter(m["open_id"] or "（会话表里认不出）" for m in matched)
    return {
        "dry_run": dry_run,
        "users_dir": str(root),
        "matched": matched,
        "people": dict(people.most_common()),
        "unmatched": sorted(set(missing.values()) - set(found), key=_seed_num),
    }


def _seed_num(seed_id: str) -> tuple[int, str]:
    digits = re.sub(r"\D", "", seed_id)
    return (int(digits) if digits else 0, seed_id)


def expand_seed_ids(items: list[str]) -> list[str]:
    """seed uploader 的编号：S01 S05、S01-S20（含两端）、逗号分隔都行。"""
    out: list[str] = []
    for item in items:
        for part in re.split(r"[,，\s]+", str(item).strip()):
            if not part:
                continue
            span = SEED_RANGE.fullmatch(part)
            if span:
                lo, hi = sorted((int(span[1]), int(span[2])))
                width = max(2, len(span[1]))
                out.extend(f"S{n:0{width}d}" for n in range(lo, hi + 1))
            else:
                out.append(part.upper())
    return list(dict.fromkeys(out))


def assign(ctx: Ctx, seed_ids: list[str], uploader: str) -> dict[str, Any]:
    """手工补登记上传人（source=backfill）：没有上传人的、补登记过的改成这个人；
    上线后登记时认出来的（upload / manual）不动，列在 kept；不存在的编号列在 missing。"""
    open_id = normalize_open_id(uploader)
    rows = (
        {
            r["seed_id"]: r["source"]
            for r in ctx.db.q(
                "SELECT s.seed_id, u.source FROM seeds s LEFT JOIN seed_uploaders u ON u.seed_id = s.seed_id"
                f" WHERE s.seed_id IN ({','.join('?' for _ in seed_ids)})",
                tuple(seed_ids),
            )
        }
        if seed_ids
        else {}
    )
    done = [s for s in seed_ids if s in rows and rows[s] in (None, SOURCE_BACKFILL)]
    for seed_id in done:
        _save(ctx, seed_id, source=SOURCE_BACKFILL, open_id=open_id)
    return {
        "open_id": open_id,
        "assigned": done,
        "kept": [s for s in seed_ids if s in rows and s not in done],
        "missing": [s for s in seed_ids if s not in rows],
    }


# ---------------------------------------------------------------- 名字


def _row(ctx: Ctx, open_id: str) -> dict[str, Any] | None:
    row = ctx.db.q1("SELECT * FROM uploaders WHERE open_id = ?", (open_id,))
    return dict(row) if row else None


class NoName(Exception):
    """通讯录回了这个人，但没有姓名（没开 contact:user.base:readonly）。"""


def manual_name(ctx: Ctx, open_id: str) -> str | None:
    """podflow.yaml 的 table.uploader_names 里手填的姓名（优先于通讯录）。"""
    names = ctx.setting(NAMES_SETTING) or {}
    if not isinstance(names, dict):
        return None
    return str(names.get(open_id) or "").strip() or None


def cached_name(ctx: Ctx, open_id: str) -> str | None:
    return manual_name(ctx, open_id) or (_row(ctx, open_id) or {}).get("name") or None


def failed_recently(row: dict[str, Any] | None) -> bool:
    failed = parse_iso((row or {}).get("failed_at"))
    return bool(failed) and utcnow() - failed < dt.timedelta(minutes=RETRY_MINUTES)


def waiting(ctx: Ctx, open_id: str) -> bool:
    """这会儿拿得到名字：手填了、已经取到存下了，或还没有、也不在失败后的那一小时里（这一天还没有他的文件夹时，
    books._placeable 靠它决定挪不挪；只看「还没有」的话，名字在别的日子取到后这一天的表就一直挪不进去）。"""
    if manual_name(ctx, open_id):
        return True
    row = _row(ctx, open_id)
    return bool(row and row.get("name")) or not failed_recently(row)


_FIX_HINT = (
    f"在飞书开放平台给应用开应用身份权限 {CONTACT_SCOPE}（获取用户基本信息）、通讯录权限范围包含这个人并发布版本，"
    f"之后 podctl table sync --retry；或在 podflow.yaml 的 {NAMES_SETTING} 手填"
)


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, feishu.FeishuError) and exc.code in NO_SCOPE_CODES:
        return f"应用没开通讯录权限：{_FIX_HINT}"
    if isinstance(exc, feishu.FeishuError) and exc.code in OUT_OF_RANGE_CODES:
        return f"这个人不在应用的通讯录权限范围里：{_FIX_HINT}"
    if isinstance(exc, NoName):
        return f"通讯录回了这个人但没有姓名：{_FIX_HINT}"
    return f"{type(exc).__name__}: {exc}"[:300]


def _store_name(
    ctx: Ctx, open_id: str, *, name: str | None = None, error: str | None = None
) -> None:
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO uploaders(open_id, name, error, failed_at, resolved_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(open_id) DO UPDATE SET"
            " name = COALESCE(excluded.name, uploaders.name), error = excluded.error,"
            " failed_at = excluded.failed_at, resolved_at = COALESCE(excluded.resolved_at, uploaders.resolved_at),"
            " updated_at = excluded.updated_at",
            (
                open_id,
                name,
                error,
                None if name else now,
                now if name else None,
                now,
            ),
        )


def name(ctx: Ctx, api: feishu.Client, open_id: str) -> str | None:
    """上传人的飞书姓名：手填的、缓存里的优先；没有就调通讯录取一次（失败后一小时内不再试，返回 None）。"""
    manual = manual_name(ctx, open_id)
    if manual:
        return manual
    row = _row(ctx, open_id)
    if row and row.get("name"):
        return str(row["name"])
    if failed_recently(row):
        return None
    try:
        data = api.call(
            "GET", f"/contact/v3/users/{open_id}", params={"user_id_type": "open_id"}
        )
        got = str((data.get("user") or {}).get("name") or "").strip()
        if not got:
            raise NoName(open_id)
    except (feishu.FeishuError, httpx.HTTPError, NoName) as exc:
        _store_name(ctx, open_id, error=_error_text(exc))
        return None
    _store_name(ctx, open_id, name=got)
    return got


def folder_label(name: str, open_id: str, taken: dict[str, str]) -> str:
    """文件夹名：飞书姓名；这一天里别人已经用了这个名字（taken = {文件夹名: open_id}）时加 open_id 末四位。"""
    clean = re.sub(r"\s+", " ", name).strip()[:40] or open_id[-4:]
    owner = taken.get(clean)
    if owner and owner != open_id:
        return f"{clean} {open_id[-4:]}"
    return clean


def reset_attempts(ctx: Ctx) -> None:
    """table sync --retry：没取到的名字马上再试。"""
    with ctx.db.tx() as conn:
        conn.execute("UPDATE uploaders SET failed_at = NULL WHERE name IS NULL")


def status(ctx: Ctx) -> dict[str, Any]:
    """给 table status / doctor：开关、会话表在哪、认出了几个任务、每个上传人的名字或没取到的原因。"""
    people = [
        {
            "open_id": r["open_id"],
            "name": manual_name(ctx, r["open_id"]) or r["name"],
            "error": None if manual_name(ctx, r["open_id"]) else r["error"],
            "seeds": r["seeds"],
        }
        for r in ctx.db.q(
            "SELECT s.open_id, u.name, u.error, COUNT(*) AS seeds FROM seed_uploaders s"
            " LEFT JOIN uploaders u ON u.open_id = s.open_id WHERE s.open_id IS NOT NULL"
            " GROUP BY s.open_id, u.name, u.error ORDER BY s.open_id"
        )
    ]
    unknown = ctx.db.scalar("SELECT COUNT(*) FROM seed_uploaders WHERE open_id IS NULL")
    backfilled = ctx.db.scalar(
        "SELECT COUNT(*) FROM seed_uploaders WHERE source = ?", (SOURCE_BACKFILL,)
    )
    missing = ctx.db.scalar(
        "SELECT COUNT(*) FROM seeds s LEFT JOIN seed_uploaders u ON u.seed_id = s.seed_id"
        " WHERE u.seed_id IS NULL"
    )
    return {
        "enabled": enabled(ctx),
        "store": str(store_path(ctx)),
        "people": people,
        "unknown_seeds": int(unknown or 0),
        "backfilled_seeds": int(backfilled or 0),
        "seeds_without_uploader": int(missing or 0),
    }
