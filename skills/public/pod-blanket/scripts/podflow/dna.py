"""Pattern DNA 裂变：调 mooya 编译提示词，落成每方向 1 张的 DNA 候选；并做整轮 i2i/t2i 抽签。

- mooya `POST /api/service/v1/pattern-dna/compile` 返回 3 档 × 2 链路的 prompt；
- 输出意图缺省 auto（请求不带 output_intent，mooya 按识图定）：单幅构图强行按四方连续编，出图会平铺成 2×2；
- POD 自己用 sunburst 出图（跳过 P05 / P06）；
- 小变化固定 i2i；DNA 的 dna_plus→i2i、dna_only→t2i；其余方向按 plan.mode_ratio（2:1）抽签，写成 null 就照旧双开；
- 编译在策划开头放到后台线程（`start_compile`），和 P05 同时跑；没做成时普通方向照常出图，DNA 由 dna_backfill 补一批。
- 节日锁与中文字（2026-11-25，S02H / stages/locks.py）：节日图在 user_requirement 后面加一句英文节日要求（守住这个节日）；
  印花里有中文字时请求带 english_text_only（mooya 把中文字改成英文、提示词里不留汉字）。锁在主线程读好再交给后台线程。
"""

from __future__ import annotations

import datetime as dt
import random
import threading
import time
from typing import Any

from . import images, long_retry, mooya
from .context import Ctx
from .db import log_event
from .stages import locks as locksmod
from .stages.common import StageError, ConfigError, seed_bytes, get_seed
from .util import iso, utcnow

DNA = "dna"
DNA_LABEL = "Pattern DNA"
SLOT_PREFIX = "N"

LEVEL_LABELS = {"low": "低相似", "medium": "中相似", "high": "高相似"}
MODE_LABELS = {
    "dna_only_generation": "文生图链路",
    "dna_plus_reference_image_generation": "图生图链路",
}

DEFAULT_LEVELS = ("low", "medium", "high")
DEFAULT_MODES = (
    "dna_only_generation",
    "dna_plus_reference_image_generation",
)
# auto = 跟随 mooya 识图（单幅 → 独立图案、花型 → 四方连续、其他 → 按识图的组织方式）；其余三个是强制值
AUTO_OUTPUT_INTENT = "auto"
OUTPUT_INTENTS = (AUTO_OUTPUT_INTENT, "seamless_pattern", "standalone_pattern", "other_organization")
# mooya 编译是同步的（识图 + 每条提示词一次 LLM，6 条实测约 3 分钟），等它的时间单独给，不用 mooya.timeout_seconds
DEFAULT_TIMEOUT_SECONDS = 600
# 发给 mooya 识图的副本：限最长边、转 JPEG（种子原图常有 8–9 MB，mooya 识图前自己也会压）
UPLOAD_MAX_SIDE = 2048


def dna_settings(ctx: Ctx) -> dict[str, Any] | None:
    """plan.dna：关着或缺省返回 None。"""
    raw = ctx.setting("plan.dna") or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"plan.dna 要写成字典，现在是 {raw!r}")
    if not bool(raw.get("enabled", False)):
        return None
    levels = list(raw.get("levels") or DEFAULT_LEVELS)
    modes = list(raw.get("modes") or DEFAULT_MODES)
    if not levels or not modes:
        raise ConfigError("plan.dna.levels / modes 不能为空")
    try:
        timeout = float(raw.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"plan.dna.timeout_seconds 要写秒数，现在是 {raw.get('timeout_seconds')!r}") from exc
    if timeout <= 0:
        raise ConfigError(f"plan.dna.timeout_seconds 要大于 0，现在是 {timeout:g}")
    intent = str(raw.get("output_intent") or "").strip() or AUTO_OUTPUT_INTENT
    if intent not in OUTPUT_INTENTS:
        raise ConfigError(f"plan.dna.output_intent 只能是 {' / '.join(OUTPUT_INTENTS)}，现在是 {intent!r}")
    return {
        "levels": levels,
        "modes": modes,
        "count": len(levels) * len(modes),
        "target_model": str(raw.get("target_model") or "gpt_image_25_sunburst"),
        "category": str(raw.get("category") or "blanket"),
        "output_intent": intent,
        "user_requirement": str(raw.get("user_requirement") or ""),
        "timeout_seconds": timeout,
    }


