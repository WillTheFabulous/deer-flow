"""候选表「2D 标签」（2026-11-10 用户定）：选款时和店铺一起勾，勾了的款套图带左下角「2D flat printing」标签。

- 列（FIELD，勾选框）：新表建表时就有（放在「选中」后面，开着店铺列时在店铺列和「货号」后面），之前建的表在表格同步时
  补在最后（候选表列版本 6，SINCE）；视图版本 10 把它摆到店铺列后面，画册「待选」「全部画册」「已选中」的卡片上也有；
  视图版本 12 起每家店的「N店已选」卡片上也有，在这家店的勾后面（views.Layout.beside）。
- 以选中那一刻为准：犹豫期到点（candidate_stores.process_pending）、不设犹豫期当场定、已选中的款新勾店铺
  （candidate_stores.apply_ticks）、点「选款完成」（candidates.accept）时回读那一行，remember 记进 selection_options。
  已经在出、出完了套图的款不改记录：交出去的那一套以当时为准。入队出套图时（scenes.enqueue）勾了的款用 mooya.preset_2d
  （缺省 pod_blanket_2d），记在 scene_sets.preset；自愈重出、手动「出套图」沿用记下的选择。
- mooya 那边 pod_blanket_2d 出图与 pod_blanket 一样，入包时给 7 张点缀场景图加标签（派生版本，原图不动），07 机洗 /
  08 适用场景两张卖点图和尺码图不加；带标的图在交付清单里是 file-N，拉图、打包、上架取图照旧按清单走。
- 只勾它不算选中（不进 candidate_stores.picks / 「算已选」）；表顶按钮行 / 交付包行上勾它算点了按钮（「任意一个勾选框」），
  处理完和别的勾一起清掉（candidate_stores.cleared）。聊天框里选的款、套图行上的勾都不带 2D。
"""

from __future__ import annotations

from typing import Any, Iterable

from .context import Ctx
from .util import now_iso

FIELD = "2D 标签"
# 候选表列版本 6（2026-11-10）起表里有这一列
SINCE = 6
HELP = (
    "要给这款套图的场景图左下角加「2D flat printing」标签就勾上，和店铺一起勾：勾店铺后 5 分钟内、或点「选款完成」之前"
    "勾上都算（07 机洗、08 适用场景两张卖点图和尺码图不加）。套图交给 mooya 以后再改不影响已出的那一套。"
    "只勾它不算选中；套图行上的勾不算。"
)
SPEC: dict[str, Any] = {
    "field_name": FIELD,
    "type": 7,
    "description": {"disable_sync": True, "text": HELP},
}
DEFAULT_PRESET = "pod_blanket_2d"


def columns(ctx: Ctx | None, table_id: str) -> tuple[str, ...]:
    """这张候选表里已经有的 2D 列：列还没跟上版本 6 的老表没有（写或读一个表里没有的列，整行都会报错）。"""
    if ctx is None:
        return ()
    from . import candidates  # 候选表模块依赖本模块，用时再导入

    return (FIELD,) if candidates.fields_version(ctx, table_id) >= SINCE else ()


def ticked(values: dict[str, Any] | None) -> bool:
    from .downloads import _ticked

    return _ticked((values or {}).get(FIELD))


def preset(ctx: Ctx) -> str:
    """勾了 2D 的款交给 mooya 的预设。"""
    return str(ctx.setting("mooya.preset_2d") or DEFAULT_PRESET)


def remember(
    ctx: Ctx, choices: dict[str, bool], *, by: str | None, source: str
) -> dict[str, int]:
    """记下这几款选中时「2D 标签」勾没勾（{asset_id: 勾没勾}）。最近一套套图在出或出完了的不改：交出去的那一套以当时为准；
    没出过、上次没出成 / 停掉的照记（下一套按它出）。返回 {saved, kept}。"""
    from . import scenes  # 套图模块依赖本模块，用时再导入

    if not choices:
        return {"saved": 0, "kept": 0}
    latest = scenes.latest_sets(ctx, list(choices))
    todo = {
        asset_id: bool(on)
        for asset_id, on in choices.items()
        if (latest.get(asset_id) or {}).get("status")
        not in (*scenes.ACTIVE, *scenes.OK_FINAL)
    }
    decide(ctx, todo, by=by, source=source)
    return {"saved": len(todo), "kept": len(choices) - len(todo)}


def decide(ctx: Ctx, choices: dict[str, bool], *, by: str | None, source: str) -> None:
    """直接改记下的选择（{asset_id: 要不要}），不看套图出没出过：只影响之后入队的那一套（手动 `scenes start --label-2d`）。"""
    if not choices:
        return
    now = now_iso()
    with ctx.db.tx() as conn:
        for asset_id, on in choices.items():
            conn.execute(
                "INSERT INTO selection_options(asset_id, label_2d, decided_by, source, updated_at)"
                " VALUES(?, ?, ?, ?, ?) ON CONFLICT(asset_id) DO UPDATE SET"
                " label_2d = excluded.label_2d, decided_by = excluded.decided_by,"
                " source = excluded.source, updated_at = excluded.updated_at",
                (asset_id, 1 if on else 0, by, source, now),
            )


def wanted(ctx: Ctx, asset_ids: Iterable[str]) -> set[str]:
    """这些款里记着要 2D 标签的。"""
    ids = list(dict.fromkeys(asset_ids))
    if not ids:
        return set()
    marks = ", ".join("?" * len(ids))
    return {
        r["asset_id"]
        for r in ctx.db.q(
            f"SELECT asset_id FROM selection_options WHERE label_2d = 1 AND asset_id IN ({marks})",
            tuple(ids),
        )
    }


def for_records(ctx: Ctx, seed_id: str, labels: dict[str, bool]) -> dict[str, bool]:
    """候选表回读的 2D 勾（{record_id: 勾没勾}）→ 这个任务里选中的款 {asset_id: 勾没勾}（没读到的行不在里面）。"""
    if not labels:
        return {}
    return {
        r["asset_id"]: bool(labels[r["record_id"]])
        for r in ctx.db.q(
            "SELECT c.asset_id, c.record_id FROM candidate_rows c JOIN assets a ON a.asset_id = c.asset_id"
            " WHERE c.seed_id = ? AND c.record_id IS NOT NULL AND a.human_decision = 'approved'",
            (seed_id,),
        )
        if r["record_id"] in labels
    }
