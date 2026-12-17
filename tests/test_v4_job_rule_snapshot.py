from types import SimpleNamespace

from forwarding.rule_snapshot import snapshot_delivery_rule


def test_queued_job_keeps_target_and_client_mode_from_enqueue_time():
    rule = SimpleNamespace(
        id=7,
        use_bot=False,
        target_chat=SimpleNamespace(
            telegram_chat_id="-100-new",
            name="new target",
            username="new_target",
        ),
    )
    job = SimpleNamespace(target_peer="-100-original", use_bot=True)

    snapshot = snapshot_delivery_rule(rule, job)

    assert snapshot is not rule
    assert snapshot.use_bot is True
    assert snapshot.target_chat.telegram_chat_id == "-100-original"
    assert snapshot.target_chat.name == "-100-original"
    assert snapshot.target_chat.username is None
    assert rule.use_bot is False
    assert rule.target_chat.telegram_chat_id == "-100-new"
