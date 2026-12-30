"""定制款判定提前到选款时（custom_marks.py，2026-12-24，feature-plans/pod-custom-listing）：程序看出图提示词里要印的字先猜，
写进候选表「定制提示」；人勾「定制款」/「不是定制」，以后都听人的。三列只给打开开关以后新建的候选表（模板先补列），老表不动；
不影响选中；两个都勾听后勾的；巡检补漏掉的勾、不改回命令行标的；回测按验收标准给结论。"""

from __future__ import annotations

import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest

from conftest import BOT_OPEN_ID, reopen, set_config
from podflow import (
    books,
    candidate_stores,
    candidates,
    cli,
    custom_marks,
    feishu,
    feishu_table,
    label2d,
    maintenance,
    rug_tables,
    store,
    stores,
    table_template,
    week_migration,
)
from podflow.custom_marks import HINT_FIELD, NO_FIELD, YES_FIELD, Facts, judge
from podflow.util import dumps, loads, now_iso
from podflow.worker import Worker
from test_auto_listing import _auto_home, _tick
from test_candidate_control import _action_id, _runs
from test_candidates import _candidate_table, _open_items, _record
from test_pipeline import bootstrap
from test_temu import COL3, spawned  # noqa: F401 - spawned 是夹具
from test_weekly_books import _template_with_fit, _weekly

pytestmark = pytest.mark.usefixtures("spawned")

PICKER = "feishu:ou_picker"


# ---------------------------------------------------------------- 预填规则


@pytest.mark.parametrize(
    ("facts", "want", "why"),
    [
        (Facts(quotes=("MERRY CHRISTMAS", "NAME")), True, "NAME"),
        (Facts(quotes=("Your Name Here",)), True, "Your Name Here"),
        (Facts(quotes=("name/text",)), True, "name/text"),
        (Facts(quotes=("Dog's Name",)), True, "Dog's Name"),
        (Facts(quotes=("[TEXT]",)), True, "[TEXT]"),
        (Facts(quotes=("Please add your photo",)), True, "add your photo"),
        (Facts(quotes=("Your Picture",)), True, "Your Picture"),
        (Facts(quotes=("PET PHOTO", "NAME HERE")), True, "PET PHOTO"),
        (Facts(quotes=("NAME'S WORLD",)), True, "NAME'S WORLD"),
        (Facts(quotes=("EST. ____",)), True, "EST. ____"),
        # 不是占位的说法
        (Facts(quotes=("Add a little sparkle", "Picture perfect", "What's in a name", "EST. 1998")), False, ""),
        (Facts(quotes=("MERRY CHRISTMAS", "EMMA")), True, "EMMA"),
        (Facts(quotes=("Happy Birthday, Lily!",)), True, "Lily"),
        (Facts(quotes=("Team Mia",)), True, "Team Mia"),
        (Facts(quotes=("Emma's Garage",)), True, "Emma's Garage"),
        # 句子里带名字、不是整句名字：不算
        (Facts(quotes=("ALL EMMA WANTS IS A FULL TANK",)), False, ""),
        # 常用词、圣经章节号、称谓不是名字
        (Facts(quotes=("Autumn", "BUDDY", "Peanut")), False, ""),
        (Facts(quotes=("Isaiah 53:5", "John 3:16", "Grandma")), False, ""),
        (Facts(quotes=("Name your price",)), False, ""),
        # 参考图上的名字还在引号里（整句里带着也算）
        (Facts(quotes=("MAYSON OF GOD",), ref_names=frozenset({"mayson"})), True, "MAYSON OF GOD"),
        (Facts(quotes=("CHILD OF GOD",), ref_names=frozenset({"mayson"})), False, ""),
        (Facts(quotes=("MERRY",), slot_changed=True, text_changed=True), True, "可定制位"),
        # 图生图没提字：参考图上的名字多半还在；提了字、改了字、大变化的不这么算
        (Facts(kind="small", ref_names=frozenset({"milo"})), True, "milo"),
        (Facts(kind="big", ref_names=frozenset({"milo"})), False, ""),
        (Facts(kind="small", ref_names=frozenset({"milo"}), text_changed=True), False, ""),
        (Facts(kind="small", ref_names=frozenset({"milo"}), quotes=("HELLO",)), False, ""),
        (Facts(kind="small"), False, ""),
        # Pattern DNA 方向照着参考图的字重画：参考图有名字就算，提示词里引了别的字也一样
        (Facts(kind="dna", ref_names=frozenset({"milo"}), quotes=("reference image",)), True, "milo"),
        (Facts(kind="dna", quotes=("reference image",)), False, ""),
        # 没有出图提示词（人传的图）：不猜
        (Facts(quotes=("NAME",), prompted=False), None, ""),
    ],
)
def test_judge(facts, want, why) -> None:
    got, text = judge(facts)
    assert got is want
    assert why in text and (bool(text) is bool(want))


