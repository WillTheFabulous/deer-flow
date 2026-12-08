"""候选表新行成批建（2026-11-23）：没有预留行可补的新行按表攒满一批（candidates._ROW_BATCH）或轮到下一张表时一次
batch_create，带 client_token（uuid4）；报错时重试用同一个 token，飞书那边已经建了也不会建两遍。
假飞书见 conftest：bitable_batch_tokens 是见过的 client_token，bitable_batch_lost 让成批建行建好了却回报错。"""

from __future__ import annotations

import math
import uuid

import pytest

from conftest import make_png
from podflow import candidates, feishu_table, store
from podflow.worker import Worker
from test_pipeline import bootstrap
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_weekly_books import TUESDAY, _weekly

pytestmark = pytest.mark.usefixtures("spawned")


def _rows(ctx) -> list[dict]:
    return [
        dict(r) for r in ctx.db.q("SELECT * FROM candidate_rows WHERE seed_id = 'S01'")
    ]


def _labels(fake, table_id: str) -> list[str]:
    """这张表里每一行的「素材」（表顶的按钮行没有）。"""
    return [
        fields["素材"]
        for record_id, fields in fake.bitable_records.items()
        if fake.bitable_record_tables.get(record_id) == table_id and fields.get("素材")
    ]


def test_new_rows_are_created_in_batches(home, fake, seed_image, monkeypatch) -> None:
    ctx, _ = _weekly(home, seed_image)
    feishu_table.sync(ctx)
    monkeypatch.setattr(candidates, "_ROW_BATCH", 3)
    candidates.sync(ctx)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    rows = _rows(ctx)
    assert len(rows) > 3
    assert all(r["record_id"] and r["state"] == candidates.STATE_PENDING for r in rows)
    # 每 3 行一批，每批一个 uuid4 的 client_token；行都是成批建出来的，没有一行一行建
    assert len(fake.bitable_batch_tokens) == math.ceil(len(rows) / 3)
    assert all(uuid.UUID(t).version == 4 for t in fake.bitable_batch_tokens)
    batched = {
        r["record_id"] for batch in fake.bitable_batch_tokens.values() for r in batch
    }
    assert {r["record_id"] for r in rows} == batched
    assert sorted(_labels(fake, table_id)) == sorted(set(_labels(fake, table_id)))


def test_rows_of_two_tasks_go_into_their_own_tables(
    home, fake, seed_image, tmp_path
) -> None:
    ctx, _ = _weekly(home, seed_image)
    second = tmp_path / "second.png"
    second.write_bytes(make_png(7, size=(988, 1282)))
    bootstrap(ctx, second, limit=1)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seeds SET created_at = ?", (TUESDAY,))
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    # S01 的行攒着、轮到 S02 的表时先建掉：两张表的行各在各的表里
    for seed_id in ("S01", "S02"):
        table_id = candidates.table_info(ctx, seed_id)["table_id"]
        ids = [
            r["record_id"]
            for r in ctx.db.q(
                "SELECT record_id FROM candidate_rows WHERE seed_id = ?", (seed_id,)
            )
        ]
        assert ids and all(ids)
        assert {fake.bitable_record_tables[r] for r in ids} == {table_id}
        assert len(_labels(fake, table_id)) == len(ids)


def test_lost_response_is_retried_with_the_same_token(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, _ = _weekly(home, seed_image)
    feishu_table.sync(ctx)
    waits: list[float] = []
    monkeypatch.setattr(candidates.time, "sleep", waits.append)
    # 第一次成批建行飞书那边建好了，响应却是报错：重试带同一个 token，拿回那一批，不再建一遍
    fake.bitable_batch_lost = 1
    candidates.sync(ctx)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    rows = _rows(ctx)
    assert waits == [2]
    assert all(r["record_id"] and r["attempts"] == 0 for r in rows)
    labels = _labels(fake, table_id)
    assert len(labels) == len(rows) == len(set(labels))


def test_batch_failing_twice_is_retried_next_round(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, _ = _weekly(home, seed_image)
    feishu_table.sync(ctx)
    monkeypatch.setattr(candidates.time, "sleep", lambda _: None)
    fake.bitable_fail.add(("POST", "/batch_create"))
    candidates.sync(ctx)
    rows = _rows(ctx)
    assert rows and all(not r["record_id"] and r["attempts"] == 1 for r in rows)
    assert all("fake failure" in r["last_error"] for r in rows)
    # 下一轮接着建
    fake.bitable_fail.clear()
    candidates.sync(ctx)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    rows = _rows(ctx)
    assert all(r["record_id"] and r["attempts"] == 0 for r in rows)
    assert len(_labels(fake, table_id)) == len(rows)
