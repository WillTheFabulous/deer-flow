"""网页工作台与快捷命令：复用飞书工作台（pod_cards.PodCardsMixin）的卡片与按钮逻辑，只换收发这一层。

飞书里按钮回调先回 toast、再在后台 patch 原卡片；网页这边 ``_pod_async`` 只把渲染函数记下来，路由等它画完，
把新卡片和 toast 一起返回，浏览器原地换卡片。缩略图不传飞书，换成 ``web:<签名令牌>``（access.FileSigner）。
「发原图」改成给下载链接；「进入 POD 对话」交给前端打开 pod-blanket 新对话。操作人、看卡的人一律是登录人
绑定的飞书 open_id，引擎里记下的选中人、上传人和在飞书里点的一样。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from app.channels.feishu import FeishuChannel
from app.channels.fork.pod_bridge import PodBridge, PodctlError
from app.channels.fork.pod_cards import (
    BACKGROUND_NOTICE,
    CUSTOM_USAGE,
    POD_CARD_ACTIONS,
    POD_PERSONA,
    QUICK_CUSTOM,
    QUICK_SIZES,
    PodCardsMixin,
    _toast,
    build_pod_error_card,
    parse_custom_request,
)
from app.channels.fork.pod_intake import IntakeOutcome, image_ext, intake_reply, pod_inbox_dir, register_seed_image
from app.channels.fork.pod_web.access import WEB_KEY_PREFIX, FileSigner
from app.channels.fork.pod_web.identity import Viewer

logger = logging.getLogger(__name__)

FILES_PATH = "/api/fork/pod/files"
WEB_SOURCE_REF = "网页上传"
QUICK_MAX_CHARS = 500
# 不改业务库的按钮：没绑飞书的管理员也能点
READ_ACTIONS = frozenset(
    {
        "pod_dashboard",
        "pod_reviews",
        "pod_daily",
        "pod_sales",
        "pod_queue",
        "pod_plan_view",
        "pod_history",
        "pod_tasks",
        "pod_shelf",
        "pod_timeline",
        "pod_gallery",
    }
)
NEEDS_BINDING = "这一步要记在你的飞书账号名下：先在飞书机器人单聊里用 /connect 绑定，再刷新页面"
QUICK_HELP = (
    "这不是快捷命令。写法和飞书单聊一样：\n"
    "- 只发编号查款：货号（FLRP2384）、素材 IMG…、任务 S…、套图 SS…、批次 B…、Temu 商品 ID\n"
    "- 规格图：「规格图 FLRP2384」，几款一起「规格图 A B C」\n"
    "- 销量：「销量」「今日销量」「11-12 销量」\n"
    "- 排队：「排队」「我的排队」「排队 盘帅」\n"
    "- 定制：「定制 货号 尺寸 内容」，照片定制在下面传照片\n"
    "别的问题去「POD 对话」问人设。"
)


def text_card(text: str) -> dict[str, Any]:
    """和飞书渠道回纯文字时一样的卡片（只有一段 markdown）。"""
    return json.loads(FeishuChannel._build_card_content(text))


def as_card(result: dict[str, Any] | str) -> dict[str, Any]:
    return json.loads(result) if isinstance(result, str) else result


@dataclass
class WebActionContext:
    """网页按钮回调的上下文，字段和飞书的 CardActionContext 对得上（卡片逻辑只读这几个）。"""

    value: dict[str, Any]
    open_id: str | None
    form_value: dict[str, Any] | None = None
    chat_id: str = "web"
    message_id: str = "web"
    render: Callable[[], Awaitable[dict[str, Any]]] | None = None


class WebPodCards(PodCardsMixin):
    name = "web"

    def __init__(self, *, bridge: PodBridge, signer: FileSigner, viewer: Viewer) -> None:
        self._pod_bridge = bridge
        self._signer = signer
        self.viewer = viewer

    def _pod_is_p2p(self, chat_id: str | None, open_id: str | None) -> bool:
        return True

    def _pod_persona_chat(self, chat_id: str | None, open_id: str | None) -> bool:
        return True

    def _pod_guard(self, ctx: Any) -> dict[str, Any] | None:
        return None

    def _pod_async(self, ctx: Any, label: str, render: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        ctx.render = render
        return {"toast": _toast("info", f"{label}…")}

    @staticmethod
    def _build_card_content(text: str) -> str:
        return FeishuChannel._build_card_content(text)

    async def _pod_image_keys(self, paths: list[str]) -> dict[str, str]:
        user_id = self.viewer.user_id

        def sign_all() -> dict[str, str]:
            keys: dict[str, str] = {}
            for path in dict.fromkeys(paths):
                token = self._signer.sign(path, user_id)
                if token:
                    keys[path] = f"{WEB_KEY_PREFIX}{token}"
            return keys

        return await asyncio.to_thread(sign_all)

    async def _pod_send_originals(self, chat_id: str, asset_ids: list[str]) -> str:
        """「发原图」：网页给下载链接（文件名和飞书里收到的一样）。"""
        args = ["ui", "originals"]
        for asset_id in asset_ids:
            args += ["--asset", asset_id]
        result = await self._pod().run(*args)
        failed = [f"{r.get('label') or r['asset_id']}（{r['reason']}）" for r in result.get("refused") or []]
        links: list[str] = []
        for item in result.get("files") or []:
            label = item.get("label") or item["asset_id"]
            token = await asyncio.to_thread(self._signer.sign, item["path"], self.viewer.user_id, name=item.get("filename"))
            if token:
                links.append(f"[{label}]({FILES_PATH}/{token}?download=1)")
            else:
                failed.append(f"{label}（本机没有这张原图）")
        parts = []
        if links:
            parts.append(f"原图下载：{'、'.join(links)}")
        if failed:
            parts.append(f"没有原图：{'、'.join(failed)}")
        return "；".join(parts) or "没有可下载的原图"


async def render_card(render: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """和飞书原地 patch 卡片时一样：引擎报错画红卡，别的意外画「内部错误」。"""
    try:
        return await render()
    except PodctlError as exc:
        return build_pod_error_card(str(exc))
    except Exception:
        logger.exception("[PodWeb] rendering card failed")
        return build_pod_error_card("内部错误，请稍后重试")


async def dashboard(cards: WebPodCards) -> dict[str, Any]:
    return await render_card(lambda: cards._pod_dashboard_card(viewer=cards.viewer.open_id))


async def run_action(cards: WebPodCards, value: Any, form_value: Any) -> dict[str, Any]:
    """点了卡片上的按钮（或提交了卡片里的表单）：交给飞书工作台同名的 _card_action_*，返回 toast 和新卡片。"""
    action = value.get("action") if isinstance(value, dict) else None
    if not isinstance(action, str) or action not in POD_CARD_ACTIONS:
        return {"toast": _toast("error", "不认识的按钮：刷新一下页面")}
    if action == "pod_enter_chat":
        return {"toast": _toast("info", "正在打开 POD 对话…"), "open_chat": POD_PERSONA}
    if action == "pod_return_chat":
        return {"toast": _toast("info", "网页里在左侧的会话列表切换对话")}
    if action not in READ_ACTIONS and not cards.viewer.open_id:
        return {"toast": _toast("warning", NEEDS_BINDING)}
    ctx = WebActionContext(value=dict(value), open_id=cards.viewer.open_id, form_value=form_value if isinstance(form_value, dict) else None)
    try:
        result = getattr(cards, f"_card_action_{action}")(ctx) or {}
    except Exception:
        logger.exception("[PodWeb] card action %s failed", action)
        return {"toast": _toast("error", "处理失败，请重试")}
    out: dict[str, Any] = {"toast": result.get("toast")}
    if ctx.render is not None:
        out["card"] = await render_card(ctx.render)
    return out


async def run_quick(cards: WebPodCards, text: str) -> dict[str, Any]:
    """快捷命令：写法和飞书单聊一模一样（查款 / 规格图 / 销量 / 排队 / 定制），回同一张卡片。"""
    text = text.strip()[:QUICK_MAX_CHARS]
    open_id = cards.viewer.open_id
    quick = cards._pod_quick_command("web", open_id, text) if text else None
    if quick is None:
        return {"kind": None, "card": text_card(QUICK_HELP)}
    kind = quick[0]
    if kind in (QUICK_SIZES, QUICK_CUSTOM) and not open_id:
        return {"kind": kind, "card": text_card(NEEDS_BINDING)}
    card = as_card(await render_card(lambda: _quick_card(cards, quick)))
    return {"kind": kind, "card": card}


async def _quick_card(cards: WebPodCards, quick: tuple[str, str]) -> dict[str, Any]:
    return as_card(await cards._pod_quick_card(cards.viewer.open_id, quick, chat_id="web"))


# -- 上传（参考图登记 / 照片定制）-------------------------------------------------


def upload_dir() -> Path:
    """上传先落到这里（和 inbox 同一块盘），收完、认过是图再改名挪进 inbox：inbox 里不会出现写了一半的文件。"""
    return pod_inbox_dir().parent / "web-cache" / "uploads"


def _save(source: BinaryIO, dest: Path, limit: int) -> str | None:
    """边读边写，超过 limit 字节或不是图片就删掉返回 None；是图片返回扩展名。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    head = b""
    with dest.open("wb") as out:
        while chunk := source.read(1 << 20):
            if not head:
                head = chunk[:16]
            size += len(chunk)
            if size > limit:
                break
            out.write(chunk)
    ext = image_ext(head)
    if size == 0 or size > limit or ext == "img":
        dest.unlink(missing_ok=True)
        return None
    return ext