def test_quotes_and_reference_names() -> None:
    quotes, prompted = custom_marks.quotes_of(
        {
            "final_prompt": 'Letter "EMMA" on top, then “Merry” and "EMMA" again',
            "i2i_prompts": {"gpt": 'keep the tag "MILO"'},
            "prompts": {"gpt": '"ignored"'},
        }
    )
    assert (quotes, prompted) == (("EMMA", "Merry", "MILO"), True)
    assert custom_marks.quotes_of({}) == ((), False)
    assert custom_marks.quotes_of(None) == ((), False)

    def analysis(value, evidence="observed", field_id="D50"):
        return {"fields": [{"field_id": field_id, "evidence_type": evidence, "value": value}]}

    slot = {"slots": [{"current_text": "Team Milo", "note": "狗牌上的名字“Zoey”，可替换"}, {"label": "Olivia"}]}
    assert custom_marks.ref_names(analysis(slot)) == {"milo", "zoey"}
    assert custom_marks.ref_names(analysis({"placeholder": "NAME"})) == {"name"}
    assert custom_marks.ref_names(analysis({"note": "未见姓名“Zoey”一类的位置"})) == frozenset()
    assert custom_marks.ref_names(analysis(slot, evidence="not_applicable")) == frozenset()
    assert custom_marks.ref_names(analysis(slot, field_id="D49")) == frozenset()
    assert custom_marks.ref_names(None) == frozenset()


# ---------------------------------------------------------------- 候选表


def _prompt(ctx, asset_id: str, text: str) -> None:
    """把这一款的出图提示词换成要的（只留文生图那一份）。"""
    job_id = ctx.db.scalar("SELECT job_id FROM assets WHERE asset_id = ?", (asset_id,))
    render = loads(ctx.db.scalar("SELECT render_spec_json FROM jobs WHERE job_id = ?", (job_id,)), {}) or {}
    render.update(final_prompt=text, i2i_prompts={})
    with ctx.db.tx() as conn:
        conn.execute("UPDATE jobs SET render_spec_json = ? WHERE job_id = ?", (dumps(render), job_id))


def _ready(home, fake, seed_image, *, marks: bool = True, views: bool = False, grace: float = 0, prompt: str = 'the name "EMMA"'):
    """3店全自动、开着店铺列和定制标记的候选表：第一款提示词里要印名字，别的没有字。返回 (ctx, 要印名字的那款, 另一款)。"""
    _auto_home(home, fake, grace=grace)
    set_config(home, "temu.custom", {"marks": marks})
    if views:
        set_config(home, "table.views", True)
    ctx = reopen(home)
    # 两个方向：提示词按出图任务存，要两款分属两个任务
    bootstrap(ctx, seed_image, limit=2)
    Worker(ctx, max_minutes=5).run()
    store.sync(ctx)
    items = [i["subject_id"] for i in _open_items(ctx)]
    jobs = {a: ctx.db.scalar("SELECT job_id FROM assets WHERE asset_id = ?", (a,)) for a in items}
    named = items[0]
    plain = next(a for a in items if jobs[a] != jobs[named])
    for asset_id in items:
        _prompt(ctx, asset_id, "a plain pattern")
    _prompt(ctx, named, prompt)
    candidates.sync(ctx)
    return ctx, named, plain


def _human(ctx, asset_id: str) -> bool | None:
    return (custom_marks.marks(ctx, [asset_id]).get(asset_id) or {}).get("human")


