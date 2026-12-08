"""每日仪表盘（dashboard.enabled）：每周选款表里每天的文件夹放一个「11-03 仪表盘」统计图，那本周表格「仪表盘数据」文件夹里
是它读的「看板数据」「看板构成」。

- 口径：当天发生的数按本地日界线（Asia/Shanghai）算，UTC 还在前一天、本地已经过了零点的算这一天；快照列是刷新时的值。
  选中、套图生成完成 / 失败、自动化上架按选中那天算、算给勾的人（之后几天上的架记回选中那天，定稿后只要那天选的款又有
  动作就回头重算、不限天数），扔图 / 裂变 / 待选算给上传人，没选按点「选款完成」那天；维度「上传人」改叫「人员」。
  2026-11-07 曾全部归上传日（列名「（按上传日）」，版本 4），11-09 回到按选中日（版本 5），旧表原地升级。
- 仪表盘：组件（最前面每家店的选中，裂变出图 / 套图生成 / 上架分段）按 12 列栅格摆、筛选写死那一天（["ExactDate", 本地零点毫秒]），建好挪进那天的文件夹；没开权限时数照写、
  记下原因，建到一半断了下一次接着建、不重复。假飞书的建组件接口照官方 data_config 规则校验（conftest._block_problem）。
- 跨周：一天的数也写进趋势窗口（前 13 天）盖到它的后几周；新的一周第一次用时把窗口里记过的日子回填进去。
- 写：只写变了的行（整体一行每次都写），全是 0 的上传人行删掉，人删掉的行重建；第二天早上 9 点把前一天定稿。
- 迁移：18:02 那一版单独的「POD 每日仪表盘」那本搬进每天的文件夹，删掉那本（删不了记下来要人删），可以重跑。
"""

from __future__ import annotations

import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest

from conftest import BOT_OPEN_ID, reopen, set_config
from podflow import (
    books,
    cli,
    dashboard,
    digest,
    doctor,
    feishu,
    feishu_table,
    lease,
    uploaders,
)
from podflow.util import dumps
from test_scenes import spawned  # noqa: F401 - 夹具，下面 usefixtures 用
from test_weekly_books import _folders, _records, _tables, _template_with_fit, _weekly

pytestmark = pytest.mark.usefixtures("spawned")

ZHANG = "ou_zhang0001"
LI = "ou_li00000002"
DAY = "2026-11-03"
# 11-03 10:00（本地）
IN_DAY = "2026-11-03T02:00:00+00:00"
# 11-03 01:30（本地）：UTC 还是 11-02，写法带 Z 和毫秒（mooya 镜像回来的时间戳就是这样）
LATE_UTC = "2026-11-02T17:30:00.123456Z"
# 11-02 23:00（本地）
PREV = "2026-11-02T15:00:00+00:00"
# 11-04 00:30（本地）
NEXT = "2026-11-03T16:30:00+00:00"
# 11-03 09:00 / 12:00 / 13:00（本地）
MORNING = "2026-11-03T01:00:00+00:00"
MIDDAY = "2026-11-03T04:00:00+00:00"
AFTERNOON = "2026-11-03T05:00:00+00:00"
NOON = dt.datetime(2026, 11, 3, 4, 0, tzinfo=dt.UTC)
# 11-04 09:00（本地）：11-03 定稿
NINE = dt.datetime(2026, 11, 4, 1, 0, tzinfo=dt.UTC)
STORES = [
    {
        "key": "s1",
        "label": "1店",
        "name": "毛毯pod",
        "prefix": "FLRP",
        "shop_id": "1",
        "template_detail_id": "8001",
    },
    {
        "key": "s3",
        "label": "3店",
        "name": "CozWeave H",
        "prefix": "FLow",
        "shop_id": "3",
        "template_detail_id": "8003",
    },
]


def _home(home, seed_image, **settings):
    ctx, picked = _weekly(home, seed_image, **settings)
    set_config(home, "temu.stores", STORES)
    set_config(home, "temu.listed.crafted.clients", ["ai_temu"])
    set_config(home, "dashboard.enabled", True)
    return reopen(home), picked


def _assets(ctx) -> list[str]:
    return [r["asset_id"] for r in ctx.db.q("SELECT asset_id FROM assets ORDER BY asset_id")]


def _seed(ctx, seed_id: str, created_at: str) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO seeds(seed_id, sha256, original_path, status, created_at, updated_at) VALUES(?, ?, ?, 'new', ?, ?)",
            (
                seed_id,
                seed_id * 16,
                f"seeds/{seed_id}/original.png",
                created_at,
                created_at,
            ),
        )


def _listing(ctx, asset_id, store_key, seed_id, state, *, chosen=None, listed=None, by=None) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO store_listings(asset_id, store_key, seed_id, state, chosen_by, chosen_at, listed_at, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (asset_id, store_key, seed_id, state, by, chosen, listed, IN_DAY, IN_DAY),
        )


def _scene(ctx, set_id, asset_id, seed_id, status, finished=None) -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO scene_sets(set_id, asset_id, seed_id, status, preset, finished_at, created_at, updated_at) VALUES(?, ?, ?, ?, 'pod_blanket', ?, ?, ?)",
            (set_id, asset_id, seed_id, status, finished, IN_DAY, IN_DAY),
        )


def _crafted(ctx, code, store_key, listed, client="ai_temu") -> None:
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO listed_rows(code, client, store_key, listed_at, snapshot_json, ledger_json, created_at, updated_at) VALUES(?, ?, ?, ?, '{}', '{}', ?, ?)",
            (code, client, store_key, listed, IN_DAY, IN_DAY),
        )


def _arrange(ctx) -> dict:
    """S01（张三传的，出了一批图、选中一张）的各种事件拨到 11-03 前后；再加两个没有上传人的任务和上架、套图、精作款。
    勾店铺的人：张三勾 S02 那款和前一天 / 10-29 的几款，李四勾 S01 当天的几款（勾的人和上传人不是同一个）；每一款都是
    先选中、后上架。"""
    uploaders._save(ctx, "S01", source=uploaders.SOURCE_UPLOAD, open_id=ZHANG)
    # 一轮只出了一个方向：照它再登记三个（只给看板数方向）
    with ctx.db.tx() as conn:
        for n in (2, 3, 4):
            conn.execute(
                "INSERT INTO variants(variant_id, family_id, family_version, batch_id, plan_hash, parent_variant_id,"
                " generation_depth, axis, plan_json, created_at) SELECT ?, family_id, family_version, batch_id, ?,"
                " parent_variant_id, generation_depth, axis, plan_json, created_at FROM variants WHERE variant_id = 'V0001'",
                (f"V{n:04d}", f"hash-{n}"),
            )
    variants = [r["variant_id"] for r in ctx.db.q("SELECT variant_id FROM variants ORDER BY variant_id")]
    assets = _assets(ctx)
    jobs = [r["job_id"] for r in ctx.db.q("SELECT job_id FROM jobs ORDER BY job_id")]
    assert len(variants) >= 4 and len(assets) >= 6 and jobs
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seeds SET created_at = ?", (LATE_UTC,))
        conn.execute("UPDATE variants SET created_at = ?", (IN_DAY,))
        conn.execute(
            "UPDATE variants SET created_at = ? WHERE variant_id = ?",
            (PREV, variants[-1]),
        )
        kinds = [
            {"kind": "small"},
            {"kind": "combo"},
            {"kind": "big", "derived_from": "B001"},
        ]
        for variant_id, plan in zip(variants, kinds, strict=False):
            conn.execute(
                "UPDATE variants SET plan_json = ? WHERE variant_id = ?",
                (dumps(plan), variant_id),
            )
        conn.execute("UPDATE assets SET created_at = ?", (IN_DAY,))
        conn.execute("UPDATE assets SET created_at = ? WHERE asset_id = ?", (NEXT, assets[0]))
        conn.execute(
            "UPDATE reviews SET decided_at = ? WHERE subject_type = 'asset_selection' AND status = 'decided'",
            (LATE_UTC,),
        )
        # 一个方向还在出：还差 1 张
        conn.execute("UPDATE jobs SET status = 'ready' WHERE job_id = ?", (jobs[0],))
        conn.execute(
            "UPDATE job_slots SET status = 'pending' WHERE job_id = ? AND slot_id = (SELECT MIN(slot_id) FROM job_slots WHERE job_id = ?)",
            (jobs[0], jobs[0]),
        )
    _seed(ctx, "S02", IN_DAY)
    _seed(ctx, "S03", PREV)
    a = assets
    zhang, li = f"feishu:{ZHANG}", f"feishu:{LI}"
    # 当天选、第二天凌晨才上架：记回当天
    _listing(ctx, a[0], "s3", "S01", "listed", chosen=IN_DAY, listed=NEXT, by=li)
    _listing(ctx, a[1], "s3", "S02", "in_box", chosen=IN_DAY, by=zhang)
    _listing(ctx, a[1], "s1", "S02", "chosen", chosen=PREV, by=zhang)
    _listing(ctx, a[2], "s1", "S01", "cancelled", chosen=IN_DAY, by=li)
    # 周一（11-02）23:00 选、当天上午上架：记回 11-02（当天只进本周）；上周 10-29 选、周一才上架的只进累计（本周按选中日）
    _listing(ctx, a[3], "s1", "S01", "listed", chosen=PREV, listed=MORNING, by=zhang)
    _listing(
        ctx,
        a[4],
        "s3",
        "S01",
        "listed",
        chosen="2026-10-29T03:00:00+00:00",
        listed="2026-11-02T03:00:00+00:00",
        by=zhang,
    )
    _listing(ctx, a[5], "s3", "S01", "listed", chosen=IN_DAY, listed=AFTERNOON, by=li)
    # 套图：a[0] 第二天凌晨才出完（记回当天）；a[1] 11-02 就选中了，没出成记在 11-02；a[5] 当天出完
    _scene(ctx, "SS0001", a[0], "S01", "done", NEXT)
    _scene(ctx, "SS0002", a[1], "S02", "failed", LATE_UTC)
    _scene(ctx, "SS0003", a[2], "S01", "running")
    _scene(ctx, "SS0004", a[3], "S01", "waiting_human")
    _scene(ctx, "SS0005", a[4], "S01", "submitted")
    _scene(ctx, "SS0006", a[5], "S01", "done", MIDDAY)
    _crafted(ctx, "FLR0001", "s1", IN_DAY)
    _crafted(ctx, "FLR0002", "s1", LATE_UTC)
    _crafted(ctx, "FLR0003", "s1", PREV)
    _crafted(ctx, "FLow0001", "s3", IN_DAY, client="deerflow")
    return {"variants": variants, "assets": assets}


