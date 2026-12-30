"""定制款判定提前到选款时（2026-12-24，feature-plans/pod-custom-listing）：程序先猜（预填），人在候选表里标。

- 候选表三列（开关 temu.custom.marks，只给打开以后新建的候选表，不补老表；哪些表有记在 meta custom.tables）：
  「定制提示」程序写（猜是定制款时写为什么，猜不是的空着）；「定制款」「不是定制」人勾。排在「2D 标签」后面，三个画册和
  「N店已选」的卡片上都有；不影响选中，按钮行上勾它算点了按钮（candidate_stores.action_columns）。
- 模板：「候选表模板」在每周选款表备模板时补上三列（upgrade_templates），从它复制的表继承（inherit）。
- 预填（judge，只看库里已有的东西、不调模型）：出图提示词里带引号、要印到图上的字是占位字（NAME、Your Name、[text]…），
  或整句是人名 / 宠物名（references/custom_names.json），或参考图「可定制位」（D50）里已有的名字还在引号里；这个方向改了
  D50；参考图上有名字、而这个方向是照着原字重画的（Pattern DNA）或图生图没提任何字。没有出图提示词的（人传的图）不猜（NULL）。改了规则或词表把 PREFILL_VERSION 加 1，
  没人标过的下次用到时重算。
- 记在 custom_marks（一款一行）：prefill 预填、human 人标的（以后都听它的）、cell 候选表那一行两个勾上次看到的样子：
  变了才当成人改的，所以命令行标的、没读到的都不会被巡检改回去。
- 勾（只认原图行，套图行上的不算）：记录变更事件（table_event）当场处理，巡检整张读时兜底（poll_table）。两个都勾上时听
  后勾的那个、把先勾的取消；第一次看到就两个都勾着的分不出先后，不算定，备注提醒只留一个。取消勾 = 撤回。
- 预填参不参与自动发布看 temu.custom.auto（回测达标才开，见 feature 文档「预填验收标准」）：关着时只当提示，不交给 mooya。
- 交给 mooya（mooya_listing）：交单时带上人标的（和开着 auto 时的预填，submit_fields）；交了以后又标 / 撤回的转 mooya 的
  custom 动作（change）。地毯款看扩图前的那张原图标的（for_listings）。
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import feishu, feishu_table, rug, store, table_registry, trace
from .context import Ctx
from .db import log_event
from .paths import REFERENCES_DIR
from .util import dumps, loads, now_iso, utcnow

HINT_FIELD = "定制提示"
YES_FIELD = "定制款"
NO_FIELD = "不是定制"
FIELDS = (HINT_FIELD, YES_FIELD, NO_FIELD)
TICKS = (YES_FIELD, NO_FIELD)
HINT_HELP = (
    "程序自动填，手改不算：这张图上像是要印名字或「NAME」这类占位字，可能要按定制款卖，写了是哪几个字。"
    "看一眼：是就勾「定制款」，不是就勾「不是定制」。空着 = 程序没看出来，不代表一定不是。"
)
YES_HELP = (
    "按定制款卖就勾上（买家下单时能换名字 / 文字的那种）。勾了就算同意：这家店开了定制发布的，套图出完按定制价直接发布到 Temu，"
    "中间不再问，发布后改不回普通款，还要人在 Temu 填定制信息；别再手工上这一款，会重复。没开的店照旧要人手工上。"
    "随时能勾，已经建进妙手以后再改不算；取消勾算撤回。只勾它不算选中；套图行上的勾不算。"
)
NO_HELP = (
    "图上有名字、但就按普通款卖，勾这个。随时能勾，已经建进妙手以后再改不算；取消勾算撤回。"
    "两个都不勾时，程序猜的和写标题时判的一致才自动上，不一致会停下来等人定。套图行上的勾不算。"
)


def _help(text: str) -> dict[str, Any]:
    return {"disable_sync": True, "text": text}


SPECS: tuple[dict[str, Any], ...] = (
    {"field_name": HINT_FIELD, "type": 1, "description": _help(HINT_HELP)},
    {"field_name": YES_FIELD, "type": 7, "description": _help(YES_HELP)},
    {"field_name": NO_FIELD, "type": 7, "description": _help(NO_HELP)},
)
# 有这三列的候选表（和候选表模板）：{"done": [table_id], "attempts": {table_id: 次数}, "error": 最近的原因}
TABLES_META_KEY = "custom.tables"
BOTH_NOTE = "「定制款」和「不是定制」都勾着，不知道听哪个：只留一个"
TRACE_STAGE = "custom"
POLL_BY = "feishu:选款表"
# 预填规则的版本：改了规则或词表就加 1（没人标过的款下次用到时重算），并拿没看过的新数据重新回测
# 1 = 2026-12-24 第一版（12-10 至 12-23 的回测：找出率 91%，但有 2 天不一致超过 5 款，没过）；2 = 同日补上放照片等占位字
PREFILL_VERSION = 2
NAMES_PATH = REFERENCES_DIR / "custom_names.json"
_CHUNK = 200
_FAILURES = (feishu.FeishuError, store.StorageError, OSError, httpx.HTTPError, KeyError)


# ---------------------------------------------------------------- 开关


def enabled(ctx: Ctx) -> bool:
    """新建的候选表带不带这三列（要开着 Temu 自动上架）。"""
    return bool(ctx.setting("temu.enabled", False)) and bool(ctx.setting("temu.custom.marks", False))


def auto(ctx: Ctx) -> bool:
    """预填参不参与自动发布（关着时只当提示，不交给 mooya）。"""
    return enabled(ctx) and bool(ctx.setting("temu.custom.auto", False))


# ---------------------------------------------------------------- 预填：看出图提示词里要印的字


# 占位字：[name] / your name / custom text / pet name / 整句是 NAME、Name、name/text、initials、YYYY；
# 版本 2 加上放照片的（add your photo、PET PHOTO）、NAME HERE、NAME'S …、留着下划线的空（EST. ____）
_PLACE = re.compile(
    r"(?i:\[\s*(?:your\s*)?(?:name|text|photo|date)\s*\]|\byour\s*name\b|\bcustom\s*(?:name|text)\b"
    r"|\b(?:player|child|kid|baby|pet|dog|cat|first|last|family)(?:'?s)?\s*name\b"
    r"|\b(?:your|add|upload|insert|place)\s+(?:your\s+|a\s+|the\s+)?(?:own\s+)?(?:photo|picture|name)s?\b"
    r"|\b(?:name|photo|picture|text)\s+here\b|\b(?:pet|dog|cat|family)(?:'?s)?\s+photo\b|_{2,}"
    r"|^\W*(?:name\s*/\s*text|text\s*/\s*name|initials?|monogram|your (?:text|photo))\W*$|^\W*Y{4}\W*$)"
    r"|^\W*(?:NAMES?|Names?)\W*$|\bNAME['’]S\b"
)
# 圣经章节号（Isaiah 53:5）里的人名不算
_VERSE = re.compile(r"\d\s*:\s*\d")
_QUOTED = re.compile(r"[\"“”]([^\"“”\n]{1,90})[\"“”]")
_POSSESSIVE = re.compile(r"^\W*([A-Za-z]+)['’][sS]\b")
_SLOT_KEYS = re.compile(r"(?i)current|placeholder|existing_text")
_SLOT_QUOTED = re.compile(r"[“\"]([A-Za-z][A-Za-z' .]{0,20})[”\"]")
_MAX_QUOTES = 40
_NAME_WORDS = 6
_EVIDENCE = ("observed", "inferred", "judgment", "user_provided")
_TEXT_FIELDS = ("D49", "D50")
_SLOT_FIELD = "D50"
_IN_PLACE_KINDS = ("small", "derived")
# Pattern DNA 方向：换画法重画，参考图上的字原样保留
_DNA_KIND = "dna"


@functools.lru_cache(maxsize=1)
def words() -> dict[str, frozenset[str]]:
    data = json.loads(NAMES_PATH.read_text(encoding="utf-8"))
    return {k: frozenset(v) for k, v in data.items() if isinstance(v, list)}


def _tokens(text: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z]+", re.sub(r"['’][sS]\b", "", text))]


def is_name(word: str) -> bool:
    w = words()
    return (word in w["people"] or word in w["pets"]) and word not in w["ambiguous"]


def name_only(quote: str) -> bool:
    """整句就是名字：去掉「Team」「Happy Birthday」这类连着写的词以后全是名字，或以「Emma's」开头。"""
    if _VERSE.search(quote):
        return False
    parts = _tokens(quote)
    if not parts or len(parts) > _NAME_WORDS:
        return False
    core = [w for w in parts if w not in words()["fill"]]
    if core and all(is_name(w) for w in core):
        return True
    owner = _POSSESSIVE.match(quote)
    return bool(owner and is_name(owner.group(1).lower()))


