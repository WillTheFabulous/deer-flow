"""S02K 既有角色识别（P16）：画面描述之后，看这张图的可变单元里哪些本身就是可识别的既有角色（动画、电影、
游戏、绘本里有名有姓的角色，或照着它们画的），以及哪些文字是作品专属的关联文字（台词、口号、角色名、作品名）。

认出来的单元在之后的每个裂变方向里由程序强制改掉（plan.py 的 forced）：角色 / 物件整个换成原创主体（D09），
只沿用位置、大小、姿态、配色和画风；文字整段改写成原创文字（D49），排版和字体风格照原样。方向里带 originalize，
P06 / P07 照它写指令、查图。起因是 2026-11-04 F102（圣诞夜惊魂群像）、F101（格林奇）的方向都要求原角色照留，
和项目约束「不出现可识别的既有角色」冲突，三十多个方向在 P06 被拦下；同晚 F101 又因格林奇台词被拦 8 个、跳过 17 个。

按拆解存（known_characters，主键 analysis_id）：重新拆解要重新识别；人可以用 podctl seed known --set / --clear 改，
人改过的不被自动识别覆盖（--force 才重跑）。没有可变单元清单的图（画面描述没写成、旧版）不识别，策划照旧。
plan.known_characters（缺省 true）关掉时拆解不识别、策划不强制换（回到以前的做法）。
"""

from __future__ import annotations

from typing import Any

from .. import llm
from ..context import Ctx
from ..db import log_event
from ..util import clip, dumps, loads, now_iso, plain
from . import profile
from .common import (
    StageError,
    get_seed,
    latest_analysis,
    pattern_path,
    seed_bytes,
    vision_image,
)

KNOWN_STAGE = "S02K"
KNOWN_PROMPT = "P16"
KNOWN_STEP = "S02K 既有角色识别"
SOURCE_AUTO, SOURCE_MANUAL = "auto", "manual"
# 能整个换掉的单元类型（换主体 D09 只挂这两类）；文字单元（D49 文字内容）整段改写
SWAPPABLE_KINDS = ("character", "object")
TEXT_KIND = "text"
KNOWN_KINDS = (*SWAPPABLE_KINDS, TEXT_KIND)
SOURCE_CHARS = 60
EVIDENCE_CHARS = 120
MANUAL_SOURCE = "人工标记"
NO_UNITS_NOTE = "没有能整个换掉的角色、物件或文字单元"


def enabled(ctx: Ctx) -> bool:
    return bool(ctx.setting("plan.known_characters", True))


def get_record(ctx: Ctx, analysis_id: str | None) -> dict[str, Any] | None:
    """这份拆解的识别结果（unit_ids、detail{units: {unit_id: {source, evidence}}, notes}、来源、谁改的）；没有为 None。"""
    if not analysis_id:
        return None
    row = ctx.db.q1(
        "SELECT * FROM known_characters WHERE analysis_id = ?", (analysis_id,)
    )
    if not row:
        return None
    out = dict(row)
    out["unit_ids"] = [str(u) for u in loads(out.pop("unit_ids_json"), []) or []]
    out["detail"] = loads(out.pop("detail_json"), {}) or {}
    out["call_ids"] = loads(out.pop("call_ids_json"), []) or []
    return out


def flagged(ctx: Ctx, analysis_id: str | None) -> dict[str, dict[str, str]]:
    """策划要强制换掉的单元：{unit_id: {source, evidence}}；关着、没识别过或一个都不是时为空。"""
    if not enabled(ctx):
        return {}
    rec = get_record(ctx, analysis_id)
    if not rec:
        return {}
    units = rec["detail"].get("units") or {}
    return {uid: dict(units.get(uid) or {}) for uid in rec["unit_ids"]}


def candidate_units(desc: dict[str, Any] | None) -> list[dict[str, Any]]:
    """画面描述里能强制改掉的单元（角色 / 物件主体 / 文字），给 P16 看、给人工标记核对编号。"""
    return [
        {
            "unit_id": str(u["unit_id"]),
            "name": str(u.get("name") or u["unit_id"]),
            "kind": u.get("kind"),
            "object_ids": [str(o) for o in u.get("object_ids") or []],
            "parent": str(u["parent"]) if u.get("parent") else None,
            "en": str(u.get("en") or ""),
        }
        for u in profile.change_units(desc)
        if u.get("kind") in KNOWN_KINDS
    ]


