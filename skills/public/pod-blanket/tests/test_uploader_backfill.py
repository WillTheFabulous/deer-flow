"""补登记上线前任务的上传人（2026-11-03，每日看板按上传人统计）：在 deer-flow 上传目录里按 sha256 找回原文件，从路径取
会话、在渠道会话表里认 open_id，记 source=backfill；或 seed uploader 手工补。2026-11-05 起（用户定）补登记的也按上传人放：
周表格里已有的候选表排进待挪清单，下一次表格同步挪进他的文件夹（归档了的进他的「张三 10-26 已归档」）。"""

from __future__ import annotations

import hashlib
import json
import os

import pytest

from conftest import make_png, reopen, set_config
from podflow import books, candidates, cli, feishu_table, shelf, uploaders
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_candidates import _age_selection
from test_uploader_folders import BY, DAY, LI, ZHANG, _store, _table_id, _upload_path
from test_weekly_books import _folders, _weekly

pytestmark = pytest.mark.usefixtures("spawned")


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _seed_bytes(ctx, seed_id: str = "S01") -> bytes:
    path = ctx.db.scalar("SELECT original_path FROM seeds WHERE seed_id = ?", (seed_id,))
    return (ctx.home / path).read_bytes()


def _add_seed(ctx, seed_id: str, sha: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seeds(seed_id, sha256, original_path, status, created_at, updated_at)"
            " VALUES(?, ?, ?, 'new', '2026-10-27T03:00:00+00:00', '2026-10-27T03:00:00+00:00')",
            (seed_id, sha, f"seeds/{seed_id}/original.png"),
        )


def test_backfill_matches_upload_files_then_moves_tables(
    home, fake, seed_image, tmp_path, capsys
) -> None:
    ctx, _ = _weekly(home, seed_image)
    users = tmp_path / "deerflow" / "users"
    set_config(home, "table.uploader_users", str(users))
    _store(
        home,
        {
            "feishu:oc_a": {"user_id": ZHANG, "thread_id": "t-zhang", "updated_at": 1},
            "feishu:oc_b": {"user_id": LI, "thread_id": "t-li", "updated_at": 1},
        },
    )
    ctx = reopen(home)
    # 补登记前候选表已经建好，在当天文件夹
    fake.contact_names[LI] = "李四"
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["folder_id"]
    data = _seed_bytes(ctx)
    # 同一张图传过两次（先李四、后张三）：取最早那次
    older = _upload_path(users.parent, "u-li", "t-li", "a.png")
    older.write_bytes(data)
    newer = _upload_path(users.parent, "u-zh", "t-zhang", "b.png")
    newer.write_bytes(data)
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(newer, (1_800_000_000, 1_800_000_000))
    # S02 的原文件在一个会话表里没有的会话里；S03 在上传目录里找不到
    other = make_png(77)
    _upload_path(users.parent, "u-x", "t-gone", "c.png").write_bytes(other)
    _add_seed(ctx, "S02", hashlib.sha256(other).hexdigest())
    _add_seed(ctx, "S03", "f" * 64)
    # 先看会记成谁：不写库
    code, out = _cli(capsys, "seed", "uploaders", "backfill", "--dry-run")
    assert code == 0 and out["dry_run"] is True
    assert out["matched"] == [
        {"seed_id": "S01", "open_id": LI, "thread_id": "t-li"},
        {"seed_id": "S02", "open_id": None, "thread_id": "t-gone"},
    ]
    assert out["unmatched"] == ["S03"] and out["people"] == {LI: 1, "（会话表里认不出）": 1}
    assert out["queued"] == [table_id]
    assert ctx.db.scalar("SELECT COUNT(*) FROM seed_uploaders") == 0
    assert not books.day_info(ctx, DAY).get("unplaced")
    code, out = _cli(capsys, "seed", "uploaders", "backfill")
    assert code == 0 and len(out["matched"]) == 2 and out["queued"] == [table_id]
    ctx = reopen(home)
    who = uploaders.of_seed(ctx, "S01")
    assert (who["open_id"], who["source"], who["thread_id"]) == (LI, "backfill", "t-li")
    # 补登记的也按上传人放：排进待挪清单，下一次表格同步挪进「李四」
    assert uploaders.open_id_of(ctx, "S01") == LI
    assert books.day_info(ctx, DAY)["unplaced"] == [table_id]
    assert feishu_table.sync(ctx)["weekly"]["placed"] == [table_id]
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["people"][LI]["folder_id"] and "unplaced" not in day
    # 再跑一遍：已经有上传人的不动、不再排
    code, out = _cli(capsys, "seed", "uploaders", "backfill")
    assert out["matched"] == [] and out["unmatched"] == ["S03"] and out["queued"] == []
    code, status = _cli(capsys, "seed", "uploaders", "status")
    assert (status["backfilled_seeds"], status["seeds_without_uploader"]) == (2, 1)