def _event(ctx, fake, record_id: str, by: str = "ou_picker", **cells) -> dict:
    fake.bitable_records[record_id].update(cells)
    fake.bitable_modifiers[record_id] = by
    return candidates.control_event(
        ctx,
        file_token=feishu_table.base(ctx)["app_token"],
        table_id=candidates.table_info(ctx, "S01")["table_id"],
        record_ids=[record_id],
        by=f"feishu:{by}",
    )


def _names(fake, table_id: str) -> list[str]:
    return [f["field_name"] for f in fake.bitable_tables[table_id]["fields"]]


def test_new_table_has_the_three_columns_and_the_hint(home, fake, seed_image) -> None:
    ctx, named, plain = _ready(home, fake, seed_image, views=True)
    table_id, table = _candidate_table(fake)
    names = _names(fake, table_id)
    at = names.index(label2d.FIELD)
    assert names[at + 1 : at + 4] == [HINT_FIELD, YES_FIELD, NO_FIELD]
    types = {f["field_name"]: f["type"] for f in table["fields"]}
    assert (types[HINT_FIELD], types[YES_FIELD], types[NO_FIELD]) == (1, 7, 7)
    # 每个画册的卡片上都在「2D 标签」后面；「算已选」不看它们
    cols = list(candidate_stores.column_map(ctx))
    for board in ("待选", "已选中", "全部画册", *(f"{c[:2]}已选" for c in cols)):
        cards = fake.visible_names(table_id, board)
        spot = cards.index(label2d.FIELD)
        assert cards[spot + 1 : spot + 4] == [HINT_FIELD, YES_FIELD, NO_FIELD], board
    assert not {YES_FIELD, NO_FIELD} & set(candidates._layout_for(ctx, table_id).picks)
    # 要印名字的写提示，别的空着；两款都记了猜的结果
    assert fake.bitable_records[_record(ctx, named)][HINT_FIELD] == "图上要印「EMMA」"
    assert HINT_FIELD not in fake.bitable_records[_record(ctx, plain)]
    got = custom_marks.marks(ctx, [named, plain])
    assert (got[named]["prefill"], got[plain]["prefill"]) == (True, False)
    assert got[named]["human"] is None and got[named]["prefill_version"] == custom_marks.PREFILL_VERSION


def test_off_or_old_tables_stay_as_they_were(home, fake, seed_image) -> None:
    ctx, named, _ = _ready(home, fake, seed_image, marks=False, views=True)
    table_id, _ = _candidate_table(fake)
    assert not {HINT_FIELD, YES_FIELD, NO_FIELD} & set(_names(fake, table_id))
    assert custom_marks.columns(ctx, table_id) == ()
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_marks") == 0
    # 之后打开开关：已经建好的表不补列、不重摆，行照旧写
    set_config(home, "temu.custom", {"marks": True})
    ctx = reopen(home)
    before = len(fake.bitable_calls)
    candidates.sync(ctx)
    assert not [c for c in fake.bitable_calls[before:] if c[0] != "GET" and ("/fields" in c[1] or "/views" in c[1]) and table_id in c[1]]
    assert custom_marks.columns(ctx, table_id) == ()
    assert _event(ctx, fake, _record(ctx, named), **{label2d.FIELD: True}).get("ignored")


def test_ticks_are_remembered_and_select_nothing(home, fake, seed_image) -> None:
    ctx, named, plain = _ready(home, fake, seed_image)
    out = _event(ctx, fake, _record(ctx, named), **{YES_FIELD: True})
    assert out == {"custom": {"decided": {named: True}}}
    mark = custom_marks.marks(ctx, [named])[named]
    assert (mark["human"], mark["human_by"], mark["human_source"], mark["cell"]) == (True, PICKER, "table", "yes")
    assert _event(ctx, fake, _record(ctx, plain), **{NO_FIELD: True})["custom"] == {"decided": {plain: False}}
    # 只标定制不算选中、不记店铺
    for asset_id in (named, plain):
        assert ctx.db.scalar("SELECT human_decision FROM assets WHERE asset_id = ?", (asset_id,)) != "approved"
        assert stores.rows(ctx, asset_ids=[asset_id]) == []
    # 没变的再来一次事件（店铺列的勾、程序自己写的格子）：不重复记
    assert "custom" not in _event(ctx, fake, _record(ctx, named))
    steps = [
        (r["from_state"], r["to_state"], r["actor"])
        for r in ctx.db.q("SELECT * FROM trace_events WHERE asset_id = ? AND stage = 'custom' ORDER BY trace_id", (named,))
    ]
    assert steps == [(None, "yes", PICKER)]
    # 取消勾 = 撤回
    assert _event(ctx, fake, _record(ctx, named), **{YES_FIELD: False})["custom"] == {"cleared": [named]}
    assert _human(ctx, named) is None