@dataclass(frozen=True)
class Facts:
    """猜一款是不是定制款要看的几样（都是库里已有的）。"""

    quotes: tuple[str, ...] = ()
    kind: str = ""
    text_changed: bool = False
    slot_changed: bool = False
    ref_names: frozenset[str] = field(default_factory=frozenset)
    prompted: bool = True


def judge(facts: Facts) -> tuple[bool | None, str]:
    """（猜是不是定制款, 为什么）；没有出图提示词的不猜（None）。"""
    if not facts.prompted:
        return None, ""
    for quote in facts.quotes:
        if _PLACE.search(quote):
            return True, f"图上要印「{_short(quote)}」这类占位字"
    for quote in facts.quotes:
        if name_only(quote):
            return True, f"图上要印「{_short(quote)}」"
    if facts.ref_names:
        for quote in facts.quotes:
            if set(_tokens(quote)) & facts.ref_names and not _VERSE.search(quote):
                return True, f"参考图上的名字还在：「{_short(quote)}」"
    if facts.slot_changed:
        return True, "这个方向改了参考图的可定制位"
    if facts.ref_names and facts.kind == _DNA_KIND:
        return True, f"参考图上有名字「{'、'.join(sorted(facts.ref_names))}」，这个方向照着参考图的字重画"
    if facts.ref_names and facts.kind in _IN_PLACE_KINDS and not facts.quotes and not facts.text_changed:
        return True, f"参考图上有名字「{'、'.join(sorted(facts.ref_names))}」，改图时没提到，多半还在"
    return False, ""


