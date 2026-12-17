"""1店礼品折叠主图（gift_fold.py，2026-12-10 用户定，mooya feature-plans/blanket-fold-lead）：勾了 `mooya.fold_stores` 里的店的款
交 mooya 的折叠预设（多一张礼品折叠图），勾了「2D 标签」的换 2D 折叠预设，其余照旧；开关缺省关着。图位校验不把折叠图算进
标准 10 张；折叠预设的套图缺这张时按缺图自愈；本机引擎不上它。测试里用 3店（s3）当「1店」。"""

from __future__ import annotations

import json

import pytest

from conftest import reopen, set_config
from podflow import candidates, gift_fold, label2d, mooya, scenes, store, temu_assets
from podflow.worker import Worker
from test_auto_listing import _auto_home, _tick
from test_candidates import _open_items, _record
from test_pipeline import bootstrap
from test_temu import COL3, COL4, PLAN_IDS, spawned  # noqa: F401 - spawned 是夹具

pytestmark = pytest.mark.usefixtures("spawned")

PLAIN = "pod_blanket"
FOLD = "pod_blanket_fold"
FOLD_2D = "pod_blanket_2d_fold"


def _ready(home, fake, seed_image, *, fold_stores: list[str] | None = ["s3"]):  # noqa: B006 - 只读
    """3店 / 4店都开全自动、开着店铺列的候选表；fold_stores 为 None 时不配（开关关着）。"""
    _auto_home(home, fake, stores_on=("s3", "s4"))
    if fold_stores is not None:
        set_config(home, "mooya.fold_stores", list(fold_stores))
    ctx = reopen(home)
    bootstrap(ctx, seed_image, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    candidates.sync(ctx)
    return ctx


def _preset(ctx, asset_id: str) -> str:
    return scenes.latest_sets(ctx, [asset_id])[asset_id]["preset"]


def _submitted(fake, asset_id: str) -> str:
    """假 mooya 收到的这一款的预设（label 里带素材号）。"""
    return next(
        j["meta"]["preset"]
        for j in fake.mooya_jobs.values()
        if asset_id in (j["meta"].get("label") or "")
    )


def test_store1_ticks_use_the_fold_presets(home, fake, seed_image) -> None:
    ctx = _ready(home, fake, seed_image)
    items = _open_items(ctx)
    assert len(items) >= 3
    with_2d, other_store, both = (items[i]["subject_id"] for i in range(3))
    _tick(ctx, fake, _record(ctx, with_2d), COL3, label2d.FIELD)
    _tick(ctx, fake, _record(ctx, other_store), COL4)
    _tick(ctx, fake, _record(ctx, both), COL3, COL4)
    # 勾了 1店（s3）的款换折叠预设、同时勾了 2D 的换 2D 折叠预设；只勾别的店的照旧
    assert {a: _preset(ctx, a) for a in (with_2d, other_store, both)} == {
        with_2d: FOLD_2D,
        other_store: PLAIN,
        both: FOLD,
    }
    queued = ctx.db.q1(
        "SELECT payload_json FROM trace_events WHERE asset_id = ? AND stage = 'scenes' AND to_state = 'queued'",
        (with_2d,),
    )
    payload = json.loads(queued["payload_json"])
    assert (payload["gift_fold"], payload["label_2d"]) == (True, True)
    scenes.sync(ctx)
    assert {a: _submitted(fake, a) for a in (with_2d, other_store, both)} == {
        with_2d: FOLD_2D,
        other_store: PLAIN,
        both: FOLD,
    }
    status = scenes.status(ctx)
    assert (status["fold_stores"], status["preset_fold"], status["preset_2d_fold"]) == (["s3"], FOLD, FOLD_2D)
    by_asset = {s["asset_id"]: s for s in status["sets"]}
    # 2D 折叠预设也算 2D 款
    assert (by_asset[with_2d]["label_2d"], by_asset[with_2d]["gift_fold"]) == (True, True)
    assert (by_asset[other_store]["label_2d"], by_asset[other_store]["gift_fold"]) == (False, False)
    assert (by_asset[both]["label_2d"], by_asset[both]["gift_fold"]) == (False, True)


def test_switch_off_by_default(home, fake, seed_image) -> None:
    ctx = _ready(home, fake, seed_image, fold_stores=None)
    asset_id = _open_items(ctx)[0]["subject_id"]
    _tick(ctx, fake, _record(ctx, asset_id), COL3)
    assert gift_fold.stores(ctx) == set()
    assert _preset(ctx, asset_id) == PLAIN


def test_fold_stores_written_as_a_string(home) -> None:
    set_config(home, "mooya.fold_stores", "s3")
    ctx = reopen(home)
    assert gift_fold.stores(ctx) == {"s3"}
    assert gift_fold.presets(ctx) == {FOLD, FOLD_2D}
    assert gift_fold.is_fold_set(ctx, {"preset": FOLD_2D}) and not gift_fold.is_fold_set(ctx, {"preset": PLAIN})


def test_slot_check_does_not_count_the_fold_image() -> None:
    files = [{"image_id": f"scene-{i:02d}", "role": "scene", "plan_id": p} for i, p in enumerate(PLAN_IDS, 1)]
    fold = {"image_id": "scene-10", "role": "scene", "plan_id": gift_fold.PLAN_ID}
    chart = {"image_id": "file-9001", "role": "insert", "plan_id": None}
    standard = [*files, chart]
    with_fold = [*files[:7], fold, *files[7:], chart]
    assert temu_assets.slot_problems(standard) == []
    assert temu_assets.slot_problems(with_fold) == []
    assert gift_fold.without_fold(with_fold) == standard
    # 其余图位照样核对：08 / 07 对调、少一张都拦
    assert any("第 8 张" in p for p in temu_assets.slot_problems([*files[:7], fold, files[8], files[7], chart]))
    assert "正好 10 张" in temu_assets.slot_problems([*files[:6], fold, *files[7:], chart])[0]
    # 本机引擎按标准 10 张排（不上折叠图）
    local = temu_assets.listing_order(gift_fold.without_fold(with_fold))
    assert local == temu_assets.listing_order(standard) and fold not in local


def test_partial_fold_set_missing_the_fold_image_is_healed(home, fake, seed_image) -> None:
    ctx = _ready(home, fake, seed_image)
    fake.mooya_scenes = 10
    fake.mooya_plan_ids = [*PLAN_IDS, gift_fold.PLAN_ID]
    asset_id = _open_items(ctx)[0]["subject_id"]
    _tick(ctx, fake, _record(ctx, asset_id), COL3)
    fake.mooya_script = ["queued", "running", "partial"]
    scenes.sync(ctx)
    current = scenes.latest_sets(ctx, [asset_id])[asset_id]
    # 缺的正好是折叠图：标准 10 张对得上，但折叠预设要它，照缺图让 mooya 补
    assert current["preset"] == FOLD
    assert [a for _job, a in fake.mooya_actions] == [mooya.ACTION_REGENERATE_MISSING]
    assert current["status"] == "done"
    assert not temu_assets.fold_missing(ctx, current)
    assert temu_assets.slot_check(ctx, current["set_id"]) == []


def test_partial_plain_set_does_not_wait_for_a_fold_image(home, fake, seed_image) -> None:
    ctx = _ready(home, fake, seed_image, fold_stores=None)
    fake.mooya_scenes = 10
    fake.mooya_plan_ids = [*PLAN_IDS, gift_fold.PLAN_ID]
    asset_id = _open_items(ctx)[0]["subject_id"]
    _tick(ctx, fake, _record(ctx, asset_id), COL3)
    fake.mooya_script = ["queued", "running", "partial"]
    scenes.sync(ctx)
    current = scenes.latest_sets(ctx, [asset_id])[asset_id]
    # 不是折叠预设：缺的那张不在标准 10 张里，不自愈
    assert current["preset"] == PLAIN
    assert fake.mooya_actions == []
    assert not temu_assets.fold_missing(ctx, current)