def _by(rows: list[dict]) -> dict[tuple[str, str], dict]:
    return {(r["dim"], r["key"]): r for r in rows}


# ---------------------------------------------------------------- 统计口径


def test_metrics_count_by_local_day_store_and_person(home, fake, seed_image) -> None:
    ctx, _ = _home(home, seed_image)
    made = _arrange(ctx)
    a = made["assets"]
    n_variants = len(made["variants"])
    n_assets = len(a)
    # 当天聊天卡片里又选中一张（没勾店铺）：不算选中；李四点「选款完成」时没选中一张：没选算给李四
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE reviews SET status = 'decided', decision = 'approved', decided_at = ? WHERE review_id = (SELECT MIN(review_id) FROM reviews WHERE subject_type = 'asset_selection' AND status = 'open')",
            (IN_DAY,),
        )
        conn.execute(
            "UPDATE reviews SET status = 'decided', decision = 'rejected', decided_by = ?, decided_at = ? WHERE review_id = (SELECT MIN(review_id) FROM reviews WHERE subject_type = 'asset_selection' AND status = 'open')",
            (f"feishu:{LI}", IN_DAY),
        )
        # 李四前一天（11-02 本地 18:00）点的「选款完成」：没选算在 11-02，不算当天
        earlier = conn.execute(
            "UPDATE reviews SET status = 'decided', decision = 'rejected', decided_by = ?, decided_at = ? WHERE review_id = (SELECT MIN(review_id) FROM reviews WHERE subject_type = 'asset_selection' AND status = 'open')",
            (f"feishu:{LI}", "2026-11-02T10:00:00+00:00"),
        )
        assert earlier.rowcount == 1
    pending = ctx.db.scalar("SELECT COUNT(*) FROM reviews WHERE subject_type = 'asset_selection' AND status = 'open'")
    approved = ctx.db.scalar("SELECT COUNT(*) FROM reviews WHERE subject_type = 'asset_selection' AND decision = 'approved'")
    # 第一款李四当天又勾了 1店：店铺各算一次，整体还是一款；11-02 就选中了的那款当天又勾 3店：只算 3店的
    _listing(ctx, a[0], "s1", "S01", "chosen", chosen=IN_DAY, by=f"feishu:{LI}")
    _listing(ctx, a[3], "s3", "S01", "chosen", chosen=IN_DAY, by=f"feishu:{LI}")
    with ctx.db.tx() as conn:
        # 程序代勾的（不是飞书里点的）：算未认出的人
        conn.execute(
            "UPDATE store_listings SET chosen_by = 'cursor-agent:首款' WHERE asset_id = ?",
            (a[5],),
        )
        # 还在 5 分钟犹豫期里的勾（store_tick_pending）不算选中
        conn.execute(
            "INSERT INTO store_tick_pending(table_id, record_id, asset_id, keys_json, first_seen_at, due_at) VALUES('tblX', 'recX', ?, '[\"s3\"]', ?, ?)",
            (a[5], IN_DAY, IN_DAY),
        )
    out = dashboard.metrics(ctx, DAY)
    rows = _by(out["rows"])
    overall = rows[(dashboard.DIM_OVERALL, dashboard.KEY_ALL)]["values"]
    assert overall["seeds"] == 2  # S01（本地 01:30）+ S02；S03 是 11-02 23:00
    assert overall["directions"] == n_variants - 1
    assert (overall["small"], overall["big"], overall["derived"]) == (1, 1, 1)
    assert overall["images"] == n_assets - 1  # 第一张拨到了 11-04
    # 选中按勾：当天定下来的是第一款和第六款（第二款、第四款 11-02 就勾了，当天再勾别的店不算又选中；取消的、犹豫期里的
    # 不算），聊天卡片 / 验收里选中的（reviews approved）不算
    assert overall["picked"] == 2 and approved > 1 and overall["rejected"] == 1
    assert "approved" not in overall and "chosen" not in overall
    # 自动化上架按选中日：第一款 11-04 凌晨才上架也记回当天；第四款当天上午上架、11-02 选的，不算当天
    assert overall["listed"] == 2 and overall["crafted"] == 2
    # 套图按选中日：第一款 11-04 凌晨出完记回当天；第二款没出成记在 11-02（它那天选中的）
    assert (overall["scenes_done"], overall["scenes_failed"]) == (2, 0)
    assert (overall["scenes_active"], overall["scenes_parked"]) == (2, 1)
    assert (overall["jobs_running"], overall["images_left"]) == (1, 1)
    assert overall["pending"] == pending
    assert (overall["queue"], overall["miaoshou"]) == (3, 1)
    # 本周 / 累计按选中日：本周是当天选的 2 + 周一选的 1，累计再加 10-29 那款；精作款按上架日，本周 3（含 11-02 23:00 那条）
    assert (overall["week_listed"], overall["week_crafted"]) == (3, 3)
    assert (overall["total_listed"], overall["total_crafted"]) == (4, 3)
    # 店铺：店铺行的选中是勾了这家店的款；deerflow 客户端的「已上架的款」不算精作款
    s1 = rows[(dashboard.DIM_STORE, "s1")]
    s3 = rows[(dashboard.DIM_STORE, "s3")]
    assert s1["name"] == "1店 毛毯pod" and s1["order"] < s3["order"]
    assert s1["values"] == {
        "picked": 1,
        "listed": 0,
        "crafted": 2,
        "queue": 2,
        "miaoshou": 0,
        "alerts": 0,
        "week_listed": 1,
        "week_crafted": 3,
        "total_listed": 1,
        "total_crafted": 3,
    }
    assert (
        s3["values"]["picked"],
        s3["values"]["listed"],
        s3["values"]["miaoshou"],
    ) == (4, 2, 1)
    assert (s3["values"]["week_listed"], s3["values"]["total_listed"]) == (2, 3)
    assert (s3["values"]["week_crafted"], s3["values"]["total_crafted"]) == (0, 0)
    # 人员：扔图 / 裂变 / 待选算给上传人（张三传了 S01，S02 没有上传人），选中 / 没选 / 套图 / 上架算给勾的人
    # （李四勾了张三的图，程序代勾的算未认出）；名字还没取到时写 open_id 末四位
    zhang = rows[(dashboard.DIM_PERSON, ZHANG)]
    li = rows[(dashboard.DIM_PERSON, LI)]
    nobody = rows[(dashboard.DIM_PERSON, dashboard.KEY_NONE)]
    assert zhang["name"] == "飞书用户 …0001" and li["name"] == "飞书用户 …0002"
    assert uploaders.CONTACT_SCOPE in zhang["note"] and uploaders.NAMES_SETTING in zhang["note"]
    assert (zhang["values"]["seeds"], li["values"]["seeds"], nobody["values"]["seeds"]) == (1, 0, 1)
    assert zhang["values"]["images"] == n_assets - 1 and li["values"]["images"] == 0
    assert zhang["values"]["pending"] == pending and li["values"]["pending"] == 0
    assert (zhang["values"]["picked"], li["values"]["picked"], nobody["values"]["picked"]) == (0, 1, 1)
    assert (zhang["values"]["listed"], li["values"]["listed"], nobody["values"]["listed"]) == (0, 1, 1)
    assert (li["values"]["scenes_done"], nobody["values"]["scenes_done"]) == (1, 1)
    assert (zhang["values"]["rejected"], li["values"]["rejected"]) == (0, 1)
    # 快照也算给勾的人：张三勾的 S02 那款在排队 / 妙手里、10-29 和 11-02 那两款的套图在出 / 等人工；李四当天又勾的两家店在
    # 排队；取消了的那款套图还在出，算给当时勾它的李四
    assert (zhang["values"]["queue"], zhang["values"]["miaoshou"]) == (1, 1)
    assert (zhang["values"]["scenes_active"], zhang["values"]["scenes_parked"]) == (1, 1)
    assert (li["values"]["queue"], li["values"]["scenes_active"]) == (2, 1)
    assert (nobody["values"]["queue"], nobody["values"]["miaoshou"]) == (0, 0)
    assert "crafted" not in zhang["values"] and "week_listed" not in zhang["values"]
    assert nobody["name"] == dashboard.NONE_NAME and zhang["order"] < li["order"] < nobody["order"]
    # 前一天：S03 和 11-02 那几条在那天；第二款、第四款 11-02 勾了 1店，算那天的选中；第四款第二天上午上架、第二款套图第二天
    # 凌晨没出成，都记回 11-02、算给勾的张三
    prev = _by(dashboard.metrics(ctx, "2026-11-02", snapshot=False)["rows"])
    before = prev[(dashboard.DIM_OVERALL, dashboard.KEY_ALL)]["values"]
    assert before["seeds"] == 1 and before["directions"] == 1 and before["crafted"] == 1
    assert before["picked"] == 2 and prev[(dashboard.DIM_STORE, "s1")]["values"]["picked"] == 2
    assert (before["listed"], before["scenes_failed"]) == (1, 1)
    assert prev[(dashboard.DIM_PERSON, ZHANG)]["values"]["listed"] == 1
    assert prev[(dashboard.DIM_PERSON, ZHANG)]["values"]["scenes_failed"] == 1
    assert before["pending"] is None and before["queue"] is None
    assert (before["week_listed"], before["total_listed"]) == (1, 2)
    assert (before["week_crafted"], before["total_crafted"]) == (1, 1)
    # podflow.yaml 手填的姓名优先（不用等通讯录）
    set_config(home, uploaders.NAMES_SETTING, {ZHANG: "张三"})
    named = _by(dashboard.metrics(reopen(home), DAY)["rows"])[(dashboard.DIM_PERSON, ZHANG)]
    assert (named["name"], named["note"]) == ("张三", "")


