from datetime import UTC, datetime
from types import SimpleNamespace
import asyncio

import pytest

from forwarding.runtime import ForwardingRuntime
from storage.job_store import ForwardJobStore


def make_rule():
    return SimpleNamespace(
        id=12,
        use_bot=True,
        target_chat=SimpleNamespace(telegram_chat_id="-100200"),
    )


def make_event(message_id=55, grouped_id=None):
    return SimpleNamespace(
        chat_id=-100100,
        message=SimpleNamespace(id=message_id, grouped_id=grouped_id),
    )


@pytest.mark.asyncio
async def test_successful_job_writes_receipt(tmp_path):
    store = ForwardJobStore(tmp_path / "forward.db", random_id_factory=lambda: 4)
    store.ensure_schema()
    runtime = ForwardingRuntime(store, clock=lambda: datetime.now(UTC))
    enqueue = runtime.enqueue(make_rule(), make_event())

    async def processor(job):
        assert job.id == enqueue.job.id
        return {"ok": True}

    outcome = await runtime.run_once(processor)

    assert outcome.status.value == "succeeded"
    assert store.has_receipt(12, "m:55") is True


@pytest.mark.asyncio
async def test_filtered_job_is_terminal_without_retry(tmp_path):
    store = ForwardJobStore(tmp_path / "forward.db")
    store.ensure_schema()
    runtime = ForwardingRuntime(store, clock=lambda: datetime.now(UTC))
    runtime.enqueue(make_rule(), make_event())

    async def processor(job):
        return {"ok": False, "stop_reason": "media_type"}

    outcome = await runtime.run_once(processor)

    assert outcome.status.value == "rejected"
    assert store.has_receipt(12, "m:55") is False
    assert store.claim_next(datetime.now(UTC)) is None


@pytest.mark.asyncio
async def test_forward_failure_is_retried_without_receipt(tmp_path):
    now = datetime.now(UTC)
    store = ForwardJobStore(tmp_path / "forward.db")
    store.ensure_schema()
    runtime = ForwardingRuntime(store, clock=lambda: now, base_retry_seconds=10)
    enqueue = runtime.enqueue(make_rule(), make_event())

    async def processor(job):
        return {
            "ok": False,
            "stop_reason": "forward_failed",
            "stop_reason_detail": "temporary telegram error",
        }

    outcome = await runtime.run_once(processor)

    job = store.get_job(enqueue.job.id)
    assert outcome.status.value == "retry"
    assert job.status.value == "retry"
    assert job.next_attempt_at > now
    assert store.has_receipt(12, "m:55") is False


def test_duplicate_event_does_not_create_second_job(tmp_path):
    store = ForwardJobStore(tmp_path / "forward.db")
    store.ensure_schema()
    runtime = ForwardingRuntime(store)

    first = runtime.enqueue(make_rule(), make_event(grouped_id=900))
    duplicate = runtime.enqueue(make_rule(), make_event(56, grouped_id=900))

    assert first.created is True
    assert duplicate.created is False
    assert duplicate.job.id == first.job.id


@pytest.mark.asyncio
async def test_cancelled_worker_returns_claimed_job_to_retry(tmp_path):
    store = ForwardJobStore(tmp_path / "forward.db")
    store.ensure_schema()
    runtime = ForwardingRuntime(store)
    enqueue = runtime.enqueue(make_rule(), make_event())
    started = asyncio.Event()

    async def processor(job):
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(runtime.run_once(processor))
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    job = store.get_job(enqueue.job.id)
    assert job.status.value == "retry"
    assert job.last_error == "worker cancelled"


@pytest.mark.asyncio
async def test_post_delivery_retry_keeps_primary_delivery_checkpoint(tmp_path):
    now = datetime.now(UTC)
    store = ForwardJobStore(tmp_path / "forward.db")
    store.ensure_schema()
    runtime = ForwardingRuntime(store, clock=lambda: now, base_retry_seconds=0)
    enqueue = runtime.enqueue(make_rule(), make_event())
    attempts = 0

    async def processor(job):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            store.mark_primary_delivered(job.id)
            return {
                "ok": False,
                "stop_reason": "push_failed",
                "stop_reason_detail": "temporary push failure",
            }
        assert job.primary_delivered is True
        return {"ok": True}

    first = await runtime.run_once(processor)
    second = await runtime.run_once(processor)

    assert first.status.value == "retry"
    assert second.status.value == "succeeded"
    assert store.get_job(enqueue.job.id).primary_delivered is True
    assert attempts == 2


@pytest.mark.asyncio
async def test_ambiguous_delivery_is_dead_lettered_without_automatic_retry(tmp_path):
    store = ForwardJobStore(tmp_path / "forward.db")
    store.ensure_schema()
    runtime = ForwardingRuntime(store)
    enqueue = runtime.enqueue(make_rule(), make_event())

    async def processor(job):
        return {
            "ok": False,
            "stop_reason": "delivery_ambiguous",
            "stop_reason_detail": "delivery started without checkpoint",
        }

    outcome = await runtime.run_once(processor)

    assert outcome.status.value == "dead_letter"
    assert store.claim_next(datetime.now(UTC)) is None
