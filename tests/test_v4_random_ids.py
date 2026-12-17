import importlib

import pytest


def load_builder():
    try:
        return importlib.import_module(
            "forwarding.telethon_transport"
        ).stable_random_ids
    except ModuleNotFoundError as exc:
        pytest.fail(f"stable MTProto random IDs are not implemented: {exc}")


def test_stable_random_ids_are_repeatable_and_unique_per_message():
    build = load_builder()

    first = build((123456,), (10, 11, 12))
    second = build((123456,), (10, 11, 12))

    assert first == second
    assert len(first) == 3
    assert len(set(first)) == 3
    assert all(0 < value < 2**63 for value in first)


def test_existing_random_ids_are_preserved_when_counts_match():
    build = load_builder()

    assert build((21, 22), (10, 11)) == (21, 22)
