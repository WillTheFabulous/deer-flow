"""「下载图案」改 JPG（2026-11-11，feature-plans/pod-size-packs）：用户要程序给的图一律是 JPG，PNG 太大。

- 每个原文件转一份 JPG（pattern_jpg.quality，缺省 95，4:4:4），记在 pattern_jpgs（source 主键）：
  - 这条流水线上的款：source 是 scenes.pattern_path 给的存储路径（mooya 改过字的那张优先，否则是裂变图）；
  - 精作款：source 是「mooya:<货号>」，原文件按 pattern_links 里 mooya 签的链接下载，origin 记链接的路径部分。
- 原图直接从 OSS 读进内存，不落本机；JPG 写进 exports/pattern-jpg/、传 OSS，传完删本机副本（本机只做中转，回填几千张不占盘）。
- 三张表的「下载图案」：JPG 做好了就签 JPG（feishu_table.pattern_link / refresh_sql、listed_table.refresh_patterns），
  还没做好的行先留原来的链接，做好后按「签的文件换了」重签。新动销推送的原图也用它（file_for_row）。
- 后台 `podctl patterns jpg`（kind patterns-jpg）转缺的那些；网关定时器每分钟 kick 一次，一次最多转 RUN_LIMIT 张。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import bg, http, images, oss, store
from .context import Ctx
from .util import now_iso, sha256_text

EXPORT_DIR = "exports/pattern-jpg"
DEFAULT_QUALITY = 95
MOOYA_PREFIX = "mooya:"
KIND = "patterns-jpg"
# 一次后台最多转多少张（再多的下一次 kick 接着转）
RUN_LIMIT = 400
# 下载 / 读原图最多读这么多字节（和 listed_table.PATTERN_FILE_MAX 一样，再大不转）
SOURCE_MAX = 64 * 1024 * 1024
_FAILURES = (store.StorageError, oss.OSSError, httpx.HTTPError, OSError, ValueError)


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("pattern_jpg.enabled", False))


def quality(ctx: Ctx) -> int:
    value = int(ctx.setting("pattern_jpg.quality", DEFAULT_QUALITY) or DEFAULT_QUALITY)
    return max(50, min(100, value))


def mooya_source(code: str) -> str:
    return f"{MOOYA_PREFIX}{code}"


def jpg_paths(ctx: Ctx, sources: list[str | None]) -> dict[str, str]:
    """{原文件: 做好的 JPG}；没开时为空（一律签原文件）。"""
    if not enabled(ctx):
        return {}
    wanted = sorted({s for s in sources if s})
    out: dict[str, str] = {}
    for start in range(0, len(wanted), 500):
        chunk = wanted[start : start + 500]
        marks = ",".join("?" for _ in chunk)
        out.update(
            {
                r["source"]: r["path"]
                for r in ctx.db.q(f"SELECT source, path FROM pattern_jpgs WHERE source IN ({marks})", tuple(chunk))
            }
        )
    return out


def sign_target(ctx: Ctx, source: str | None) -> str | None:
    """「下载图案」该签的文件：这个原文件的 JPG 做好了签 JPG，否则签原文件。"""
    if not source:
        return source
    return jpg_paths(ctx, [source]).get(source) or source


def to_jpeg(data: bytes, quality_value: int = DEFAULT_QUALITY) -> tuple[bytes, int, int]:
    """转成 JPG（透明的部分垫白、色彩配置文件带上）：(内容, 宽, 高)。"""
    img = images.open_image(data)
    icc = img.info.get("icc_profile")
    rgb = images.to_rgb(img)
    buf = io.BytesIO()
    options: dict[str, Any] = {"format": "JPEG", "quality": quality_value, "subsampling": 0, "optimize": True}
    if icc:
        options["icc_profile"] = icc
    rgb.save(buf, **options)
    return buf.getvalue(), rgb.width, rgb.height


def read_stored(ctx: Ctx, stored: str) -> bytes:
    """存储里一个文件的内容：本机有就读本机，没有就直接从 OSS 读进内存（不落本机）。"""
    path = store.resolve(ctx.home, stored)
    if path.is_file():
        return path.read_bytes()
    if not store.oss_enabled(ctx):
        raise store.StorageError(f"{stored} 本机没有，也没开 OSS")
    try:
        return store.client(ctx).get(store.object_key(ctx, stored))
    except (oss.OSSError, httpx.HTTPError) as exc:
        raise store.StorageError(f"从 OSS 读 {stored} 失败：{exc}") from exc


def download(url: str, limit: int = SOURCE_MAX) -> bytes | None:
    """按链接下载（mooya 签好的图案）；超过 limit 返回 None。"""
    chunks: list[bytes] = []
    size = 0
    with http.make_client(120) as client, client.stream("GET", url) as resp:
        resp.raise_for_status()
        for chunk in resp.iter_bytes():
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
    return b"".join(chunks)


def origin_of(url: str | None) -> str | None:
    """mooya 图案链接去掉签名的那一段（路径），用来认出图案换没换。"""
    return urlsplit(url).path if url else None


def _jpg_rel(source: str, origin: str | None) -> str:
    if source.startswith(MOOYA_PREFIX):
        code = source[len(MOOYA_PREFIX) :]
        return f"{EXPORT_DIR}/mooya/{code}-{sha256_text(origin or '')[:8]}.jpg"
    return f"{EXPORT_DIR}/{Path(source).with_suffix('.jpg').as_posix()}"


def convert(ctx: Ctx, source: str, data: bytes, *, origin: str | None = None) -> dict[str, Any]:
    """把一个原文件转成 JPG、传 OSS、记进 pattern_jpgs：{source, path, bytes, width, height, data}。
    同一路径以前传过（上次没记完）就直接沿用，不重复上传。"""
    jpg, width, height = to_jpeg(data, quality(ctx))
    rel = _jpg_rel(source, origin)
    uploaded = ctx.db.q1("SELECT status FROM storage_objects WHERE path = ?", (rel,))
    if not (uploaded and uploaded["status"] == "uploaded"):
        path = ctx.home / rel
        if path.exists():
            path.unlink()
        with ctx.db.tx() as conn:
            store.save(ctx, conn, path, jpg)
        if store.oss_enabled(ctx):
            store.upload_now(ctx, path)
            path.unlink(missing_ok=True)
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO pattern_jpgs(source, path, origin, bytes, width, height, created_at) VALUES(?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(source) DO UPDATE SET path = excluded.path, origin = excluded.origin, bytes = excluded.bytes,"
            " width = excluded.width, height = excluded.height, created_at = excluded.created_at",
            (source, rel, origin, len(jpg), width, height, now_iso()),
        )
    return {"source": source, "path": rel, "bytes": len(jpg), "width": width, "height": height, "data": jpg}


# ---------------------------------------------------------------- 要转的


def _selected_sources(ctx: Ctx) -> list[str]:
    """「选中的款」里有行的款现在该签的原文件（scenes.pattern_path 的口径），只算已经传上 OSS 的。"""
    from . import scenes  # 套图依赖表格模块，用时再导入

    rows = list(
        ctx.db.q(
            "SELECT a.asset_id, a.path FROM assets a JOIN table_rows t ON t.asset_id = a.asset_id"
            " WHERE a.human_decision = 'approved' AND t.record_id IS NOT NULL"
        )
    )
    fixed = scenes.pattern_paths(ctx, [r["asset_id"] for r in rows])
    return [fixed.get(r["asset_id"]) or r["path"] for r in rows if fixed.get(r["asset_id"]) or r["path"]]


def _uploaded(ctx: Ctx, paths: list[str]) -> set[str]:
    out: set[str] = set()
    wanted = sorted(set(paths))
    for start in range(0, len(wanted), 500):
        chunk = wanted[start : start + 500]
        marks = ",".join("?" for _ in chunk)
        out.update(
            r["path"]
            for r in ctx.db.q(
                f"SELECT path FROM storage_objects WHERE status = 'uploaded' AND path IN ({marks})", tuple(chunk)
            )
        )
    return out


def due(ctx: Ctx, *, limit: int | None = None) -> list[dict[str, Any]]:
    """还没有 JPG 的原文件：[{source, stored} | {source, url, origin, code}]（只看库，不调网络）。"""
    from . import listed_table  # 已上架的款依赖本模块，用时再导入

    if not enabled(ctx):
        return []
    stored = set(_selected_sources(ctx))
    listed = listed_table.rows(ctx) if listed_table.enabled(ctx) else []
    stored.update(listed_table._pattern_targets(ctx, [r for r in listed if r.get("asset_id")]).values())
    if store.oss_enabled(ctx):
        stored &= _uploaded(ctx, list(stored))
    mooya_rows = [
        r
        for r in listed
        if not r.get("asset_id")
        and (r.get("pattern") or {}).get("state") == "ok"
        and (r.get("pattern") or {}).get("source") == "mooya"
        and (r.get("pattern") or {}).get("url")
    ]
    have = set(jpg_paths(ctx, [*stored, *(mooya_source(r["code"]) for r in mooya_rows)]))
    out: list[dict[str, Any]] = [{"source": s, "stored": s} for s in sorted(stored - have)]
    for r in mooya_rows:
        source = mooya_source(r["code"])
        if source not in have:
            url = r["pattern"]["url"]
            out.append({"source": source, "url": url, "origin": origin_of(url), "code": r["code"]})
    return out[:limit] if limit else out


def run(ctx: Ctx, *, limit: int | None = RUN_LIMIT) -> dict[str, Any]:
    """转缺的 JPG（一次最多 limit 张）：原图读进内存、转码、传 OSS、删本机副本；有转成的拉起表格同步换链接。"""
    from . import feishu_table  # 表格依赖本模块，用时再导入

    todo = due(ctx, limit=limit)
    out: dict[str, Any] = {"converted": 0, "too_large": 0, "failed": 0, "errors": []}
    for i, item in enumerate(todo, 1):
        bg.step(ctx, f"转 JPG {i}/{len(todo)}")
        try:
            if "stored" in item:
                data: bytes | None = read_stored(ctx, item["stored"])
                if len(data) > SOURCE_MAX:
                    data = None
            else:
                data = download(item["url"])
            if data is None:
                out["too_large"] += 1
                continue
            convert(ctx, item["source"], data, origin=item.get("origin"))
            out["converted"] += 1
        except _FAILURES as exc:
            out["failed"] += 1
            out["errors"].append({"source": item["source"], "error": f"{type(exc).__name__}: {exc}"[:200]})
    out["errors"] = out["errors"][:5]
    out["left"] = len(due(ctx))
    if out["converted"]:
        feishu_table.kick(ctx)
    return {k: v for k, v in out.items() if v or k in ("converted", "left")}


def kick(ctx: Ctx) -> dict[str, Any] | None:
    """有没转的、又没有转码后台在跑时，拉起 `podctl patterns jpg`。"""
    if not enabled(ctx) or any(t["kind"] == KIND for t in bg.running(ctx)):
        return None
    if not due(ctx, limit=1):
        return None
    return bg.spawn(ctx, ["patterns", "jpg"], kind=KIND)


def status(ctx: Ctx) -> dict[str, Any]:
    row = ctx.db.q1("SELECT COUNT(*) AS n, COALESCE(SUM(bytes), 0) AS b FROM pattern_jpgs")
    return {
        "enabled": enabled(ctx),
        "quality": quality(ctx),
        "converted": int(row["n"] or 0) if row else 0,
        "bytes": int(row["b"] or 0) if row else 0,
        "left": len(due(ctx)),
        "running": [t["task_id"] for t in bg.running(ctx) if t["kind"] == KIND],
    }


# ---------------------------------------------------------------- 新动销推送用


def file_for_row(ctx: Ctx, row: dict[str, Any]) -> dict[str, Any] | None:
    """一款「下载图案」的 JPG（推送用）：{data, filename, bytes}；做好的直接读，没做好的当场转一份（顺带记下，表里也换）。
    没有图案返回 None；原图超过上限时 data 为 None。读不到、下不来抛 _FAILURES 里的错。"""
    from . import listed_table  # 已上架的款依赖本模块，用时再导入

    code = row["code"]
    filename = f"{code}_图案.jpg"
    if row.get("asset_id"):
        source = listed_table._pattern_targets(ctx, [row]).get(code)
    else:
        source = mooya_source(code)
    if not source:
        return None
    done = ctx.db.q1("SELECT path, bytes FROM pattern_jpgs WHERE source = ?", (source,))
    if done:
        data = read_stored(ctx, done["path"])
        return {"data": data, "filename": filename, "bytes": len(data)}
    original = listed_table.pattern_file(ctx, row, original=True)
    if original is None:
        return None
    if original["data"] is None:
        return {"data": None, "filename": filename, "bytes": original["bytes"]}
    if enabled(ctx):
        made = convert(ctx, source, original["data"], origin=original.get("origin"))
        return {"data": made["data"], "filename": filename, "bytes": made["bytes"]}
    jpg, _w, _h = to_jpeg(original["data"], quality(ctx))
    return {"data": jpg, "filename": filename, "bytes": len(jpg)}
