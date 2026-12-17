import importlib

import pytest


def load_registry():
    try:
        return importlib.import_module("forwarding.listener_registry").ListenerRegistry
    except ModuleNotFoundError as exc:
        pytest.fail(f"v4 listener registry is not implemented: {exc}")


class FakeClient:
    def __init__(self):
        self.added = []
        self.removed = []

    def add_event_handler(self, callback, event_filter):
        self.added.append((callback, event_filter))

    def remove_event_handler(self, callback, event_filter):
        self.removed.append((callback, event_filter))


def test_registering_same_listener_twice_is_idempotent():
    registry = load_registry()()
    client = FakeClient()
    callback = object()
    event_filter = object()

    assert registry.register("user_messages", client, callback, event_filter) is True
    assert registry.register("user_messages", client, callback, event_filter) is False
    assert client.added == [(callback, event_filter)]


def test_replacing_client_unregisters_previous_listener():
    registry = load_registry()()
    old_client = FakeClient()
    new_client = FakeClient()
    old_callback = object()
    old_filter = object()
    new_callback = object()
    new_filter = object()

    registry.register("user_messages", old_client, old_callback, old_filter)
    registry.register("user_messages", new_client, new_callback, new_filter)

    assert old_client.removed == [(old_callback, old_filter)]
    assert new_client.added == [(new_callback, new_filter)]
    assert registry.count == 1

