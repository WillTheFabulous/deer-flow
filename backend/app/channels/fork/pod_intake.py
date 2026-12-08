"""POD 单聊只发图：网关直接登记参考图、拉起后台拆解，不经过人设。由 ForkFeishuChannel 混入（放在最前面）。

- 人设对话在同一会话里是串行的（每张图一轮，约 25 秒），后面的图在网关内存里排队，网关重启就丢。只发图时这里在
  ``_prepare_inbound`` 接管：逐张按自己那条消息的编号下载，``podctl seed add --uploader`` 登记，新登记的接着
  ``seed analyze --detach --notify``，几秒内回一张卡片列出编号。
- 只接管同时满足这些条件的：单聊、这个单聊存的人设为空或是 pod-blanket、已绑定、附件全是图片、正文除了 ``[image]``
  占位没有别的字、不是回复 / 话题 / 澄清问题的回答、装了 pod-blanket。其余照旧交给人设。
- 一张都没登记上（引擎报错、图都没下载下来）就交回人设，由人设按原流程处理；登记上了的部分失败写在卡片里。
- 下载的图先放进 pod-blanket 的 ``inbox``，``seed add`` 会把图复制进素材库，登记完就删掉这份。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.channels.feishu import FEISHU_MAX_INBOUND_FILE_BYTES
from app.channels.fork.inbound_batch import FILE_MESSAGE_ID_KEY
from app.channels.fork.pod_bridge import PodBridge, PodctlError, podctl_path
from app.channels.message_bus import RESOLVED_FROM_PENDING_CLARIFICATION_METADATA_KEY, InboundMessage, InboundMessageType, InboundReservation
from deerflow.config.paths import get_paths

logger = logging.getLogger(__name__)

POD_IMAGE_INTAKE = True
POD_INTAKE_CONCURRENCY = 2
INTAKE_SOURCE_REF = "飞书单聊上传"

_IMAGE_PLACEHOLDER_RE = re.compile(r"\[image\]")
_OPEN_ID_RE = re.compile(r"^ou_[A-Za-z0-9_-]+$")
_SEED_ID_RE = re.compile(r"^S(\d+)$")
_NAME_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]")
_NOT_INTAKE_KEYS = ("parent_id", "root_id", "thread_id", RESOLVED_FROM_PENDING_CLARIFICATION_METADATA_KEY)


@dataclass
class IntakeOutcome:
    """一批图的登记结果；位置从 1 数，和用户发图的顺序一致。"""

    total: int
    created: list[str] = field(default_factory=list)
    existing: list[str] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)
    failed: list[tuple[int, str]] = field(default_factory=list)
    not_started: list[tuple[str, str]] = field(default_factory=list)

    @property
    def handled(self) -> bool:
        return bool(self.created or self.existing)


def pod_inbox_dir() -> Path:
    """和 podctl 找数据目录的规则一致：PODFLOW_HOME，否则 $DEER_FLOW_HOME/pod-blanket。"""
    explicit = os.environ.get("PODFLOW_HOME")
    home = Path(explicit) if explicit else get_paths().base_dir / "pod-blanket"
    return home / "inbox"


def is_image_only(inbound: InboundMessage) -> bool:
    if inbound.msg_type != InboundMessageType.CHAT or not inbound.files:
        return False
    if not all(isinstance(f, dict) and isinstance(f.get("image_key"), str) and f["image_key"] for f in inbound.files):
        return False
    if _IMAGE_PLACEHOLDER_RE.sub("", inbound.text or "").strip():
        return False
    metadata = inbound.metadata or {}
    return not any(metadata.get(key) for key in _NOT_INTAKE_KEYS)


def image_ext(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"GIF8"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "img"


def compact_ids(seed_ids: list[str]) -> str:
    """连号写成 S336–S341，其余用顿号隔开。"""
    parts: list[str] = []
    run: list[tuple[int, str]] = []

    def close_run() -> None:
        if run:
            parts.append(run[0][1] if len(run) == 1 else f"{run[0][1]}–{run[-1][1]}")
            run.clear()

    for seed_id in dict.fromkeys(seed_ids):
        match = _SEED_ID_RE.match(seed_id)
        if match is None:
            close_run()
            parts.append(seed_id)
            continue
        number = int(match.group(1))
        if run and number != run[-1][0] + 1:
            close_run()
        run.append((number, seed_id))
    close_run()
    return "、".join(parts)


def _which(positions: list[int], total: int) -> str:
    return "图片" if total == 1 else f"第 {'、'.join(str(p) for p in positions)} 张图片"


def intake_reply(outcome: IntakeOutcome) -> str:
    lines: list[str] = []
    if outcome.created:
        count = f" 共 {len(outcome.created)} 张" if len(outcome.created) > 1 else ""
        lines.append(f"已登记 **{compact_ids(outcome.created)}**{count}，后台在拆解：拆完自动策划裂变方向、直接出图，约 25–35 分钟后开始出图，图出好进候选表。")
    if outcome.existing:
        lines.append(f"{compact_ids(outcome.existing)} 之前登记过同一张图，没有重复登记。")
    if outcome.missing:
        lines.append(f"{_which(outcome.missing, outcome.total)}没收到（下载失败或超过 20MB），请单独重发。")
    lines.extend(f"{_which([position], outcome.total)}登记失败（{reason}），请重发。" for position, reason in outcome.failed)
    lines.extend(f"{seed_id} 已登记，但拆解没开始（{reason}），可以说「{seed_id} 重新拆解」。" for seed_id, reason in outcome.not_started)
    if outcome.created:
        lines.append(f"要补来源或授权受限直接说，比如「{outcome.created[0]} 授权受限」。")
    return "\n\n".join(lines)


def _write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _remove_file(path: Path) -> None:
    path.unlink(missing_ok=True)


async def register_seed_image(bridge: PodBridge, path: Path, *, uploader: str, source_ref: str, position: int, outcome: IntakeOutcome) -> bool:
    """登记 inbox 里的一张图（登记完删掉这份）：新登记的接着在后台拆解，结果记进 outcome。飞书单聊和网页上传共用。
    登记上了（新登记，或之前登记过同一张图）返回 True。"""
    try:
        added = await bridge.run("seed", "add", "--from-inbox", path.name, "--uploader", uploader, "--source-ref", source_ref)
    except PodctlError as exc:
        outcome.failed.append((position, str(exc)))
        return False
    finally:
        await asyncio.to_thread(_remove_file, path)
    seed_id = str(added.get("seed_id") or "")
    if not _SEED_ID_RE.match(seed_id):
        outcome.failed.append((position, "引擎没有给编号"))
        return False
    if not added.get("created"):
        outcome.existing.append(seed_id)
        return True
    outcome.created.append(seed_id)
    try:
        await bridge.run("seed", "analyze", seed_id, "--detach", "--notify")
    except PodctlError as exc:
        outcome.not_started.append((seed_id, str(exc)))
    return True


class PodImageIntakeMixin:
    """覆盖上游 FeishuChannel._prepare_inbound（混入时放在最前面）。依赖宿主的 _pod / _pod_persona_chat /
    _resolve_identity / _add_reaction / _reply_card / _api_client / _GetMessageResourceRequest。"""

    async def _prepare_inbound(
        self,
        msg_id: str,
        inbound: InboundMessage,
        *,
        source_message_ids: list[str] | None = None,
        reservation: InboundReservation | None = None,
    ) -> None:
        handled = False
        try:
            if await self._pod_intake_wanted(inbound):
                handled = await self._pod_intake(msg_id, inbound, list(source_message_ids or [msg_id]))
        except asyncio.CancelledError:
            if reservation is not None:
                reservation.release()
            raise
        except Exception:
            logger.exception("[Feishu] pod intake failed, handing over to the persona: chat_id=%s anchor=%s", inbound.chat_id, msg_id)
        if handled:
            if reservation is not None:
                reservation.release()
            return
        await super()._prepare_inbound(msg_id, inbound, source_message_ids=source_message_ids, reservation=reservation)

    async def _pod_intake_wanted(self, inbound: InboundMessage) -> bool:
        if not (POD_IMAGE_INTAKE and is_image_only(inbound) and _OPEN_ID_RE.match(inbound.user_id or "")):
            return False
        if not self._pod_persona_chat(inbound.chat_id, inbound.user_id) or not podctl_path().is_file():
            return False
        identity = await self._resolve_identity(inbound.chat_id, inbound.user_id)
        return not identity.blocked

    def _pod_intake_slots(self) -> asyncio.Semaphore:
        slots = getattr(self, "_pod_intake_semaphore", None)
        if slots is None:
            slots = self._pod_intake_semaphore = asyncio.Semaphore(POD_INTAKE_CONCURRENCY)
        return slots

    async def _pod_intake(self, anchor: str, inbound: InboundMessage, source_ids: list[str]) -> bool:
        bridge: PodBridge = self._pod()
        outcome = IntakeOutcome(total=len(inbound.files))
        done: list[str] = []
        async with self._pod_intake_slots():
            await asyncio.gather(*(self._add_reaction(mid, "OK") for mid in dict.fromkeys(source_ids)))
            inbox = pod_inbox_dir()
            stamp = time.strftime("%Y%m%dT%H%M%S")
            for position, file in enumerate(inbound.files, start=1):
                message_id = file.get(FILE_MESSAGE_ID_KEY) or anchor
                data = await self._pod_intake_download(message_id, file["image_key"])
                if data is None:
                    outcome.missing.append(position)
                    continue
                name = f"feishu-{stamp}-{_NAME_TOKEN_RE.sub('', message_id)[-12:]}-{position}.{image_ext(data)}"
                path = inbox / name
                await asyncio.to_thread(_write_file, path, data)
                if await register_seed_image(bridge, path, uploader=f"feishu:{inbound.user_id}", source_ref=INTAKE_SOURCE_REF, position=position, outcome=outcome):
                    done.append(message_id)
        logger.info(
            "[Feishu] pod intake: chat_id=%s anchor=%s files=%d created=%s existing=%s missing=%s failed=%s not_started=%s",
            inbound.chat_id,
            anchor,
            outcome.total,
            outcome.created,
            outcome.existing,
            outcome.missing,
            outcome.failed,
            outcome.not_started,
        )
        if not outcome.handled:
            return False
        await asyncio.gather(*(self._add_reaction(mid, "DONE") for mid in dict.fromkeys(done)))
        try:
            await self._reply_card(anchor, intake_reply(outcome))
        except Exception:
            logger.warning("[Feishu] pod intake reply failed: chat_id=%s anchor=%s", inbound.chat_id, anchor, exc_info=True)
        return True

    async def _pod_intake_download(self, message_id: str, image_key: str) -> bytes | None:
        """按消息编号取图片原文件；失败、为空或超过 20MB 返回 None。"""
        if not self._api_client or not self._GetMessageResourceRequest:
            return None
        request = self._GetMessageResourceRequest.builder().message_id(message_id).file_key(image_key).type("image").build()
        try:
            response = await asyncio.to_thread(self._api_client.im.v1.message_resource.get, request)
        except Exception:
            logger.warning("[Feishu] pod intake download failed: message_id=%s", message_id, exc_info=True)
            return None
        if not response.success():
            logger.warning("[Feishu] pod intake download failed: message_id=%s code=%s msg=%s", message_id, response.code, response.msg)
            return None
        stream = getattr(response, "file", None)
        if stream is None:
            return None
        try:
            content = await asyncio.to_thread(stream.read, FEISHU_MAX_INBOUND_FILE_BYTES + 1)
        except Exception:
            logger.warning("[Feishu] pod intake read failed: message_id=%s", message_id, exc_info=True)
            return None
        if isinstance(content, bytearray | memoryview):
            content = bytes(content)
        if not isinstance(content, bytes) or not content or len(content) > FEISHU_MAX_INBOUND_FILE_BYTES:
            return None
        return content
