"""S02H 节日与中文字识别（P20，2026-11-25）：拆解（和画面描述）之后看这张参考图是不是某个公共节日的主题图、
印花里有没有中文字（汉字）。

认出来的在之后每一轮裂变里由程序用上（用户 2026-11-25 定）：
- 节日（holiday）：所有方向（小变化、单字段大改、三处组合、二次大变化）都守住这个节日：主题 / 叙事情节 / 季节场景的
  大改只在同一个节日里换场景、情节或地点（字段字典 D05 / D06 / D07 的 holiday_change），不换成别的节日、不带到和它
  冲突的季节（plan.py 的 holiday_lock）；P18 复核把「换了节日」当冲突，P19 底图检查同样；DNA 编译请求带一句英文节日要求。
- 中文字（chinese_text）：每个方向都把印花里的中文字整段换成意思相近的英文（对得上文字单元的强制改 D49，对不上的
  走通用规则），P06 提示词里不许有汉字；DNA 编译带 english_text_only。

按拆解存（fission_locks，主键 analysis_id）：重新拆解要重新识别。人可以用 podctl seed locks --holiday / --no-holiday
改节日，人改过的不被自动识别覆盖（--force 才重跑）。没有画面描述的图也识别（中文字对不上单元，走通用规则）。
识别没做成不挡拆解也不挡策划（这一轮按不加锁走，下一轮策划前再补）。
plan.fission_locks（缺省 {holiday: true, chinese_text: true}）关掉的那一项策划时不用；两项都关时不识别。
"""

from __future__ import annotations

import re
from typing import Any

from .. import llm
from ..config import ConfigError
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

LOCKS_STAGE = "S02H"
LOCKS_PROMPT = "P20"
LOCKS_STEP = "S02H 节日与中文字识别"
SOURCE_AUTO, SOURCE_MANUAL = "auto", "manual"
HOLIDAY, CHINESE = "holiday", "chinese_text"
SETTING_KEYS = (HOLIDAY, CHINESE)
TEXT_KIND = "text"
# 汉字（基本区 + 扩展 A + 兼容区）；日文假名、韩文不算
HAN = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
HOLIDAY_CHARS = 12
HOLIDAY_EN_CHARS = 40
EVIDENCE_CHARS = 120
TEXT_CHARS = 60
WHERE_CHARS = 40
MAX_TEXTS = 12
MANUAL_EVIDENCE = "人工标记"


def has_han(value: Any) -> bool:
    return bool(HAN.search(str(value or "")))


def settings(ctx: Ctx) -> dict[str, bool]:
    """plan.fission_locks：{holiday, chinese_text} 两个开关（缺省都开）；写成 true / false 时两项一起开关。"""
    raw = ctx.setting("plan.fission_locks", True)
    if raw is None or isinstance(raw, bool):
        on = True if raw is None else raw
        return {key: on for key in SETTING_KEYS}
    if not isinstance(raw, dict):
        raise ConfigError(
            f"plan.fission_locks 要写成 {{holiday: true, chinese_text: true}} 或 true / false，现在是 {raw!r}"
        )
    unknown = sorted(set(raw) - set(SETTING_KEYS))
    if unknown:
        raise ConfigError(
            f"plan.fission_locks 只认 holiday / chinese_text，不认识 {unknown}"
        )
    return {key: bool(raw.get(key, True)) for key in SETTING_KEYS}


def enabled(ctx: Ctx) -> bool:
    """有一项开着就识别。"""
    return any(settings(ctx).values())


def get_record(ctx: Ctx, analysis_id: str | None) -> dict[str, Any] | None:
    """这份拆解的识别结果（holiday、chinese_text、来源、谁改的）；没有为 None。"""
    if not analysis_id:
        return None
    row = ctx.db.q1("SELECT * FROM fission_locks WHERE analysis_id = ?", (analysis_id,))
    if not row:
        return None
    out = dict(row)
    out["holiday"] = loads(out.pop("holiday_json"), None) or None
    out["chinese_text"] = list(loads(out.pop("chinese_json"), []) or [])
    out["detail"] = loads(out.pop("detail_json"), {}) or {}
    out["call_ids"] = loads(out.pop("call_ids_json"), []) or []
    return out


