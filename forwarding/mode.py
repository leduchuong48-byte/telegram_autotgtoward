from __future__ import annotations

from enum import Enum


class ForwardingMode(str, Enum):
    DISABLED = "disabled"
    CANARY = "canary"
    ACTIVE = "active"

    @property
    def connect_telegram(self) -> bool:
        return self is not ForwardingMode.DISABLED

    @property
    def capture_events(self) -> bool:
        return self is not ForwardingMode.DISABLED

    @property
    def deliver_messages(self) -> bool:
        return self is ForwardingMode.ACTIVE


def get_forwarding_mode(raw: str | None = None) -> ForwardingMode:
    value = (raw or ForwardingMode.DISABLED.value).strip().lower()
    if not value:
        value = ForwardingMode.DISABLED.value
    try:
        return ForwardingMode(value)
    except ValueError as exc:
        supported = ", ".join(mode.value for mode in ForwardingMode)
        raise ValueError(
            f"FORWARDING_MODE must be one of: {supported}; got {raw!r}"
        ) from exc
