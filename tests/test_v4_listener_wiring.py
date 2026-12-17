from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_runtime_uses_explicit_listener_registry():
    listener_source = (ROOT / "message_listener.py").read_text(encoding="utf-8")
    handler_source = (ROOT / "web/app/core/handler_loader.py").read_text(
        encoding="utf-8"
    )

    assert "@user_client.on" not in listener_source
    assert "@bot_client.on" not in listener_source
    assert "listener_registry.register" in listener_source
    assert "listener_registry.register" in handler_source
    assert "process_forward_rule(" not in listener_source
    assert "claim_processed" not in listener_source
    assert "forwarding_runtime.enqueue" in listener_source
    assert "listener_registry.unregister_all" in (
        ROOT / "main.py"
    ).read_text(encoding="utf-8")


def test_canary_listener_uses_capture_only_handler():
    listener_source = (ROOT / "message_listener.py").read_text(encoding="utf-8")
    main_source = (ROOT / "main.py").read_text(encoding="utf-8")

    assert "capture_only" in listener_source
    assert "handle_forwarding_event" in listener_source
    assert "capture_only=not forwarding_mode.deliver_messages" in main_source
    assert "if not forwarding_mode.deliver_messages:" in main_source
    assert main_source.index("if not forwarding_mode.deliver_messages:") < main_source.index(
        "await register_all_handlers(current_bot)"
    )


def test_active_runtime_uses_multiple_durable_workers():
    worker_source = (ROOT / "forwarding/worker.py").read_text(encoding="utf-8")
    main_source = (ROOT / "main.py").read_text(encoding="utf-8")

    assert "self._tasks" in worker_source
    assert "concurrency" in worker_source
    assert "self._rule_locks" in worker_source
    assert "FORWARD_WORKER_CONCURRENCY" in main_source