def test_scene_sets_count_back_to_pick_day(home, fake, seed_image) -> None:
    """套图完成 / 失败记回选中那天：有一套出完就算完成（之前没出成的那套不算失败）；最后一套没出成、也没在重出的才算失败；
    没有选中记录的老套图按出完那天、算给上传人。"""
    ctx, _ = _home(home, seed_image)
    a = _arrange(ctx)["assets"]

    def counts(day: str) -> tuple[int, int]:
        overall = dashboard.metrics(ctx, day, snapshot=False)["rows"][0]["values"]
        return overall["scenes_done"], overall["scenes_failed"]

    # 第二款 11-02 选的，套图 11-03 凌晨没出成：算 11-02 的失败
    assert counts("2026-11-02") == (0, 1) and counts(DAY) == (2, 0)
    # 在重出：不算失败
    _scene(ctx, "SS0007", a[1], "S02", "running")
    assert counts("2026-11-02") == (0, 0)
    # 重出完了（11-04 凌晨）：算 11-02 的完成，之前没出成的那套不再算
    with ctx.db.tx() as conn:
        conn.execute("UPDATE scene_sets SET status = 'done', finished_at = ? WHERE set_id = 'SS0007'", (NEXT,))
    assert counts("2026-11-02") == (1, 0)
    prev = _by(dashboard.metrics(ctx, "2026-11-02", snapshot=False)["rows"])
    assert prev[(dashboard.DIM_PERSON, ZHANG)]["values"]["scenes_done"] == 1
    # 没有选中记录的套图（10-30 前的流程）：按出完那天、算给上传人（S01 是张三传的）
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM store_listings WHERE asset_id = ?", (a[4],))
        conn.execute("UPDATE scene_sets SET status = 'done', finished_at = ? WHERE set_id = 'SS0005'", (IN_DAY,))
    rows = _by(dashboard.metrics(ctx, DAY, snapshot=False)["rows"])
    assert rows[(dashboard.DIM_OVERALL, dashboard.KEY_ALL)]["values"]["scenes_done"] == 3
    assert rows[(dashboard.DIM_PERSON, ZHANG)]["values"]["scenes_done"] == 1
    assert rows[(dashboard.DIM_PERSON, LI)]["values"]["scenes_done"] == 2


def test_app_bot_is_never_counted_as_a_person(home, fake, seed_image) -> None:
    """应用机器人自己（也是 ou_ 开头）名下的选中、没选不算哪个人，算进「未认出的人」（2026-11-10：11-04～11-06 的
    「飞书用户 …dcdc」就是它）。"""
    ctx, _ = _home(home, seed_image)
    bot = f"feishu:{BOT_OPEN_ID}"
    app_id = str(ctx.secrets.get("FEISHU_APP_ID") or "")
    reviewed = ctx.db.scalar("SELECT subject_id FROM reviews WHERE subject_type = 'asset_selection' ORDER BY subject_id LIMIT 1")
    others = [a for a in _assets(ctx) if a != reviewed]
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, feishu.BOT_META_KEY, dumps({"app_id": app_id, "open_id": BOT_OPEN_ID}))
        conn.execute(
            "UPDATE reviews SET status = 'decided', decision = 'rejected', decided_by = ?, decided_at = ?"
            " WHERE subject_type = 'asset_selection' AND subject_id = ?",
            (bot, IN_DAY, reviewed),
        )
    _listing(ctx, others[0], "s3", "S01", "queued", chosen=IN_DAY, by=bot)
    _listing(ctx, others[1], "s3", "S01", "queued", chosen=IN_DAY, by=f"feishu:{LI}")
    rows = _by(dashboard.metrics(ctx, DAY, snapshot=False)["rows"])
    assert (dashboard.DIM_PERSON, BOT_OPEN_ID) not in rows
    nobody = rows[(dashboard.DIM_PERSON, dashboard.KEY_NONE)]["values"]
    assert (nobody["picked"], nobody["rejected"]) == (1, 1)
    assert rows[(dashboard.DIM_PERSON, LI)]["values"]["picked"] == 1
    assert rows[(dashboard.DIM_OVERALL, dashboard.KEY_ALL)]["values"]["picked"] == 2


def test_pick_written_after_the_last_refresh_is_followed_up(home, fake, seed_image) -> None:
    """选中时刻是人勾的那一刻、犹豫期满才写进来（2026-11-10）：勾在那天上次刷新之前、写进来在之后的，也要回头重算。"""
    ctx, _ = _home(home, seed_image)
    a = _assets(ctx)
    dashboard._save_day(ctx, DAY, refreshed_at="2026-11-03T15:59:00+00:00")
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO store_listings(asset_id, store_key, seed_id, state, chosen_by, chosen_at, created_at, updated_at)"
            " VALUES(?, 's3', 'S01', 'chosen', ?, ?, ?, ?)",
            (a[0], f"feishu:{LI}", "2026-11-03T15:58:00+00:00", "2026-11-03T16:03:00+00:00", "2026-11-03T16:03:00+00:00"),
        )
    assert dashboard._due_follow(ctx, NINE) == [DAY]


