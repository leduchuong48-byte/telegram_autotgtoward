from __future__ import annotations

import hashlib
import os


def should_hide_forward_source(rule=None) -> bool:
    """Explicit canonical false wins; legacy fallback is only for old callers."""
    value = getattr(rule, "strict_hide_sender", None)
    if value is None:
        value = getattr(rule, "hide_forward_source", None)
    if value is not None:
        return bool(value)
    return os.getenv("HIDE_FORWARD_SOURCE", "true").strip().lower() not in {
        "0", "false", "no", "off",
    }


def set_privacy_mode(rule, enabled: bool) -> None:
    """One internal setting; retain a synchronized alias for old API consumers."""
    rule.strict_hide_sender = bool(enabled)
    rule.hide_forward_source = bool(enabled)


def stable_random_ids(
    persisted_random_ids: tuple[int, ...], message_ids: tuple[int, ...]
) -> tuple[int, ...]:
    if len(persisted_random_ids) == len(message_ids):
        return persisted_random_ids
    if not persisted_random_ids:
        raise ValueError("a persisted random ID seed is required")

    seed = int(persisted_random_ids[0]).to_bytes(8, "big", signed=False)
    generated = []
    for message_id in message_ids:
        digest = hashlib.blake2b(
            int(message_id).to_bytes(8, "big", signed=True),
            key=seed,
            digest_size=8,
            person=b"autotgv4",
        ).digest()
        value = int.from_bytes(digest, "big") & ((1 << 63) - 1)
        generated.append(value or 1)
    return tuple(generated)


def extract_forwarded_messages(
    client,
    result,
    target_peer,
    persisted_random_ids: tuple[int, ...] | None = None,
    message_ids=None,
) -> list:
    """Extract Telethon Message objects from either forward_messages or ForwardMessagesRequest Updates."""
    if result is None:
        return []
    if isinstance(result, (list, tuple)):
        return [item for item in result if item is not None and hasattr(item, "id")]
    if hasattr(result, "id") and not hasattr(result, "updates"):
        return [result]
    if persisted_random_ids and message_ids is not None and hasattr(client, "_get_response_message"):
        ids = (
            tuple(int(value) for value in message_ids)
            if isinstance(message_ids, (list, tuple))
            else (int(message_ids),)
        )
        try:
            random_ids = list(stable_random_ids(tuple(persisted_random_ids), ids))
            extracted = client._get_response_message(random_ids, result, target_peer)
            if isinstance(extracted, (list, tuple)):
                return [item for item in extracted if item is not None and hasattr(item, "id")]
            if extracted is not None and hasattr(extracted, "id"):
                return [extracted]
        except Exception:
            pass
    updates = getattr(result, "updates", None) or []
    found = []
    for upd in updates:
        msg = getattr(upd, "message", None)
        if msg is not None and hasattr(msg, "id"):
            found.append(msg)
    return found


async def forward_messages_idempotent(
    client,
    source_peer,
    target_peer,
    message_ids,
    persisted_random_ids: tuple[int, ...],
    *,
    hide_forward_source: bool | None = None,
):
    from telethon.tl.functions.messages import ForwardMessagesRequest

    ids = (
        tuple(int(value) for value in message_ids)
        if isinstance(message_ids, (list, tuple))
        else (int(message_ids),)
    )
    random_ids = stable_random_ids(persisted_random_ids, ids)
    from_peer = await client.get_input_entity(source_peer)
    to_peer = await client.get_input_entity(target_peer)
    return await client(
        ForwardMessagesRequest(
            from_peer=from_peer,
            id=list(ids),
            to_peer=to_peer,
            drop_author=(should_hide_forward_source() if hide_forward_source is None else hide_forward_source),
            random_id=list(random_ids),
        )
    )