def _short(text: str, limit: int = 30) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def quotes_of(render: dict[str, Any] | None) -> tuple[tuple[str, ...], bool]:
    """出图提示词里带引号的字（去重，最多 _MAX_QUOTES 个），和有没有提示词。"""
    render = render or {}
    i2i = render.get("i2i_prompts")
    texts = [str(render.get("final_prompt") or "")]
    texts += [str(v or "") for v in i2i.values()] if isinstance(i2i, dict) else []
    text = "\n".join(texts)
    found = tuple(dict.fromkeys(q.strip() for q in _QUOTED.findall(text)))[:_MAX_QUOTES]
    return found, bool(text.strip())


def ref_names(analysis: dict[str, Any] | None) -> frozenset[str]:
    """参考图「可定制位」（D50）里已经写着的名字（小写）；拆解没看到可定制位的为空。"""
    skip = words()["fill"] | words()["kin"] | words()["ambiguous"]
    for item in (analysis or {}).get("fields") or []:
        if not isinstance(item, dict) or item.get("field_id") != _SLOT_FIELD or item.get("evidence_type") not in _EVIDENCE:
            continue
        texts: set[str] = set()
        _collect_slot(item.get("value"), "", texts)
        found = {w for t in texts for w in _tokens(t) if w not in skip and len(w) > 1}
        return frozenset(w for w in found if is_name(w) or w == "name")
    return frozenset()