def _validate_p16(unit_ids: list[str]):
    allowed = set(unit_ids)

    def check(result: dict[str, Any]) -> list[str]:
        ids = [
            str(u.get("unit_id"))
            for u in result.get("known_units") or []
            if isinstance(u, dict)
        ]
        errors = []
        unknown = sorted({i for i in ids if i not in allowed})
        if unknown:
            errors.append(
                f"known_units 用了 units 里没有的编号 {unknown}：unit_id 只能照抄 units 里的编号"
            )
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            errors.append(f"known_units 里 {dup} 写了不止一条：每个单元只写一条")
        return errors

    return check


def _latest(
    ctx: Ctx, seed_id: str
) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    seed = get_seed(ctx, seed_id)
    if seed["status"] == "blocked":
        raise StageError(f"{seed_id} 素材受限，已隔离，不做既有角色识别")
    analysis = latest_analysis(ctx, seed_id)
    if not analysis:
        raise StageError(f"{seed_id} 还没做 S02 拆解")
    analysis_id = analysis["analysis_id"]
    desc = profile.get_description(ctx, analysis_id)
    return seed, analysis_id, (desc or {}).get("result")


def _no_inventory(seed_id: str, analysis_id: str) -> dict[str, Any]:
    return {
        "seed_id": seed_id,
        "analysis_id": analysis_id,
        "skipped": f"还没有可变单元清单（画面描述没写成或是旧版）：先 podctl seed describe {seed_id} --force",
    }


def _save(
    ctx: Ctx,
    seed_id: str,
    analysis_id: str,
    unit_ids: list[str],
    detail: dict[str, Any],
    *,
    source: str,
    by: str | None = None,
    out: llm.StageOutput | None = None,
) -> None:
    now = now_iso()
    replaced = get_record(ctx, analysis_id) is not None
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO known_characters(analysis_id, seed_id, unit_ids_json, detail_json, source, decided_by,"
            " model, prompt_version, call_ids_json, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(analysis_id) DO UPDATE SET unit_ids_json = excluded.unit_ids_json,"
            " detail_json = excluded.detail_json, source = excluded.source, decided_by = excluded.decided_by,"
            " model = excluded.model, prompt_version = excluded.prompt_version,"
            " call_ids_json = excluded.call_ids_json, updated_at = excluded.updated_at",
            (
                analysis_id,
                seed_id,
                dumps(unit_ids),
                dumps(detail),
                source,
                by,
                out.model if out else None,
                out.prompt_version if out else None,
                dumps(out.call_ids if out else []),
                now,
                now,
            ),
        )
        log_event(
            conn,
            seed_id,
            "known_characters_saved",
            {
                "analysis_id": analysis_id,
                "unit_ids": unit_ids,
                "source": source,
                "by": by,
                "replaced": replaced,
            },
        )


def check_seed(ctx: Ctx, seed_id: str, *, force: bool = False) -> dict[str, Any]:
    """识别这张图最新拆解里的既有角色单元（P16）。已识别过（含人改过的）时跳过，除非 force。"""
    seed, analysis_id, desc = _latest(ctx, seed_id)
    if desc is None or "change_units" not in desc:
        return _no_inventory(seed_id, analysis_id)
    if get_record(ctx, analysis_id) and not force:
        return {**show(ctx, seed_id), "skipped": "已识别过（要重新识别加 --force）"}
    units = candidate_units(desc)
    if not units:
        _save(
            ctx,
            seed_id,
            analysis_id,
            [],
            {"units": {}, "notes": NO_UNITS_NOTE},
            source=SOURCE_AUTO,
        )
        return show(ctx, seed_id)
    if ctx.setting("pattern_extract.enabled", True) and pattern_path(ctx, seed_id):
        label = f"{seed_id} 从参考图提取的平面图案"
    else:
        label = f"{seed_id} 参考图原图：只看有效印花区域"
    out = llm.run_stage(
        ctx,
        KNOWN_PROMPT,
        scope_id=f"seed:{seed_id}",
        job_id=f"seed:{seed_id}",
        variables={
            "units": units,
            "reference_profile": profile.reference_profile(ctx, analysis_id),
        },
        images={"source_image": [vision_image(ctx, seed_bytes(ctx, seed), label)]},
        extra_validate=_validate_p16([u["unit_id"] for u in units]),
    )
    found: dict[str, dict[str, str]] = {}
    for item in out.result.get("known_units") or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("unit_id"))
        if uid in found:
            continue
        found[uid] = {
            "source": clip(plain(item.get("source")), SOURCE_CHARS),
            "evidence": clip(plain(item.get("evidence")), EVIDENCE_CHARS),
        }
    order = [u["unit_id"] for u in units]
    unit_ids = [uid for uid in order if uid in found]
    _save(
        ctx,
        seed_id,
        analysis_id,
        unit_ids,
        {"units": found, "notes": clip(plain(out.result.get("notes")), 200)},
        source=SOURCE_AUTO,
        out=out,
    )
    return show(ctx, seed_id)