def for_analysis(ctx: Ctx, analysis_id: str | None) -> dict[str, Any]:
    """策划要用的锁：{holiday: {name, name_en, evidence} | None, chinese_text: [{text, where, unit_id}]}；
    开关关着的那一项、没识别过时为空（两项都关时不查库）。"""
    on = settings(ctx)
    rec = get_record(ctx, analysis_id) if any(on.values()) else None
    return {
        HOLIDAY: (rec or {}).get(HOLIDAY) if on[HOLIDAY] else None,
        CHINESE: list((rec or {}).get(CHINESE) or []) if on[CHINESE] else [],
    }


def for_seed(ctx: Ctx, seed_id: str) -> dict[str, Any]:
    """这张图最新拆解的锁（DNA 编译用，见 for_analysis）；没有这张图时为空。"""
    if not enabled(ctx):
        return for_analysis(ctx, None)
    row = ctx.db.q1(
        "SELECT latest_analysis_id FROM seeds WHERE seed_id = ?", (seed_id,)
    )
    return for_analysis(ctx, row["latest_analysis_id"] if row else None)


def chinese_by_unit(locks: dict[str, Any]) -> dict[str, list[str]]:
    """中文字按文字单元收：{unit_id: [原文]}（没对上单元的不在里面）。"""
    out: dict[str, list[str]] = {}
    for item in locks.get(CHINESE) or []:
        if item.get("unit_id"):
            out.setdefault(str(item["unit_id"]), []).append(str(item["text"]))
    return out


def text_units(desc: dict[str, Any] | None) -> list[dict[str, Any]]:
    """画面描述里的文字单元（给 P20 对中文字的位置）；没有描述时为空。"""
    return [
        {
            "unit_id": str(u["unit_id"]),
            "name": str(u.get("name") or u["unit_id"]),
            "en": str(u.get("en") or ""),
        }
        for u in profile.change_units(desc)
        if u.get("kind") == TEXT_KIND
    ]


def _validate_p20(unit_ids: list[str]):
    allowed = set(unit_ids)

    def check(result: dict[str, Any]) -> list[str]:
        errors = []
        used = [
            str(t.get("unit_id"))
            for t in result.get(CHINESE) or []
            if isinstance(t, dict) and t.get("unit_id")
        ]
        unknown = sorted({u for u in used if u not in allowed})
        if unknown:
            errors.append(
                f"chinese_text 用了 text_units 里没有的编号 {unknown}：unit_id 只能照抄 text_units 里的编号，对不上写 null"
            )
        holiday = result.get(HOLIDAY)
        if isinstance(holiday, dict) and not (
            plain(holiday.get("name")) and plain(holiday.get("name_en"))
        ):
            errors.append("holiday 要写 name 和 name_en；不是节日图时 holiday 写 null")
        return errors

    return check


