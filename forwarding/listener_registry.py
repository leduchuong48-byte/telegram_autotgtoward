from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class _Registration:
    client: Any
    callback: Any
    event_filter: Any


class ListenerRegistry:
    """Owns Telethon handler registration for the full process lifetime."""

    def __init__(self) -> None:
        self._registrations: dict[str, _Registration] = {}

    @property
    def count(self) -> int:
        return len(self._registrations)

    def count_prefix(self, prefix: str) -> int:
        return sum(key.startswith(prefix) for key in self._registrations)

    def register(self, key: str, client, callback, event_filter) -> bool:
        current = self._registrations.get(key)
        candidate = _Registration(client, callback, event_filter)
        if current == candidate:
            return False
        if current is not None:
            current.client.remove_event_handler(current.callback, current.event_filter)
        client.add_event_handler(callback, event_filter)
        self._registrations[key] = candidate
        return True

    def unregister(self, key: str) -> bool:
        current = self._registrations.pop(key, None)
        if current is None:
            return False
        current.client.remove_event_handler(current.callback, current.event_filter)
        return True

    def unregister_all(self) -> None:
        for key in tuple(self._registrations):
            self.unregister(key)

    def unregister_prefix(self, prefix: str) -> None:
        for key in tuple(self._registrations):
            if key.startswith(prefix):
                self.unregister(key)