def test_manual_assign_only_fills_missing_or_backfilled(home, fake, seed_image, capsys) -> None:
    ctx, _ = _weekly(home, seed_image)
    _add_seed(ctx, "S02", "e" * 64)
    _add_seed(ctx, "S03", "d" * 64)
    # S02 登记时就认出了上传人（上线后传的）：手工补登记不改它
    uploaders._save(ctx, "S02", source=uploaders.SOURCE_UPLOAD, open_id=LI)
    code, out = _cli(capsys, "seed", "uploader", "S01-S03", "S09", "--uploader", f"feishu:{ZHANG}")
    assert code == 0
    assert out == {"open_id": ZHANG, "assigned": ["S01", "S03"], "kept": ["S02"], "missing": ["S09"], "queued": []}
    ctx = reopen(home)
    assert uploaders.of_seed(ctx, "S03")["source"] == "backfill"
    assert uploaders.of_seed(ctx, "S02")["open_id"] == LI
    assert uploaders.open_id_of(ctx, "S01") == ZHANG and uploaders.open_id_of(ctx, "S02") == LI
    # 补错了再改：补登记的可以改
    code, out = _cli(capsys, "seed", "uploader", "S03", "--uploader", LI)
    assert out["assigned"] == ["S03"] and uploaders.of_seed(reopen(home), "S03")["open_id"] == LI
    assert cli.main(["seed", "uploader", "S01", "--uploader", "张三"]) != 0
    capsys.readouterr()
    assert uploaders.expand_seed_ids(["S1-S3,s07", "S05 S05"]) == ["S01", "S02", "S03", "S07", "S05"]


def test_archived_old_tables_go_into_the_uploaders_archive_folder(home, fake, seed_image, capsys) -> None:
    # 上线前登记、已经归档了的任务：候选表在当天的「10-27 已归档」；手工补登记后挪进他的「李四 10-27 已归档」
    ctx, _ = _weekly(home, seed_image)
    fake.contact_names[LI] = "李四"
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    _age_selection(ctx)
    candidates.accept(ctx, "S01", by=BY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    candidates.sync(ctx)
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["archive_folder_id"]
    code, out = _cli(capsys, "seed", "uploader", "S01", "--uploader", LI)
    assert code == 0 and out["assigned"] == ["S01"] and out["queued"] == [table_id]
    ctx = reopen(home)
    assert feishu_table.sync(ctx)["weekly"]["placed"] == [table_id]
    day = books.day_info(ctx, DAY)
    mine = day["people"][LI]
    assert fake.bitable_parents[table_id] == mine["archive_folder_id"]
    assert _folders(fake, day["app_token"])[mine["archive_folder_id"]]["name"] == "李四 10-27 已归档"
    assert _folders(fake, day["app_token"])[mine["archive_folder_id"]]["parent_id"] == day["folder_id"]
    # table people：认得出上传人的都排（--dry-run 只列）；挪到已经在的文件夹照样算挪好
    code, out = _cli(capsys, "table", "people", "--dry-run")
    assert (out["dry_run"], out["queued"], out["tables"]) == (True, 1, [table_id])
    assert not books.day_info(reopen(home), DAY).get("unplaced")
    code, out = _cli(capsys, "table", "people")
    assert code == 0 and out["queued"] == 1 and out["next"]
    ctx = reopen(home)
    assert feishu_table.sync(ctx)["weekly"]["placed"] == [table_id]
    assert fake.bitable_parents[table_id] == mine["archive_folder_id"]
    assert "unplaced" not in books.day_info(ctx, DAY) and not books.has_work(ctx)