def test_pick_day_keeps_counting_after_final(home, fake, seed_image) -> None:
    """当天选的款第二天才出完套图、上了架：数记回选中那天。那天第二天 9 点定稿后，那天选的款又有动作（出完套图、上架、
    取消勾）就照刷新间隔回头重算，不限天数：快照不动、定稿时间和说明不变、那天的数没变就不碰飞书；补一次刷新之后就不再动。"""
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    a = _arrange(ctx)["assets"]
    # 第一款还在妙手里、套图还在出
    with ctx.db.tx() as conn:
        conn.execute("UPDATE store_listings SET state = 'in_box', listed_at = NULL WHERE asset_id = ?", (a[0],))
        conn.execute("UPDATE scene_sets SET status = 'running', finished_at = NULL WHERE set_id = 'SS0001'")
    _run(ctx)
    data_id = _table(ctx, "data")
    day_ms = _midnight(DAY)
    rows = _rows_on(fake, data_id, day_ms)
    assert (rows["整体"]["自动化上架（按选中日）"], rows["整体"]["套图生成完成（按选中日）"]) == (1, 1)
    # 11-04 09:00 定稿：快照停在这一刻
    assert [d["day"] for d in _run(ctx, NINE)["days"]] == [DAY, "2026-11-04"]
    finalized = dashboard.day_row(ctx, DAY)["finalized_at"]
    pending = _rows_on(fake, data_id, day_ms)["整体"]["待选"]
    assert not dashboard.has_work(ctx, NINE + dt.timedelta(minutes=4))
    # 11-04 10:00 第一款套图出完、上了架；又多了一张待选（只算 11-04 的快照）
    with ctx.db.tx() as conn:
        conn.execute("UPDATE scene_sets SET status = 'done', finished_at = ? WHERE set_id = 'SS0001'", ("2026-11-04T02:00:00+00:00",))
        conn.execute(
            "UPDATE store_listings SET state = 'listed', listed_at = ? WHERE asset_id = ? AND store_key = 's3'",
            ("2026-11-04T02:00:00+00:00", a[0]),
        )
        conn.execute("UPDATE reviews SET status = 'open', decision = NULL WHERE subject_type = 'asset_selection' AND status = 'decided'")
    later = NINE + dt.timedelta(minutes=5)
    assert dashboard._due_follow(ctx, later) == [DAY] and dashboard.has_work(ctx, later)
    out = _run(ctx, later)
    assert [d["day"] for d in out["days"]] == [DAY, "2026-11-04"]
    assert out["days"][0]["final"] is True and "error" not in out["days"][0]
    rows = _rows_on(fake, data_id, day_ms)
    assert (rows["整体"]["自动化上架（按选中日）"], rows["整体"]["套图生成完成（按选中日）"]) == (2, 2)
    assert rows["3店 CozWeave H"]["自动化上架（按选中日）"] == 2
    assert rows["飞书用户 …0002"]["自动化上架（按选中日）"] == 2
    assert rows["整体"]["待选"] == pending and rows["整体"][dashboard.F_FINAL] is True
    assert "已定稿：快照列是 11-04 09:00 的" in rows["整体"][dashboard.F_NOTE]
    assert dashboard.day_row(ctx, DAY)["finalized_at"] == finalized
    # 11-04 那天：第一款不是它那天选的，上架和套图都不算它的；待选是它的快照
    today = _rows_on(fake, data_id, _midnight("2026-11-04"))["整体"]
    assert (today["自动化上架（按选中日）"], today["套图生成完成（按选中日）"]) == (0, 0) and today["待选"] == pending + 1
    # 再过 5 分钟、11-03 的数没变：一行都不写（整体那一行也不重写）
    out = _run(ctx, later + dt.timedelta(minutes=5))
    back = out["days"][0]
    assert back["day"] == DAY and (back["created"], back["updated"], back["deleted"]) == (0, 0, 0)
    assert back["mix"] == {"created": 0, "updated": 0, "deleted": 0}
    # 今天刚刷过、只有 11-03 到了刷新间隔：也要拉起同步
    last = later + dt.timedelta(minutes=5)
    assert not dashboard.has_work(ctx, last + dt.timedelta(minutes=1))
    dashboard._save_day(ctx, DAY, refreshed_at=(last - dt.timedelta(minutes=10)).isoformat())
    assert dashboard.has_work(ctx, last + dt.timedelta(minutes=1))
    # 定稿那天只有快照里有数、改名前记下的「未登记上传人」行（S02 补上了上传人，现算已经没有这一行）：回头重算时照旧
    # 留着，换成现在的叫法
    uploaders._save(ctx, "S02", source=uploaders.SOURCE_BACKFILL, open_id=ZHANG)
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO dashboard_rows(day, dim, key, name, values_json, updated_at) VALUES(?, ?, ?, '未登记上传人', ?, ?)"
            " ON CONFLICT(day, dim, key) DO UPDATE SET name = excluded.name, values_json = excluded.values_json",
            (DAY, dashboard.DIM_PERSON, dashboard.KEY_NONE, dumps({"queue": 3}), IN_DAY),
        )
    fresh = dashboard.metrics(ctx, DAY, snapshot=False)["rows"]
    assert dashboard.KEY_NONE not in {r["key"] for r in fresh}
    (nobody,) = [r for r in dashboard._with_previous(ctx, DAY, fresh) if r["key"] == dashboard.KEY_NONE]
    assert (nobody["name"], nobody["values"]["queue"]) == (dashboard.NONE_NAME, 3)
    # 动作时刻是 11-04 10:00，上面的刷新还在 09:1x，所以两周后仍要回头；补一次刷新之后就不再动
    caught_up = dt.datetime(2026, 11, 4, 2, 30, tzinfo=dt.UTC)
    assert dashboard._due_follow(ctx, caught_up) == [DAY]
    _run(ctx, caught_up)
    weeks_later = dt.datetime(2026, 11, 18, 4, 0, tzinfo=dt.UTC)
    assert dashboard._due_follow(ctx, weeks_later) == []
    # 11-05 第六款的勾取消了（李四 11-03 勾的、已经上架）：11-03 的选中和自动化上架各少一款，过了两周也回头
    picked = dashboard.metrics(ctx, DAY, snapshot=False)["rows"][0]["values"]
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET state = 'cancelled', updated_at = ? WHERE asset_id = ?",
            ("2026-11-05T02:00:00+00:00", a[5]),
        )
    assert dashboard._due_follow(ctx, weeks_later) == [DAY]
    after = dashboard.metrics(ctx, DAY, snapshot=False)["rows"][0]["values"]
    assert (after["picked"], after["listed"]) == (picked["picked"] - 1, picked["listed"] - 1)
    # 第二款 11-02 勾 1店、11-03 勾 3店：1店那家取消了，这一款的选中挪到 11-03；两天都要回头
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET state = 'cancelled', updated_at = ? WHERE asset_id = ? AND store_key = 's1'",
            ("2026-11-05T03:00:00+00:00", a[1]),
        )
    cancelled_at = dt.datetime(2026, 11, 5, 3, 0, tzinfo=dt.UTC)
    activity = dashboard._activity_by_day(ctx)
    assert (activity["2026-11-02"], activity[DAY]) == (cancelled_at, cancelled_at)
    assert dashboard.metrics(ctx, DAY, snapshot=False)["rows"][0]["values"]["picked"] == after["picked"] + 1


# ---------------------------------------------------------------- 表


def _run(ctx, now=NOON):
    return dashboard.run(ctx, now=now)


def _week(ctx, bid: str = "2026-W45") -> tuple[dict, dict]:
    """(周表格信息, 这本里的两张表信息)。"""
    return books.book(ctx, bid), dashboard.week_tables(ctx)[bid]


def _table(ctx, kind: str, bid: str = "2026-W45") -> str:
    return _week(ctx, bid)[1]["tables"][kind]["table_id"]


def _rows_in(fake, table_id) -> dict[str, dict]:
    return {fake.bitable_records[r][dashboard.F_NAME]: dict(fake.bitable_records[r]) for r in _records(fake, table_id)}


def _rows_on(fake, table_id, day_ms: int) -> dict[str, dict]:
    return {fake.bitable_records[r][dashboard.F_NAME]: dict(fake.bitable_records[r]) for r in _records(fake, table_id) if fake.bitable_records[r][dashboard.F_DAY] == day_ms}


def _days_in(fake, table_id) -> set[int]:
    return {fake.bitable_records[r][dashboard.F_DAY] for r in _records(fake, table_id)}


def _mix_in(fake, table_id, day_ms: int) -> dict[tuple[str, str], int | None]:
    return {
        (
            fake.bitable_records[r][dashboard.F_GROUP],
            fake.bitable_records[r][dashboard.F_ITEM],
        ): fake.bitable_records[r].get(dashboard.F_VALUE)
        for r in _records(fake, table_id)
        if fake.bitable_records[r][dashboard.F_DAY] == day_ms
    }


def _dash_perm(fake, app: str, role_type: str, name: str) -> str | None:
    role = next(r for r in fake.bitable_roles[app] if r["role_type"] == role_type)
    return ((role.get("dashboard_rule_map") or {}).get(name) or {}).get("perm")


def _board(fake, app: str, name: str) -> dict:
    (found,) = [b for b in fake.bitable_dashboards.get(app, []) if b["name"] == name]
    return found


def _blocks(board: dict) -> dict[str, dict]:
    return {b["name"]: b for b in board["blocks"]}


def _midnight(day: str) -> int:
    return int(dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), ZoneInfo("Asia/Shanghai")).timestamp() * 1000)