def clean_holiday(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    name = clip(plain(raw.get("name")), HOLIDAY_CHARS)
    name_en = clip(plain(raw.get("name_en")), HOLIDAY_EN_CHARS)
    if not name or not name_en:
        return None
    return {
        "name": name,
        "name_en": name_en,
        "evidence": clip(plain(raw.get("evidence")), EVIDENCE_CHARS),
    }


def clean_texts(raw: Any, unit_ids: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """(留下的中文字, 丢掉的原文)：没有汉字的条目丢掉（拼音、英文、假名不算），同一单元同一段只留一条。"""
    kept: list[dict[str, Any]] = []
    dropped: list[str] = []
    seen: set[tuple[str, str | None]] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        text = clip(plain(item.get("text")), TEXT_CHARS)
        if not has_han(text):
            if text:
                dropped.append(text)
            continue
        uid = str(item.get("unit_id") or "").strip() or None
        if uid not in unit_ids:
            uid = None
        if (text, uid) in seen:
            continue
        seen.add((text, uid))
        kept.append(
            {
                "text": text,
                "where": clip(plain(item.get("where")), WHERE_CHARS),
                "unit_id": uid,
            }
        )
    return kept[:MAX_TEXTS], dropped


def _latest(
    ctx: Ctx, seed_id: str
) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
    seed = get_seed(ctx, seed_id)
    if seed["status"] == "blocked":
        raise StageError(f"{seed_id} 素材受限，已隔离，不做节日与中文字识别")
    analysis = latest_analysis(ctx, seed_id)
    if not analysis:
        raise StageError(f"{seed_id} 还没做 S02 拆解")
    analysis_id = analysis["analysis_id"]
    desc = profile.get_description(ctx, analysis_id)
    return seed, analysis_id, (desc or {}).get("result")


def _save(
    ctx: Ctx,
    seed_id: str,
    analysis_id: str,
    holiday: dict[str, str] | None,
    texts: list[dict[str, Any]],
    detail: dict[str, Any],
    *,
    source: str,
    by: str | None = None,
    out: llm.StageOutput | None = None,
    keep_call: dict[str, Any] | None = None,
) -> None:
    """写一条识别结果。keep_call：人工改节日时沿用上次自动识别的模型、版本与调用编号。"""
    now = now_iso()
    old = get_record(ctx, analysis_id)
    model = out.model if out else (keep_call or {}).get("model")
    version = out.prompt_version if out else (keep_call or {}).get("prompt_version")
    calls = out.call_ids if out else (keep_call or {}).get("call_ids") or []
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO fission_locks(analysis_id, seed_id, holiday_json, chinese_json, detail_json, source,"
            " decided_by, model, prompt_version, call_ids_json, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(analysis_id) DO UPDATE SET holiday_json = excluded.holiday_json,"
            " chinese_json = excluded.chinese_json, detail_json = excluded.detail_json, source = excluded.source,"
            " decided_by = excluded.decided_by, model = excluded.model, prompt_version = excluded.prompt_version,"
            " call_ids_json = excluded.call_ids_json, updated_at = excluded.updated_at",
            (
                analysis_id,
                seed_id,
                dumps(holiday) if holiday else None,
                dumps(texts),
                dumps(detail),
                source,
                by,
                model,
                version,
                dumps(calls),
                now,
                now,
            ),
        )
        log_event(
            conn,
            seed_id,
            "fission_locks_saved",
            {
                "analysis_id": analysis_id,
                "holiday": (holiday or {}).get("name"),
                "chinese_text": [t["text"] for t in texts],
                "source": source,
                "by": by,
                "replaced": old is not None,
            },
        )


def check_seed(ctx: Ctx, seed_id: str, *, force: bool = False) -> dict[str, Any]:
    """识别这张图最新拆解的节日与中文字（P20）。已识别过（含人改过的）时跳过，除非 force。"""
    seed, analysis_id, desc = _latest(ctx, seed_id)
    if get_record(ctx, analysis_id) and not force:
        return {**show(ctx, seed_id), "skipped": "已识别过（要重新识别加 --force）"}
    units = text_units(desc)
    if ctx.setting("pattern_extract.enabled", True) and pattern_path(ctx, seed_id):
        label = f"{seed_id} 从参考图提取的平面图案"
    else:
        label = f"{seed_id} 参考图原图：只看有效印花区域"
    out = llm.run_stage(
        ctx,
        LOCKS_PROMPT,
        scope_id=f"seed:{seed_id}",
        job_id=f"seed:{seed_id}",
        variables={
            "text_units": units,
            "reference_profile": profile.reference_profile(ctx, analysis_id),
        },
        images={"source_image": [vision_image(ctx, seed_bytes(ctx, seed), label)]},
        extra_validate=_validate_p20([u["unit_id"] for u in units]),
    )
    holiday = clean_holiday(out.result.get(HOLIDAY))
    texts, dropped = clean_texts(out.result.get(CHINESE), {u["unit_id"] for u in units})
    detail: dict[str, Any] = {"notes": clip(plain(out.result.get("notes")), 200)}
    if dropped:
        detail["dropped_texts"] = dropped[:MAX_TEXTS]
    _save(
        ctx, seed_id, analysis_id, holiday, texts, detail, source=SOURCE_AUTO, out=out
    )
    return show(ctx, seed_id)


def parse_holiday(value: str) -> dict[str, str]:
    """人工标的节日：「圣诞节:Christmas」（中文名:英文名，冒号可以是全角）。"""
    name, _, name_en = str(value or "").replace("：", ":").partition(":")
    holiday = clean_holiday(
        {"name": name.strip(), "name_en": name_en.strip(), "evidence": MANUAL_EVIDENCE}
    )
    if holiday is None:
        raise StageError(
            "--holiday 写成「中文名:英文名」，如 --holiday 圣诞节:Christmas、--holiday 春节:Lunar New Year"
        )
    return holiday


def set_holiday(
    ctx: Ctx, seed_id: str, holiday: dict[str, str] | None, *, by: str
) -> dict[str, Any]:
    """人定这张图是哪个节日（None = 不是节日图）：之后的策划照它锁节日，自动识别不再覆盖（--force 除外）。
    还没识别过时先识别一次（中文字照自动识别的结果）。"""
    _, analysis_id, _ = _latest(ctx, seed_id)
    if get_record(ctx, analysis_id) is None:
        check_seed(ctx, seed_id)
    old = get_record(ctx, analysis_id) or {}
    detail = dict(old.get("detail") or {})
    if old.get("source") == SOURCE_AUTO:
        # 留着自动识别当时的结论，人改错了能对照
        detail["auto_holiday"] = old.get(HOLIDAY)
    _save(
        ctx,
        seed_id,
        analysis_id,
        holiday,
        list(old.get(CHINESE) or []),
        detail,
        source=SOURCE_MANUAL,
        by=by,
        keep_call=old,
    )
    return show(ctx, seed_id)


def show(ctx: Ctx, seed_id: str) -> dict[str, Any]:
    """这张图最新拆解的识别结果（不调用模型）；text_units 是能对上中文字的文字单元。"""
    _, analysis_id, desc = _latest(ctx, seed_id)
    rec = get_record(ctx, analysis_id)
    out: dict[str, Any] = {
        "seed_id": seed_id,
        "analysis_id": analysis_id,
        "settings": settings(ctx),
        "checked": rec is not None,
        "text_units": [f"{u['unit_id']} {u['name']}" for u in text_units(desc)],
        HOLIDAY: None,
        CHINESE: [],
    }
    if rec is None:
        return out
    out.update(
        {
            HOLIDAY: rec[HOLIDAY],
            CHINESE: rec[CHINESE],
            "source": rec["source"],
            "decided_by": rec["decided_by"],
            "updated_at": rec["updated_at"],
            "notes": rec["detail"].get("notes"),
        }
    )
    return out


def check_quietly(ctx: Ctx, seed_id: str) -> dict[str, Any]:
    """拆解流程里的 S02H：开着才做；没识别成只记事件和 locks_error，拆解照常往下走（策划前会再补）。

    预算阻断照常抛出（后面的阶段一样会被挡住）。
    """
    if not enabled(ctx):
        return {}
    try:
        out = check_seed(ctx, seed_id)
    except (StageError, llm.LLMError) as exc:
        error = f"{type(exc).__name__}：{exc}"[:300]
        with ctx.db.tx() as conn:
            log_event(conn, seed_id, "fission_locks_failed", {"error": error})
        return {"locks_error": error}
    return {
        k: out[k]
        for k in ("analysis_id", HOLIDAY, CHINESE, "skipped", "source")
        if k in out
    }


def ensure(ctx: Ctx, fam: dict[str, Any]) -> dict[str, Any] | None:
    """正式策划前：开着、这个系列用的就是最新拆解、还没识别过时补识别一次（老图在下一次策划前补上）。

    没识别成不挡策划（这一轮按不加锁走，下一轮再补）；预览（preview_slots）不调这里、不花钱。
    """
    if not enabled(ctx) or not fam.get("seed_id"):
        return None
    analysis_id = fam["spec"].get("analysis_id") or fam.get("analysis_id")
    if not analysis_id or get_record(ctx, analysis_id):
        return None
    seed = get_seed(ctx, fam["seed_id"])
    if seed["latest_analysis_id"] != analysis_id or seed["status"] == "blocked":
        return None
    return check_quietly(ctx, fam["seed_id"])


def summary_text(locks: dict[str, Any]) -> str:
    """给人看的一句：「圣诞节 · 中文字 2 段（福、新年快乐）」；都没有时为空串。"""
    parts = []
    if locks.get(HOLIDAY):
        parts.append(f"节日 {locks[HOLIDAY]['name']}")
    texts = [t["text"] for t in locks.get(CHINESE) or []]
    if texts:
        parts.append(
            f"中文字 {len(texts)} 段（{'、'.join(texts[:4])}{'…' if len(texts) > 4 else ''}）"
        )
    return " · ".join(parts)