def test_same_event_can_select_and_mark(home, fake, seed_image) -> None:
    ctx, named, _ = _ready(home, fake, seed_image)
    out = _tick(ctx, fake, _record(ctx, named), COL3, YES_FIELD)
    assert out["stores"]["selected_rows"] == [named] and out["custom"]["decided"] == {named: True}
    assert _human(ctx, named) is True


def test_last_tick_wins_when_both_are_on(home, fake, seed_image) -> None:
    ctx, named, plain = _ready(home, fake, seed_image)
    record_id = _record(ctx, named)
    _event(ctx, fake, record_id, **{YES_FIELD: True})
    out = _event(ctx, fake, record_id, **{NO_FIELD: True})
    assert out["custom"] == {"decided": {named: False}}
    # 先勾的那个程序取消，表里只留后勾的
    assert fake.bitable_records[record_id][YES_FIELD] is False and fake.bitable_records[record_id][NO_FIELD] is True
    assert "custom" not in _event(ctx, fake, record_id)
    assert _event(ctx, fake, record_id, **{YES_FIELD: True})["custom"] == {"decided": {named: True}}
    assert fake.bitable_records[record_id][NO_FIELD] is False
    # 第一次看到就两个都勾着：分不出先后，不算定、备注提醒；只留一个以后照样认
    other = _record(ctx, plain)
    out = _event(ctx, fake, other, **{YES_FIELD: True, NO_FIELD: True})
    assert out["custom"] == {"conflict": [plain]} and _human(ctx, plain) is None
    assert custom_marks.BOTH_NOTE in fake.bitable_records[other][candidates.NOTE_FIELD]
    assert _event(ctx, fake, other, **{NO_FIELD: False})["custom"] == {"decided": {plain: True}}


def test_failed_untick_does_not_flip_back(home, fake, seed_image, monkeypatch) -> None:
    """两个都勾、取消先勾的那个没写成：听后勾的，之后巡检看到还是两个都勾着，不会反过来听先勾的。"""
    ctx, named, _ = _ready(home, fake, seed_image)
    record_id = _record(ctx, named)
    _event(ctx, fake, record_id, **{YES_FIELD: True})
    real = custom_marks.feishu.Client.call

    def broken(self, method, path, **kwargs):
        if method == "PUT" and path.endswith(record_id):
            raise custom_marks.feishu.FeishuError("写不进去")
        return real(self, method, path, **kwargs)

    monkeypatch.setattr(custom_marks.feishu.Client, "call", broken)
    out = _event(ctx, fake, record_id, **{NO_FIELD: True})
    assert out["custom"]["decided"] == {named: False} and out["custom"]["errors"]
    assert "custom" not in _event(ctx, fake, record_id)
    assert _human(ctx, named) is False


def test_program_writes_are_not_a_person(home, fake, seed_image) -> None:
    ctx, named, _ = _ready(home, fake, seed_image)
    out = _event(ctx, fake, _record(ctx, named), by=BOT_OPEN_ID, **{YES_FIELD: True})
    assert out.get("program_operator") == BOT_OPEN_ID
    assert _human(ctx, named) is None
    # 没有店铺列的表，前面那一道不拦：这里自己也要认出来
    note = {"ignored": "机器人写的", "program_operator": BOT_OPEN_ID}
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    got = custom_marks.table_event(
        ctx, feishu_table.base(ctx), table_id, [_record(ctx, named)], by="feishu:x", program=lambda: note
    )
    assert got == note
    assert _human(ctx, named) is None


