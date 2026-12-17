from __future__ import annotations

import asyncio
import logging

from sqlalchemy.orm import joinedload
from telethon.tl.types import Channel

from filters.process import process_forward_rule
from forwarding.event import QueuedMessageEvent
from forwarding.rule_snapshot import snapshot_delivery_rule
from handlers import user_handler
from models.models import ForwardRule, get_session


logger = logging.getLogger(__name__)


class TelegramJobProcessor:
    def __init__(self, user_client, bot_client) -> None:
        self._user_client = user_client
        self._bot_client = bot_client
        self._rule_locks: dict[int, asyncio.Lock] = {}

    async def __call__(self, job):
        lock = self._rule_locks.setdefault(job.rule_id, asyncio.Lock())
        async with lock:
            return await self._process_job(job)

    async def _process_job(self, job):
        session = get_session()
        try:
            rule = (
                session.query(ForwardRule)
                .options(
                    joinedload(ForwardRule.source_chat),
                    joinedload(ForwardRule.target_chat),
                )
                .filter(ForwardRule.id == job.rule_id)
                .first()
            )
            if not rule or not rule.enable_rule:
                return {
                    "ok": False,
                    "stop_reason": "filter_chain_blocked",
                    "stop_reason_detail": "rule missing or disabled",
                }

            rule = snapshot_delivery_rule(rule, job)

            source_peer = self._parse_peer(job.source_peer)
            message = await self._user_client.get_messages(
                source_peer, ids=job.message_ids[0]
            )
            if not message:
                return {
                    "ok": False,
                    "stop_reason": "forward_failed",
                    "stop_reason_detail": "source message is unavailable",
                }

            event = QueuedMessageEvent(message, self._user_client, source_peer, job)
            if event.sender is None:
                try:
                    event._sender = await message.get_sender()
                except Exception as exc:
                    logger.debug("无法加载队列消息发送者 %s: %s", job.id, exc)
            delivery_client = self._user_client
            if job.use_bot:
                delivery_client = self._bot_client
                # A bot can receive a queued job from the user session but still
                # lack the source entity required by forwardMessages. Preflight
                # the source and fall back before any delivery checkpoint starts.
                try:
                    bot_source = await self._bot_client.get_entity(source_peer)
                    if not isinstance(bot_source, Channel):
                        raise ValueError('private/basic-chat message IDs are account-specific')
                    bot_message = await self._bot_client.get_messages(source_peer, ids=job.message_ids[0])
                    if bot_message is None or not getattr(bot_message, 'message', None) and not getattr(bot_message, 'media', None):
                        raise ValueError('bot cannot read the source message')
                except Exception as exc:
                    logger.warning(
                        "Bot 无法读取源消息 %s，使用用户客户端且保留完整规则处理: %s",
                        source_peer,
                        exc,
                    )
                    delivery_client = self._user_client
            if job.use_bot:
                return await process_forward_rule(
                    delivery_client, event, str(source_peer), rule
                )
            return await user_handler.process_forward_rule(
                delivery_client, event, str(source_peer), rule
            )
        finally:
            session.close()

    @staticmethod
    def _parse_peer(value: str):
        stripped = str(value).strip()
        try:
            return int(stripped)
        except ValueError:
            return stripped


class ForwardingWorker:
    def __init__(
        self,
        runtime,
        processor,
        idle_seconds: float = 0.5,
        concurrency: int = 4,
    ) -> None:
        self._runtime = runtime
        self._processor = processor
        self._idle_seconds = idle_seconds
        self._concurrency = max(1, int(concurrency))
        self._tasks: list[asyncio.Task] = []

    @property
    def running(self) -> bool:
        return any(not task.done() for task in self._tasks)

    def start(self) -> None:
        if self.running:
            return
        self._tasks = [
            asyncio.create_task(self._run(), name=f"forwarding-worker-{index + 1}")
            for index in range(self._concurrency)
        ]

    async def stop(self) -> None:
        if not self._tasks:
            return
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    async def _run(self) -> None:
        while True:
            try:
                job = await self._runtime.run_once(self._processor)
                if job is None:
                    await asyncio.sleep(self._idle_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("forwarding worker iteration failed")
                await asyncio.sleep(self._idle_seconds)
