"""周表格写满自动续本（2026-11-23）：一本多维表格的数据表 + 仪表盘最多 300 个，W47 写满后复制数据表报 800080105。
新的一天放进这一周最后一本没满的（剩下的不够一天的余量就续开「W44 续 2」）；已经建在写满那本里的那一天，剩下的候选表进
续本里的「10-27 周二（续）」，挪表、归档都留在那本续本里。还有飞书 token 长任务里续期、同一轮里一张参考图建表失败只试一次。
假飞书见 conftest：bitable_block_limit 是每本的块数上限，feishu_token_invalid 让接下来几次调用回 token 失效。"""

from __future__ import annotations

import pytest

from conftest import BOT_OPEN_ID, reopen, set_config
from podflow import books, candidates, dashboard, feishu, feishu_table, shelf
from test_candidates import _age_selection
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_ui import _enable_feishu
from test_weekly_books import BY, _editor_rules, _folders, _weekly

pytestmark = pytest.mark.usefixtures("spawned")

WEEK = "2026-W44"
PART = "2026-W44-2"
DAY = "2026-10-27"


def _rows(ctx, seed_id: str = "S01") -> list[str]:
    return [
        r["record_id"]
        for r in ctx.db.q(
            "SELECT record_id FROM candidate_rows WHERE seed_id = ? AND record_id IS NOT NULL",
            (seed_id,),
        )
    ]


def test_part_names_and_weeks() -> None:
    assert books.week_of(PART) == WEEK and books.week_of(WEEK) == WEEK
    assert books.part_no(WEEK) == 1 and books.part_no(PART) == 2
    assert books.part_id(WEEK, 1) == WEEK and books.part_id(WEEK, 3) == "2026-W44-3"
    assert books.week_monday(PART) == books.week_monday(WEEK)
    assert books.book_title(DAY, 2) == "POD 选款表 W44（10.26–11.01）续 2"
    assert books.book_title(DAY) == "POD 选款表 W44（10.26–11.01）"
    assert books.overflow_folder_name(DAY) == "10-27 周二（续）"
    assert books.overflow_archive_name(DAY) == "10-27 已归档（续）"
    assert dashboard.window(PART) == dashboard.window(WEEK)


