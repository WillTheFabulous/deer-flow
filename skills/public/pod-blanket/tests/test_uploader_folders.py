"""候选表按上传人分文件夹（table.uploader_folders，2026-11-03）：seed add 从飞书上传的路径认出上传人（渠道会话表里这个会话
的 open_id），周表格里每天的文件夹下按上传人（飞书通讯录的姓名）再分一层文件夹放候选表；名字取不到时先放当天文件夹、
之后补挪；调出时回到上传人的文件夹。假通讯录见 conftest（contact_names / contact_denied）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import make_png, reopen, set_config
from podflow import (
    books,
    candidates,
    cli,
    doctor,
    feishu,
    feishu_table,
    shelf,
    uploaders,
)
from podflow.stages import seed as seedmod
from podflow.stages.common import StageError
from test_candidates import _age_selection
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_weekly_books import _folders, _weekly

pytestmark = pytest.mark.usefixtures("spawned")

BY = "feishu:ou_tester"
ZHANG = "ou_zhang0001"
LI = "ou_li00000002"
DAY = "2026-10-27"


def _store(home: Path, entries: dict) -> Path:
    """渠道会话表（照 deer-flow channels/store.json 的样子）写到临时目录，配进 table.uploader_store。"""
    path = home / "channels-store.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    set_config(home, "table.uploader_store", str(path))
    return path


def _upload_path(
    root: Path, user: str, thread: str, name: str = "feishu_x.png"
) -> Path:
    path = root / "users" / user / "threads" / thread / "user-data" / "uploads" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _uploaded_by(ctx, open_id: str, seed_id: str = "S01") -> None:
    """装成这个任务是 open_id 从飞书传的（seed add 时从路径认出来的那一行）。"""
    uploaders._save(ctx, seed_id, source=uploaders.SOURCE_MANUAL, open_id=open_id)


def _table_id(ctx, seed_id: str = "S01") -> str:
    return candidates.table_info(ctx, seed_id)["table_id"]


# ---------------------------------------------------------------- 纯函数


def test_paths_open_ids_and_folder_names() -> None:
    found = uploaders.parse_upload_path(
        "/app/backend/.deer-flow/users/9c7a/threads/f3b7-1/user-data/uploads/feishu_1.png"
    )
    assert found == ("9c7a", "f3b7-1")
    # 不是从 deer-flow 上传目录来的（运维手工放的图）认不出
    assert uploaders.parse_upload_path("/tmp/seed.png") is None
    assert (
        uploaders.parse_upload_path("/x/users/u/threads/t/user-data/outputs/a.png")
        is None
    )
    assert uploaders.normalize_open_id("feishu:ou_abcd1234") == "ou_abcd1234"
    assert uploaders.normalize_open_id(" ou_abcd1234 ") == "ou_abcd1234"
    for bad in ("张三", "feishu:system", "ou_"):
        with pytest.raises(StageError, match="open_id"):
            uploaders.normalize_open_id(bad)
    # 同一天里别人已经用了这个名字：后来的加 open_id 末四位；自己再来还是原名
    assert uploaders.folder_label("张三", ZHANG, {}) == "张三"
    assert uploaders.folder_label(" 张  三 ", ZHANG, {}) == "张 三"
    assert uploaders.folder_label("张三", LI, {"张三": ZHANG}) == "张三 0002"
    assert uploaders.folder_label("张三", ZHANG, {"张三": ZHANG}) == "张三"


# ---------------------------------------------------------------- seed add 认人


def test_seed_add_takes_uploader_from_upload_path(home, fake, tmp_path, capsys) -> None:
    root = tmp_path / "deerflow"
    _store(
        home,
        {
            # 单聊这一条：当前会话是 t-old，t-new 在会话注册表里
            "feishu:oc_a": {
                "user_id": ZHANG,
                "thread_id": "t-old",
                "sessions": {"t-new": {}},
                "updated_at": 100,
            },
            # 话题里的一条（每条消息一条）：同一个会话、更新的是李四（取最近更新的那条）
            "feishu:oc_a:om_1": {
                "user_id": LI,
                "thread_id": "t-new",
                "updated_at": 200,
            },
            "feishu:user:ou_zhang0001": {"chat_id": "oc_a"},
            # 别的渠道的同名会话不算
            "slack:c1": {
                "user_id": "ou_slack0001",
                "thread_id": "t-new",
                "updated_at": 999,
            },
        },
    )
    fake.contact_names[LI] = "李四"
    src = _upload_path(root, "u-1", "t-new")
    src.write_bytes(make_png(11))
    code, out = _cli(capsys, "seed", "add", str(src), "--source-ref", "飞书单聊上传")
    assert code == 0 and out["created"] is True
    assert out["uploader"] == {"open_id": LI, "name": None, "source": "upload"}
    row = uploaders.of_seed(reopen(home), out["seed_id"])
    assert (row["user_id"], row["thread_id"]) == ("u-1", "t-new")
    # seed show 带上上传人；名字等表格同步时才取
    code, shown = _cli(capsys, "seed", "show", out["seed_id"])
    assert shown["uploader"] == {"open_id": LI, "name": None, "source": "upload"}
    # 同一张图再登记：不建新任务，上传人也不改
    again = seedmod.add_seed(reopen(home), src, uploader="feishu:ou_other001")
    assert (
        again["created"] is False
        and uploaders.of_seed(reopen(home), out["seed_id"])["open_id"] == LI
    )


def test_seed_add_with_manual_uploader_or_unknown_thread(
    home, fake, tmp_path, capsys
) -> None:
    _store(home, {})
    ctx = reopen(home)
    # 手工登记（运维放的图）：--uploader 给 open_id
    manual = tmp_path / "a.png"
    manual.write_bytes(make_png(12))
    code, out = _cli(
        capsys, "seed", "add", str(manual), "--uploader", f"feishu:{ZHANG}"
    )
    assert (
        code == 0
        and out["uploader"]["open_id"] == ZHANG
        and out["uploader"]["source"] == "manual"
    )
    # --uploader 写错：报错，图不登记
    bad = tmp_path / "b.png"
    bad.write_bytes(make_png(13))
    assert cli.main(["seed", "add", str(bad), "--uploader", "张三"]) != 0
    capsys.readouterr()
    assert ctx.db.scalar("SELECT COUNT(*) FROM seeds") == 1
    # 上传目录里的图、会话表里还没有这个会话：先记账号和会话，之后会话表有了再认
    src = _upload_path(tmp_path / "deerflow", "u-2", "t-later")
    src.write_bytes(make_png(14))
    code, out = _cli(capsys, "seed", "add", str(src))
    assert out["uploader"] == {"open_id": None, "name": None, "source": "upload"}
    assert uploaders.open_id_of(ctx, out["seed_id"]) is None
    _store(
        home, {"feishu:oc_b": {"user_id": LI, "thread_id": "t-later", "updated_at": 1}}
    )
    ctx = reopen(home)
    assert uploaders.open_id_of(ctx, out["seed_id"]) == LI
    assert (
        ctx.db.scalar(
            "SELECT open_id FROM seed_uploaders WHERE seed_id = ?", (out["seed_id"],)
        )
        == LI
    )
    # 不是上传目录里的图、也没给 --uploader：不记上传人（候选表放当天文件夹）
    plain = tmp_path / "c.png"
    plain.write_bytes(make_png(15))
    code, out = _cli(capsys, "seed", "add", str(plain))
    assert out["uploader"] is None and uploaders.of_seed(ctx, out["seed_id"]) is None


# ---------------------------------------------------------------- 放表


def test_candidate_table_goes_into_uploader_folder(home, fake, seed_image) -> None:
    ctx, _ = _weekly(home, seed_image)
    fake.contact_names.update({ZHANG: "张三", LI: "张三"})
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    day = books.day_info(ctx, DAY)
    folders = _folders(fake, day["app_token"])
    table_id = _table_id(ctx)
    person = fake.bitable_parents[table_id]
    # 「10-27 周二」下面一层「张三」，候选表在里面；「选中的款」「已归档」还在当天这一层
    assert (
        folders[person]["name"] == "张三 10-27"
        and folders[person]["parent_id"] == day["folder_id"]
    )
    assert fake.bitable_parents[day["table_id"]] == day["folder_id"]
    assert folders[day["archive_folder_id"]]["parent_id"] == day["folder_id"]
    assert day["people"][ZHANG]["folder_id"] == person and "unplaced" not in day
    assert (
        ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'book_person_folder'")
        == 1
    )
    # 名字取一次就缓存
    assert fake.contact_calls == [ZHANG]
    assert uploaders.of_seed(ctx, "S01")["name"] == "张三"
    # 同一天另一个同名的人：后来的文件夹加 open_id 末四位
    with feishu.Client(ctx) as api:
        other = books.person_folder(ctx, api, DAY, LI)
        assert books.person_folder(ctx, api, DAY, ZHANG) == person
    assert _folders(fake, day["app_token"])[other]["name"] == "张三 0002 10-27"
    status = books.status(ctx)
    (state,) = status["days"]
    assert state["people"] == ["张三", "张三 0002"] and "unplaced" not in state
    assert status["uploaders"]["people"] == [
        {"open_id": ZHANG, "name": "张三", "error": None, "seeds": 1}
    ]
    assert not books.has_work(ctx)
    # 同一本表格里文件夹不能重名（11-05 线上 800010106）：同一个人另一天的文件夹带那天的日期
    with feishu.Client(ctx) as api:
        books.ensure_day(ctx, api, "2026-10-28")
        next_day = books.person_folder(ctx, api, "2026-10-28", ZHANG)
    assert _folders(fake, day["app_token"])[next_day]["name"] == "张三 10-28"


def test_without_contact_scope_tables_wait_in_day_folder(
    home, fake, seed_image, monkeypatch
) -> None:
    ctx, _ = _weekly(home, seed_image)
    fake.contact_denied = True
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    day = books.day_info(ctx, DAY)
    table_id = _table_id(ctx)
    # 名字取不到：先放当天文件夹（表照常能用），记着等名字；一小时内不再去取
    assert fake.bitable_parents[table_id] == day["folder_id"]
    assert day["unplaced"] == [table_id] and not day.get("people")
    assert fake.contact_calls == [ZHANG]
    assert books._placeable(ctx, day) == [] and not books.has_work(ctx)
    feishu_table.sync(ctx)
    # 这一小时里同一个人再建表（或调出）：直接放当天文件夹，不再去通讯录
    with feishu.Client(ctx) as api:
        assert books.home_folder(ctx, api, DAY, "S01") == (day["folder_id"], True)
    assert fake.contact_calls == [ZHANG]
    # doctor 提示开权限
    (check,) = doctor._uploader_checks(books.status(ctx))
    assert check["ok"] is False and uploaders.CONTACT_SCOPE in check["detail"]
    assert books.status(ctx)["days"][0]["unplaced"] == 1
    # 开了权限、table sync --retry：马上去取，挪进他的文件夹
    fake.contact_denied = False
    fake.contact_names[ZHANG] = "张三"
    out = feishu_table.sync(ctx, retry=True)
    assert out["weekly"]["placed"] == [table_id]
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["people"][ZHANG]["folder_id"]
    assert "unplaced" not in day and not books.has_work(ctx)
    (check,) = doctor._uploader_checks(books.status(ctx))
    assert check["ok"] is True and "张三" in check["detail"]


def test_contact_without_name_points_to_user_scope_then_manual_name(
    home, fake, seed_image
) -> None:
    ctx, _ = _weekly(home, seed_image)
    # 照 11-04 线上：只开了 contact:contact.base:readonly，接口回 200 但没有姓名
    fake.contact_no_name = True
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    day = books.day_info(ctx, DAY)
    assert day["unplaced"] == [table_id] and fake.contact_calls == [ZHANG]
    (check,) = doctor._uploader_checks(books.status(ctx))
    assert check["ok"] is False and "没有姓名" in check["detail"]
    assert "contact:user.base:readonly" in check["detail"] and uploaders.NAMES_SETTING in check["detail"]
    # podflow.yaml 手填姓名：不用再等通讯录（也不再去取），挪进他的文件夹，doctor 通过
    set_config(home, uploaders.NAMES_SETTING, {ZHANG: "张三"})
    ctx = reopen(home)
    assert uploaders.cached_name(ctx, ZHANG) == "张三" and books._placeable(ctx, day) == [table_id]
    out = feishu_table.sync(ctx)
    assert out["weekly"]["placed"] == [table_id] and fake.contact_calls == [ZHANG]
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["people"][ZHANG]["folder_id"]
    assert day["people"][ZHANG]["name"] == "张三"
    (check,) = doctor._uploader_checks(books.status(ctx))
    assert check["ok"] is True and "张三" in check["detail"]


def test_waiting_tables_follow_archive_and_switch(home, fake, seed_image) -> None:
    ctx, _ = _weekly(home, seed_image)
    fake.contact_denied = True
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    # 等名字的时候归档了：先进当天的「10-27 已归档」、还记着等名字
    _age_selection(ctx)
    candidates.accept(ctx, "S01", by=BY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    candidates.sync(ctx)
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["archive_folder_id"]
    assert day["unplaced"] == [table_id]
    # 名字到了：挪进他自己的「张三 10-27 已归档」（这时才建，和他的文件夹并排在当天文件夹里；只为归档不建空的「张三 10-27」）
    fake.contact_denied = False
    fake.contact_names[ZHANG] = "张三"
    uploaders.reset_attempts(ctx)
    assert books._placeable(ctx, day) == [table_id]
    feishu_table.sync(ctx)
    day = books.day_info(ctx, DAY)
    mine = day["people"][ZHANG]
    assert fake.bitable_parents[table_id] == mine["archive_folder_id"] and "unplaced" not in day
    assert "folder_id" not in mine
    folders = _folders(fake, day["app_token"])
    assert (folders[mine["archive_folder_id"]]["name"], folders[mine["archive_folder_id"]]["parent_id"]) == (
        "张三 10-27 已归档",
        day["folder_id"],
    )
    # 调出：回到上传人的文件夹（这时才建「张三 10-27」，归档文件夹的记录留着）
    shelf.restore(ctx, "S01", by=BY)
    assert candidates.sync(ctx)["moved"] == 1
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["people"][ZHANG]["folder_id"]
    assert day["people"][ZHANG]["archive_folder_id"] == mine["archive_folder_id"]
    # 开关关掉：等着的表不再等（这里装成又在等），调出时回当天文件夹
    found = books.day_info(ctx, DAY)
    found["unplaced"] = [table_id]
    books.save_day(ctx, found)
    set_config(home, "table.uploader_folders", False)
    ctx = reopen(home)
    assert books._placeable(ctx, books.day_info(ctx, DAY)) == [table_id]
    feishu_table.sync(ctx)
    assert "unplaced" not in books.day_info(ctx, DAY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    candidates.sync(ctx)
    shelf.restore(ctx, "S01", by=BY)
    candidates.sync(ctx)
    assert fake.bitable_parents[table_id] == day["folder_id"]


def test_name_fetched_on_another_day_still_places_waiting_tables(home, fake, seed_image) -> None:
    # 11-04 线上：名字在同步 11-03 时取到存下，11-04 还没有他的文件夹——等着的表也要挪
    ctx, _ = _weekly(home, seed_image)
    fake.contact_denied = True
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    assert books.day_info(ctx, DAY)["unplaced"] == [table_id]
    fake.contact_denied = False
    fake.contact_names[ZHANG] = "张三"
    uploaders.reset_attempts(ctx)
    with feishu.Client(ctx) as api:
        assert uploaders.name(ctx, api, ZHANG) == "张三"
    day = books.day_info(ctx, DAY)
    assert not day.get("people") and books._placeable(ctx, day) == [table_id] and books.has_work(ctx)
    assert feishu_table.sync(ctx)["weekly"]["placed"] == [table_id]
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[table_id] == day["people"][ZHANG]["folder_id"] and "unplaced" not in day
    assert fake.contact_calls == [ZHANG, ZHANG]


def test_archive_goes_into_uploaders_own_archive_folder(home, fake, seed_image) -> None:
    ctx, _ = _weekly(home, seed_image)
    fake.contact_names.update({ZHANG: "张三", LI: "李四"})
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    _age_selection(ctx)
    candidates.accept(ctx, "S01", by=BY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    assert candidates.sync(ctx)["moved"] == 1
    day = books.day_info(ctx, DAY)
    mine = day["people"][ZHANG]
    folders = _folders(fake, day["app_token"])
    # 归档进他自己的「张三 10-27 已归档」（当天文件夹里、和「张三 10-27」并排：飞书文件夹只能套两层），不进当天的「10-27 已归档」
    assert fake.bitable_parents[table_id] == mine["archive_folder_id"] != day["archive_folder_id"]
    archive = folders[mine["archive_folder_id"]]
    assert (archive["name"], archive["parent_id"]) == ("张三 10-27 已归档", day["folder_id"])
    assert folders[mine["folder_id"]]["name"] == "张三 10-27"
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'book_person_archive_folder'") == 1
    # 调出回他的文件夹；再归档用同一个归档文件夹
    shelf.restore(ctx, "S01", by=BY)
    candidates.sync(ctx)
    assert fake.bitable_parents[table_id] == mine["folder_id"]
    shelf.archive(ctx, "S01", by=BY, force=True)
    candidates.sync(ctx)
    assert fake.bitable_parents[table_id] == mine["archive_folder_id"]
    assert ctx.db.scalar("SELECT COUNT(*) FROM events WHERE event = 'book_person_archive_folder'") == 1
    # 同一天另一个人：另有他自己的「李四 10-27 已归档」（只要归档，不顺带建「李四 10-27」）
    with feishu.Client(ctx) as api:
        other = books.person_archive_folder(ctx, api, DAY, LI)
    day = books.day_info(ctx, DAY)
    folders = _folders(fake, day["app_token"])
    assert folders[other]["name"] == "李四 10-27 已归档" and folders[other]["parent_id"] == day["folder_id"]
    assert "folder_id" not in day["people"][LI] and day["people"][LI]["name"] == "李四"
    # 人把「张三 10-27 已归档」删了：下次归档时挪不进去就忘掉它，再下一次重建再挪
    shelf.restore(ctx, "S01", by=BY)
    candidates.sync(ctx)
    del fake.bitable_folders[mine["archive_folder_id"]]
    shelf.archive(ctx, "S01", by=BY, force=True)
    assert "moved" not in candidates.sync(ctx)
    assert "archive_folder_id" not in books.day_info(ctx, DAY)["people"][ZHANG]
    assert candidates.sync(ctx)["moved"] == 1
    again = books.day_info(ctx, DAY)["people"][ZHANG]["archive_folder_id"]
    assert again != mine["archive_folder_id"] and fake.bitable_parents[table_id] == again


def test_restore_rebuilds_a_deleted_uploader_folder(home, fake, seed_image) -> None:
    ctx, _ = _weekly(home, seed_image)
    fake.contact_names[ZHANG] = "张三"
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = _table_id(ctx)
    first = books.day_info(ctx, DAY)["people"][ZHANG]["folder_id"]
    _age_selection(ctx)
    candidates.accept(ctx, "S01", by=BY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    candidates.sync(ctx)
    # 人在飞书里把「张三 10-27」文件夹删了；调出时挪不进去：只忘掉它（并排的「张三 10-27 已归档」还在、还记着），
    # 下一次同步重建再挪
    archive = books.day_info(ctx, DAY)["people"][ZHANG]["archive_folder_id"]
    del fake.bitable_folders[first]
    shelf.restore(ctx, "S01", by=BY)
    out = candidates.sync(ctx)
    left = books.day_info(ctx, DAY)["people"][ZHANG]
    assert "moved" not in out and "folder_id" not in left and left["archive_folder_id"] == archive
    assert candidates.sync(ctx)["moved"] == 1
    day = books.day_info(ctx, DAY)
    second = day["people"][ZHANG]["folder_id"]
    assert second != first and fake.bitable_parents[table_id] == second
    assert _folders(fake, day["app_token"])[second]["name"] == "张三 10-27"


def test_tasks_without_uploader_stay_in_day_folder(home, fake, seed_image) -> None:
    # 上线前登记的任务（没有上传人）：照旧放当天文件夹，不调通讯录
    ctx, _ = _weekly(home, seed_image)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[_table_id(ctx)] == day["folder_id"]
    assert (
        fake.contact_calls == [] and not day.get("people") and not day.get("unplaced")
    )
    assert doctor._uploader_checks(books.status(ctx))[0]["ok"] is True
    # 归档进当天的「10-27 已归档」；table people 也不排它
    _age_selection(ctx)
    candidates.accept(ctx, "S01", by=BY)
    shelf.archive(ctx, "S01", by=BY, force=True)
    candidates.sync(ctx)
    assert fake.bitable_parents[_table_id(ctx)] == day["archive_folder_id"]
    assert books.queue_people(ctx) == [] and not books.day_info(ctx, DAY).get("unplaced")
    with feishu.Client(ctx) as api:
        # 进的是当天的「已归档」，不算进了上传人的文件夹
        assert books.move_archive(ctx, api, DAY, _table_id(ctx), "S01") is False


def test_switch_off_keeps_day_folder(home, fake, seed_image) -> None:
    ctx, _ = _weekly(home, seed_image, **{"table.uploader_folders": False})
    fake.contact_names[ZHANG] = "张三"
    _uploaded_by(ctx, ZHANG)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    day = books.day_info(ctx, DAY)
    assert fake.bitable_parents[_table_id(ctx)] == day["folder_id"]
    assert fake.contact_calls == [] and not day.get("people")
    assert doctor._uploader_checks(books.status(ctx)) == []