def test_dashboard_goes_into_day_folder_with_week_tables(home, fake, seed_image, monkeypatch) -> None:
    # 「今天的仪表盘链接」按现在的时间认今天：拨到 11-03 中午
    monkeypatch.setattr(dashboard, "utcnow", lambda: NOON)
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)
    fake.contact_names[ZHANG] = "张三"
    fake.contact_names[LI] = "李四"
    out = _run(ctx)
    assert out["errors"] == []
    (today,) = out["days"]
    assert (
        today["day"],
        today["book_id"],
        today["created"],
        today["final"],
        today["blocks"],
    ) == (DAY, "2026-W45", 6, False, len(dashboard.blocks(ctx)))
    week, entry = _week(ctx)
    app = week["app_token"]
    # W45 根目录「仪表盘数据」文件夹里两张表；整本复制带过来的空「Dashboard」删掉了
    folders = _folders(fake, app)
    assert folders[entry["folder_id"]]["name"] == "仪表盘数据" and folders[entry["folder_id"]]["parent_id"] is None
    data_id, mix_id = _table(ctx, "data"), _table(ctx, "mix")
    assert {fake.bitable_parents[data_id], fake.bitable_parents[mix_id]} == {entry["folder_id"]}
    assert _tables(fake, app)[dashboard.DATA_TABLE] == data_id
    named = {v["view_name"]: v for v in fake.bitable_views[data_id]}
    assert list(named) == ["全部", "整体", "按店铺", "按人员"]
    assert fake.bitable_view_sorts[(data_id, named["全部"]["view_id"])] == [
        {"field": "日期", "desc": True},
        {"field": "排序", "desc": False},
    ]
    assert dashboard.F_ORDER not in fake.visible_names(data_id, "全部")
    assert "上传参考图" not in fake.visible_names(data_id, "按店铺")
    # 「11-03 仪表盘」在 W45「11-03 周二」文件夹里
    assert [b["name"] for b in fake.bitable_dashboards[app]] == ["11-03 仪表盘"]
    board = _board(fake, app, "11-03 仪表盘")
    day = books.day_info(ctx, DAY)
    assert board["parent_id"] == day["folder_id"] and folders[day["folder_id"]]["name"] == "11-03 周二"
    assert len(board["blocks"]) == len(dashboard.blocks(ctx)) == 35
    cells: set[tuple[int, int]] = set()
    for block in board["blocks"]:
        pos = block["position"]
        for x in range(pos["x"], pos["x"] + pos["w"]):
            for y in range(pos["y"], pos["y"] + pos["h"]):
                assert (x, y) not in cells
                cells.add((x, y))
    blocks = _blocks(board)
    day_ms = _midnight(DAY)
    # 飞书存文字组件时会去掉换行：说明只写一行
    assert "11-03 周二" in blocks["说明"]["data_config"]["text"] and "\n" not in blocks["说明"]["data_config"]["text"]
    assert blocks["裂变出图"]["data_config"]["filter"]["conditions"] == [
        {"field_name": "日期", "operator": "is", "value": ["ExactDate", day_ms]},
        {"field_name": "维度", "operator": "is", "value": "整体"},
    ]
    # 最前面：每家店一张选中卡（按维度「店铺」和店铺列名筛）+ 合计（款），再是各店选中柱状图和占比
    assert [b["name"] for b in board["blocks"][1:6]] == [
        "1店选中",
        "3店选中",
        "今天选中（款，交去做套图）",
        "各店今天选中（款）",
        "各店选中占比",
    ]
    assert blocks["3店选中"]["data_config"]["filter"]["conditions"] == [
        {"field_name": "日期", "operator": "is", "value": ["ExactDate", day_ms]},
        {"field_name": "维度", "operator": "is", "value": "店铺"},
        {"field_name": "名称", "operator": "is", "value": "3店 CozWeave H"},
    ]
    assert blocks["3店选中"]["data_config"]["series"] == [{"field_name": "选中", "rollup": "SUM"}]
    assert blocks["3店选中"]["position"] == {"x": 2, "y": 1, "w": 2, "h": 2}
    assert blocks["今天选中（款，交去做套图）"]["position"] == {
        "x": 4,
        "y": 1,
        "w": 8,
        "h": 2,
    }
    # 快照指标标「（现在）」；裂变 / 套图 / 上架三段各有一行说明
    assert "裂变出图中的方向（现在）" in blocks and "套图生成中（现在）" in blocks and "自动化待上架（现在）" in blocks
    assert {"裂变出图说明", "套图生成说明", "上架说明"} <= {b["name"] for b in board["blocks"] if b["type"] == "text"}
    assert "精作上架" in blocks["上架说明"]["data_config"]["text"] and "\n" not in blocks["上架说明"]["data_config"]["text"]
    assert blocks["裂变方向构成"]["data_config"]["table_name"] == dashboard.MIX_TABLE
    trend = blocks["近 14 天裂变出图与方向"]["data_config"]["filter"]["conditions"]
    assert trend[:2] == [
        {
            "field_name": "日期",
            "operator": "isGreater",
            "value": ["ExactDate", _midnight("2026-10-20")],
        },
        {
            "field_name": "日期",
            "operator": "isLess",
            "value": ["ExactDate", _midnight("2026-11-04")],
        },
    ]
    # 「看板数据」「看板构成」：这一天的行带日期（本地零点）
    rows = _rows_in(fake, data_id)
    assert list(rows) == [
        "整体",
        "1店 毛毯pod",
        "3店 CozWeave H",
        "张三",
        "李四",
        dashboard.NONE_NAME,
    ]
    assert {r[dashboard.F_DAY] for r in rows.values()} == {day_ms}
    assert rows["整体"]["上传参考图"] == 2 and rows["3店 CozWeave H"]["选中"] == 3
    assert {r[dashboard.F_DIM] for r in rows.values()} == {"整体", "店铺", "人员"}
    # 李四勾的两款当天都上了架（一款第二天凌晨才上）、套图都出完了；张三传的图算在他名下
    assert (rows["李四"]["选中"], rows["李四"]["自动化上架（按选中日）"], rows["李四"]["套图生成完成（按选中日）"]) == (2, 2, 2)
    assert (rows["张三"]["上传参考图"], rows["张三"]["选中"]) == (1, 0)
    assert rows["整体"][dashboard.F_FINAL] is False and "每 5 分钟刷新" in rows["整体"][dashboard.F_NOTE]
    # 高级权限下编辑者 / 阅读者要单独授仪表盘，否则侧边栏里没有
    assert _dash_perm(fake, app, "editor", "11-03 仪表盘") == "read_only"
    assert _dash_perm(fake, app, "reader", "11-03 仪表盘") == "read_only"
    mix = _mix_in(fake, mix_id, day_ms)
    assert mix[("方向构成", "小变化")] == 1 and mix[("套图", "生成中")] == 2 and mix[("上架流水线", "今天选的已上架")] == 2
    assert mix[("套图", "今天选的已出完")] == 2
    assert len(mix) == 13
    # 链接打开这一天的仪表盘；状态总结带「今日仪表盘」按钮
    info = dashboard.day_row(ctx, DAY)["info"]
    assert info["url"] == f"{week['url']}?table={board['dashboard_id']}" and info["placed"] is True
    assert dashboard.today_url(ctx) == info["url"]
    card = digest.digest_card(digest.digest_view(ctx))
    assert any(b.get("url") == info["url"] and b["text"]["content"] == "今日仪表盘" for e in card["elements"] for b in e.get("actions") or [])


def test_second_sync_only_writes_changed_rows(home, fake, seed_image) -> None:
    ctx, _ = _home(home, seed_image)
    made = _arrange(ctx)
    fake.contact_names[ZHANG] = "张三"
    _run(ctx)
    data_id = _table(ctx, "data")
    app = _week(ctx)[0]["app_token"]
    path = f"/bitable/v1/apps/{app}/tables/{data_id}/records"
    first = _rows_in(fake, data_id)
    fake.bitable_calls.clear()
    later = NOON + dt.timedelta(minutes=31)
    out = _run(ctx, later)
    # 什么都没变：只改「看板数据」整体一行，构成表、仪表盘、文件夹都不动
    assert out["days"][0]["updated"] == 1 and out["days"][0]["created"] == 0
    assert out["days"][0]["mix"] == {"created": 0, "updated": 0, "deleted": 0}
    assert [c for c in fake.bitable_calls if "/records" in c[1]] == [
        ("POST", f"{path}/batch_get"),
        ("POST", f"{path}/batch_update"),
    ]
    assert not [c for c in fake.bitable_calls if "/dashboards" in c[1] or "/blocks" in c[1]]
    again = _rows_in(fake, data_id)
    assert again["整体"][dashboard.F_UPDATED] > first["整体"][dashboard.F_UPDATED]
    assert again["张三"][dashboard.F_UPDATED] == first["张三"][dashboard.F_UPDATED]
    # S02 补上了上传人（张三）：未登记那一行全是 0、删掉
    uploaders._save(ctx, "S02", source=uploaders.SOURCE_BACKFILL, open_id=ZHANG)
    out = _run(ctx, later + dt.timedelta(minutes=31))
    assert (out["days"][0]["updated"], out["days"][0]["deleted"]) == (2, 1)
    rows = _rows_in(fake, data_id)
    assert dashboard.NONE_NAME not in rows and rows["张三"]["上传参考图"] == 2
    assert (
        ctx.db.scalar(
            "SELECT COUNT(*) FROM dashboard_records WHERE key = ?",
            (dashboard.KEY_NONE,),
        )
        == 0
    )
    assert ctx.db.scalar("SELECT COUNT(*) FROM dashboard_rows WHERE key = ?", (dashboard.KEY_NONE,)) == 0
    # 人把「3店」那一行删了：下次刷新重建；构成表跟着变
    record = ctx.db.scalar("SELECT record_id FROM dashboard_records WHERE key = 's3'")
    fake.bitable_records.pop(record)
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE store_listings SET state = 'listed', listed_at = ? WHERE asset_id = ? AND store_key = 's3'",
            (IN_DAY, made["assets"][1]),
        )
    out = _run(ctx, later + dt.timedelta(minutes=62))
    assert out["days"][0]["created"] == 1 and out["days"][0]["mix"]["updated"] == 2
    rows = _rows_in(fake, data_id)
    assert rows["3店 CozWeave H"]["自动化上架（按选中日）"] == 3 and rows["3店 CozWeave H"]["自动化上架中（妙手）"] == 0
    assert ctx.db.scalar("SELECT record_id FROM dashboard_records WHERE key = 's3'") != record


def _older(field: str, *maps: dict[str, str]) -> str:
    """现在的列名倒推回更早一版（maps 从新到旧，如 RENAMED_V3、RENAMED_V2）。"""
    for renamed in maps:
        field = {new: old for old, new in renamed.items()}.get(field, field)
    return field


# 现在的列名倒推回某一版要经过的改名（从新到旧）：版本 3 的列名和现在一样，版本 4 是「（按上传日）」
_OLDER_MAPS = {
    1: (dashboard.RENAMED_V3, dashboard.RENAMED_V2),
    2: (dashboard.RENAMED_V3,),
    3: (),
    4: (dashboard.RENAMED_V5,),
}


