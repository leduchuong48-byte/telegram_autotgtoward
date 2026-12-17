from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Awaitable, Callable

from forwarding.models import ForwardJob, ForwardJobSpec, JobStatus


TERMINAL_REJECTION_REASONS = {
    "keyword",
    "media_type",
    "media_size",
    "media_duration",
    "extension",
    "ai_blocked",
    "filter_chain_blocked",
    "download_policy",
    "unsupported_media",
}

AMBIGUOUS_DELIVERY_REASONS = {
    "delivery_ambiguous",
    "push_delivery_ambiguous",
}


class ForwardingRuntime:
    def __init__(
        self,
        store,
        clock: Callable[[], datetime] | None = None,
        base_retry_seconds: int = 5,
        max_attempts: int = 5,
        processing_timeout_seconds: int | None = None,
    ) -> None:
        self.store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._base_retry_seconds = base_retry_seconds
        self._max_attempts = max_attempts
        self._processing_timeout_seconds = processing_timeout_seconds or max(
            60, int(os.getenv("FORWARD_JOB_TIMEOUT_SECONDS", "900"))
        )

    def enqueue(self, rule, event):
        message = event.message
        grouped_id = getattr(message, "grouped_id", None)
        dedup_key = f"g:{grouped_id}" if grouped_id else f"m:{message.id}"
        return self.store.enqueue(
            ForwardJobSpec(
                rule_id=int(rule.id),
                source_peer=str(event.chat_id),
                target_peer=str(rule.target_chat.telegram_chat_id),
                dedup_key=dedup_key,
                message_ids=(int(message.id),),
                use_bot=bool(rule.use_bot),
            )
        )

    async def run_once(
        self, processor: Callable[[ForwardJob], Awaitable[object]]
    ) -> ForwardJob | None:
        job = self.store.claim_next(self._clock())
        if job is None:
            return None

        try:
            raw_result = await asyncio.wait_for(
                processor(job), timeout=self._processing_timeout_seconds
            )
        except asyncio.TimeoutError:
            return self._retry_or_dead_letter(
                job,
                f"forward job timed out after {self._processing_timeout_seconds}s",
                None,
            )
        except asyncio.CancelledError:
            self.store.mark_retry(job.id, "worker cancelled", self._clock())
            raise
        except Exception as exc:
            return self._retry_or_dead_letter(job, str(exc), None)

        ok, reason, detail, flood_wait = self._normalize_result(raw_result)
        if ok:
            self.store.mark_succeeded(job.id)
        elif reason in TERMINAL_REJECTION_REASONS:
            self.store.mark_rejected(job.id, detail or reason)
        elif reason in AMBIGUOUS_DELIVERY_REASONS:
            self.store.mark_dead_letter(job.id, detail or reason)
        else:
            self._retry_or_dead_letter(job, detail or reason or "forward failed", flood_wait)
        return self.store.get_job(job.id)

    def _retry_or_dead_letter(
        self, job: ForwardJob, error: str, flood_wait: int | None
    ) -> ForwardJob:
        if job.attempt_count >= self._max_attempts:
            self.store.mark_dead_letter(job.id, error)
        else:
            delay = flood_wait or min(
                3600,
                self._base_retry_seconds * (2 ** max(0, job.attempt_count - 1)),
            )
            self.store.mark_retry(
                job.id,
                error,
                self._clock() + timedelta(seconds=delay),
            )
        return self.store.get_job(job.id)

    @staticmethod
    def _normalize_result(result) -> tuple[bool, str | None, str, int | None]:
        if isinstance(result, dict):
            return (
                bool(result.get("ok")),
                result.get("stop_reason"),
                result.get("stop_reason_detail") or "",
                result.get("flood_wait_seconds"),
            )
        if isinstance(result, tuple):
            ok = bool(result[0]) if result else False
            flood_wait = result[1] if len(result) > 1 else None
            return ok, None, "", flood_wait
        return bool(result), None, "", None
