"""网关容器的内存余量（2026-11-30，batch.memory_guard）。

podctl 的后台和网关 worker 同在一个容器内存上限里（11-30 起 7G）。只按个数限还不够：常驻的出图 worker、表格同步，
加上 8 个拆解、几个对话框规格图同时冲高，仍会顶到上限（11-29 一次 26 个拆解把 6G 吃满，网关 worker 被 OOM 杀掉）。
重活拉起前先看容器内存实占——进程占的（RSS）加换出去的，不含可回收的文件缓存（cgroup 的 usage 含缓存，会误报）：

- 实占 + 在跑的同类重活离峰值还差的 + 这一个的峰值，不超过上限 × 比例才起，不够就排着 / 等着；
- 拆解、长重试的拆解 / 策划 / 二次大变化按 start_ratio（缺省 0.70）；对话框规格图按 chat_ratio（缺省 0.80，小、做得快）；
  一个拆解都没在跑时按 idle_ratio（缺省 0.85）也放 1 个，免得内存一直被别的占着时整队卡住；
- 读不到 cgroup（不在容器里、没有上限）时放行，退回只按个数。写 false 关掉。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import ConfigError

SETTING = "batch.memory_guard"
DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "start_ratio": 0.70,
    "chat_ratio": 0.80,
    "idle_ratio": 0.85,
}
RATIOS = ("start_ratio", "chat_ratio", "idle_ratio")
# 单个后台冲到的峰值（MB）：拆解按 11-29 OOM 时内核记的 rss + swap（0.35–0.45G）取上沿；规格图解一张 1856×2304 原图、
# 出三张 JPG，进程本身导入依赖约 100MB
ANALYZE_MB = 450.0
CHAT_MB = 200.0
# 算「在跑的还会涨多少」时算进去的重活后台（bg kind），都按 ANALYZE_MB 的峰值算：拆解、图案提取、画面描述、策划、
# 二次大变化、系列修订
HEAVY_KINDS = ("analyze", "extract", "describe", "plan", "derive", "revise")
CHECK = "内存余量（batch.memory_guard）"
CGROUP_V1 = Path("/sys/fs/cgroup/memory/memory.stat")
CGROUP_V2_DIR = Path("/sys/fs/cgroup")
PROC = Path("/proc")
_MB = 1024 * 1024
# cgroup v1 没设上限时 hierarchical_memory_limit 是接近 2^63 的数：当没有上限
_NO_LIMIT = 1 << 60


def settings(ctx: Any) -> dict[str, Any]:
    """batch.memory_guard（写 true / false 只当开关）；写错时报 ConfigError。"""
    raw = ctx.setting(SETTING, {})
    if raw is None:
        raw = {}
    if isinstance(raw, bool):
        raw = {"enabled": raw}
    if not isinstance(raw, dict):
        raise ConfigError(f"{SETTING} 要写成一组设置或 true / false：{raw!r}")
    out = dict(DEFAULTS, enabled=bool(raw.get("enabled", DEFAULTS["enabled"])))
    for key in RATIOS:
        value = raw.get(key, DEFAULTS[key])
        if isinstance(value, bool):
            raise ConfigError(f"{SETTING}.{key} 要写 0–1 之间的小数：{value!r}")
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                f"{SETTING}.{key} 要写 0–1 之间的小数：{value!r}"
            ) from exc
        if not 0 < number <= 1:
            raise ConfigError(f"{SETTING}.{key} 要在 0–1 之间：{value!r}")
        out[key] = number
    return out


def settings_or_defaults(ctx: Any) -> dict[str, Any]:
    """拉起后台时用：写错了按缺省放行规则走，不挡流程（doctor 报配置错）。"""
    try:
        return settings(ctx)
    except ConfigError:
        return dict(DEFAULTS)


def _read_stat(path: Path) -> dict[str, int] | None:
    try:
        text = path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return None
    out: dict[str, int] = {}
    for line in text.splitlines():
        name, _, value = line.partition(" ")
        if value.strip().isdigit():
            out[name] = int(value)
    return out or None


def _read_int(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return int(text) if text.isdigit() else None


def usage() -> dict[str, int] | None:
    """容器内存 {used, limit}（字节）：used = 进程实占 + 换出去的，不含文件缓存；读不到、没有上限返回 None。"""
    stat = _read_stat(CGROUP_V1)
    if stat and "hierarchical_memory_limit" in stat:
        limit = stat["hierarchical_memory_limit"]
        used = stat.get("total_rss", 0) + stat.get("total_swap", 0)
    else:
        v2 = _read_stat(CGROUP_V2_DIR / "memory.stat")
        limit = _read_int(CGROUP_V2_DIR / "memory.max")
        if not v2 or limit is None:
            return None
        used = v2.get("anon", 0) + (
            _read_int(CGROUP_V2_DIR / "memory.swap.current") or 0
        )
    if limit <= 0 or limit >= _NO_LIMIT:
        return None
    return {"used": used, "limit": limit}


def rss_mb(pid: Any) -> float | None:
    """一个进程现在占多少内存（MB，/proc/<pid>/status 的 VmRSS）；读不到返回 None。"""
    try:
        text = (PROC / str(int(pid)) / "status").read_text(
            encoding="ascii", errors="replace"
        )
    except (OSError, TypeError, ValueError):
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) / 1024
    return None


def ramp_mb(
    running: list[dict[str, Any]], kinds: tuple[str, ...], peak_mb: float
) -> float:
    """在跑的这几类重活离峰值还差多少（MB）：刚起的拆解从约 100MB 慢慢涨到 450MB，现在的实占里还没有；
    读不到进程内存的当它已到峰值（实占里已经有了）。"""
    total = 0.0
    for task in running:
        if task.get("kind") not in kinds:
            continue
        rss = rss_mb(task.get("pid"))
        if rss is not None:
            total += max(0.0, peak_mb - rss)
    return total


def room(ctx: Any, need_mb: float, key: str = "start_ratio") -> bool:
    """实占 + need_mb 不超过上限 × key 那一档比例；关着、读不到容器内存时都算有。"""
    conf = settings_or_defaults(ctx)
    if not conf["enabled"]:
        return True
    current = usage()
    if current is None:
        return True
    return current["used"] + need_mb * _MB <= current["limit"] * conf[key]


def _gb(value: float) -> str:
    return f"{value / 1024 / _MB:.1f}G"


def describe(current: dict[str, int] | None = None) -> str:
    """「内存实占 1.2G / 7.0G（17%）」；读不到时说明。"""
    current = usage() if current is None else current
    if current is None:
        return "读不到容器内存（不在容器里或没有上限），只按个数放行"
    share = current["used"] / current["limit"]
    return f"内存实占 {_gb(current['used'])} / {_gb(current['limit'])}（{share:.0%}）"


def doctor_checks(ctx: Any) -> list[dict[str, Any]]:
    """doctor 里的一项：放行规则与现在的实占；写错报错，关着报 warn，实占超过 start_ratio 报 warn（新的拆解会先排着）。"""
    try:
        conf = settings(ctx)
    except ConfigError as exc:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "error",
                "detail": f"{exc}；按缺省比例放行",
            }
        ]
    if not conf["enabled"]:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "warn",
                "detail": "关着（false）：拆解、长重试、对话框规格图只按个数放行，同时冲高会把网关容器的内存吃满",
            }
        ]
    rule = (
        f"拆解 / 长重试实占加预估不超过上限 {conf['start_ratio']:.0%} 才起，对话框规格图 {conf['chat_ratio']:.0%}，"
        f"一个拆解都没在跑时 {conf['idle_ratio']:.0%} 也放 1 个"
    )
    current = usage()
    detail = f"开着：{rule}；{describe(current)}"
    if current is not None and current["used"] > current["limit"] * conf["start_ratio"]:
        return [
            {
                "check": CHECK,
                "ok": False,
                "level": "warn",
                "detail": detail + "，新的拆解先排着",
            }
        ]
    return [{"check": CHECK, "ok": True, "level": "ok", "detail": detail}]