def _as_old(ctx, fake, version: int) -> dict:
    """装成旧版建的样子，都带旧版组件的仪表盘。版本 1 / 2 是维度「上传人」（飞书里的选项、格子和库里记下的行）、视图
    「按上传人」；版本 4（11-07）：套图 / 自动化上架几列带「（按上传日）」；版本 3（11-06）：列名和现在一样；版本 2（11-05）：
    这几列不带括号；版本 1（11-04）：再旧的列名（出图、已上架…）、有「勾店铺」、没有精作两列。"""
    data_id = _table(ctx, "data")
    maps = _OLDER_MAPS[version]
    uploader_dim = version <= 2
    names = {f["field_name"]: _older(f["field_name"], *maps) for f in fake.bitable_tables[data_id]["fields"]}
    new_only = {"本周精作上架", "累计精作上架"} if version == 1 else set()
    fields = []
    for field in fake.bitable_tables[data_id]["fields"]:
        if field["field_name"] in new_only:
            continue
        field = {**field, "field_name": names[field["field_name"]]}
        if field["field_name"] == dashboard.F_DIM and uploader_dim:
            field["property"] = {"options": [{"name": "上传人" if o["name"] == dashboard.DIM_PERSON else o["name"]} for o in field["property"]["options"]]}
        fields.append(field)
    if version == 1:
        fields.append({"field_name": "勾店铺", "type": 2, "property": {"formatter": "0"}})
    fake.bitable_tables[data_id]["fields"] = fields
    for r in _records(fake, data_id):
        rec = fake.bitable_records[r]
        for name in new_only:
            rec.pop(name, None)
        for new, old in names.items():
            if new in rec and new != old:
                rec[old] = rec.pop(new)
        if uploader_dim and rec.get(dashboard.F_DIM) == dashboard.DIM_PERSON:
            rec[dashboard.F_DIM] = "上传人"
        if version == 1:
            rec["勾店铺"] = 9
    view = next(v for v in fake.bitable_views[data_id] if v["view_name"] == "按人员")
    if uploader_dim:
        view["view_name"] = "按上传人"
    meta = dashboard.week_tables(ctx)
    for table in meta["2026-W45"]["tables"].values():
        table["fields_version"] = version
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, dashboard.BOOKS_META_KEY, dumps(meta))
        if uploader_dim:
            conn.execute("UPDATE dashboard_rows SET dim = '上传人' WHERE dim = '人员'")
            conn.execute("UPDATE dashboard_records SET dim = '上传人' WHERE dim = '人员'")
    info = dashboard.day_row(ctx, DAY)["info"]
    dashboard._save_day(ctx, DAY, info={**info, "blocks_version": version})
    return {
        "data_id": data_id,
        "records": set(_records(fake, data_id)),
        "board": info["dashboard_id"],
        "view": view["view_id"],
    }


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_old_columns_renamed_in_place_and_old_dashboard_rebuilt(home, fake, seed_image, version) -> None:
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)
    _run(ctx)
    old = _as_old(ctx, fake, version)
    app = _week(ctx)[0]["app_token"]
    plan = dashboard.migrate(ctx, dry_run=True)
    assert (plan["upgrade_books"], plan["upgrade_days"], plan["move"]) == (
        ["2026-W45"],
        [DAY],
        [],
    )
    # 下一次刷新：列原地升上来（行号不变、格子里的数跟着改名）；旧仪表盘这一次删不掉就先不建新的
    fake.dashboard_fail_deletes[app] = 1
    out = _run(ctx, NOON + dt.timedelta(minutes=31))
    assert "旧版仪表盘没删掉" in out["days"][0]["error"]
    assert [b["dashboard_id"] for b in fake.bitable_dashboards[app]] == [old["board"]]
    names = [f["field_name"] for f in fake.bitable_tables[old["data_id"]]["fields"]]
    assert {m.field for m in dashboard.METRICS} <= set(names) and len(names) == len(set(names))
    assert not set(dashboard.RENAMED_FIELDS) & set(names) and "勾店铺" not in names
    assert set(_records(fake, old["data_id"])) == old["records"]
    rows = _rows_on(fake, old["data_id"], _midnight(DAY))
    assert (rows["3店 CozWeave H"]["选中"], rows["3店 CozWeave H"]["自动化上架（按选中日）"]) == (3, 2)
    assert rows["1店 毛毯pod"]["本周精作上架"] == 3 and "勾店铺" not in rows["1店 毛毯pod"]
    # 维度「上传人」原地改名「人员」：选项 id 不变、格子跟着变；视图「按上传人」原地改名（视图 id 不变）；库里的行号接着用
    (dim_field,) = [f for f in fake.bitable_tables[old["data_id"]]["fields"] if f["field_name"] == dashboard.F_DIM]
    dim_index = fake.bitable_tables[old["data_id"]]["fields"].index(dim_field)
    assert [o["name"] for o in dim_field["property"]["options"]] == ["整体", "店铺", "人员"]
    if version <= 2:
        assert dim_field["property"]["options"][2]["id"] == f"opt{dim_index}_2"
    assert {r[dashboard.F_DIM] for r in rows.values()} == {"整体", "店铺", "人员"}
    assert next(v for v in fake.bitable_views[old["data_id"]] if v["view_id"] == old["view"])["view_name"] == "按人员"
    assert ctx.db.scalar("SELECT COUNT(*) FROM dashboard_records WHERE dim = '上传人'") == 0
    assert ctx.db.scalar("SELECT COUNT(*) FROM dashboard_rows WHERE dim = '上传人'") == 0
    for view_key, (view_name, _dim) in dashboard.DIM_VIEWS.items():
        assert fake.visible_names(old["data_id"], view_name) == dashboard.visible_for(view_key)
    assert dashboard.week_tables(ctx)["2026-W45"]["tables"]["data"]["fields_version"] == dashboard.FIELDS_VERSION
    # migrate：旧版仪表盘删掉照新的重建（还在那天的文件夹），重跑不再动
    done = dashboard.migrate(ctx, dry_run=False, now=NOON + dt.timedelta(minutes=40))
    assert done["errors"] == [] and done["upgrade_days"] == [DAY] and done["upgrade_books"] == []
    (board,) = fake.bitable_dashboards[app]
    assert board["dashboard_id"] != old["board"] and len(board["blocks"]) == len(dashboard.blocks(ctx))
    assert board["parent_id"] == books.day_info(ctx, DAY)["folder_id"]
    info = dashboard.day_row(ctx, DAY)["info"]
    assert info["blocks_version"] == dashboard.BLOCKS_VERSION and info["dashboard_id"] == board["dashboard_id"]
    again = dashboard.migrate(ctx, dry_run=False, now=NOON + dt.timedelta(minutes=50))
    assert (again["upgrade_days"], again["upgrade_books"]) == ([], [])
    assert [b["dashboard_id"] for b in fake.bitable_dashboards[app]] == [board["dashboard_id"]]
    # 人在飞书里把旧版仪表盘删了：认作删掉了，照新的建
    dashboard._save_day(ctx, DAY, info={**info, "blocks_version": 1})
    fake.bitable_dashboards[app] = []
    out = _run(ctx, NOON + dt.timedelta(minutes=90))
    assert "error" not in out["days"][0] and [b["name"] for b in fake.bitable_dashboards[app]] == ["11-03 仪表盘"]


def test_next_week_backfills_trend_days_and_later_rewrites_both_weeks(home, fake, seed_image) -> None:
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)
    _run(ctx)
    # 下周一（11-09）：W46 从模板复制、建两张表时把 11-03（近 14 天里的）回填进去；11-09 的数只进 W46
    monday = dt.datetime(2026, 11, 9, 2, 0, tzinfo=dt.UTC)
    out = _run(ctx, monday)
    (today,) = [d for d in out["days"] if d["day"] == "2026-11-09"]
    assert today["book_id"] == "2026-W46" and today["backfilled"] == {"2026-W46": [DAY]}
    w46, entry = _week(ctx, "2026-W46")
    assert _days_in(fake, _table(ctx, "data", "2026-W46")) == {
        _midnight(DAY),
        _midnight("2026-11-09"),
    }
    assert _days_in(fake, _table(ctx, "data")) == {_midnight(DAY)}
    assert _mix_in(fake, _table(ctx, "mix", "2026-W46"), _midnight(DAY))[("方向构成", "小变化")] == 1
    # 「11-09 仪表盘」在 W46「11-09 周一」，趋势从 10-27 起
    board = _board(fake, w46["app_token"], "11-09 仪表盘")
    assert board["parent_id"] == books.day_info(ctx, "2026-11-09")["folder_id"]
    trend = _blocks(board)["近 14 天选中与上架（自动化上架按选中日）"]["data_config"]["filter"]["conditions"][0]
    assert trend["value"] == ["ExactDate", _midnight("2026-10-26")]
    assert [b["name"] for b in fake.bitable_dashboards[w46["app_token"]]] == ["11-09 仪表盘"]
    # 之后重算 11-03（数变了）：W45 和 W46 两本里的那一天都改
    with ctx.db.tx() as conn:
        conn.execute("UPDATE seeds SET created_at = ? WHERE seed_id = 'S03'", (IN_DAY,))
    out = dashboard.rebuild(ctx, DAY, now=monday)
    assert out["book_id"] == "2026-W45"
    for bid in ("2026-W45", "2026-W46"):
        rows = _rows_on(fake, _table(ctx, "data", bid), _midnight(DAY))
        assert rows["整体"]["上传参考图"] == 3, bid
    assert dashboard.books_of(DAY) == ["2026-W45", "2026-W46", "2026-W47"]
    assert dashboard.books_of("2026-11-09") == ["2026-W46", "2026-W47"]
    assert dashboard.window("2026-W46") == ("2026-10-27", "2026-11-15")


def _old_base(ctx, fake) -> dict:
    """装成 18:02 那一版的样子：知识库里单独一本「POD 每日仪表盘」，11-03 的仪表盘在那本里，11-03 已定稿、快照「待选」记的是 7。"""
    with feishu.Client(ctx) as api:
        node = api.call(
            "POST",
            "/wiki/v2/spaces/spcW/nodes",
            json={
                "obj_type": "bitable",
                "node_type": "origin",
                "title": dashboard.BASE_TITLE,
            },
        )["node"]
        app = node["obj_token"]
        # 那一版建好那本时就删了自带的空「Dashboard」
        fake.bitable_dashboards[app] = []
        dash = api.call("POST", f"/base/v3/bases/{app}/dashboards", json={"name": "11-03 仪表盘"})["dashboard_id"]
    with ctx.db.tx() as conn:
        ctx.db.set_meta(
            conn,
            dashboard.OLD_BASE_META_KEY,
            dumps(
                {
                    "app_token": app,
                    "node_token": node["node_token"],
                    "url": f"https://www.feishu.cn/wiki/{node['node_token']}",
                    "cleaned": True,
                }
            ),
        )
    dashboard._save_day(
        ctx,
        DAY,
        info={
            "dashboard_id": dash,
            "url": f"https://www.feishu.cn/wiki/{node['node_token']}?table={dash}",
            "blocks": {"title": "chtOld"},
            "complete": True,
        },
        app_token=app,
        table_id=dash,
        refreshed_at="2026-11-03T15:59:00+00:00",
        finalized_at="2026-11-03T16:02:00+00:00",
    )
    overall = dashboard.metrics(ctx, DAY, snapshot=False)["rows"][0]
    values = {**overall["values"], "pending": 7, "queue": 0, "miaoshou": 0, "alerts": 0}
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO dashboard_rows(day, dim, key, record_id, name, values_json, written_hash, updated_at) VALUES(?, '整体', 'all', 'recOld1', '整体', ?, 'h', '2026-11-03T15:59:00+00:00')",
            (DAY, dumps(values)),
        )
    return {"app": app, "node": node["node_token"], "dashboard": dash}