def _collect_slot(value: Any, key: str, out: set[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _collect_slot(v, str(k), out)
    elif isinstance(value, list):
        for v in value:
            _collect_slot(v, key, out)
    elif isinstance(value, str):
        if _SLOT_KEYS.search(key) and len(value) <= 24:
            out.add(value)
        if re.search("姓名|名字|定制", value) and not re.search("未见|没有|无明确|不存在", value):
            out.update(_SLOT_QUOTED.findall(value))


def load_facts(q: Callable[..., Iterable[Any]], asset_ids: Iterable[str]) -> dict[str, Facts]:
    """从业务库取这些款的 Facts（q 是 db.q；回测用只读连接时传自己的）。找不到的不在结果里。"""
    ids = list(dict.fromkeys(asset_ids))
    out: dict[str, Facts] = {}
    names: dict[str, frozenset[str]] = {}
    for i in range(0, len(ids), _CHUNK):
        chunk = ids[i : i + _CHUNK]
        rows = list(
            q(
                "SELECT a.asset_id, f.seed_id, j.render_spec_json, v.plan_json FROM assets a"
                " JOIN variants v ON v.variant_id = a.variant_id"
                " JOIN families f ON f.family_id = v.family_id AND f.family_version = v.family_version"
                " LEFT JOIN jobs j ON j.job_id = a.job_id"
                f" WHERE a.asset_id IN ({','.join('?' * len(chunk))})",
                tuple(chunk),
            )
        )
        seeds = sorted({r["seed_id"] for r in rows} - set(names))
        for j in range(0, len(seeds), _CHUNK):
            part = seeds[j : j + _CHUNK]
            for r in q(
                "SELECT seed_id, result_json FROM analyses n WHERE seed_id IN"
                f" ({','.join('?' * len(part))}) AND analysis_version ="
                " (SELECT MAX(m.analysis_version) FROM analyses m WHERE m.seed_id = n.seed_id)",
                tuple(part),
            ):
                names[r["seed_id"]] = ref_names(loads(r["result_json"], {}) or {})
        for r in rows:
            plan = loads(r["plan_json"], {}) or {}
            changed = [c for c in plan.get("changed_fields") or [] if isinstance(c, dict) and c.get("field_id") in _TEXT_FIELDS]
            quotes, prompted = quotes_of(loads(r["render_spec_json"], {}) or {})
            out[r["asset_id"]] = Facts(
                quotes=quotes,
                kind=str(plan.get("kind") or plan.get("task_type") or ""),
                text_changed=bool(changed),
                slot_changed=any(c["field_id"] == _SLOT_FIELD for c in changed),
                ref_names=names.get(r["seed_id"], frozenset()),
                prompted=prompted,
            )
    return out


# ---------------------------------------------------------------- 记录


def _bool(value: Any) -> bool | None:
    return None if value is None else bool(value)


def marks(ctx: Ctx, asset_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """已经记下的：{asset_id: {prefill, prefill_why, prefill_version, human, human_by, human_source, human_at, cell}}。"""
    ids = list(dict.fromkeys(asset_ids))
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        for r in ctx.db.q(f"SELECT * FROM custom_marks WHERE asset_id IN ({','.join('?' * len(chunk))})", tuple(chunk)):
            out[r["asset_id"]] = {**dict(r), "prefill": _bool(r["prefill"]), "human": _bool(r["human"])}
    return out


def ensure(ctx: Ctx, asset_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """这些款的判定；没猜过的、按旧规则猜的现在猜了记下（人标的不动）。"""
    ids = list(dict.fromkeys(asset_ids))
    have = marks(ctx, ids)
    todo = [a for a in ids if int((have.get(a) or {}).get("prefill_version") or 0) < PREFILL_VERSION]
    if not todo:
        return have
    facts = load_facts(ctx.db.q, todo)
    now = now_iso()
    with ctx.db.tx() as conn:
        for asset_id, fact in facts.items():
            guess, why = judge(fact)
            conn.execute(
                "INSERT INTO custom_marks(asset_id, prefill, prefill_why, prefill_version, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(asset_id) DO UPDATE SET prefill = excluded.prefill,"
                " prefill_why = excluded.prefill_why, prefill_version = excluded.prefill_version,"
                " updated_at = excluded.updated_at",
                (asset_id, None if guess is None else int(guess), why or None, PREFILL_VERSION, now, now),
            )
    return marks(ctx, ids)


def decide(
    ctx: Ctx, asset_id: str, human: bool | None, *, by: str | None, source: str, cell: str | None = None
) -> bool:
    """记下人标的（None = 撤回）；cell 给了就一起记候选表那一行现在的样子。和原来一样时只更新 cell。返回变了没有。"""
    old = marks(ctx, [asset_id]).get(asset_id) or {}
    changed = old.get("human") is not human
    now = now_iso()
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO custom_marks(asset_id, prefill_version, created_at, updated_at) VALUES(?, 0, ?, ?)"
            " ON CONFLICT(asset_id) DO NOTHING",
            (asset_id, now, now),
        )
        if cell is not None:
            conn.execute("UPDATE custom_marks SET cell = ?, updated_at = ? WHERE asset_id = ?", (cell or None, now, asset_id))
        if changed:
            conn.execute(
                "UPDATE custom_marks SET human = ?, human_by = ?, human_source = ?, human_at = ?, updated_at = ? WHERE asset_id = ?",
                (None if human is None else int(human), by, source, now, now, asset_id),
            )
            trace.record(
                conn,
                asset_id,
                TRACE_STAGE,
                frm=_word(old.get("human")),
                to=_word(human),
                actor=by,
                source=source,
                reason={True: "人标：按定制款卖", False: "人标：不是定制款", None: "撤回定制判定"}[human],
                payload={"prefill": old.get("prefill"), "why": old.get("prefill_why")},
            )
    return changed


def _word(human: bool | None) -> str | None:
    return None if human is None else YES if human else NO


# ---------------------------------------------------------------- 交给 mooya


def for_listings(ctx: Ctx, asset_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """上架用的判定 {款: 记录}（没有记录是空字典）：地毯款看扩图前的那张原图；开着 auto 时没猜过的现在猜。"""
    ids = list(dict.fromkeys(asset_ids))
    rugs = rug.rug_assets(ctx, ids)
    sources = {a: (rug.source_of(ctx, a) or a) if a in rugs else a for a in ids}
    have = ensure(ctx, sources.values()) if auto(ctx) else marks(ctx, sources.values())
    return {a: have.get(source) or {} for a, source in sources.items()}


def submit_fields(ctx: Ctx, asset_id: str) -> dict[str, bool]:
    """交上架单时带给 mooya 的：人标的、（开着 auto 时）预填；都没有就不带。"""
    mark = for_listings(ctx, [asset_id])[asset_id]
    out: dict[str, bool] = {}
    if mark.get("human") is not None:
        out["custom_human"] = mark["human"]
    if auto(ctx) and mark.get("prefill") is not None:
        out["custom_prefill"] = mark["prefill"]
    return out


def change(mark: dict[str, Any], remote: dict[str, Any], *, prefill: bool) -> dict[str, bool]:
    """mooya 那一单的判定（载荷 custom）和本机不一样时，custom 动作要带的参数；一样为空。撤回只在本机标过又撤回时做：
    本机从没标过的（人在 mooya 改标题时定的）不动。prefill：预填也要一致（开着 auto、不是没上成的单）。"""
    out: dict[str, bool] = {}
    human = mark.get("human")
    if human is not None:
        if remote.get("human") is not human:
            out["is_custom"] = human
    elif mark.get("human_at") and remote.get("human") is not None:
        out["clear"] = True
    if prefill and mark.get("prefill") is not None and remote.get("prefill") is not mark["prefill"]:
        out["prefill"] = mark["prefill"]
    return out


# ---------------------------------------------------------------- 候选表的三列


YES, NO, BOTH, EMPTY = "yes", "no", "both", ""


def _meta(ctx: Ctx) -> dict[str, Any]:
    return loads(ctx.db.get_meta(TABLES_META_KEY), None) or {}


def _save_meta(ctx: Ctx, meta: dict[str, Any]) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, TABLES_META_KEY, dumps(meta))


def tables(ctx: Ctx) -> frozenset[str]:
    """带这三列的候选表（和候选表模板）。"""
    return frozenset(_meta(ctx).get("done") or [])


def has_columns(ctx: Ctx, table_id: str | None) -> bool:
    return bool(table_id) and table_id in tables(ctx)


def columns(ctx: Ctx | None, table_id: str) -> tuple[str, ...]:
    """这张候选表里已经有的定制列（没有就是空：写或读一个表里没有的列，整行都会报错）。"""
    return FIELDS if ctx is not None and has_columns(ctx, table_id) else ()


def tick_columns(ctx: Ctx, table_id: str) -> tuple[str, ...]:
    """两个勾选框：按钮行上勾它们也算点了按钮。"""
    return TICKS if has_columns(ctx, table_id) else ()


def mark_table(ctx: Ctx, table_id: str) -> None:
    meta = _meta(ctx)
    meta["done"] = sorted({*(meta.get("done") or []), table_id})
    attempts = meta.get("attempts") or {}
    attempts.pop(table_id, None)
    meta["attempts"] = attempts
    if not attempts:
        meta.pop("error", None)
    _save_meta(ctx, meta)


def inherit(ctx: Ctx, source: str | None, target: str) -> None:
    """target 是从 source 复制来的：source 有这三列，它也有。"""
    if has_columns(ctx, source):
        mark_table(ctx, target)


def specs(ctx: Ctx) -> list[dict[str, Any]]:
    """新建候选表时加的列（关着时为空）。"""
    return [dict(s) for s in SPECS] if enabled(ctx) else []


def cell_state(values: dict[str, Any] | None) -> str:
    """一行两个勾现在的样子：yes / no / both / 空。"""
    from .downloads import _ticked  # 下载模块依赖表格模块，用时再导入

    on = tuple(_ticked((values or {}).get(name)) for name in TICKS)
    return {(True, False): YES, (False, True): NO, (True, True): BOTH}.get(on, EMPTY)


def row_cells(ctx: Ctx, table_id: str, asset_id: str) -> dict[str, Any]:
    """新行这三格写什么：提示；已经标过的（命令行标的、搬表重写的行）连勾一起写，记成现在的样子。"""
    if not has_columns(ctx, table_id):
        return {}
    mark = ensure(ctx, [asset_id]).get(asset_id) or {}
    cells: dict[str, Any] = {}
    if mark.get("prefill") and mark.get("prefill_why"):
        cells[HINT_FIELD] = mark["prefill_why"]
    human = mark.get("human")
    if human is not None:
        cells[YES_FIELD if human else NO_FIELD] = True
        decide(ctx, asset_id, human, by=mark.get("human_by"), source=str(mark.get("human_source") or ""), cell=_word(human))
    return cells


def _design_rows(ctx: Ctx, table_id: str, record_ids: Iterable[str] | None = None) -> dict[str, str]:
    """这张候选表的原图行 {record_id: asset_id}（record_ids 给了只看这几行）。"""
    ids = None if record_ids is None else list(dict.fromkeys(r for r in record_ids if r))
    if ids is not None and not ids:
        return {}
    where = "" if ids is None else f" AND c.record_id IN ({','.join('?' * len(ids))})"
    return {
        r["record_id"]: r["asset_id"]
        for r in ctx.db.q(
            "SELECT c.asset_id, c.record_id FROM candidate_rows c JOIN candidate_tables t ON t.seed_id = c.seed_id"
            f" WHERE t.table_id = ? AND c.record_id IS NOT NULL{where}",
            (table_id, *(ids or ())),
        )
    }


def table_event(
    ctx: Ctx,
    info: dict[str, Any],
    table_id: str,
    record_ids: list[str],
    *,
    by: str,
    program: Callable[[], dict[str, Any] | None],
) -> dict[str, Any] | None:
    """记录变更事件里改了勾选框的行：回读两个勾，变了的记下。这张表没有这三列、改的不是原图行、没变都返回 None；
    操作人是应用机器人自己时返回 program 的结果（整批不处理）。"""
    if not has_columns(ctx, table_id):
        return None
    rows = _design_rows(ctx, table_id, record_ids)
    if not rows:
        return None
    ignored = program()
    if ignored:
        return ignored
    from . import candidate_stores  # 候选表模块依赖本模块，用时再导入

    with feishu.Client(ctx) as api:
        seen = candidate_stores._read_rows(api, info, table_id, list(rows))
        return _take(ctx, api, info, table_id, rows, seen, by=by)


def poll_table(
    ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str, records: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """巡检兜底：records 是整张表读回来的，漏掉的勾、取消的勾照样记下。"""
    if not has_columns(ctx, table_id):
        return None
    rows = {rid: a for rid, a in _design_rows(ctx, table_id).items() if rid in records}
    return _take(ctx, api, info, table_id, rows, records, by=POLL_BY)


def _take(
    ctx: Ctx,
    api: feishu.Client,
    info: dict[str, Any],
    table_id: str,
    rows: dict[str, str],
    seen: dict[str, dict[str, Any]],
    *,
    by: str,
) -> dict[str, Any] | None:
    """rows = {record_id: asset_id}，seen = 回读到的 {record_id: {fields, by}}：两个勾和上次不一样的，按现在的样子记。"""
    from . import candidate_stores  # 同上
    from .candidates import NOTE_FIELD

    known = marks(ctx, rows.values())
    out: dict[str, Any] = {"decided": {}, "cleared": [], "conflict": [], "errors": []}
    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/records"
    for record_id, asset_id in rows.items():
        got = seen.get(record_id)
        if got is None:
            continue
        values = got.get("fields") or {}
        now, before = cell_state(values), str((known.get(asset_id) or {}).get("cell") or EMPTY)
        if now == before:
            continue
        who = got.get("by") or by
        fix: dict[str, Any] = {}
        if now == BOTH:
            if before == EMPTY:
                decide(ctx, asset_id, None, by=who, source="table", cell=BOTH)
                fix = {NOTE_FIELD: candidate_stores._append_note(values, BOTH_NOTE)}
                out["conflict"].append(asset_id)
            else:
                # 后勾的算数：把先勾的取消；没写成就记成两个都勾着，下次变了再看，不会反过来听先勾的
                now = NO if before == YES else YES
                fix = {YES_FIELD if now == NO else NO_FIELD: False}
        written = True
        if fix:
            try:
                api.call("PUT", f"{path}/{record_id}", params={"user_id_type": "open_id"}, json={"fields": fix})
            except _FAILURES as exc:
                written = False
                out["errors"].append({"asset_id": asset_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
        if now == BOTH:
            continue
        human = {YES: True, NO: False}.get(now)
        if decide(ctx, asset_id, human, by=who, source="table", cell=now if written else BOTH):
            if human is None:
                out["cleared"].append(asset_id)
            else:
                out["decided"][asset_id] = human
    out = {k: v for k, v in out.items() if v}
    return out or None


def set_marks(ctx: Ctx, asset_ids: list[str], human: bool | None, *, by: str) -> dict[str, Any]:
    """`podctl temu custom set`：命令行标；候选表里有这三列的，两个勾一起改成一样（改不成只记在库里，不会被巡检改回）。
    给的是地毯款时标它扩图前的那张原图。"""
    out: dict[str, Any] = {"set": [], "same": [], "table": [], "errors": []}
    asset_ids = [rug.source_of(ctx, a) or a if rug.is_rug_asset(ctx, a) else a for a in asset_ids]
    known = {
        r["asset_id"]
        for r in ctx.db.q(f"SELECT asset_id FROM assets WHERE asset_id IN ({','.join('?' * len(asset_ids))})", tuple(asset_ids))
    }
    ensure(ctx, [a for a in asset_ids if a in known])
    info = feishu_table.base(ctx) or {}
    with contextlib.ExitStack() as stack:
        api: feishu.Client | None = None
        for asset_id in dict.fromkeys(asset_ids):
            if asset_id not in known:
                out["errors"].append({"asset_id": asset_id, "error": "没有这款"})
                continue
            cell = None
            row = ctx.db.q1(
                "SELECT c.record_id, t.table_id FROM candidate_rows c JOIN candidate_tables t ON t.seed_id = c.seed_id"
                " WHERE c.asset_id = ? AND c.record_id IS NOT NULL",
                (asset_id,),
            )
            if row and info and has_columns(ctx, row["table_id"]):
                try:
                    api = api or stack.enter_context(feishu.Client(ctx))
                    api.call(
                        "PUT",
                        f"/bitable/v1/apps/{table_registry.app_for(info, row['table_id'])}/tables/{row['table_id']}"
                        f"/records/{row['record_id']}",
                        params={"user_id_type": "open_id"},
                        json={"fields": {YES_FIELD: human is True, NO_FIELD: human is False}},
                    )
                    cell = _word(human) or EMPTY
                    out["table"].append(asset_id)
                except _FAILURES as exc:
                    out["errors"].append({"asset_id": asset_id, "error": f"{type(exc).__name__}: {exc}"[:300]})
            changed = decide(ctx, asset_id, human, by=by, source="cli", cell=cell)
            out["set" if changed else "same"].append(asset_id)
    return out


# ---------------------------------------------------------------- 候选表模板


def _template_holders(ctx: Ctx) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """还没有这三列的「候选表模板」：模板表格的，和这一周起各本周表格的（过去几周不再有新任务）。
    [(template / 周表格编号, 那本表格的 info, 模板的 meta)]；失败满上限的不再试，默认视图没跟上的等它先升。"""
    if not enabled(ctx):
        return []
    from . import books, candidates, views  # 都依赖本模块，用时再导入

    if not books.enabled(ctx):
        return []
    done = set(_meta(ctx).get("done") or [])
    attempts = _meta(ctx).get("attempts") or {}

    def due(meta: dict[str, Any] | None) -> bool:
        if not meta or not meta.get("table_id") or meta["table_id"] in done:
            return False
        if int(attempts.get(meta["table_id"], 0)) >= feishu_table.MAX_ATTEMPTS:
            return False
        return not views.enabled(ctx) or int(meta.get("views_version") or 0) >= candidates.VIEWS_VERSION

    out = []
    tpl = books.template(ctx) or {}
    meta = (tpl.get("tables") or {}).get("candidate")
    if tpl.get("app_token") and due(meta):
        out.append(("template", {"app_token": tpl["app_token"], "url": tpl.get("url")}, meta))
    monday = books.week_start(books.local_day(ctx, now_iso()) or utcnow().date()).isoformat()
    for found in books.books(ctx):
        meta = (found.get("templates") or {}).get("candidate")
        if str(found.get("week_start") or "") >= monday and due(meta):
            out.append((found["book_id"], {"app_token": found["app_token"], "url": found.get("url")}, meta))
    return out


def templates_pending(ctx: Ctx) -> bool:
    return bool(_template_holders(ctx))


def add_columns(ctx: Ctx, api: feishu.Client, info: dict[str, Any], table_id: str) -> None:
    """给一张模板表补上这三列（加在最后）、记下它有了；视图由调用方按新的布局重摆。"""
    from . import views  # 同上

    path = f"/bitable/v1/apps/{table_registry.app_for(info, table_id)}/tables/{table_id}/fields"
    names = {f.get("field_name") for f in views.list_fields(api, info, table_id)}
    for spec in SPECS:
        if spec["field_name"] not in names:
            api.call("POST", path, json=spec)
    mark_table(ctx, table_id)


def upgrade_templates(ctx: Ctx, api: feishu.Client, errors: list[dict[str, str]]) -> list[str]:
    """「候选表模板」补上这三列、重摆毛毯那套视图（books.prepare 里调）：之后从它复制的候选表就带着。返回改了哪几张。"""
    from . import books, candidates, views  # 同上

    done: list[str] = []
    for label, info, meta in _template_holders(ctx):
        table_id = meta["table_id"]
        tried = int((_meta(ctx).get("attempts") or {}).get(table_id, 0))
        try:
            # 布局按「有这三列」算：补列时先记下，摆不成再撤掉、下次重来
            add_columns(ctx, api, info, table_id)
            ids = meta.get("views") or {}
            if views.enabled(ctx) and {"all", "all_gallery", "picked", "pending"} <= set(ids):
                layout = candidates._layout_for(ctx, table_id)
                views.apply_layout(
                    api,
                    info,
                    table_id,
                    layout,
                    grids=(ids["all"],),
                    galleries={
                        **dict(zip((ids["all_gallery"], ids["picked"], ids["pending"]), layout.boards())),
                        **layout.store_galleries(ids),
                    },
                )
            done.append(label)
        except _FAILURES as exc:
            meta_ = _meta(ctx)
            meta_["done"] = [t for t in meta_.get("done") or [] if t != table_id]
            meta_.setdefault("attempts", {})[table_id] = tried + 1
            meta_["error"] = f"{type(exc).__name__}: {exc}"[:300]
            _save_meta(ctx, meta_)
            errors.append({"table": f"{label}·{books.CANDIDATE_TEMPLATE}", "error": f"定制列没加上：{meta_['error']}"})
    if done:
        with ctx.db.tx() as conn:
            log_event(conn, "table", "custom_mark_templates", {"tables": done})
    return done


# ---------------------------------------------------------------- 给命令行看的


def status(ctx: Ctx) -> dict[str, Any]:
    meta = _meta(ctx)
    row = ctx.db.q1(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN prefill = 1 THEN 1 ELSE 0 END) AS guessed,"
        " SUM(CASE WHEN human = 1 THEN 1 ELSE 0 END) AS yes, SUM(CASE WHEN human = 0 THEN 1 ELSE 0 END) AS no FROM custom_marks"
    )
    return {
        "marks": enabled(ctx),
        "auto": auto(ctx),
        "prefill_version": PREFILL_VERSION,
        "tables": len(meta.get("done") or []),
        "templates_pending": [label for label, *_ in _template_holders(ctx)],
        "error": meta.get("error"),
        "assets": int(row["n"] or 0),
        "guessed_custom": int(row["guessed"] or 0),
        "human_custom": int(row["yes"] or 0),
        "human_plain": int(row["no"] or 0),
    }


def compare(pairs: Iterable[tuple[str, str, bool, bool | None]], *, max_per_day: int, min_recall: float) -> dict[str, Any]:
    """预填和写标题的模型比：pairs = [(款, 哪天, 模型判, 预填)]。算找出率、精确率、每天不一致几款，按验收标准给结论。"""
    rows = list(pairs)
    hit = [r for r in rows if r[2] and r[3]]
    missed = [r for r in rows if r[2] and not r[3]]
    extra = [r for r in rows if not r[2] and r[3]]
    per_day: dict[str, int] = {day: 0 for day in sorted({r[1] for r in rows})}
    for day, n in Counter(r[1] for r in (*missed, *extra)).items():
        per_day[day] = n
    recall = len(hit) / (len(hit) + len(missed)) if hit or missed else None
    worst = max(per_day.values(), default=0)
    return {
        "rows": len(rows),
        "model_custom": len(hit) + len(missed),
        "hit": len(hit),
        "missed": [r[0] for r in missed],
        "extra": [r[0] for r in extra],
        "recall": recall,
        "precision": len(hit) / (len(hit) + len(extra)) if hit or extra else None,
        "disagree_per_day": per_day,
        "disagree_mean": (len(missed) + len(extra)) / len(per_day) if per_day else 0.0,
        "disagree_max": worst,
        "passed": recall is not None and recall >= min_recall and worst <= max_per_day,
    }


def backtest(
    q: Callable[..., Iterable[Any]],
    *,
    since: str,
    until: str | None = None,
    tz: dt.tzinfo,
    max_per_day: int = 5,
    min_recall: float = 0.9,
) -> dict[str, Any]:
    """`podctl temu custom backtest`：since（含）到 until（不含，ISO）写好标题的款，用现在的规则猜一遍，和写标题的模型比。
    只读库，不记任何东西；人改过标题的也用模型当时判的 is_custom。"""
    rows = list(
        q(
            "SELECT t.asset_id, t.created_at, t.meta_json FROM listing_titles t JOIN assets a ON a.asset_id = t.asset_id"
            " WHERE t.created_at >= ? AND a.status <> 'rug'" + (" AND t.created_at < ?" if until else "") + " ORDER BY t.created_at",
            (since, until) if until else (since,),
        )
    )
    facts = load_facts(q, [r["asset_id"] for r in rows])
    pairs = []
    unknown = 0
    for r in rows:
        said = (loads(r["meta_json"], {}) or {}).get("is_custom")
        fact = facts.get(r["asset_id"])
        if not isinstance(said, bool) or fact is None:
            unknown += 1
            continue
        day = dt.datetime.fromisoformat(str(r["created_at"]).replace("Z", "+00:00")).astimezone(tz).date().isoformat()
        pairs.append((r["asset_id"], day, said, judge(fact)[0]))
    out = compare(pairs, max_per_day=max_per_day, min_recall=min_recall)
    return {"since": since, "until": until, "prefill_version": PREFILL_VERSION, "unknown": unknown, **out}