def round_image_cap(ctx: Ctx) -> int | None:
    """plan.round_image_cap：每轮出图硬顶；缺省 / 0 / false = 不限制。"""
    raw = ctx.setting("plan.round_image_cap")
    if raw in (None, "", False, 0, "0"):
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"plan.round_image_cap 要是正整数或 0，现在是 {raw!r}") from exc
    if n < 1:
        raise ConfigError(f"plan.round_image_cap 至少是 1（或 0 表示不限制），现在是 {n}")
    return n


def backfill_settings(ctx: Ctx) -> dict[str, Any]:
    """plan.dna.backfill：{enabled（缺省开）}。补的节奏跟 batch.auto_retry（long_retry），以前的 max_attempts /
    retry_minutes 写了也不认。"""
    raw = (ctx.setting("plan.dna") or {}).get("backfill") or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"plan.dna.backfill 要写成字典，现在是 {raw!r}")
    return {"enabled": bool(raw.get("enabled", True))}


def mode_ratio(ctx: Ctx) -> tuple[int, int] | None:
    """plan.mode_ratio：{i2i, t2i} 整数比（样例与线上 2:1）。写成 null / false = 不抽签，每方向照
    image_generation.modes 出（回退用；只删掉这个键不行，会用样例的值）。"""
    raw = ctx.setting("plan.mode_ratio")
    if raw in (None, False):
        return None
    if not isinstance(raw, dict):
        raise ConfigError(f"plan.mode_ratio 要写成 {{i2i: n, t2i: m}}，现在是 {raw!r}")
    try:
        i2i = int(raw.get("i2i", 2))
        t2i = int(raw.get("t2i", 1))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"plan.mode_ratio 的 i2i / t2i 要是整数，现在是 {raw!r}") from exc
    if i2i < 0 or t2i < 0 or i2i + t2i < 1:
        raise ConfigError(f"plan.mode_ratio 无效：{raw!r}")
    return i2i, t2i


def _settings_or_raise(ctx: Ctx) -> dict[str, Any]:
    settings = dna_settings(ctx)
    if settings is None:
        raise StageError("plan.dna 没开，不能编译 Pattern DNA")
    return settings


def upload_image(ctx: Ctx, seed_id: str) -> bytes:
    """发给 mooya 的参考图（要查库、可能从 OSS 拉，只在主线程调）。"""
    return images.to_vision_jpeg(seed_bytes(ctx, get_seed(ctx, seed_id)), UPLOAD_MAX_SIDE)


def holiday_requirement(holiday: dict[str, Any]) -> str:
    """节日图给 mooya 的一句英文要求（编译模型把用户要求当高优先级）。"""
    name = holiday["name_en"]
    return (
        f"This is a {name} design: keep it clearly a {name} design. Every motif, greeting and colour "
        f"must still read as {name}; do not switch it to another holiday, season or occasion."
    )


def lock_request(locks: dict[str, Any] | None) -> dict[str, Any]:
    """S02H 的锁换成编译请求里的两项：{requirement（节日要求，没有为空串）, english_text_only}。"""
    holiday = (locks or {}).get(locksmod.HOLIDAY)
    return {
        "requirement": holiday_requirement(holiday) if holiday else "",
        "english_text_only": bool((locks or {}).get(locksmod.CHINESE)),
    }


