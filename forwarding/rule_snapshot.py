from __future__ import annotations

from types import SimpleNamespace


class DeliveryRuleSnapshot:
    def __init__(self, rule, job) -> None:
        self._rule = rule
        self.use_bot = bool(job.use_bot)
        self.target_chat = SimpleNamespace(
            telegram_chat_id=str(job.target_peer),
            name=str(job.target_peer),
            username=None,
        )

    def __getattr__(self, name):
        return getattr(self._rule, name)


def snapshot_delivery_rule(rule, job):
    """Keep routing fields captured by the durable job immutable at delivery time."""
    return DeliveryRuleSnapshot(rule, job)