def test_migrate_moves_old_base_into_day_folders(home, fake, seed_image, capsys) -> None:
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)
    old = _old_base(ctx, fake)
    assert any("单独的" in c["check"] and not c["ok"] for c in dashboard.doctor_checks(ctx))
    # 新代码上线后、migrate 之前先刷了一次：数照写进 W45，仪表盘不动（还记在单独那本里）
    early = dashboard.rebuild(ctx, DAY, now=NOON + dt.timedelta(days=1))
    assert "dashboard migrate" in early["error"] and early["blocks"] == 1
    assert fake.bitable_dashboards[_week(ctx)[0]["app_token"]] == []
    assert dashboard.day_row(ctx, DAY)["app_token"] == old["app"]
    assert cli.main(["dashboard", "migrate", "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["dry_run"] is True and plan["move"] == [DAY] and plan["old_base"].endswith(old["node"])
    out = dashboard.migrate(ctx, dry_run=False, now=NOON + dt.timedelta(days=1))
    assert out["errors"] == [] and out["left"] == [] and out["old_base_deleted"] is True
    assert out["dropped"] == [old["dashboard"]]
    # 单独那本删了（知识库节点）、meta 清掉；模板表格自带的空「Dashboard」也删了
    assert fake.wiki_deleted == [old["node"]] and dashboard.old_base(ctx) == {}
    assert fake.bitable_dashboards.get(books.template(ctx)["app_token"]) == []
    # 11-03 进了 W45：两张表（定稿、快照用当时记下的 7），仪表盘在「11-03 周二」
    week, _entry = _week(ctx)
    rows = _rows_on(fake, _table(ctx, "data"), _midnight(DAY))
    assert rows["整体"]["待选"] == 7 and rows["整体"][dashboard.F_FINAL] is True
    board = _board(fake, week["app_token"], "11-03 仪表盘")
    assert board["parent_id"] == books.day_info(ctx, DAY)["folder_id"] and len(board["blocks"]) == 35
    found = dashboard.day_row(ctx, DAY)
    assert found["finalized_at"] == "2026-11-03T16:02:00+00:00"
    assert (found["app_token"], found["table_id"]) == (
        week["app_token"],
        board["dashboard_id"],
    )
    assert not any("单独的" in c["check"] for c in dashboard.doctor_checks(ctx))
    # 重跑：不再搬、不多建
    again = dashboard.migrate(ctx, dry_run=False, now=NOON + dt.timedelta(days=1))
    assert again["move"] == [] and again["dropped"] == [] and again["errors"] == []
    assert len(fake.bitable_dashboards[week["app_token"]]) == 1
    assert len(_rows_on(fake, _table(ctx, "data"), _midnight(DAY))) == len(rows)


def test_migrate_keeps_note_when_old_base_cannot_be_deleted(home, fake, seed_image) -> None:
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    old = _old_base(ctx, fake)
    later = NOON + dt.timedelta(days=1)
    # 线上删知识库节点回 131005；按天记下的旧仪表盘和按列表补删都碰上飞书出错
    fake.wiki_delete_fail = 131005
    fake.dashboard_fail_deletes[old["app"]] = 2
    out = dashboard.migrate(ctx, dry_run=False, now=later)
    assert out["errors"] == [] and out["dropped"] == [] and "old_base_deleted" not in out
    assert "「11-03 仪表盘」删不掉" in out["left"][0] and len(out["left"]) == 2
    left = dashboard.old_base(ctx)
    assert left["retired_at"] and left["left"] == out["left"]
    check = next(c for c in dashboard.doctor_checks(ctx) if "单独的" in c["check"])
    assert "要人在知识库里删" in check["detail"]
    # 重跑：天已经搬完、行号作废了，只能按那本里列得出的找回旧仪表盘删掉
    again = dashboard.migrate(ctx, dry_run=False, now=later)
    assert again["move"] == [] and again["dropped"] == [old["dashboard"]] and len(again["left"]) == 1
    assert fake.bitable_dashboards[old["app"]] == []
    # 人在知识库里删掉那本之后再跑一次：认出没了，清掉记录，doctor 不再提醒
    fake.wiki_nodes.pop(old["app"])
    fake.wiki_node_objs.pop(old["node"])
    done = dashboard.migrate(ctx, dry_run=False, now=later)
    assert done["old_base_deleted"] is True and done["left"] == [] and dashboard.old_base(ctx) == {}
    assert not any("单独的" in c["check"] for c in dashboard.doctor_checks(ctx))

    # 只有「节点不存在」才算人删掉了；别的错（限流、没权限）当它还在
    class _Failing:
        def __init__(self, code: int) -> None:
            self.code = code

        def call(self, *_args, **_kwargs):
            raise feishu.FeishuError("fake", code=self.code)

    assert dashboard._wiki_node_gone(_Failing(131005), "app") is True
    assert dashboard._wiki_node_gone(_Failing(99991400), "app") is False


def test_midnight_finalizes_yesterday_with_closing_snapshot(home, fake, seed_image) -> None:
    ctx, _ = _home(home, seed_image)
    _arrange(ctx)
    _run(ctx)
    pending = dashboard.metrics(ctx, DAY)["rows"][0]["values"]["pending"]
    assert not dashboard.has_work(ctx, NOON + dt.timedelta(minutes=4))
    assert dashboard.has_work(ctx, NOON + dt.timedelta(minutes=5))
    # 过了零点（11-04 00:05）：11-03 还不定稿，快照继续更新；「11-04 仪表盘」已经建出
    after = dt.datetime(2026, 11, 3, 16, 5, tzinfo=dt.UTC)
    assert dashboard.has_work(ctx, after)
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE reviews SET status = 'decided', decision = 'rejected', decided_at = ? WHERE status = 'open'",
            (NEXT,),
        )
    out = _run(ctx, after)
    assert [d["day"] for d in out["days"]] == [DAY, "2026-11-04"]
    assert out["days"][0]["final"] is False
    day_ms = _midnight(DAY)
    rows = _rows_on(fake, _table(ctx, "data"), day_ms)
    assert all(r[dashboard.F_FINAL] is False for r in rows.values())
    assert rows["整体"]["待选"] == 0 and "快照列是 00:05 的" in rows["整体"][dashboard.F_NOTE]
    assert dashboard.day_row(ctx, DAY)["finalized_at"] is None
    assert dashboard._due_past(ctx, after) == [DAY]
    assert not dashboard.has_work(ctx, after + dt.timedelta(minutes=4))
    assert dashboard.has_work(ctx, after + dt.timedelta(minutes=5))
    app = _week(ctx)[0]["app_token"]
    assert [b["name"] for b in fake.bitable_dashboards[app]] == [
        "11-03 仪表盘",
        "11-04 仪表盘",
    ]
    assert _dash_perm(fake, app, "editor", "11-04 仪表盘") == "read_only"
    assert _dash_perm(fake, app, "reader", "11-03 仪表盘") == "read_only"
    assert _board(fake, app, "11-04 仪表盘")["parent_id"] == books.day_info(ctx, "2026-11-04")["folder_id"]
    # 00:30 那批「没选」算在 11-04
    assert _mix_in(fake, _table(ctx, "mix"), day_ms)[("选款结果", "没选（张）")] == 0
    assert _mix_in(fake, _table(ctx, "mix"), _midnight("2026-11-04"))[("选款结果", "没选（张）")] > 0
    # 11-04 09:00 才把 11-03 定稿，快照停在这一刻
    nine = dt.datetime(2026, 11, 4, 1, 0, tzinfo=dt.UTC)
    out = _run(ctx, nine)
    assert out["days"][0]["day"] == DAY and out["days"][0]["final"] is True
    rows = _rows_on(fake, _table(ctx, "data"), day_ms)
    assert "已定稿：快照列是 11-04 09:00 的" in rows["整体"][dashboard.F_NOTE]
    assert dashboard.day_row(ctx, DAY)["finalized_at"]
    assert dashboard._due_past(ctx, nine) == []
    # 网关停过、过了定稿时刻 2 小时才跑到：不重算快照，用定稿前最后一次刷新的
    ctx2_day = "2026-11-04"
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE reviews SET status = 'open', decision = NULL WHERE decided_at = ?",
            (NEXT,),
        )
    late = dt.datetime(2026, 11, 5, 3, 30, tzinfo=dt.UTC)
    out = _run(ctx, late)
    # 11-03 已定稿、那天选的款定稿后没有新动作：不用回头；11-04 到了定稿时刻
    assert [d["day"] for d in out["days"]] == [ctx2_day, "2026-11-05"]
    stored = {r["key"]: json.loads(r["values_json"]) for r in ctx.db.q("SELECT key, values_json FROM dashboard_rows WHERE day = ?", (ctx2_day,))}
    assert stored[dashboard.KEY_ALL]["pending"] == 0
    # 说明写的是快照真正算的那一刻（11-04 09:00 那次刷新），不是晚到的定稿时刻
    note = _rows_on(fake, _table(ctx, "data"), _midnight(ctx2_day))["整体"][dashboard.F_NOTE]
    assert "已定稿：快照列是 11-04 09:00 的" in note
    assert pending > 0