def test_full_book_sends_the_rest_of_the_day_into_a_continuation(
    home, fake, seed_image
) -> None:
    ctx, _ = _weekly(home, seed_image)
    feishu_table.sync(ctx)
    first = books.book(ctx, WEEK)
    # 那一天和当天的「选中的款」建好之后这本写满了：再复制数据表报 800080105
    fake.bitable_block_limit[first["app_token"]] = fake.block_count(first["app_token"])
    candidates.sync(ctx)
    assert books.book(ctx, WEEK)["full_at"]
    part = books.book(ctx, PART)
    assert fake.wiki_titles[part["node_token"]] == "POD 选款表 W44（10.26–11.01）续 2"
    # 续本照周表格的样子：模板挪进「模板」文件夹、订阅事件、编辑者对模板只读
    assert (part["app_token"], "bitable") in fake.bitable_subscriptions
    rules = _editor_rules(fake, part["app_token"])
    for name in books.TEMPLATE_NAMES.values():
        assert rules[name] == books.READ_ONLY_RULE
    # 那一天本身还在第一本（「选中的款」不挪）；剩下的候选表进续本里的「10-27 周二（续）」
    day = books.day_info(ctx, DAY)
    assert day["book_id"] == WEEK and day["table_id"]
    entry = day["parts"][PART]
    folders = _folders(fake, part["app_token"])
    assert folders[entry["folder_id"]]["name"] == "10-27 周二（续）"
    archive = folders[entry["archive_folder_id"]]
    assert (
        archive["name"] == "10-27 已归档（续）"
        and archive["parent_id"] == entry["folder_id"]
    )
    table = candidates.table_info(ctx, "S01")
    table_id = table["table_id"]
    assert fake.bitable_table_apps[table_id] == part["app_token"]
    assert (
        fake.bitable_tables[table_id]["copied_from"]
        == part["templates"]["candidate"]["table_id"]
    )
    assert fake.bitable_parents[table_id] == entry["folder_id"]
    assert table["url"].startswith(part["url"])
    assert rules[fake.bitable_tables[table_id]["name"]] == books.EDIT_RULE
    rows = _rows(ctx)
    assert rows and {fake.bitable_record_tables[r] for r in rows} == {table_id}
    # 按表找那一天：给续本那个家
    where = books.table_day(ctx, table_id)
    assert where["day"] == DAY and where["app_token"] == part["app_token"]
    assert where["url"] == part["url"]
    status = books.status(ctx)
    assert [b["book_id"] for b in status["books"] if b.get("full_at")] == [WEEK]
    assert status["days"][0]["parts"] == [PART]

    # 归档、调出都在续本里挪（文件夹只能挪进同一本里的）
    _age_selection(ctx)
    candidates.accept(ctx, "S01", by=BY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    assert candidates.sync(ctx)["moved"] == 1
    assert fake.bitable_parents[table_id] == entry["archive_folder_id"]
    shelf.restore(ctx, "S01", by=BY)
    assert candidates.sync(ctx)["moved"] == 1
    assert fake.bitable_parents[table_id] == entry["folder_id"]
    assert not books.has_work(ctx)


def test_new_day_opens_a_continuation_when_room_is_short(
    home, fake, seed_image
) -> None:
    ctx, _ = _weekly(home, seed_image)
    with feishu.Client(ctx) as api:
        books.ensure_day(ctx, api, "2026-10-26")
    first = books.book(ctx, WEEK)
    # 剩下的块不够新的一天（只剩 50 个，要 120）
    limits = {
        "blocks": fake.block_count(first["app_token"]) + 50,
        "folders": 100,
        "day_blocks": 120,
        "day_folders": 15,
    }
    set_config(home, "table.book_limits", limits)
    ctx = reopen(home)
    feishu_table.sync(ctx)
    assert books.book(ctx, WEEK)["full_at"]
    part = books.book(ctx, PART)
    day = books.day_info(ctx, DAY)
    assert day["book_id"] == PART and day["app_token"] == part["app_token"]
    folders = _folders(fake, part["app_token"])
    assert folders[day["folder_id"]]["name"] == "10-27 周二"
    assert fake.bitable_tables[day["table_id"]]["name"] == "10-27 选中的款"
    assert fake.bitable_table_apps[day["table_id"]] == part["app_token"]
    assert books.day_info(ctx, "2026-10-26")["book_id"] == WEEK
    candidates.sync(ctx)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    assert fake.bitable_table_apps[table_id] == part["app_token"]
    assert fake.bitable_parents[table_id] == day["folder_id"]
    assert "parts" not in books.day_info(ctx, DAY)
    # 仪表盘：那一天的放进它在的续本；数写进这一周的每一本
    with feishu.Client(ctx) as api:
        week, where = dashboard._place(ctx, api, DAY)
    assert week["book_id"] == PART and where["folder_id"] == day["folder_id"]
    assert dashboard.with_parts(ctx, [WEEK, "2026-W45"]) == [WEEK, PART, "2026-W45"]


def test_selected_copy_hitting_the_limit_rebuilds_the_day_in_a_continuation(
    home, fake, seed_image
) -> None:
    ctx, _ = _weekly(home, seed_image)
    with feishu.Client(ctx) as api:
        books.ensure_day(ctx, api, "2026-10-26")
    first = books.book(ctx, WEEK)
    fake.bitable_block_limit[first["app_token"]] = fake.block_count(first["app_token"])
    feishu_table.sync(ctx)
    assert books.book(ctx, WEEK)["full_at"]
    part = books.book(ctx, PART)
    day = books.day_info(ctx, DAY)
    assert day["book_id"] == PART and day["table_id"] and "error" not in day
    assert _folders(fake, part["app_token"])[day["folder_id"]]["name"] == "10-27 周二"
    # 写满那本里建了一半的文件夹记下来，要人删
    left = day["abandoned"][0]
    assert left["book_id"] == WEEK
    assert _folders(fake, first["app_token"])[left["folder_id"]]["name"] == "10-27 周二"
    assert (
        books.status(ctx)["days"][1]["abandoned"][0]["folder_id"] == left["folder_id"]
    )


def test_token_is_refreshed_when_invalid_or_about_to_expire(
    home, fake, monkeypatch
) -> None:
    _enable_feishu(home)
    ctx = reopen(home)
    with feishu.Client(ctx) as api:
        assert fake.feishu_token_requests == 1
        # 长任务里 token 失效：重取一次再调
        fake.feishu_token_invalid = 1
        assert api.bot_info()["open_id"] == BOT_OPEN_ID
        assert fake.feishu_token_requests == 2
        # 剩不到 5 分钟：先重取
        start = feishu._clock()
        monkeypatch.setattr(feishu, "_clock", lambda: start + 7200 - 100)
        api.bot_info()
        assert fake.feishu_token_requests == 3
        api.bot_info()
        assert fake.feishu_token_requests == 3
        # 重取之后还是失效：照常报错，不再重试
        fake.feishu_token_invalid = 2
        with pytest.raises(feishu.FeishuError) as raised:
            api.bot_info()
        assert raised.value.code == 99991663 and fake.feishu_token_requests == 4


def test_failed_table_is_tried_once_per_seed_in_a_round(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, _ = _weekly(home, seed_image)
    feishu_table.sync(ctx)
    calls: list[str] = []

    def broken(ctx, api, where, tpl, name, seed_id=None):
        calls.append(str(seed_id))
        raise feishu.FeishuError("POST copy 失败：1254290 TooManyRequest", code=1254290)

    monkeypatch.setattr(books, "copy_candidate", broken)
    candidates.sync(ctx)
    rows = ctx.db.q(
        "SELECT attempts, last_error FROM candidate_rows WHERE seed_id = 'S01'"
    )
    assert calls == ["S01"]
    assert len(rows) > 1
    assert all(r["attempts"] == 1 and "TooManyRequest" in r["last_error"] for r in rows)
