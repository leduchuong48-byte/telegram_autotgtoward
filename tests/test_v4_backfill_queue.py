from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _run_backfill_source() -> str:
    source = (ROOT / "managers/backfill_manager.py").read_text(encoding="utf-8")
    return source.split("async def run_backfill(", 1)[1].split(
        "async def run_video_forward(", 1
    )[0]


def test_standard_backfill_only_enqueues_durable_jobs():
    source = _run_backfill_source()

    assert "get_forwarding_runtime()" in source
    assert "forwarding_runtime.enqueue(rule, event)" in source
    assert "await process_forward_rule" not in source
    assert "await user_handler.process_forward_rule" not in source
    assert "claim_processed" not in source
    assert "is_processed" not in source


def test_backfill_progress_describes_queued_work_not_completed_delivery():
    source = _run_backfill_source()

    assert "已入队" in source