def test_dashboard_scope_missing_then_resume_without_duplicates(home, fake, seed_image) -> None:
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)
    # 应用还没开仪表盘权限：数照样写进这周的两张表，这一天记下原因，doctor 照实说
    fake.dashboard_denied = True
    out = _run(ctx)
    (today,) = out["days"]
    assert today["created"] == 6 and today["blocks"] == 0 and "base:dashboard" in today["error"]
    check = next(c for c in dashboard.doctor_checks(ctx) if "今天的刷过" in c["check"])
    assert check["ok"] is False and "开放平台" in check["detail"]
    app = _week(ctx)[0]["app_token"]
    # 整本复制带过来的空「Dashboard」那时删不掉；开了权限后下一次刷新补删
    assert [b["name"] for b in fake.bitable_dashboards[app]] == ["Dashboard"]
    # 开了权限，但建到第 5 个组件时飞书出错一次：建出来的记着，下一次接着建，不重复
    fake.dashboard_denied = False
    original = fake._dashboards

    def flaky(method, api, request, seq):
        if method == "POST" and api.endswith("/blocks") and sum(len(b["blocks"]) for b in fake.bitable_dashboards.get(app, [])) == 4 and not getattr(flaky, "tripped", False):
            flaky.tripped = True
            fake.dashboard_fail_blocks = 1
        return original(method, api, request, seq)

    fake._dashboards = flaky
    out = _run(ctx, NOON + dt.timedelta(minutes=31))
    assert out["days"][0]["blocks"] == 4 and "仪表盘没建成" in out["days"][0]["error"]
    out = _run(ctx, NOON + dt.timedelta(minutes=62))
    assert out["days"][0]["blocks"] == 35 and "error" not in out["days"][0]
    assert [b["name"] for b in fake.bitable_dashboards[app]] == ["11-03 仪表盘"]
    (board,) = fake.bitable_dashboards[app]
    assert len(board["blocks"]) == 35 and len({b["name"] for b in board["blocks"]}) == 35
    assert board["parent_id"] == books.day_info(ctx, DAY)["folder_id"]
    assert dashboard.day_row(ctx, DAY)["error"] is None


def test_kick_waits_for_table_sync_and_switches(home, fake, seed_image, spawned) -> None:  # noqa: F811
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    set_config(home, "dashboard.enabled", False)
    assert dashboard.kick(reopen(home)) is None and dashboard.doctor_checks(reopen(home)) == []
    set_config(home, "dashboard.enabled", True)
    ctx = reopen(home)
    spawned.clear()
    task = dashboard.kick(ctx)
    assert task and spawned[-1][2:] == ["dashboard", "sync"]
    # 已经在跑：不再拉
    assert dashboard.kick(ctx) is None
    # 今天的文件夹还没建、表格同步正占着租约（别的进程）：这一轮不建，5 分钟后再来
    with ctx.db.tx() as conn:
        ctx.db.set_meta(
            conn,
            feishu_table.LEASE_KEY,
            dumps(
                {
                    "owner": "other",
                    "until": (dt.datetime.now(dt.UTC) + dt.timedelta(minutes=5)).isoformat(),
                }
            ),
        )
    now = dt.datetime.now(dt.UTC)
    out = dashboard.run(ctx, now=now)
    assert "选款表正在同步" in out["days"][0]["waiting"]
    assert not dashboard.has_work(ctx, now + dt.timedelta(minutes=4))
    assert dashboard.has_work(ctx, now + dt.timedelta(minutes=6))
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, feishu_table.LEASE_KEY)
    out = dashboard.run(ctx, now=now + dt.timedelta(minutes=6))
    assert out["days"][0]["created"] >= 3 and not lease.active(ctx, feishu_table.LEASE_KEY)
    assert not lease.active(ctx, dashboard.LEASE_KEY)
    assert not dashboard.has_work(ctx, now + dt.timedelta(minutes=10))
    # 每周选款表关着：仪表盘也算关着，doctor 报出来
    set_config(home, "table.weekly", False)
    ctx = reopen(home)
    assert not dashboard.enabled(ctx) and dashboard.kick(ctx) is None
    (check,) = dashboard.doctor_checks(ctx)
    assert check["ok"] is False and "每周选款表" in check["check"]


def test_cli_show_status_and_doctor(home, fake, seed_image, capsys, monkeypatch) -> None:
    # 命令行按现在的时间算「今天」：拨到 11-04，11-03 就是之前的一天
    monkeypatch.setattr(dashboard, "utcnow", lambda: NOON + dt.timedelta(days=1))
    ctx, _ = _home(home, seed_image)
    _arrange(ctx)
    assert cli.main(["dashboard", "show", "--day", DAY]) == 0
    shown = json.loads(capsys.readouterr().out)
    # 不是今天、还没记过：现算当天发生的
    assert shown["day"] == DAY and shown["overall"]["上传参考图"] == 2 and "待选" not in shown["overall"]
    assert {p["name"] for p in shown["people"]} == {"飞书用户 …0001", "飞书用户 …0002", dashboard.NONE_NAME}
    assert cli.main(["dashboard", "rebuild", "--day", "2026-13-01"]) != 0
    capsys.readouterr()
    dashboard.rebuild(ctx, DAY, now=NOON)
    assert cli.main(["dashboard", "show", "--day", DAY]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["source"].startswith("记下的") and "?table=blkD" in shown["url"]
    assert shown["stores"][0]["name"] == "1店 毛毯pod" and "构成" not in json.dumps(shown, ensure_ascii=False)
    assert cli.main(["dashboard", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["enabled"] and status["books"]["2026-W45"]["ready"] and status["old_base"] is None
    assert status["days"][0]["blocks"] == 35 and status["days"][0]["placed"] is True
    assert status["uploaders"]["seeds_without_uploader"] == 2
    checks = {c["check"]: c for c in doctor._dashboard_checks(ctx)}
    missing = next(c for name, c in checks.items() if "上传人" in name)
    assert missing["ok"] is False and missing["level"] == "warn" and "backfill" in missing["detail"]
    # recreate：仪表盘重建（旧的删掉）并挪进那天的文件夹，两张表里的行原地重写、不多出一份
    app = _week(ctx)[0]["app_token"]
    old = dashboard.day_row(ctx, DAY)["info"]["dashboard_id"]
    before = len(_records(fake, _table(ctx, "data")))
    out = dashboard.rebuild(ctx, DAY, recreate=True, now=NOON)
    new = dashboard.day_row(ctx, DAY)["info"]["dashboard_id"]
    assert new != old and [b["dashboard_id"] for b in fake.bitable_dashboards[app]] == [new]
    assert fake.bitable_dashboards[app][0]["parent_id"] == books.day_info(ctx, DAY)["folder_id"]
    assert out["created"] == 0 and out["updated"] == before
    assert len(_records(fake, _table(ctx, "data"))) == before


def test_dashboard_grant_failure_keeps_the_numbers(home, fake, seed_image, monkeypatch) -> None:
    ctx, _ = _home(home, seed_image)
    _template_with_fit(ctx, fake)
    _arrange(ctx)

    def boom(*_args, **_kwargs):
        raise feishu.FeishuError("role", code=1)

    monkeypatch.setattr(books, "grant_dashboards_read", boom)
    out = _run(ctx)
    assert out["errors"] == []
    assert "别人看不到" in out["days"][0]["error"]
    assert out["days"][0]["created"] == 6
    assert out["days"][0]["blocks"] == len(dashboard.blocks(ctx))


def test_auto_tick_refreshes_dashboard_between_inspections(home, fake, seed_image, spawned) -> None:  # noqa: F811
    """总巡检还不到 10 分钟时，当天仪表盘满 5 分钟仍拉起；刚刷过不再拉，也不拉选款表同步。"""
    ctx, _ = _home(home, seed_image)
    spawned.clear()
    now = dt.datetime.now(dt.UTC)
    with ctx.db.tx() as conn:
        ctx.db.set_meta(conn, "last_auto_tick_at", now.isoformat())
    out = cli._auto_tick(reopen(home))
    assert out.get("dashboard") and ["dashboard", "sync"] in [a[2:] for a in spawned]
    assert "table_sync" not in out
    ctx = reopen(home)
    with ctx.db.tx() as conn:
        changed = conn.execute("UPDATE bg_tasks SET status = 'done' WHERE status IN ('starting', 'running')").rowcount
    assert changed >= 1
    dashboard._save_day(ctx, dashboard.today(ctx), refreshed_at=now.isoformat())
    spawned.clear()
    assert "dashboard" not in cli._auto_tick(reopen(home))
    assert not dashboard.has_work(reopen(home), now + dt.timedelta(minutes=4))
    assert dashboard.has_work(reopen(home), now + dt.timedelta(minutes=5))


def test_auto_tick_kicks_dashboard(home, fake, seed_image, spawned) -> None:  # noqa: F811
    _home(home, seed_image)
    spawned.clear()
    ctx = reopen(home)
    with ctx.db.tx() as conn:
        ctx.db.del_meta(conn, "last_auto_tick_at")
    out = cli._auto_tick(reopen(home))
    assert out.get("dashboard") and ["dashboard", "sync"] in [a[2:] for a in spawned]