def set_manual(
    ctx: Ctx, seed_id: str, unit_ids: list[str], *, by: str
) -> dict[str, Any]:
    """人定哪些单元是既有角色（空列表 = 一个都不是）：之后的策划照它强制换，自动识别不再覆盖（--force 除外）。"""
    _, analysis_id, desc = _latest(ctx, seed_id)
    if desc is None or "change_units" not in desc:
        raise StageError(_no_inventory(seed_id, analysis_id)["skipped"])
    units = {u["unit_id"]: u for u in candidate_units(desc)}
    wanted = list(dict.fromkeys(str(u).strip() for u in unit_ids if str(u).strip()))
    unknown = [u for u in wanted if u not in units]
    if unknown:
        raise StageError(
            f"{seed_id} 没有能标的单元 {unknown}：只能写角色 / 物件 / 文字单元的编号 {sorted(units)}"
            f"（podctl seed known {seed_id} 列着）"
        )
    old = get_record(ctx, analysis_id)
    before = (old or {}).get("detail", {}).get("units") or {}
    found = {
        uid: dict(before.get(uid) or {"source": MANUAL_SOURCE, "evidence": ""})
        for uid in wanted
    }
    notes = (old or {}).get("detail", {}).get("notes")
    _save(
        ctx,
        seed_id,
        analysis_id,
        wanted,
        {"units": found, **({"notes": notes} if notes else {})},
        source=SOURCE_MANUAL,
        by=by,
    )
    return show(ctx, seed_id)


def show(ctx: Ctx, seed_id: str) -> dict[str, Any]:
    """这张图最新拆解的识别结果（不调用模型）；units 是能标的角色 / 物件 / 文字单元。"""
    _, analysis_id, desc = _latest(ctx, seed_id)
    units = {u["unit_id"]: u for u in candidate_units(desc)}
    rec = get_record(ctx, analysis_id)
    out: dict[str, Any] = {
        "seed_id": seed_id,
        "analysis_id": analysis_id,
        "enabled": enabled(ctx),
        "checked": rec is not None,
        "units": [f"{uid} {u['name']}" for uid, u in units.items()],
        "known": [],
    }
    if rec is None:
        return out
    detail = rec["detail"].get("units") or {}
    out.update(
        {
            "source": rec["source"],
            "decided_by": rec["decided_by"],
            "updated_at": rec["updated_at"],
            "notes": rec["detail"].get("notes"),
            "known": [
                {
                    "unit_id": uid,
                    "name": (units.get(uid) or {}).get("name"),
                    **(detail.get(uid) or {}),
                }
                for uid in rec["unit_ids"]
            ],
        }
    )
    return out


def check_quietly(ctx: Ctx, seed_id: str) -> dict[str, Any]:
    """拆解流程里的 S02K：开着才做；没识别成只记事件和 known_error，拆解照常往下走（策划前会再补）。

    预算阻断照常抛出（后面的阶段一样会被挡住）。
    """
    if not enabled(ctx):
        return {}
    try:
        out = check_seed(ctx, seed_id)
    except (StageError, llm.LLMError) as exc:
        error = f"{type(exc).__name__}：{exc}"[:300]
        with ctx.db.tx() as conn:
            log_event(conn, seed_id, "known_check_failed", {"error": error})
        return {"known_error": error}
    return {
        k: out[k] for k in ("analysis_id", "known", "skipped", "source") if k in out
    }


def ensure(ctx: Ctx, fam: dict[str, Any]) -> dict[str, Any] | None:
    """正式策划前：开着、这个系列用的就是最新拆解、它有可变单元清单、还没识别过时补识别一次。

    没识别成不挡策划（这一轮按没有既有角色策划，下一轮再补）；预览（preview_slots）不调这里、不花钱。
    """
    if not enabled(ctx) or not fam.get("seed_id"):
        return None
    analysis_id = fam["spec"].get("analysis_id") or fam.get("analysis_id")
    if not analysis_id or get_record(ctx, analysis_id):
        return None
    seed = get_seed(ctx, fam["seed_id"])
    if seed["latest_analysis_id"] != analysis_id or seed["status"] == "blocked":
        return None
    desc = profile.get_description(ctx, analysis_id)
    if not desc or "change_units" not in (desc["result"] or {}):
        return None
    return check_quietly(ctx, fam["seed_id"])