def _help_state(ctx, table_id: str, version: int) -> None:
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, candidates.HELP_META_KEY, dumps({"done": {table_id: version}, "attempts": {}}))


def _sync_help(ctx, fake, table_id: str) -> tuple[int, list]:
    """只跑改列说明那一步：（改了几张, 这张表的列被读 / 写了几次）。"""
    before, errors = len(fake.bitable_calls), []
    with feishu.Client(ctx) as api:
        fixed = candidates._sync_help(ctx, api, feishu_table.base(ctx), errors)
    assert errors == []
    done = loads(ctx.db.get_meta(candidates.HELP_META_KEY), {})["done"]
    assert done[table_id] == candidates.HELP_VERSION
    return fixed, [c for c in fake.bitable_calls[before:] if f"/tables/{table_id}/fields" in c[1]]


def test_tick_help_says_it_publishes_and_reaches_existing_tables(home, fake, seed_image) -> None:
    """勾「定制款」= 直接发布：已经建好的表也要把这一列的说明改成现在的。"""
    assert "直接发布" in custom_marks.YES_HELP and "打开" not in custom_marks.YES_HELP
    ctx, *_ = _ready(home, fake, seed_image)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    field = next(f for f in fake.bitable_tables[table_id]["fields"] if f["field_name"] == YES_FIELD)
    field["description"] = {"disable_sync": True, "text": "旧说明"}
    _help_state(ctx, table_id, candidates.HELP_BEFORE_CUSTOM)
    fixed, calls = _sync_help(ctx, fake, table_id)
    now = next(f for f in fake.bitable_tables[table_id]["fields"] if f["field_name"] == YES_FIELD)
    assert now["description"]["text"] == custom_marks.YES_HELP and now["type"] == 7
    # 只写变了的那一列；改过的不再读
    assert fixed == 1 and [c[0] for c in calls] == ["GET", "PUT"]
    assert _sync_help(ctx, fake, table_id) == (0, [])


def test_newest_table_gets_the_new_help_first(home, fake, seed_image, monkeypatch) -> None:
    """每次只改几张：人正在选款的新表先改，不排在老表后面。"""
    ctx, *_ = _ready(home, fake, seed_image)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    # 再放一张更早建的表（飞书里没有它，读到就会报错）
    with ctx.db.tx() as conn:
        for table, changes in (
            ("seeds", {"seed_id": "S99", "sha256": "other"}),
            ("candidate_tables", {"seed_id": "S99", "table_id": "tblOlder", "created_at": "2026-01-01T00:00:00+00:00"}),
        ):
            row = dict(ctx.db.q1(f"SELECT * FROM {table} WHERE seed_id = 'S01'"))
            row.update({k: v for k, v in changes.items() if k in row})
            conn.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", tuple(row.values()))
    monkeypatch.setattr(candidates, "HELP_TABLES_PER_SYNC", 1)
    monkeypatch.setattr(candidates, "_fields_current", lambda meta, table_id: True)
    _help_state(ctx, table_id, candidates.HELP_BEFORE_CUSTOM)
    fixed, calls = _sync_help(ctx, fake, table_id)
    assert fixed == 1 and calls


def test_tables_without_the_columns_are_not_read_for_the_new_help(home, fake, seed_image) -> None:
    ctx, *_ = _ready(home, fake, seed_image, marks=False)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    _help_state(ctx, table_id, candidates.HELP_BEFORE_CUSTOM)
    assert _sync_help(ctx, fake, table_id) == (0, [])
    # 更早的版本还是要看：别的列的说明可能也旧了
    _help_state(ctx, table_id, candidates.HELP_BEFORE_CUSTOM - 1)
    fixed, calls = _sync_help(ctx, fake, table_id)
    assert fixed == 1 and calls