def compile_image(
    ctx: Ctx,
    data: bytes,
    *,
    seed_id: str,
    idempotency_key: str,
    client: str | None = None,
    locks: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """拿已读好的参考图调 mooya 编译。不碰业务库，可以在后台线程里跑（locks 在主线程读好传进来）。
    返回 `{items, target_model, dna?}`；带了节日锁或中文字时另带 `locks`（{holiday, english_text_only}，批次记录用）。"""
    settings = _settings_or_raise(ctx)
    lock = lock_request(locks)
    requirement = "\n".join(
        r for r in (settings["user_requirement"], lock["requirement"]) if r
    )
    # 同步编译要等几分钟：在主线程调时先放下本线程的数据库连接（后台线程本来就没有连接）
    ctx.db.release()
    # 与交套图同一客户端（submit_client），避免 legacy 令牌缺省或 scopes 不一致
    with mooya.Client(ctx, client=client or mooya.submit_client(ctx)) as api:
        out = api.compile_pattern_dna(
            data=data,
            filename=f"{seed_id}.jpg",
            similarity_levels=settings["levels"],
            generation_modes=settings["modes"],
            target_model=settings["target_model"],
            category=settings["category"],
            output_intent=settings["output_intent"],
            user_requirement=requirement,
            english_text_only=lock["english_text_only"],
            idempotency_key=idempotency_key,
            client_ref=seed_id,
            timeout=settings["timeout_seconds"],
        )
    holiday = (locks or {}).get(locksmod.HOLIDAY)
    if holiday or lock["english_text_only"]:
        out["locks"] = {
            **({"holiday": holiday["name"]} if holiday else {}),
            **({"english_text_only": True} if lock["english_text_only"] else {}),
        }
    return out


def compile_for_seed(ctx: Ctx, seed_id: str, *, idempotency_key: str) -> dict[str, Any]:
    """对参考图调 mooya 编译 DNA 提示词（当场等结果）。返回 `{items, target_model, dna?}`。"""
    _settings_or_raise(ctx)
    return compile_image(
        ctx,
        upload_image(ctx, seed_id),
        seed_id=seed_id,
        idempotency_key=idempotency_key,
        locks=locksmod.for_seed(ctx, seed_id),
    )


class PendingCompile:
    """策划开头起的编译：后台线程只发 HTTP，主线程 P05 跑完再 `wait()` 取结果。

    线程设成 daemon：主线程不等了（超时）进程照样能退出，不会被一个挂着的 HTTP 请求拖住。
    """

    def __init__(self, ctx: Ctx, seed_id: str, *, idempotency_key: str):
        settings = _settings_or_raise(ctx)
        self._ctx = ctx
        self.timeout = float(settings["timeout_seconds"])
        data = upload_image(ctx, seed_id)
        client = mooya.submit_client(ctx)
        # 节日锁与中文字要查库：在主线程读好，后台线程只发 HTTP
        locks = locksmod.for_seed(ctx, seed_id)
        self._done = threading.Event()
        self._result: dict[str, Any] | None = None
        self._error: BaseException | None = None
        self._started = time.monotonic()

        def run() -> None:
            try:
                self._result = compile_image(
                    ctx,
                    data,
                    seed_id=seed_id,
                    idempotency_key=idempotency_key,
                    client=client,
                    locks=locks,
                )
            except BaseException as exc:  # noqa: BLE001 — 交给 wait() 在主线程里抛
                self._error = exc
            finally:
                self._done.set()

        threading.Thread(target=run, name=f"dna-{seed_id}", daemon=True).start()

    def wait(self) -> dict[str, Any]:
        """等编译结果，从开始算最多 timeout_seconds（再宽限 30 秒给 HTTP 自己的读超时先报）。"""
        left = self.timeout + 30 - (time.monotonic() - self._started)
        if not self._done.is_set():
            # 编译比 P05 慢时主线程要干等几分钟：等的时候不占数据库连接
            self._ctx.db.release()
        if not self._done.wait(max(0.0, left)):
            raise StageError(f"Pattern DNA 编译 {self.timeout:g} 秒没回")
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


def start_compile(ctx: Ctx, seed_id: str, *, idempotency_key: str) -> PendingCompile:
    return PendingCompile(ctx, seed_id, idempotency_key=idempotency_key)


def error_text(exc: BaseException) -> str:
    """记进批次 / 补批记录的失败原因：mooya 客户端的报错原样（auto_retry 认「连不上 mooya」开头），别的带上类型。"""
    if isinstance(exc, (StageError, mooya.MooyaError)):
        return str(exc)[:500]
    return f"{type(exc).__name__}: {exc}"[:500]


def build_dna_tasks(compiled: dict[str, Any]) -> list[dict[str, Any]]:
    """把 mooya 返回的 items 收成可插入 variants 的 task 列表（还没写 variant_id）。"""
    items = compiled.get("items") or []
    if not items:
        raise StageError("mooya Pattern DNA 编译没有返回 items")
    tasks: list[dict[str, Any]] = []
    for i, item in enumerate(items, start=1):
        level = str(item.get("similarity_level") or "")
        mode = str(item.get("generation_mode") or "")
        gen_mode = str(item.get("gen_mode") or "")
        prompt = str(item.get("prompt") or "").strip()
        if not prompt or gen_mode not in ("t2i", "i2i"):
            raise StageError(f"DNA 条目不完整：{item!r}"[:200])
        level_cn = LEVEL_LABELS.get(level, level)
        mode_cn = MODE_LABELS.get(mode, mode)
        aspect = f"{level_cn} · {mode_cn}"
        title = f"{DNA_LABEL} · {aspect}"
        to_text = f"{level}/{mode}"
        task = {
            "slot_id": f"{SLOT_PREFIX}{i:02d}",
            "kind": DNA,
            "task_type": DNA,
            "title": title,
            "aspects": [aspect],
            "axis": aspect,
            "brief": [
                {
                    "field_id": "DNA",
                    "aspect": DNA_LABEL,
                    "from": "参考图 Pattern DNA",
                    "to": to_text,
                }
            ],
            "changed_fields": [
                {
                    "field_id": "DNA",
                    "aspect": DNA_LABEL,
                    "from": "参考图 Pattern DNA",
                    "to": to_text,
                }
            ],
            "keep": "系列规则的保留项与排除项",
            "gen_mode": gen_mode,
            "dna": {
                "similarity_level": level,
                "generation_mode": mode,
                "prompt": prompt,
                "fallback": bool(item.get("fallback")),
                "negative_prompt": item.get("negative_prompt") or "",
                "target_model": compiled.get("target_model"),
                "output_intent": compiled.get("output_intent"),
            },
            "selection": {"status": "pending"},
        }
        tasks.append(task)
    return tasks


def batch_record(compiled: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """批次 plan_json 里的 `dna` 摘要。`output_intent` 是 mooya 实际按哪种意图编的（旧版 mooya 不回为 None）；
    带了节日锁或中文字时另有 `locks`（守住的节日、english_text_only）。"""
    return {
        "count": len(tasks),
        "target_model": compiled.get("target_model"),
        "output_intent": compiled.get("output_intent"),
        "levels": [t["dna"]["similarity_level"] for t in tasks],
        "modes": [t["dna"]["generation_mode"] for t in tasks],
        **({"locks": compiled["locks"]} if compiled.get("locks") else {}),
    }


def assign_gen_modes(
    tasks: list[dict[str, Any]],
    *,
    ratio_i2i: int | None,
    ratio_t2i: int | None,
    rights_restricted: bool,
    rng: random.Random,
) -> dict[str, Any]:
    """就地写入 gen_mode；返回抽签摘要。

    - 已有 gen_mode 的（DNA）不动，除非授权受限把 i2i 改成 t2i；
    - task_type == small：固定 i2i（受限则改 t2i，出图阶段会按原规则处理）；
    - 其余：按整表目标比例抽签（目标 = 全量 × i2i/(i2i+t2i)，再扣掉已固定的）；
    - 比例是 None（plan.mode_ratio 写成 null）：只处理已有 gen_mode 的，其余不写，出图照 image_generation.modes。
    """
    total = len(tasks)
    if total == 0:
        return {"total": 0, "i2i": 0, "t2i": 0, "lottery": 0}
    if ratio_i2i is None or ratio_t2i is None:
        for task in tasks:
            if rights_restricted and task.get("gen_mode") == "i2i":
                task["gen_mode"] = "t2i"
        return {
            "total": total,
            "i2i": sum(1 for t in tasks if t.get("gen_mode") == "i2i"),
            "t2i": sum(1 for t in tasks if t.get("gen_mode") == "t2i"),
            "lottery": 0,
            "disabled": True,
            "rights_restricted": rights_restricted,
        }

    want_i2i = round(total * ratio_i2i / (ratio_i2i + ratio_t2i))
    want_t2i = total - want_i2i

    fixed_i2i = fixed_t2i = 0
    lottery: list[dict[str, Any]] = []
    for task in tasks:
        kind = task.get("kind") or task.get("task_type")
        if task.get("gen_mode") in ("t2i", "i2i"):
            mode = task["gen_mode"]
            if rights_restricted and mode == "i2i":
                task["gen_mode"] = "t2i"
                mode = "t2i"
            if mode == "i2i":
                fixed_i2i += 1
            else:
                fixed_t2i += 1
            continue
        if kind == "small" or task.get("task_type") == "small":
            if rights_restricted:
                task["gen_mode"] = "t2i"
                fixed_t2i += 1
            else:
                task["gen_mode"] = "i2i"
                fixed_i2i += 1
            continue
        lottery.append(task)

    need_i2i = max(0, want_i2i - fixed_i2i)
    need_t2i = max(0, want_t2i - fixed_t2i)
    # 名额与可抽签数量对齐：多退少补
    if need_i2i + need_t2i != len(lottery):
        # 优先满足比例：先填 i2i 名额，剩余全 t2i（或反过来塞满）
        need_i2i = min(need_i2i, len(lottery))
        need_t2i = len(lottery) - need_i2i

    order = list(lottery)
    rng.shuffle(order)
    for i, task in enumerate(order):
        task["gen_mode"] = "i2i" if i < need_i2i else "t2i"

    # 受限时把抽到 i2i 的改成 t2i（已在上面处理 DNA/small；lottery 若受限应全 t2i）
    if rights_restricted:
        for task in lottery:
            task["gen_mode"] = "t2i"

    i2i = sum(1 for t in tasks if t.get("gen_mode") == "i2i")
    t2i = sum(1 for t in tasks if t.get("gen_mode") == "t2i")
    return {
        "total": total,
        "want_i2i": want_i2i,
        "want_t2i": want_t2i,
        "i2i": i2i,
        "t2i": t2i,
        "lottery": len(lottery),
        "rights_restricted": rights_restricted,
    }


def assert_round_cap(ctx: Ctx, n: int, *, where: str) -> None:
    cap = round_image_cap(ctx)
    if cap is not None and n > cap:
        raise StageError(f"{where}：这一轮要出 {n} 张，超过 plan.round_image_cap={cap}")


def queue_backfill(
    conn: Any, ctx: Ctx, *, source_batch_id: str, family_id: str, error: str | None
) -> None:
    """原批次 DNA 没编成：记一行待补（和原批次落库在同一个事务里）。第一次补等 batch.auto_retry 的第一个间隔。"""
    now = utcnow()
    first = long_retry.settings_or_defaults(ctx)["delays_minutes"][0]
    conn.execute(
        "INSERT INTO dna_backfills(source_batch_id, family_id, status, attempts, next_at, last_error,"
        " created_at, updated_at) VALUES(?, ?, 'pending', 0, ?, ?, ?, ?)",
        (
            source_batch_id,
            family_id,
            iso(now + dt.timedelta(minutes=first)),
            error,
            iso(now),
            iso(now),
        ),
    )
    log_event(conn, source_batch_id, "dna_backfill_queued", {"error": error})
