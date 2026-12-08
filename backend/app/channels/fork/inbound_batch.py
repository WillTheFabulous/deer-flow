"""飞书一次发多张图：按停顿合并成一条入站消息，每张图用它所在那条消息的编号下载。由 ForkFeishuChannel 混入。

- 电脑版飞书一次发 N 张图，到机器人这边是 N 条单图消息（间隔 0.2–0.5 秒）。上游从一批的第一条消息起按 0.75 秒的
  固定窗口合并（每批约 3 张、各跑一轮 agent），而且整批都用第一条消息的编号下载，其余的图飞书报
  234003「File not in msg.」，agent 只看到 ``Failed to obtain the [image]``。
- 这里改成：停顿不超过 ``FORK_INBOUND_BATCH_QUIET_SECONDS`` 就续进同一批，一批最长 ``FORK_INBOUND_BATCH_MAX_SPAN_SECONDS``、
  最多 ``FORK_INBOUND_BATCH_MAX_FILES`` 个文件；合并时每个文件记下自己的消息编号（``FILE_MESSAGE_ID_KEY``），下载时用它。
- 下载失败的那个文件，正文里换成「第 k 张图片没收到…请重发」，让 agent 能照实告诉用户。
- 哪些消息能合并（顶层、只有一个图片或文件、不是回复 / 话题）仍由上游 ``_is_batchable_file_inbound`` 判断。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.channels.message_bus import InboundMessage
from deerflow.config.paths import VIRTUAL_PATH_PREFIX

logger = logging.getLogger(__name__)

FORK_INBOUND_BATCH_QUIET_SECONDS = 2.0
FORK_INBOUND_BATCH_MAX_SPAN_SECONDS = 15.0
FORK_INBOUND_BATCH_MAX_FILES = 30

FILE_MESSAGE_ID_KEY = "message_id"

_KIND_WORDS = {"image": ("张", "图片"), "file": ("个", "文件")}


def missing_file_note(kind: str, position: int, total: int) -> str:
    """下载失败的文件在正文里的说明；position / total 按同类文件（图片 / 文件）分别计数。"""
    unit, label = _KIND_WORDS.get(kind, _KIND_WORDS["file"])
    which = f"第 {position} {unit}{label}" if total > 1 else label
    return f"[{which}没收到（下载失败或超过 20MB），请重发]"


def _extendable(batch: dict[str, Any], now: float, incoming: int) -> bool:
    return now - batch["last_at"] <= FORK_INBOUND_BATCH_QUIET_SECONDS and now - batch["created_at"] <= FORK_INBOUND_BATCH_MAX_SPAN_SECONDS and len(batch["inbound"].files) + incoming <= FORK_INBOUND_BATCH_MAX_FILES


def _due_at(batch: dict[str, Any]) -> float:
    return min(batch["last_at"] + FORK_INBOUND_BATCH_QUIET_SECONDS, batch["created_at"] + FORK_INBOUND_BATCH_MAX_SPAN_SECONDS)


class FeishuInboundBatchMixin:
    """覆盖上游 FeishuChannel 的单文件消息合并与附件下载（混入时放在 FeishuChannel 前面）。"""

    def _queue_file_inbound_batch(self, msg_id: str, inbound: InboundMessage) -> bool:
        for file in inbound.files:
            if isinstance(file, dict):
                file.setdefault(FILE_MESSAGE_ID_KEY, msg_id)
        key = self._pending_key(inbound.chat_id, inbound.user_id)
        closed: dict[str, Any] | None = None

        with self._thread_lock:
            batch = self._pending_inbound_batches.get(key)
            now = time.time()
            if batch is not None and _extendable(batch, now, len(inbound.files)):
                batch["message_ids"].append(msg_id)
                batch["text_parts"].append(inbound.text)
                batch["last_at"] = now
                batched = batch["inbound"]
                batched.text = "\n\n".join(part for part in batch["text_parts"] if part)
                batched.files.extend(inbound.files)
                batched.metadata["batched_message_ids"] = list(batch["message_ids"])
                logger.info(
                    "[Feishu] batched inbound file message: chat_id=%s user_id=%s anchor=%s msg_id=%s files=%d",
                    inbound.chat_id,
                    inbound.user_id,
                    batch["anchor_message_id"],
                    msg_id,
                    len(batched.files),
                )
                return True

            # 停顿太久或这一批满了：旧批次当场交出，等它的那个 flush 协程看到锚点变了会直接退出
            closed = batch
            self._pending_inbound_batches[key] = {
                "anchor_message_id": msg_id,
                "created_at": now,
                "last_at": now,
                "inbound": inbound,
                "message_ids": [msg_id],
                "text_parts": [inbound.text],
            }
            inbound.metadata["batched_message_ids"] = [msg_id]

        if closed is not None:
            self._schedule_prepare_inbound(closed["anchor_message_id"], closed["inbound"], source_message_ids=list(closed["message_ids"]))
        self._schedule_batch_flush(key, msg_id)
        return True

    async def _flush_pending_inbound_batch_after(self, key: tuple[str, str], anchor_message_id: str) -> None:
        while True:
            with self._thread_lock:
                batch = self._pending_inbound_batches.get(key)
                if not batch or batch["anchor_message_id"] != anchor_message_id:
                    return
                delay = _due_at(batch) - time.time()
            if delay <= 0:
                break
            await asyncio.sleep(delay)

        popped = self._pop_pending_inbound_batch(key, anchor_message_id=anchor_message_id)
        if not popped:
            return
        anchor_message_id, inbound, source_message_ids = popped
        reservation = self._reserve_inbound(inbound)
        if reservation is None:
            return
        logger.info(
            "[Feishu] flushing inbound file batch: chat_id=%s user_id=%s anchor=%s messages=%d files=%d",
            inbound.chat_id,
            inbound.user_id,
            anchor_message_id,
            len(source_message_ids),
            len(inbound.files),
        )
        await self._prepare_inbound(anchor_message_id, inbound, source_message_ids=source_message_ids, reservation=reservation)

    async def receive_file(self, msg: InboundMessage, thread_id: str, *, user_id: str | None = None) -> InboundMessage:
        if not msg.thread_ts or not msg.files:
            return await super().receive_file(msg, thread_id, user_id=user_id)

        entries: list[tuple[dict[str, Any], str, str]] = []
        for file in msg.files:
            if not isinstance(file, dict):
                continue
            if file.get("image_key"):
                entries.append((file, "image", file["image_key"]))
            elif file.get("file_key"):
                entries.append((file, "file", file["file_key"]))
        totals = {kind: sum(1 for _, k, _ in entries if k == kind) for kind in ("image", "file")}
        positions = dict.fromkeys(totals, 0)

        text = msg.text
        search_from = 0
        for file, kind, resource_key in entries:
            positions[kind] += 1
            message_id = file.get(FILE_MESSAGE_ID_KEY) or msg.thread_ts
            replacement = await self._receive_single_file(message_id, resource_key, kind, thread_id, user_id=user_id)
            if not replacement.startswith(f"{VIRTUAL_PATH_PREFIX}/"):
                replacement = missing_file_note(kind, positions[kind], totals[kind])
            placeholder = f"[{kind}]"
            idx = text.find(placeholder, search_from)
            if idx < 0:
                continue
            text = f"{text[:idx]}{replacement}{text[idx + len(placeholder) :]}"
            search_from = idx + len(replacement)
        msg.text = text
        return msg