def test_poll_catches_missed_ticks_and_keeps_command_line_marks(home, fake, seed_image, capsys) -> None:
    ctx, named, plain = _ready(home, fake, seed_image)
    # 事件没送到的勾：巡检整张读时补上
    fake.bitable_records[_record(ctx, plain)][NO_FIELD] = True
    fake.bitable_modifiers[_record(ctx, plain)] = "ou_picker"
    # 命令行标的：表里的勾一起改
    assert cli.main(["temu", "custom", "set", "yes", named, "--by", "tester"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["set"] == [named] and out["table"] == [named]
    assert fake.bitable_records[_record(ctx, named)][YES_FIELD] is True
    got = candidate_stores.poll(ctx)
    assert got["custom"] == {"S01": {"decided": {plain: False}}}
    assert (_human(ctx, named), _human(ctx, plain)) == (True, False)
    assert custom_marks.marks(ctx, [named])[named]["human_source"] == "cli"
    # 「定制提示」是程序列，不进人改格子的日志；两个勾是人填的，照样记
    logged = {r["field"] for r in ctx.db.q("SELECT DISTINCT field FROM table_cell_log")}
    assert HINT_FIELD not in logged


def test_command_line_mark_without_the_columns_is_not_reverted(home, fake, seed_image) -> None:
    ctx, named, _ = _ready(home, fake, seed_image, marks=False)
    out = custom_marks.set_marks(ctx, [named, "IMG99999"], False, by="tester")
    assert out["set"] == [named] and out["table"] == [] and out["errors"][0]["asset_id"] == "IMG99999"
    candidate_stores.poll(ctx)
    assert _human(ctx, named) is False
    assert custom_marks.set_marks(ctx, [named], False, by="tester")["same"] == [named]
    assert custom_marks.set_marks(ctx, [named], None, by="tester")["set"] == [named]
    assert _human(ctx, named) is None


def test_tick_on_the_button_row_counts_as_a_click(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, *_ = _ready(home, fake, seed_image)
    record_id = _action_id(ctx, "accept")
    out = _event(ctx, fake, record_id, by="ou_owner", **{YES_FIELD: True})
    assert out.get("started") and _runs(spawned, "accept")
    # 按钮行的勾取消掉，免得一直算点着
    assert fake.bitable_records[record_id][YES_FIELD] is False


def test_guess_again_when_the_rules_change_but_keep_people(home, fake, seed_image, monkeypatch) -> None:
    ctx, named, plain = _ready(home, fake, seed_image)
    custom_marks.decide(ctx, plain, True, by="tester", source="cli")
    _prompt(ctx, named, "no words at all")
    assert custom_marks.ensure(ctx, [named])[named]["prefill"] is True
    monkeypatch.setattr(custom_marks, "PREFILL_VERSION", custom_marks.PREFILL_VERSION + 1)
    got = custom_marks.ensure(ctx, [named, plain, "IMG99999"])
    assert got[named]["prefill"] is False and got[named]["prefill_why"] is None
    assert got[plain]["human"] is True and "IMG99999" not in got


def test_purge_drops_the_marks(home, fake, seed_image) -> None:
    ctx, named, _ = _ready(home, fake, seed_image)
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_marks") > 0
    maintenance.purge_old(ctx, seeds=["S01"], by="tester")
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_marks") == 0


def test_moving_a_table_takes_the_ticks_along() -> None:
    assert {YES_FIELD, NO_FIELD} <= set(week_migration.CANDIDATE_HUMAN)
    assert HINT_FIELD not in week_migration.CANDIDATE_HUMAN


def test_rewritten_rows_keep_the_ticks(home, fake, seed_image) -> None:
    """搬表重写的行：标过的连勾一起写，记成已经看到，巡检不当成又改了。"""
    ctx, named, _ = _ready(home, fake, seed_image)
    table_id, _ = _candidate_table(fake)
    custom_marks.decide(ctx, named, True, by="tester", source="cli")
    assert custom_marks.row_cells(ctx, table_id, named) == {HINT_FIELD: "图上要印「EMMA」", YES_FIELD: True}
    assert custom_marks.marks(ctx, [named])[named]["cell"] == "yes"
    assert custom_marks.row_cells(ctx, "tblOther", named) == {}


def test_rug_boards_leave_the_columns_out(home, fake, seed_image) -> None:
    ctx, *_ = _ready(home, fake, seed_image)
    table_id, _ = _candidate_table(fake)
    lay = rug_tables.layout(ctx, table_id)
    assert set(custom_marks.FIELDS) <= lay.known
    assert not set(custom_marks.FIELDS) & {*(lay.gallery or ()), *(lay.picked or ()), *lay.beside}


# ---------------------------------------------------------------- 模板


def test_weekly_templates_get_the_columns_and_copies_inherit(home, fake, seed_image) -> None:
    ctx, _ = _weekly(home, seed_image)
    _template_with_fit(ctx, fake)
    feishu_table.sync(ctx)
    old = candidates.table_info(ctx, "S01")["table_id"] if candidates.table_info(ctx, "S01") else None
    set_config(home, "temu.enabled", True)
    set_config(home, "temu.custom", {"marks": True})
    ctx = reopen(home)
    monday = books.week_start(books.local_day(ctx, now_iso()))
    # 这一周的那本要补，过去几周的不补
    book = books.books(ctx)[0]
    book["week_start"] = monday.isoformat()
    books.save_book(ctx, book)
    assert custom_marks.templates_pending(ctx) and books.has_work(ctx)
    errors: list = []
    with custom_marks.feishu.Client(ctx) as api:
        done = custom_marks.upgrade_templates(ctx, api, errors)
        assert errors == [] and done == ["template", book["book_id"]]
        tpl = books.template(ctx)["tables"]["candidate"]
        mine = books.book(ctx, book["book_id"])["templates"]["candidate"]
        for meta in (tpl, mine):
            assert set(custom_marks.FIELDS) <= set(_names(fake, meta["table_id"]))
            cards = fake.visible_names(meta["table_id"], "待选")
            assert cards[cards.index(label2d.FIELD) + 1] == HINT_FIELD
            # 人设的封面效果还在
            assert next(v for v in fake.bitable_views[meta["table_id"]] if v["view_name"] == "待选")["cover_fit"] == "fit"
        # 做过的不再做；从它复制的表带着这三列，没有的表复制出来也没有
        assert custom_marks.upgrade_templates(ctx, api, errors) == [] and not custom_marks.templates_pending(ctx)
    custom_marks.inherit(ctx, mine["table_id"], "tblCopy")
    custom_marks.inherit(ctx, old or "tblNone", "tblPlain")
    assert custom_marks.columns(ctx, "tblCopy") == custom_marks.FIELDS and custom_marks.columns(ctx, "tblPlain") == ()


def test_new_candidate_table_copied_from_the_week_book_has_the_columns(home, fake, seed_image) -> None:
    set_config(home, "temu.enabled", True)
    set_config(home, "temu.custom", {"marks": True})
    ctx, _ = _weekly(home, seed_image)
    store.sync(ctx)
    set_config(home, "table.enabled", True)
    ctx = reopen(home)
    feishu_table.sync(ctx)
    candidates.sync(ctx)
    table_id = candidates.table_info(ctx, "S01")["table_id"]
    assert set(custom_marks.FIELDS) <= set(_names(fake, table_id))
    assert custom_marks.columns(ctx, table_id) == custom_marks.FIELDS


def test_failed_template_is_retried_then_given_up(home, fake, seed_image, monkeypatch) -> None:
    ctx, _ = _weekly(home, seed_image)
    _template_with_fit(ctx, fake)
    set_config(home, "temu.enabled", True)
    set_config(home, "temu.custom", {"marks": True})
    ctx = reopen(home)

    def broken(*args, **kwargs):
        raise custom_marks.feishu.FeishuError("改不了视图")

    monkeypatch.setattr("podflow.views.apply_layout", broken)
    with custom_marks.feishu.Client(ctx) as api:
        for _ in range(feishu_table.MAX_ATTEMPTS):
            errors: list = []
            assert custom_marks.upgrade_templates(ctx, api, errors) == [] and "定制列没加上" in errors[0]["error"]
            # 没摆成就不算有：从它复制的表不会记成带着这三列
            assert not custom_marks.has_columns(ctx, books.template(ctx)["tables"]["candidate"]["table_id"])
        assert not custom_marks.templates_pending(ctx)


def test_single_base_template_catches_up(home, fake, seed_image) -> None:
    """不用每周选款表时的「候选表模板（勿删）」：打开开关以后先补列再复制，新表带着这三列。"""
    set_config(home, "table.views", True)
    ctx, *_ = _ready(home, fake, seed_image, marks=False)
    set_config(home, "table.template", True)
    ctx = reopen(home)
    candidates.sync(ctx)
    meta = table_template.current(ctx)
    assert meta and not custom_marks.has_columns(ctx, meta["table_id"])
    set_config(home, "temu.custom", {"marks": True})
    ctx = reopen(home)
    assert table_template.behind(ctx, meta) == ["custom"]
    candidates.sync(ctx)
    assert custom_marks.has_columns(ctx, meta["table_id"]) and table_template.behind(ctx, table_template.current(ctx)) == []
    cards = fake.visible_names(meta["table_id"], "待选")
    assert cards[cards.index(label2d.FIELD) + 1] == HINT_FIELD


# ---------------------------------------------------------------- 回测


def test_compare_applies_the_frozen_criteria() -> None:
    def pairs(hit: int, missed: int, extra: int, day: str = "2026-12-10"):
        rows = [(f"H{i}", day, True, True) for i in range(hit)]
        rows += [(f"M{i}", day, True, None if i % 2 else False) for i in range(missed)]
        return rows + [(f"E{i}", day, False, True) for i in range(extra)] + [("P", "2026-12-11", False, False)]

    ok = custom_marks.compare(pairs(18, 2, 3), max_per_day=5, min_recall=0.9)
    assert ok["passed"] and ok["recall"] == 0.9 and ok["disagree_per_day"] == {"2026-12-10": 5, "2026-12-11": 0}
    assert ok["disagree_mean"] == 2.5 and ok["precision"] == 18 / 21
    # 有一天超过就不过，日均再低也一样；找出率不够也不过
    assert not custom_marks.compare(pairs(18, 2, 4), max_per_day=5, min_recall=0.9)["passed"]
    assert not custom_marks.compare(pairs(17, 2, 0), max_per_day=5, min_recall=0.9)["passed"]
    assert not custom_marks.compare([], max_per_day=5, min_recall=0.9)["passed"]


def test_backtest_reads_titles_and_writes_nothing(home, fake, seed_image, capsys) -> None:
    ctx, named, plain = _ready(home, fake, seed_image)
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM custom_marks")
        for asset_id, said, at in (
            (named, True, "2026-12-09T16:30:00+00:00"),
            (plain, True, "2026-12-10T15:59:00+00:00"),
        ):
            conn.execute(
                "INSERT INTO listing_titles(asset_id, title, source, meta_json, created_at, updated_at) VALUES(?, 't', 'auto', ?, ?, ?)",
                (asset_id, dumps({"is_custom": said}), at, at),
            )
    out = custom_marks.backtest(ctx.db.q, since="2026-12-09T16:00:00Z", tz=ZoneInfo("Asia/Shanghai"))
    assert (out["rows"], out["hit"], out["missed"], out["recall"], out["passed"]) == (2, 1, [plain], 0.5, False)
    # 按北京时间分天：两款都是 12-10
    assert out["disagree_per_day"] == {"2026-12-10": 1}
    assert ctx.db.scalar("SELECT COUNT(*) FROM custom_marks") == 0
    assert cli.main(["temu", "custom", "backtest", "--since", "2026-12-10", "--until", "2026-12-11"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["rows"] == 2 and shown["missed"] == 1 and shown["since"].startswith("2026-12-09T16:00:00")
    assert custom_marks.backtest(ctx.db.q, since="2026-12-10T16:00:00Z", tz=dt.UTC)["rows"] == 0


def test_cli_status_and_show(home, fake, seed_image, capsys) -> None:
    ctx, named, _ = _ready(home, fake, seed_image)
    assert cli.main(["temu", "custom", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    # 提示词按出图任务存：同一个方向的几张一起猜成定制
    job_id = ctx.db.scalar("SELECT job_id FROM assets WHERE asset_id = ?", (named,))
    same = ctx.db.scalar("SELECT COUNT(*) FROM assets WHERE job_id = ?", (job_id,))
    assert (status["marks"], status["auto"], status["tables"], status["guessed_custom"]) == (True, False, 1, same)
    assert cli.main(["temu", "custom", "show", named]) == 0
    assert json.loads(capsys.readouterr().out)["assets"][named]["prefill_why"] == "图上要印「EMMA」"
