import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def load_types():
    try:
        models = importlib.import_module("forwarding.models")
        store = importlib.import_module("storage.job_store")
        return models, store.ForwardJobStore
    except ModuleNotFoundError as exc:
        pytest.fail(f"v4 job store is not implemented: {exc}")


def make_spec(models):
    return models.ForwardJobSpec(
        rule_id=7,
        source_peer="-100123",
        target_peer="-100456",
        dedup_key="g:999",
        message_ids=(101, 102),
        use_bot=True,
    )


def make_distinct_spec(models, rule_id, dedup_key, message_id):
    return models.ForwardJobSpec(
        rule_id=rule_id,
        source_peer="-100123",
        target_peer="-100456",
        dedup_key=dedup_key,
        message_ids=(message_id,),
        use_bot=True,
    )


def test_job_is_unique_and_receipt_is_written_only_after_success(tmp_path):
    models, store_type = load_types()
    store = store_type(tmp_path / "forward.db", random_id_factory=lambda: 42)
    store.ensure_schema()
    spec = make_spec(models)

    first = store.enqueue(spec)
    duplicate = store.enqueue(spec)

    assert first.created is True
    assert duplicate.created is False
    assert store.has_receipt(spec.rule_id, spec.dedup_key) is False

    claimed = store.claim_next(datetime.now(UTC))
    assert claimed.id == first.job.id
    assert claimed.status == models.JobStatus.RUNNING
    assert claimed.attempt_count == 1
    assert claimed.random_ids == (42, 42)
    assert store.has_receipt(spec.rule_id, spec.dedup_key) is False

    store.mark_succeeded(claimed.id)

    assert store.get_job(claimed.id).status == models.JobStatus.SUCCEEDED
    assert store.has_receipt(spec.rule_id, spec.dedup_key) is True


def test_retry_job_is_not_claimed_before_next_attempt(tmp_path):
    models, store_type = load_types()
    store = store_type(tmp_path / "forward.db", random_id_factory=lambda: 9)
    store.ensure_schema()
    created = store.enqueue(make_spec(models)).job
    now = datetime.now(UTC)
    claimed = store.claim_next(now)
    retry_at = now + timedelta(minutes=3)

    store.mark_retry(claimed.id, "FLOOD_WAIT_180", retry_at)

    assert store.claim_next(now + timedelta(minutes=2)) is None
    retried = store.claim_next(retry_at)
    assert retried.id == created.id
    assert retried.attempt_count == 2
    assert retried.random_ids == (9, 9)


def test_primary_delivery_checkpoint_survives_retry(tmp_path):
    models, store_type = load_types()
    store = store_type(tmp_path / "forward.db")
    store.ensure_schema()
    job = store.enqueue(make_spec(models)).job

    assert job.primary_delivery_started is False
    assert job.primary_delivered is False

    store.mark_primary_delivery_started(job.id)
    store.mark_primary_delivered(job.id)

    persisted = store.get_job(job.id)
    assert persisted.primary_delivery_started is True
    assert persisted.primary_delivered is True


def test_manual_retry_resets_ambiguous_delivery_legs(tmp_path):
    models, store_type = load_types()
    store = store_type(tmp_path / "forward.db")
    store.ensure_schema()
    job = store.enqueue(make_spec(models)).job
    store.mark_primary_delivery_started(job.id)
    store.mark_push_delivery_started(job.id)
    store.mark_dead_letter(job.id, "ambiguous delivery")

    assert store.retry_job(job.id) is True

    retried = store.get_job(job.id)
    assert retried.primary_delivery_started is False
    assert retried.push_delivery_started is False


def test_claiming_preserves_order_per_rule_without_blocking_other_rules(tmp_path):
    models, store_type = load_types()
    store = store_type(tmp_path / "forward.db")
    store.ensure_schema()
    first = store.enqueue(make_distinct_spec(models, 7, "m:1", 1)).job
    second = store.enqueue(make_distinct_spec(models, 7, "m:2", 2)).job
    other = store.enqueue(make_distinct_spec(models, 8, "m:3", 3)).job
    now = datetime.now(UTC)

    first_claim = store.claim_next(now)
    other_claim = store.claim_next(now)

    assert first_claim.id == first.id
    assert other_claim.id == other.id
    assert store.claim_next(now) is None

    store.mark_succeeded(first.id)

    assert store.claim_next(now).id == second.id


def test_dead_letter_can_be_listed_and_requeued(tmp_path):
    models, store_type = load_types()
    store = store_type(tmp_path / "forward.db")
    store.ensure_schema()
    job = store.enqueue(make_spec(models)).job
    claimed = store.claim_next(datetime.now(UTC))
    store.mark_dead_letter(claimed.id, "permanent failure")

    stats = store.get_stats()
    dead_letters = store.list_jobs(models.JobStatus.DEAD_LETTER, limit=10)

    assert stats[models.JobStatus.DEAD_LETTER.value] == 1
    assert dead_letters[0].id == job.id
    assert dead_letters[0].last_error == "permanent failure"

    assert store.retry_job(job.id) is True
    assert store.get_job(job.id).status == models.JobStatus.RETRY


def test_rule_delete_and_backfill_reset_manage_durable_jobs():
    source = (ROOT / "web/app/routes/dashboard.py").read_text(encoding="utf-8")

    assert "ForwardJobRecord" in source
    assert "pending_job_count" in source
    assert "当前规则仍有待处理作业" in source
    assert "db_session.query(ForwardJobRecord)" in source
