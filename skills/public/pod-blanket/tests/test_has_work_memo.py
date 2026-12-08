"""巡检判断「选款表要不要同步」（feishu_table._has_work）时，下载确认、上架几列的行比对和是哪一份无关，每一轮只算一次。
2026-11-11 线上每周表格 15 份各算一遍要 80 秒，网关 30 秒就把巡检掐断，后面的拉底账、出套图都轮不到。"""

from __future__ import annotations

import pytest

from podflow import books, downloads, feishu_table, listed_table, temu


@pytest.fixture
def counted(ctx, monkeypatch):
    """五份「选中的款」、各项就绪；两种行比对计次，结果由 results 定。"""
    calls = {"temu": 0, "downloads": 0}
    results: dict[str, list] = {"temu": [], "downloads": []}
    monkeypatch.setattr(feishu_table, "base", lambda ctx: {"table_id": "tbl0"})
    monkeypatch.setattr(books, "days", lambda ctx: [{"day": f"2026-11-0{i}", "table_id": f"tbl{i}"} for i in range(1, 6)])
    monkeypatch.setattr(feishu_table, "_pattern_work", lambda scope: False)
    monkeypatch.setattr(feishu_table, "_listing_work", lambda ctx, scope: False)
    monkeypatch.setattr(feishu_table, "_views_work", lambda ctx, scope: False)
    monkeypatch.setattr(listed_table, "has_work", lambda ctx: False)
    monkeypatch.setattr(books, "has_work", lambda ctx: False)

    monkeypatch.setattr(downloads, "enabled", lambda ctx: True)
    monkeypatch.setattr(downloads, "_meta", lambda ctx: {})
    monkeypatch.setattr(downloads, "ready", lambda info: True)
    monkeypatch.setattr(downloads, "items", lambda ctx: [])
    monkeypatch.setattr(downloads, "_layout", lambda ctx, items: {})
    monkeypatch.setattr(downloads, "_cache", lambda ctx: {})

    def download_changes(layout, cache):
        calls["downloads"] += 1
        return results["downloads"]

    monkeypatch.setattr(downloads, "_changes", download_changes)

    monkeypatch.setattr(temu, "enabled", lambda ctx: True)
    monkeypatch.setattr(feishu_table, "listing_ready", lambda info: True)
    monkeypatch.setattr(temu, "ready", lambda info: True)
    monkeypatch.setattr(temu, "pipeline_ready", lambda info: True)
    monkeypatch.setattr(temu, "_cache", lambda ctx: {})

    def temu_changes(ctx, asset_ids, cache, **kwargs):
        calls["temu"] += 1
        return results["temu"]

    monkeypatch.setattr(temu, "_changes", temu_changes)
    return calls, results


def test_has_work_compares_rows_once_per_round(ctx, counted) -> None:
    calls, results = counted
    # 六份都问过一遍，两种比对各只算一次
    assert feishu_table._has_work(ctx) is False
    assert calls == {"temu": 1, "downloads": 1}
    # 有要写的行：第一份就返回，结果和以前一样
    calls.update(temu=0, downloads=0)
    results["temu"] = [{"asset_id": "IMG00001"}]
    assert feishu_table._has_work(ctx) is True
    assert calls == {"temu": 1, "downloads": 1}
    # 下一轮重新算（不跨轮缓存）
    assert feishu_table._has_work(ctx) is True
    assert calls == {"temu": 2, "downloads": 2}


def test_without_memo_each_call_still_compares(ctx, counted, monkeypatch) -> None:
    calls, _results = counted
    for table in ("tbl1", "tbl2"):
        assert temu.has_table_work(ctx, {"table_id": table}) is False
        assert downloads.has_work(ctx, {"table_id": table}) is False
    assert calls == {"temu": 2, "downloads": 2}
    memo: dict[str, bool] = {}
    for table in ("tbl1", "tbl2", "tbl3"):
        assert temu.has_table_work(ctx, {"table_id": table}, memo=memo) is False
        assert downloads.has_work(ctx, {"table_id": table}, memo=memo) is False
    assert calls == {"temu": 3, "downloads": 3}
    # 某一份还没补列（就绪检查按份看）：照样当场返回要同步，不读缓存
    monkeypatch.setattr(temu, "ready", lambda info: info.get("table_id") != "tbl5")
    assert temu.has_table_work(ctx, {"table_id": "tbl4"}, memo=memo) is False
    assert temu.has_table_work(ctx, {"table_id": "tbl5"}, memo=memo) is True
    assert calls["temu"] == 3
