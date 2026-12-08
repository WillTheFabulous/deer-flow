"""Fork：POD 网页端插件（backend/app/channels/fork/pod_web，feature-plans/pod-web-console）。

- 推送流读引擎的 push_log：表用引擎自己的建表语句建（顺带核对两边的列对得上），谁能看哪条按 audience / receive_id；
- 工作台按钮全部经网页适配器（WebPodCards）跑一遍：不能碰到只有飞书渠道才有的东西；
- 飞书工作台和引擎推送用到的卡片元素都必须在网页渲染器的白名单（card_tags.json）里；
- 快捷命令、参考图上传、照片定制和飞书单聊交给引擎的参数一样（操作人 / 上传人是登录人绑定的飞书 open_id）。
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.channels.fork import pod_cards
from app.channels.fork.pod_bridge import PodctlError
from app.channels.fork.pod_web import cards as web_cards
from app.channels.fork.pod_web import guard
from app.channels.fork.pod_web.access import WEB_KEY_PREFIX, AccessDenied, CardKeyGrants, FileSigner, card_image_keys
from app.channels.fork.pod_web.feed import FeedStore, FeedUnavailable, visibility
from app.channels.fork.pod_web.identity import Viewer, ViewerResolver, pick_open_id
from app.channels.fork.pod_web.routes import build_router, content_disposition
from app.channels.fork.pod_web.settings import PodWebSettings
from app.channels.fork.pod_web.state import PodWebState

REPO = Path(__file__).resolve().parents[2]
SKILL_SCRIPTS = REPO / "skills" / "public" / "pod-blanket" / "scripts"
CARD_TAGS = set(json.loads((REPO / "backend" / "app" / "channels" / "fork" / "pod_web" / "card_tags.json").read_text(encoding="utf-8"))["tags"])

ALICE = Viewer(user_id="u-alice", is_admin=False, open_id="ou_alice")
BOB = Viewer(user_id="u-bob", is_admin=False, open_id="ou_bob")
ADMIN = Viewer(user_id="u-admin", is_admin=True, open_id=None)


def _podflow_db():
    if str(SKILL_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SKILL_SCRIPTS))
    from podflow import db as podflow_db

    return podflow_db


def _png(size: tuple[int, int] = (8, 8)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def pod_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "pod-blanket"
    home.mkdir()
    monkeypatch.setenv("PODFLOW_HOME", str(home))
    return home


@pytest.fixture
def push_db(pod_home: Path) -> Path:
    """用引擎的建表语句建一个 SQLite 业务库，放几条推送。"""
    db = _podflow_db().DB(pod_home / "podflow.db")
    db.init_schema()
    db.close()
    rows = [
        (
            "2026-12-07T10:00:00+00:00",
            "动销",
            "POD 动销｜12-07 18:00",
            "group",
            "chat_id",
            "oc_push",
            "interactive",
            {"header": {"title": {"content": "POD 动销"}}, "elements": [{"tag": "img", "img_key": "img_group"}]},
            "img_group",
            None,
            None,
        ),
        ("2026-12-07T10:05:00+00:00", "规格图案", "规格图案｜FLRP2384", "user", "open_id", "ou_alice", "interactive", {"elements": [{"tag": "img", "img_key": "img_alice"}]}, "img_alice", None, None),
        ("2026-12-07T10:06:00+00:00", "文件", "FLRP2384_规格图案.zip", "user", "open_id", "ou_alice", "file", {"file_key": "file_alice"}, "file_alice", "FLRP2384_规格图案.zip", 1234),
        ("2026-12-07T10:07:00+00:00", "定制", "定制成图｜JUHP2109 30x40", "user", "open_id", "ou_bob", "interactive", {"elements": [{"tag": "img", "img_key": "img_bob"}]}, "img_bob", None, None),
        ("2026-12-07T10:08:00+00:00", "其他", "欢迎", "chat", "chat_id", "oc_other", "text", {"text": "欢迎 100%_好"}, None, None, None),
    ]
    conn = sqlite3.connect(pod_home / "podflow.db")
    with conn:
        for ts, kind, title, audience, id_type, rid, msg_type, content, keys, fname, fsize in rows:
            conn.execute(
                "INSERT INTO push_log(ts, kind, title, audience, receive_id_type, receive_id, msg_type, content_json, asset_keys, file_name, file_size, message_id, ok, error) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'om_x', 1, NULL)",
                (ts, kind, title, audience, id_type, rid, msg_type, json.dumps(content, ensure_ascii=False), keys, fname, fsize),
            )
    conn.close()
    return pod_home / "podflow.db"


def run(coro):
    return asyncio.run(coro)


# -- 配置与认人 --------------------------------------------------------------


def test_settings_defaults_and_validation() -> None:
    settings = PodWebSettings.from_config({"enabled": True, "podctl_concurrency": 3, "cache_seconds": 5})
    assert settings.enabled is True and settings.podctl_concurrency == 3 and settings.cache_seconds == 5.0
    with pytest.raises(ValueError, match="不认识"):
        PodWebSettings.from_config({"nope": 1})
    with pytest.raises(ValueError, match="true / false"):
        PodWebSettings.from_config({"enabled": "yes"})
    with pytest.raises(ValueError, match="正整数"):
        PodWebSettings.from_config({"podctl_concurrency": 0})
    with pytest.raises(ValueError, match="小于 1"):
        PodWebSettings.from_config({"memory_reject_ratio": 1.2})


def test_open_id_comes_from_the_newest_live_feishu_binding() -> None:
    rows = [
        {"provider": "slack", "status": "connected", "external_account_id": "U1"},
        {"provider": "feishu", "status": "revoked", "external_account_id": "ou_old"},
        {"provider": "feishu", "status": "connected", "external_account_id": "ou_live"},
        {"provider": "feishu", "status": "connected", "external_account_id": "ou_older"},
    ]
    assert pick_open_id(rows) == "ou_live"
    assert pick_open_id([{"provider": "feishu", "status": "connected", "external_account_id": "not-an-open-id"}]) is None


def test_viewer_resolver_caches_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def connections(self, user_id: str) -> list[dict]:
        calls.append(user_id)
        return [{"provider": "feishu", "status": "connected", "external_account_id": "ou_cached"}]

    monkeypatch.setattr(ViewerResolver, "_connections", connections)
    resolver = ViewerResolver()

    async def go():
        first = await resolver.viewer("u1", is_admin=False)
        second = await resolver.viewer("u1", is_admin=False)
        return first, second

    first, second = run(go())
    assert first.open_id == second.open_id == "ou_cached" and first.member and first.by == "feishu:ou_cached"
    assert calls == ["u1"]
    assert not Viewer(user_id="x", is_admin=False, open_id=None).member
    assert Viewer(user_id="x", is_admin=True, open_id=None).member


# -- 推送流 ------------------------------------------------------------------


def test_feed_columns_exist_in_the_engine_schema(push_db: Path) -> None:
    from app.channels.fork.pod_web.feed import COLUMNS

    conn = sqlite3.connect(push_db)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(push_log)")}
    conn.close()
    assert set(COLUMNS) | {"asset_keys", "receive_id"} <= columns


def test_each_viewer_sees_the_group_and_only_their_own_deliveries(push_db: Path) -> None:
    store = FeedStore()

    def titles(viewer: Viewer, scope: str) -> list[str]:
        return [row["title"] for row in run(store.page(viewer, scope=scope))]

    assert titles(ALICE, "all") == ["FLRP2384_规格图案.zip", "规格图案｜FLRP2384", "POD 动销｜12-07 18:00"]
    assert titles(ALICE, "mine") == ["FLRP2384_规格图案.zip", "规格图案｜FLRP2384"]
    assert titles(ALICE, "group") == ["POD 动销｜12-07 18:00"]
    assert titles(BOB, "all") == ["定制成图｜JUHP2109 30x40", "POD 动销｜12-07 18:00"]
    # 没绑飞书的管理员：推送群 + 发到别的会话的，没有「我的」
    assert titles(ADMIN, "all") == ["欢迎", "POD 动销｜12-07 18:00"]
    assert titles(ADMIN, "mine") == []


def test_feed_paging_polling_kind_and_search(push_db: Path) -> None:
    store = FeedStore()
    newest = run(store.page(ALICE, limit=1))
    assert [r["title"] for r in newest] == ["FLRP2384_规格图案.zip"]
    older = run(store.page(ALICE, before=newest[0]["push_id"], limit=5))
    assert [r["title"] for r in older] == ["规格图案｜FLRP2384", "POD 动销｜12-07 18:00"]
    first_id = older[-1]["push_id"]
    assert [r["push_id"] for r in run(store.page(ALICE, after=first_id))] == [newest[0]["push_id"], older[0]["push_id"]]
    assert [r["kind"] for r in run(store.page(ALICE, kind="文件"))] == ["文件"]
    assert [r["title"] for r in run(store.page(ALICE, query="2384"))] == ["FLRP2384_规格图案.zip", "规格图案｜FLRP2384"]
    # % 和 _ 按字面找
    assert run(store.page(ADMIN, query="100%_好"))[0]["title"] == "欢迎"
    assert run(store.page(ADMIN, query="100%x")) == []
    kinds = {k["kind"]: k["count"] for k in run(store.kinds(ALICE))}
    assert kinds == {"动销": 1, "规格图案": 1, "文件": 1}


def test_assets_are_only_reachable_through_visible_pushes(push_db: Path) -> None:
    store = FeedStore()
    assert run(store.asset_owner(ALICE, "img_group"))["msg_type"] == "interactive"
    assert run(store.asset_owner(ALICE, "file_alice"))["file_name"] == "FLRP2384_规格图案.zip"
    assert run(store.asset_owner(ALICE, "img_bob")) is None
    assert run(store.asset_owner(BOB, "img_alice")) is None
    # 只认整个 key，不认片段
    assert run(store.asset_owner(ALICE, "img_gr")) is None
    assert run(store.asset_owner(ALICE, "img_%")) is None


def test_feed_before_the_engine_upgrade_says_so(pod_home: Path) -> None:
    conn = sqlite3.connect(pod_home / "podflow.db")
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.close()
    with pytest.raises(FeedUnavailable, match="推送记录还没开始"):
        run(FeedStore().page(ALICE))


def test_visibility_without_binding_shows_no_personal_rows() -> None:
    assert visibility(Viewer("u", False, None), "mine") == ("1 = 0", [])


# -- 文件签名与卡片图片放行 ------------------------------------------------------


def test_file_tokens_are_bound_to_user_path_and_time(pod_home: Path, tmp_path: Path) -> None:
    thumb = pod_home / "thumbs" / "IMG00001.jpg"
    thumb.parent.mkdir()
    thumb.write_bytes(b"\xff\xd8\xffjpg")
    signer = FileSigner(lambda: [pod_home])
    token = signer.sign(thumb, "u-alice", name="IMG00001_羊驼.jpg")
    assert token and signer.verify(token, "u-alice") == (thumb.resolve(), "IMG00001_羊驼.jpg")
    with pytest.raises(AccessDenied, match="别人"):
        signer.verify(token, "u-bob")
    body, _, mac = token.partition(".")
    with pytest.raises(AccessDenied):
        signer.verify(f"{body}x.{mac}", "u-alice")
    with pytest.raises(AccessDenied):
        FileSigner(lambda: [pod_home]).verify(token, "u-alice")  # 换了密钥（网关重启）
    expired = FileSigner(lambda: [pod_home], ttl=-1)
    with pytest.raises(AccessDenied, match="过期"):
        expired.verify(expired.sign(thumb, "u-alice") or "", "u-alice")
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(b"x")
    assert signer.sign(outside, "u-alice") is None
    (pod_home / "escape.jpg").symlink_to(outside)
    assert signer.sign(pod_home / "escape.jpg", "u-alice") is None
    (pod_home / "secrets.env").write_text("K=V", encoding="utf-8")
    assert signer.sign(pod_home / "secrets.env", "u-alice") is None
    thumb.unlink()
    with pytest.raises(AccessDenied, match="不在了"):
        signer.verify(token, "u-alice")


def test_card_image_grants_cover_only_feishu_keys_in_cards_shown_to_that_user() -> None:
    card = {"elements": [{"tag": "img", "img_key": "img_v3_x"}, {"tag": "img", "img_key": f"{WEB_KEY_PREFIX}tok"}]}
    assert card_image_keys(card) == ["img_v3_x"]
    grants = CardKeyGrants()
    grants.grant("u-alice", card)
    assert grants.allowed("u-alice", "img_v3_x") and not grants.allowed("u-bob", "img_v3_x")
    expired = CardKeyGrants(ttl=-1)
    expired.grant("u-alice", card)
    assert not expired.allowed("u-alice", "img_v3_x")


# -- 内存闸、限流、缓存 ---------------------------------------------------------


def test_cgroup_usage_v1_and_v2(tmp_path: Path) -> None:
    v1 = tmp_path / "v1"
    (v1 / "memory").mkdir(parents=True)
    (v1 / "memory" / "memory.stat").write_text("total_cache 900\ntotal_rss 600\ntotal_swap 100\nhierarchical_memory_limit 1000\n", encoding="utf-8")
    assert guard.read_cgroup_usage(v1) == (700, 1000)
    v2 = tmp_path / "v2"
    v2.mkdir()
    (v2 / "memory.stat").write_text("anon 500\nfile 900\n", encoding="utf-8")
    (v2 / "memory.max").write_text("1000\n", encoding="utf-8")
    (v2 / "memory.swap.current").write_text("50\n", encoding="utf-8")
    assert guard.read_cgroup_usage(v2) == (550, 1000)
    (v2 / "memory.max").write_text("max\n", encoding="utf-8")
    assert guard.read_cgroup_usage(v2) is None
    assert guard.MemoryGate(0.6, root=v1).busy() is True
    assert guard.MemoryGate(0.8, root=v1).busy() is False
    assert guard.MemoryGate(0.8, root=tmp_path / "none").busy() is False


class _Gate:
    def __init__(self, busy: bool = False) -> None:
        self.is_busy = busy

    async def abusy(self) -> bool:
        return self.is_busy


def test_web_bridge_caches_reads_and_forgets_after_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    async def fake_run(self, *args: str) -> dict:
        calls.append(args)
        return {"n": len(calls)}

    monkeypatch.setattr(guard.PodBridge, "run", fake_run)
    bridge = guard.WebPodBridge(concurrency=2, timeout=5, cache_seconds=60, gate=_Gate())

    async def go():
        a = await bridge.run("ui", "tasks", "--offset", "0")
        b = await bridge.run("ui", "tasks", "--offset", "0")
        await bridge.run("shelf", "archive", "S01", "--by", "feishu:ou_alice")
        c = await bridge.run("ui", "tasks", "--offset", "0")
        await bridge.run("ui", "originals", "--asset", "IMG00001")
        await bridge.run("ui", "originals", "--asset", "IMG00001")
        return a, b, c

    a, b, c = run(go())
    assert a == b == {"n": 1} and c == {"n": 3}
    assert calls.count(("ui", "originals", "--asset", "IMG00001")) == 2


def test_web_bridge_limits_concurrency_and_refuses_when_memory_is_tight(monkeypatch: pytest.MonkeyPatch) -> None:
    running = 0
    peak = 0

    async def slow_run(self, *args: str) -> dict:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1
        return {}

    monkeypatch.setattr(guard.PodBridge, "run", slow_run)
    bridge = guard.WebPodBridge(concurrency=2, timeout=5, cache_seconds=0.001, gate=_Gate())

    async def go():
        await asyncio.gather(*(bridge.run("tick") for _ in range(6)))

    run(go())
    assert peak == 2
    busy = guard.WebPodBridge(concurrency=2, timeout=5, cache_seconds=1, gate=_Gate(busy=True))
    with pytest.raises(PodctlError, match="内存紧张"):
        run(busy.run("ui", "dashboard"))


# -- 网页适配器：工作台按钮全覆盖 ----------------------------------------------


class FakeBridge:
    """按命令给引擎视图的假 podctl；记下每次的参数。"""

    def __init__(self, home: Path) -> None:
        self.calls: list[tuple[str, ...]] = []
        thumb = home / "thumbs" / "IMG00001.jpg"
        thumb.parent.mkdir(parents=True, exist_ok=True)
        thumb.write_bytes(_png())
        self.thumb = str(thumb)
        self.fail: set[tuple[str, str]] = set()

    def _image(self, label: str = "原图") -> dict:
        return {"path": self.thumb, "label": label}

    def _form(self, name: str, field: str, action: str, **params: Any) -> dict:
        return {"name": name, "input": {"name": field, "placeholder": "这次想要的方向（可选）"}, "submit": {"action": action, "label": "继续裂变", **params}}

    async def run(self, *args: str) -> dict:
        self.calls.append(args)
        head = tuple(args[:2])
        if head in self.fail:
            raise PodctlError("业务库连不上")
        if args[0] == "ui":
            return self._ui(args[1])
        if args[0] == "lookup":
            return {"card": {"header": {"title": {"tag": "plain_text", "content": f"{args[1]}｜1店"}, "template": "blue"}, "elements": [{"tag": "img", "img_key": "img_lookup", "alt": {"tag": "plain_text", "content": "图案"}}]}}
        if head == ("seed", "add"):
            return {"seed_id": "S07", "created": True}
        if args[0] == "temu":
            return {"message": "规格图在做，做好发给你"}
        if args[0] == "custom":
            return {"message": "定制在做，两三分钟后发给你"}
        if args[0] == "tick":
            return {"decision": "stop", "reason": "没有要做的"}
        return {"task_id": "BG0001", "picked": ["V0001"], "queued": [], "label": "S01 名字"}

    def _ui(self, view: str) -> dict:
        if view == "dashboard":
            return {
                "title": "POD 毛毯工作台",
                "lines": ["今天出了 3 张"],
                "progress": ["拆解中 1"],
                "next_steps": [{"text": "去选款", "actions": [{"action": "pod_reviews", "label": "去选款"}]}],
                "alerts": [],
                "open_reviews": 2,
                "notes": ["note"],
                "table_url": "https://example.feishu.cn/base/x",
            }
        if view == "reviews":
            item = {
                "review_id": "RV0001",
                "title": "IMG00001_羊驼",
                "lines": ["方向：换主体"],
                "images": [self._image(), self._image("候选")],
                "actions": [{"label": "选中", "decision": "approve", "style": "primary"}, {"label": "不要", "decision": "reject"}],
                "form": {"name": "fix_RV0001", "input": "note_RV0001", "decision": "needs_changes", "placeholder": "写清楚要改什么"},
            }
            return {"items": [item], "total": 1, "offset": 0, "limit": 3, "types": [], "type_counts": [{"type": "selection", "label": "选款", "count": 1}]}
        if view in ("daily", "timeline"):
            return {"title": "POD 日报", "lines": ["一行"]}
        if view in ("sales", "queue"):
            return {"title": f"POD {view}", "lines": ["一行"], "card": {"header": {"title": {"tag": "plain_text", "content": f"POD {view}"}, "template": "blue"}, "elements": [{"tag": "markdown", "content": "一行"}]}}
        if view == "gallery":
            return {"items": [{"asset_id": "IMG00001", "title": "IMG00001_羊驼", "lines": ["已选"], "images": [self._image()]}], "total": 1, "offset": 0, "limit": 3, "table_url": "https://example.feishu.cn/base/x"}
        if view == "directions":
            item = {"index": 1, "title": "换成恐龙", "lines": ["主体：猫 → 恐龙"], "keep": "构图", "section": "小变化", "checker": {"name": "pick_V0001", "checked": True}}
            return {
                "status": "proposed",
                "status_line": "待挑选",
                "lines": ["系列 F01"],
                "images": [self._image()],
                "items": [item],
                "batch_id": "B001",
                "form": {"name": "pick_B001", "submit": {"action": "pod_plan_confirm", "label": "按勾选的方向出图", "batch": "B001"}},
                "pick_actions": [{"action": "pod_plan_pick_all", "label": "全选", "batch": "B001", "on": 1}],
                "actions": [{"action": "pod_plan_reject", "label": "换一批", "batch": "B001"}],
            }
        if view == "history":
            return {"lines": ["S01"], "images": [self._image()], "groups": [{"head": "B001", "lines": ["V0001 已出完"]}], "nav": [], "form": self._form("plan_F01", "hint_F01", "pod_plan", family_id="F01")}
        if view == "tasks":
            item = {
                "title": "S01 名字",
                "lines": ["拆解 ✓"],
                "images": [self._image()],
                "form": self._form("plan_F01", "hint_F01", "pod_plan", family_id="F01", back="tasks"),
                "links": [{"url": "https://example.feishu.cn/base/x", "label": "候选表"}],
                "actions": [{"action": "pod_archive", "label": "归档", "seed": "S01"}],
            }
            return {"items": [item], "total": 1, "offset": 0, "limit": 4, "lines": ["进行中 1"], "actions": [], "nav": []}
        if view == "shelf":
            return {"items": [], "total": 0, "offset": 0, "limit": 4, "search": {"name": "shelf_search", "input": {"name": "shelf_q", "placeholder": "搜"}, "submit": {"action": "pod_shelf", "label": "搜索"}}}
        if view == "originals":
            return {"files": [{"asset_id": "IMG00001", "label": "IMG00001_羊驼", "path": self.thumb, "filename": "IMG00001_羊驼.png", "bytes": 10}], "refused": [{"asset_id": "IMG00002", "label": "IMG00002_熊", "reason": "还没出图"}]}
        raise AssertionError(f"没准备 ui {view}")


ACTION_VALUES: dict[str, dict[str, Any]] = {
    "pod_dashboard": {},
    "pod_reviews": {"offset": 0},
    "pod_decide": {"review_id": "RV0001", "decision": "approve"},
    "pod_tick": {},
    "pod_pause": {},
    "pod_resume": {},
    "pod_daily": {},
    "pod_sales": {},
    "pod_queue": {"person": "盘帅"},
    "pod_plan": {"family_id": "F01", "back": "tasks"},
    "pod_worker": {},
    "pod_trial_start": {},
    "pod_trial_stop": {},
    "pod_timeline": {},
    "pod_gallery": {"offset": 0},
    "pod_send_originals": {"asset_id": "IMG00001"},
    "pod_plan_view": {"batch": "B001"},
    "pod_plan_pick": {"batch": "B001", "variant": "V0001", "on": 1},
    "pod_plan_pick_all": {"batch": "B001", "on": 1},
    "pod_plan_confirm": {"batch": "B001"},
    "pod_plan_reject": {"batch": "B001"},
    "pod_history": {"family": "F01"},
    "pod_tasks": {"offset": 0},
    "pod_accept": {"seed": "S01"},
    "pod_dispatch": {"seed": "S01"},
    "pod_scenes": {"seed": "S01"},
    "pod_downloaded": {"seed": "S01", "batch": "B001"},
    "pod_shelf": {"offset": 0},
    "pod_archive": {"seed": "S01"},
    "pod_restore": {"seed": "S01", "back": "shelf"},
}


def _cards(pod_home: Path, viewer: Viewer = ALICE) -> tuple[web_cards.WebPodCards, FakeBridge]:
    bridge = FakeBridge(pod_home)
    return web_cards.WebPodCards(bridge=bridge, signer=FileSigner(lambda: [pod_home]), viewer=viewer), bridge


def _tags(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        if isinstance(node.get("tag"), str):
            found.add(node["tag"])
        for value in node.values():
            found |= _tags(value)
    elif isinstance(node, list):
        for item in node:
            found |= _tags(item)
    return found


def test_every_workbench_button_runs_through_the_web_adapter(pod_home: Path) -> None:
    assert set(ACTION_VALUES) | {"pod_enter_chat", "pod_return_chat"} == set(pod_cards.POD_CARD_ACTIONS)
    seen_tags: set[str] = set()
    for action, value in ACTION_VALUES.items():
        cards, bridge = _cards(pod_home)
        result = run(web_cards.run_action(cards, {"action": action, **value}, None))
        assert result["toast"]["type"] in ("info", "success"), (action, result)
        card = result.get("card")
        assert card and card.get("elements"), action
        assert card["header"]["template"] != "red", (action, card)
        seen_tags |= _tags(card)
        # 写操作记在登录人绑定的飞书账号名下
        for args in bridge.calls:
            if "--by" in args:
                assert args[args.index("--by") + 1] == "feishu:ou_alice", (action, args)
    assert seen_tags <= CARD_TAGS
    assert {"form", "input", "checker", "img", "column_set"} <= seen_tags


def test_web_cards_use_signed_local_thumbnails_and_download_links(pod_home: Path) -> None:
    cards, _bridge = _cards(pod_home)
    review = run(web_cards.run_action(cards, {"action": "pod_reviews"}, None))["card"]
    keys = [e["img_key"] for e in _walk(review) if e.get("tag") == "img"]
    assert keys and all(k.startswith(WEB_KEY_PREFIX) for k in keys)
    signer = cards._signer
    assert signer.verify(keys[0].removeprefix(WEB_KEY_PREFIX), "u-alice")[0].name == "IMG00001.jpg"
    gallery = run(web_cards.run_action(cards, {"action": "pod_send_originals", "asset_id": "IMG00001"}, None))["card"]
    notice = gallery["elements"][0]["content"]
    match = re.search(r"\[IMG00001_羊驼\]\(/api/fork/pod/files/([^?)]+)\?download=1\)", notice)
    assert match and signer.verify(match.group(1), "u-alice")[1] == "IMG00001_羊驼.png"
    assert "IMG00002_熊（还没出图）" in notice


def _walk(node: Any) -> list[dict]:
    out: list[dict] = []
    if isinstance(node, dict):
        out.append(node)
        for value in node.values():
            out += _walk(value)
    elif isinstance(node, list):
        for item in node:
            out += _walk(item)
    return out


def test_form_submissions_reach_the_engine_like_in_feishu(pod_home: Path) -> None:
    cards, bridge = _cards(pod_home)
    run(web_cards.run_action(cards, {"action": "pod_decide", "review_id": "RV0001", "decision": "needs_changes", "field": "note_RV0001"}, {"note_RV0001": "把猫换成狗"}))
    assert ("review", "decide", "RV0001", "--decision", "needs_changes", "--by", "feishu:ou_alice", "--note", "把猫换成狗") in bridge.calls
    run(web_cards.run_action(cards, {"action": "pod_plan_confirm", "batch": "B001"}, {"pick_V0002": True, "pick_V0001": "true", "pick_V0003": False}))
    assert ("directions", "confirm", "B001", "--by", "feishu:ou_alice", "--start", "--pick", "V0001,V0002") in bridge.calls
    run(web_cards.run_action(cards, {"action": "pod_plan", "family_id": "F01"}, {"hint_F01": "往海洋动物方向"}))
    assert ("plan", "--family", "F01", "--hint=往海洋动物方向", "--detach", "--notify") in bridge.calls


def test_chat_buttons_bindings_and_engine_errors(pod_home: Path) -> None:
    cards, _ = _cards(pod_home)
    assert run(web_cards.run_action(cards, {"action": "pod_enter_chat"}, None))["open_chat"] == "pod-blanket"
    assert "card" not in run(web_cards.run_action(cards, {"action": "pod_return_chat"}, None))
    assert run(web_cards.run_action(cards, {"action": "nope"}, None))["toast"]["type"] == "error"
    unbound, bridge = _cards(pod_home, ADMIN)
    assert run(web_cards.run_action(unbound, {"action": "pod_archive", "seed": "S01"}, None))["toast"]["content"] == web_cards.NEEDS_BINDING
    assert run(web_cards.run_action(unbound, {"action": "pod_tasks"}, None))["card"]["header"]["template"] == "blue"
    assert not any(args[0] == "shelf" for args in bridge.calls)
    broken, broken_bridge = _cards(pod_home)
    broken_bridge.fail.add(("ui", "tasks"))
    card = run(web_cards.run_action(broken, {"action": "pod_tasks"}, None))["card"]
    assert card["header"]["template"] == "red" and "业务库连不上" in json.dumps(card, ensure_ascii=False)


def test_engine_push_cards_only_use_supported_elements() -> None:
    if str(SKILL_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SKILL_SCRIPTS))
    from podflow import notify

    card = notify.pod_card(
        "新动销｜FLRP2384",
        ["一行"],
        alerts=["异常"],
        notes=["备注"],
        links=[("打开表格", "https://example.feishu.cn/base/x", "primary")],
        images=[("img_a", "图案")],
    )
    assert _tags(card) <= CARD_TAGS
    assert _tags(notify.group_card(card)) <= CARD_TAGS
    # 静态兜底：飞书工作台和引擎源码里写死的元素也都要认得（以后加了新元素，这里先拦住）
    sources = [REPO / "backend" / "app" / "channels" / "fork" / "pod_cards.py", *sorted((SKILL_SCRIPTS / "podflow").glob("*.py"))]
    literal = set()
    for source in sources:
        literal |= set(re.findall(r'"tag":\s*"([a-z_]+)"', source.read_text(encoding="utf-8")))
    assert literal <= CARD_TAGS, literal - CARD_TAGS


# -- 快捷命令、上传、照片定制 ---------------------------------------------------


def test_quick_commands_match_the_feishu_single_chat(pod_home: Path) -> None:
    cards, bridge = _cards(pod_home)
    lookup = run(web_cards.run_quick(cards, " FLRP2384 "))
    assert lookup["kind"] == pod_cards.QUICK_LOOKUP and lookup["card"]["header"]["title"]["content"] == "FLRP2384｜1店"
    assert ("lookup", "FLRP2384", "--card") in bridge.calls
    sizes = run(web_cards.run_quick(cards, "规格图 FLRP2384 JUHP2109"))
    assert sizes["kind"] == pod_cards.QUICK_SIZES
    assert ("temu", "listed", "sizes", "FLRP2384", "JUHP2109", "--deliver", "ou_alice", "--by", "feishu:ou_alice", "--detach") in bridge.calls
    run(web_cards.run_quick(cards, "定制 FLRP2384 50x60 Emma"))
    assert ("custom", "make", "FLRP2384", "--size=50x60", "--text=Emma", "--deliver", "ou_alice", "--by", "feishu:ou_alice", "--detach") in bridge.calls
    assert run(web_cards.run_quick(cards, "销量"))["kind"] == pod_cards.QUICK_SALES
    assert run(web_cards.run_quick(cards, "排队 盘帅"))["kind"] == pod_cards.QUICK_QUEUE
    help_card = run(web_cards.run_quick(cards, "今天天气怎么样"))
    assert help_card["kind"] is None and "这不是快捷命令" in help_card["card"]["elements"][0]["content"]
    unbound, unbound_bridge = _cards(pod_home, ADMIN)
    assert web_cards.NEEDS_BINDING in json.dumps(run(web_cards.run_quick(unbound, "规格图 FLRP2384"))["card"], ensure_ascii=False)
    assert not unbound_bridge.calls


def test_uploaded_reference_images_are_registered_like_feishu_images(pod_home: Path) -> None:
    cards, bridge = _cards(pod_home)
    result = run(web_cards.intake(cards, [io.BytesIO(_png()), io.BytesIO(b"not an image")], limit=20_000_000, first_position=3, total=4))
    assert result["created"] == ["S07"]
    assert result["failed"] == [{"position": 4, "reason": "不是图片或超过 20MB"}]
    add = next(args for args in bridge.calls if args[:2] == ("seed", "add"))
    assert add[2] == "--from-inbox" and add[3].startswith("web-") and add[3].endswith(".png")
    assert add[4:] == ("--uploader", "feishu:ou_alice", "--source-ref", "网页上传")
    assert ("seed", "analyze", "S07", "--detach", "--notify") in bridge.calls
    # inbox 和中转目录里都不留文件
    assert not list((pod_home / "inbox").glob("*")) and not list(web_cards.upload_dir().glob("*"))
    text = result["card"]["elements"][0]["content"]
    assert "已登记 **S07**" in text and "第 4 张图片登记失败" in text
    too_big = run(web_cards.intake(cards, [io.BytesIO(_png((64, 64)))], limit=100))
    assert too_big["created"] == [] and too_big["failed"]


def test_photo_custom_order_goes_to_the_engine_with_the_photo(pod_home: Path) -> None:
    cards, bridge = _cards(pod_home)
    result = run(web_cards.custom_photo(cards, "定制 LMT0084 40x50 Max", io.BytesIO(_png()), limit=20_000_000))
    args = next(a for a in bridge.calls if a[0] == "custom")
    photo = Path(args[args.index("--photo") + 1])
    assert args[:5] == ("custom", "make", "LMT0084", "--size=40x50", "--text=Max")
    assert args[-5:] == ("--deliver", "ou_alice", "--by", "feishu:ou_alice", "--detach")
    assert not photo.exists()
    assert "定制在做" in result["card"]["elements"][0]["content"]
    usage = run(web_cards.custom_photo(cards, "定制 LMT0084", io.BytesIO(_png()), limit=20_000_000))
    assert "定制 货号 尺寸 名字" in usage["card"]["elements"][0]["content"]


# -- 路由 --------------------------------------------------------------------


class _Principal:
    def __init__(self, user_id: str, is_admin: bool = False) -> None:
        self.user_id = user_id
        self.is_admin = is_admin


def _client(pod_home: Path, monkeypatch: pytest.MonkeyPatch, *, user: str | None = "u-alice", open_ids: dict[str, str] | None = None) -> tuple[TestClient, PodWebState, FakeBridge]:
    from deerflow_extension_api import EXTENSION_PRINCIPAL_RESOLVER_KEY, ExtensionPrincipal

    open_ids = {"u-alice": "ou_alice"} if open_ids is None else open_ids

    async def connections(self, user_id: str) -> list[dict]:
        open_id = open_ids.get(user_id)
        return [{"provider": "feishu", "status": "connected", "external_account_id": open_id}] if open_id else []

    monkeypatch.setattr(ViewerResolver, "_connections", connections)
    state = PodWebState(PodWebSettings())
    bridge = FakeBridge(pod_home)
    state.bridge = bridge  # type: ignore[assignment]

    async def image(key: str) -> tuple[bytes, str]:
        return b"\x89PNG-bytes", "image/png"

    monkeypatch.setattr(state.assets, "image", image)
    app = FastAPI()
    app.include_router(build_router(state))
    setattr(app.state, EXTENSION_PRINCIPAL_RESOLVER_KEY, lambda request: ExtensionPrincipal(user_id=user) if user else None)
    return TestClient(app), state, bridge


def test_routes_require_login_and_a_feishu_binding(pod_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    anon, _, _ = _client(pod_home, monkeypatch, user=None)
    assert anon.get("/api/fork/pod/me").status_code == 401
    stranger, _, _ = _client(pod_home, monkeypatch, user="u-stranger")
    assert stranger.get("/api/fork/pod/me").status_code == 403
    member, _, _ = _client(pod_home, monkeypatch)
    me = member.get("/api/fork/pod/me").json()
    assert me["open_id"] == "ou_alice" and me["bound"] and me["limits"]["upload_max_mb"] == 20


def test_feed_and_asset_routes(push_db: Path, pod_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = _client(pod_home, monkeypatch)
    body = client.get("/api/fork/pod/feed", params={"scope": "all"}).json()
    assert [item["title"] for item in body["items"]] == ["FLRP2384_规格图案.zip", "规格图案｜FLRP2384", "POD 动销｜12-07 18:00"]
    assert body["items"][0]["file"] == {"name": "FLRP2384_规格图案.zip", "size": 1234, "key": "file_alice"}
    assert body["items"][2]["content"]["elements"][0]["img_key"] == "img_group"
    assert client.get("/api/fork/pod/feed", params={"scope": "nope"}).status_code == 400
    assert client.get("/api/fork/pod/assets/image/img_group").content == b"\x89PNG-bytes"
    assert client.get("/api/fork/pod/assets/image/img_bob").status_code == 404
    assert client.get("/api/fork/pod/assets/image/../../etc").status_code == 404
    assert client.get("/api/fork/pod/assets/file/img_group").status_code == 404


def test_card_routes_and_local_files(pod_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, state, bridge = _client(pod_home, monkeypatch)
    card = client.get("/api/fork/pod/card/dashboard").json()["card"]
    assert card["header"]["title"]["content"] == "POD 毛毯工作台"
    reviews = client.post("/api/fork/pod/card/action", json={"value": {"action": "pod_reviews"}}).json()
    key = next(e["img_key"] for e in _walk(reviews["card"]) if e.get("tag") == "img")
    image = client.get(f"/api/fork/pod/files/{key.removeprefix(WEB_KEY_PREFIX)}")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg" and image.content.startswith(b"\x89PNG")
    assert image.headers["content-disposition"].startswith("inline")
    assert client.get("/api/fork/pod/files/forged.token").status_code == 404
    quick = client.post("/api/fork/pod/quick", json={"text": "FLRP2384"}).json()
    assert quick["card"]["header"]["title"]["content"] == "FLRP2384｜1店"
    # 查款卡里的飞书图片：发给谁谁能取
    assert client.get("/api/fork/pod/assets/image/img_lookup").status_code == 200
    upload = client.post("/api/fork/pod/intake", files=[("files", ("a.png", _png(), "image/png"))], data={"position": "2", "total": "3"})
    assert upload.json()["created"] == ["S07"]
    photo = client.post("/api/fork/pod/custom-photo", files={"photo": ("p.png", _png(), "image/png")}, data={"text": "定制 LMT0084 40x50 Max"})
    assert "定制在做" in json.dumps(photo.json(), ensure_ascii=False)
    assert any(args[0] == "custom" for args in bridge.calls)


def test_content_disposition_keeps_chinese_names() -> None:
    header = content_disposition("FLRP2384_规格图案.zip")
    assert header.startswith('attachment; filename="FLRP2384_____.zip"') and "filename*=UTF-8''FLRP2384_%E8%A7%84" in header