async def save_image(source: BinaryIO, limit: int) -> Path | None:
    temp = upload_dir() / f".{uuid.uuid4().hex}.part"
    ext = await asyncio.to_thread(_save, source, temp, limit)
    if ext is None:
        return None
    final = temp.with_name(f"web-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}.{ext}")
    await asyncio.to_thread(temp.replace, final)
    return final


def _move(path: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    path.replace(dest)


async def intake(cards: WebPodCards, sources: list[BinaryIO], *, limit: int, first_position: int = 1, total: int | None = None) -> dict[str, Any]:
    """网页传的参考图：和飞书单聊只发图一样登记、拉起后台拆解，回同一段说明（几张一起传时由前端逐张传、合起来看）。"""
    open_id = cards.viewer.open_id
    if not open_id:
        return {"created": [], "existing": [], "card": text_card(NEEDS_BINDING)}
    outcome = IntakeOutcome(total=total or len(sources))
    for offset, source in enumerate(sources):
        position = first_position + offset
        saved = await save_image(source, limit)
        if saved is None:
            outcome.failed.append((position, f"不是图片或超过 {limit // 1_000_000}MB"))
            continue
        target = pod_inbox_dir() / saved.name
        await asyncio.to_thread(_move, saved, target)
        await register_seed_image(cards._pod(), target, uploader=f"feishu:{open_id}", source_ref=WEB_SOURCE_REF, position=position, outcome=outcome)
    text = intake_reply(outcome) or "没有登记上的图"
    return {
        "created": outcome.created,
        "existing": outcome.existing,
        "failed": [{"position": p, "reason": r} for p, r in outcome.failed],
        "not_started": [{"seed_id": s, "reason": r} for s, r in outcome.not_started],
        "card": text_card(text),
    }


async def custom_photo(cards: WebPodCards, text: str, source: BinaryIO, *, limit: int) -> dict[str, Any]:
    """照片定制：照片 +「定制 货号 尺寸 名字」，和飞书里图文一起发给人设一样交引擎（custom make --photo），做好只发给本人。"""
    open_id = cards.viewer.open_id
    if not open_id:
        return {"card": text_card(NEEDS_BINDING)}
    ref = parse_custom_request(text.strip())
    if not ref:
        return {"card": text_card(f"照片定制要写「定制 货号 尺寸 名字」。\n{CUSTOM_USAGE}")}
    code, size, content = json.loads(ref)
    photo = await save_image(source, limit)
    if photo is None:
        return {"card": text_card(f"照片没收到：要 PNG / JPG / GIF / WEBP，不超过 {limit // 1_000_000}MB")}
    args = ["custom", "make", code, f"--size={size}"]
    if content:
        args.append(f"--text={content}")
    args += ["--photo", str(photo), "--deliver", open_id, "--by", f"feishu:{open_id}", "--detach"]
    try:
        result = await cards._pod().run(*args)
        message = str(result.get("message") or BACKGROUND_NOTICE)
    except PodctlError as exc:
        message = f"定制 {code}：{exc}"
    finally:
        await asyncio.to_thread(photo.unlink, missing_ok=True)
    return {"card": text_card(message)}
