"""Official MTProto channel comment resolution and strict zero-download comment forwarding."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from telethon.errors import (
    ChannelInvalidError,
    ChatAdminRequiredError,
    ChatForwardsRestrictedError,
    FloodWaitError,
    MsgIdInvalidError,
    PeerIdInvalidError,
)
from telethon.tl import functions, types

from forwarding.media_policy import download_scope
from forwarding.reference_transport import MediaReferenceUnsupported, copy_media_references

logger = logging.getLogger(__name__)

COMMENT_SCOPE_OWNER_ONLY = "owner_only"
COMMENT_SCOPE_ALL = "all"
VALID_COMMENT_SCOPES = {COMMENT_SCOPE_OWNER_ONLY, COMMENT_SCOPE_ALL}
DEFAULT_COMMENT_FORWARD_MAX_COUNT = 30

_CACHE_TTL_SECONDS = 600.0
_LIVE_MESSAGE_AGE_SECONDS = 15.0
_channel_meta_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_admin_ids_cache: dict[tuple[int, int | None], tuple[float, set[int]]] = {}
_bot_client_cache: dict[int, bool] = {}


@dataclass
class DiscussionContext:
    channel_entity: Any
    channel_id: int
    channel_username: str | None
    channel_msg_id: int
    discussion_chat: Any
    discussion_chat_id: int
    discussion_top_msg_id: int
    discussion_noforwards: bool
    replies_count: int
    comment_link: str


def clear_comment_caches() -> None:
    """Reset process-local TTL caches (primarily for unit tests)."""
    _channel_meta_cache.clear()
    _admin_ids_cache.clear()
    _bot_client_cache.clear()


def normalize_comment_forward_scope(value: Any) -> str:
    if value is None:
        return COMMENT_SCOPE_OWNER_ONLY
    raw = getattr(value, "value", value)
    normalized = str(raw).strip().lower()
    if normalized in VALID_COMMENT_SCOPES:
        return normalized
    return COMMENT_SCOPE_OWNER_ONLY


def normalize_comment_forward_max_count(value: Any, default: int = DEFAULT_COMMENT_FORWARD_MAX_COUNT) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(500, parsed))


def extract_channel_username(entity: Any) -> str | None:
    username = getattr(entity, "username", None)
    if username:
        return str(username)
    usernames = getattr(entity, "usernames", None) or []
    for item in usernames:
        if getattr(item, "active", False) and getattr(item, "username", None):
            return str(item.username)
    return None


def strip_channel_id_prefix(chat_id: Any) -> str:
    raw = str(chat_id)
    if raw.startswith("-100"):
        return raw[4:]
    if raw.startswith("-"):
        raw = raw[1:]
    if raw.startswith("100") and len(raw) > 10:
        return raw[3:]
    return raw


def build_comment_link(channel_entity: Any, channel_msg_id: int, comment_msg_id: int | None) -> str:
    username = extract_channel_username(channel_entity)
    if username:
        base = f"https://t.me/{username}/{int(channel_msg_id)}"
    else:
        raw_id = strip_channel_id_prefix(getattr(channel_entity, "id", ""))
        base = f"https://t.me/c/{raw_id}/{int(channel_msg_id)}"
    if comment_msg_id is not None and int(comment_msg_id) > 0:
        return f"{base}?comment={int(comment_msg_id)}"
    return base


def format_comment_link_text(label: str, url: str, parse_mode: str | None) -> str:
    mode = str(parse_mode or "Markdown").strip().lower()
    if mode == "html":
        return f'<a href="{url}">{label}</a>'
    return f"[{label}]({url})"


async def is_bot_client(client: Any) -> bool:
    if client is None:
        return False
    cache_key = id(client)
    if cache_key in _bot_client_cache:
        return _bot_client_cache[cache_key]
    try:
        is_bot_fn = getattr(client, "is_bot", None)
        if callable(is_bot_fn):
            result = bool(await is_bot_fn())
            _bot_client_cache[cache_key] = result
            return result
    except Exception:
        pass
    try:
        me = await client.get_me()
        result = bool(getattr(me, "bot", False))
        _bot_client_cache[cache_key] = result
        return result
    except Exception:
        return False


def _is_recent_live_message(message: Any) -> bool:
    msg_date = getattr(message, "date", None)
    if not isinstance(msg_date, datetime):
        return False
    if msg_date.tzinfo is None:
        msg_date = msg_date.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - msg_date).total_seconds()
    return -5.0 <= age <= _LIVE_MESSAGE_AGE_SECONDS


async def get_channel_linked_chat_id(client: Any, channel_entity: Any) -> int | None:
    channel_id = int(getattr(channel_entity, "id", 0) or 0)
    now = time.monotonic()
    cached = _channel_meta_cache.get(channel_id)
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1].get("linked_chat_id")
    try:
        full_channel = await client(functions.channels.GetFullChannelRequest(channel_entity))
        linked_chat_id = getattr(getattr(full_channel, "full_chat", None), "linked_chat_id", None)
        _channel_meta_cache[channel_id] = (now, {"linked_chat_id": linked_chat_id})
        return linked_chat_id
    except Exception as exc:
        logger.debug("获取频道 %s 关联讨论组失败: %s", channel_id, exc)
        return None


async def resolve_discussion_context(
    user_client: Any,
    channel_entity: Any,
    post_id: int,
    message: Any = None,
) -> DiscussionContext | None:
    """Resolve the authoritative discussion root message via messages.getDiscussionMessage."""
    if not getattr(channel_entity, "broadcast", False):
        return None

    replies = getattr(message, "replies", None) if message is not None else None
    is_live = _is_recent_live_message(message)
    if message is not None and hasattr(message, "replies"):
        if replies is not None and not getattr(replies, "comments", False):
            return None
        if replies is None and not is_live:
            return None

    retry_delays = (0.8, 1.5) if is_live else ()
    discussion = None
    for attempt in range(len(retry_delays) + 1):
        try:
            discussion = await user_client(
                functions.messages.GetDiscussionMessageRequest(
                    peer=channel_entity,
                    msg_id=int(post_id),
                )
            )
            break
        except (MsgIdInvalidError, ChannelInvalidError, PeerIdInvalidError):
            if attempt < len(retry_delays):
                await asyncio.sleep(retry_delays[attempt])
                continue
            return None
        except FloodWaitError as exc:
            if exc.seconds < 15 and attempt < len(retry_delays):
                await asyncio.sleep(exc.seconds)
                continue
            logger.warning("获取频道 %s 帖子 %s 讨论消息触发限流: %ss", getattr(channel_entity, "id", ""), post_id, exc.seconds)
            return None
        except Exception as exc:
            logger.warning("获取频道 %s 帖子 %s 讨论消息失败: %s", getattr(channel_entity, "id", ""), post_id, exc)
            return None

    messages = getattr(discussion, "messages", None) or []
    if not messages:
        return None

    discussion_msg = messages[0]
    discussion_top_msg_id = int(discussion_msg.id)
    peer_channel_id = getattr(getattr(discussion_msg, "peer_id", None), "channel_id", None)
    chats = getattr(discussion, "chats", None) or []
    discussion_chat = None
    if peer_channel_id is not None:
        for chat in chats:
            if getattr(chat, "id", None) == peer_channel_id:
                discussion_chat = chat
                break
    if discussion_chat is None and chats:
        discussion_chat = next(
            (chat for chat in chats if getattr(chat, "megagroup", False)),
            chats[0],
        )
    if discussion_chat is None and peer_channel_id is not None:
        try:
            discussion_chat = await user_client.get_entity(peer_channel_id)
        except Exception:
            discussion_chat = types.PeerChannel(int(peer_channel_id))

    discussion_chat_id = int(getattr(discussion_chat, "id", peer_channel_id or 0))
    discussion_noforwards = bool(getattr(discussion_chat, "noforwards", False))
    replies_count = int(getattr(replies, "replies", 0) or 0) if replies is not None else 0
    channel_username = extract_channel_username(channel_entity)
    comment_link = build_comment_link(channel_entity, int(post_id), discussion_top_msg_id)

    return DiscussionContext(
        channel_entity=channel_entity,
        channel_id=int(getattr(channel_entity, "id", 0) or 0),
        channel_username=channel_username,
        channel_msg_id=int(post_id),
        discussion_chat=discussion_chat,
        discussion_chat_id=discussion_chat_id,
        discussion_top_msg_id=discussion_top_msg_id,
        discussion_noforwards=discussion_noforwards,
        replies_count=replies_count,
        comment_link=comment_link,
    )


async def get_channel_admin_ids(
    user_client: Any,
    channel_entity: Any,
    discussion_chat: Any = None,
) -> set[int]:
    channel_id = int(getattr(channel_entity, "id", 0) or 0)
    discussion_id = int(getattr(discussion_chat, "id", 0) or 0) if discussion_chat is not None else None
    cache_key = (channel_id, discussion_id)
    now = time.monotonic()
    cached = _admin_ids_cache.get(cache_key)
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return set(cached[1])

    admin_ids: set[int] = set()
    for peer in (channel_entity, discussion_chat):
        if peer is None:
            continue
        try:
            async for participant in user_client.iter_participants(
                peer,
                filter=types.ChannelParticipantsAdmins(),
            ):
                uid = getattr(participant, "id", None)
                if uid is not None:
                    admin_ids.add(int(uid))
        except (ChatAdminRequiredError, ChannelInvalidError, PeerIdInvalidError):
            continue
        except Exception as exc:
            logger.debug("无法读取聊天 %s 管理员列表（将仅使用频道/匿名管理员身份匹配）: %s", getattr(peer, "id", ""), exc)
            continue

    _admin_ids_cache[cache_key] = (now, set(admin_ids))
    return admin_ids


def _peer_channel_id(peer: Any) -> int | None:
    if peer is None:
        return None
    if isinstance(peer, types.PeerChannel):
        return int(peer.channel_id)
    channel_id = getattr(peer, "channel_id", None)
    return int(channel_id) if channel_id is not None else None


def _peer_user_id(peer: Any) -> int | None:
    if peer is None:
        return None
    if isinstance(peer, types.PeerUser):
        return int(peer.user_id)
    user_id = getattr(peer, "user_id", None)
    return int(user_id) if user_id is not None else None


def is_auto_forwarded_root_post(
    comment_msg: Any,
    source_channel_id: int,
    source_post_id: int,
    discussion_top_msg_id: int,
) -> bool:
    if int(getattr(comment_msg, "id", 0) or 0) == int(discussion_top_msg_id):
        return True
    fwd_from = getattr(comment_msg, "fwd_from", None)
    if fwd_from is not None:
        fwd_channel_id = _peer_channel_id(getattr(fwd_from, "from_id", None))
        fwd_post_id = getattr(fwd_from, "channel_post", None)
        if (
            fwd_channel_id is not None
            and abs(fwd_channel_id) == abs(int(source_channel_id))
            and fwd_post_id is not None
            and int(fwd_post_id) == int(source_post_id)
        ):
            return True
    return False


def is_owner_or_admin_comment(
    comment_msg: Any,
    source_channel_id: int,
    discussion_chat_id: int,
    admin_user_ids: set[int],
) -> bool:
    from_id = getattr(comment_msg, "from_id", None)
    from_channel_id = _peer_channel_id(from_id)
    if from_channel_id is not None and abs(from_channel_id) in {
        abs(int(source_channel_id)),
        abs(int(discussion_chat_id)),
    }:
        return True

    from_user_id = _peer_user_id(from_id)
    if from_user_id is not None and from_user_id in admin_user_ids:
        return True

    sender_id = getattr(comment_msg, "sender_id", None)
    if sender_id is not None:
        raw_sender = strip_channel_id_prefix(sender_id)
        if raw_sender in {
            strip_channel_id_prefix(source_channel_id),
            strip_channel_id_prefix(discussion_chat_id),
        }:
            return True
        try:
            if int(sender_id) in admin_user_ids:
                return True
        except (TypeError, ValueError):
            pass

    return False


def has_transferable_media(message: Any) -> bool:
    media = getattr(message, "media", None)
    if media is None or isinstance(media, (types.MessageMediaEmpty, types.MessageMediaWebPage)):
        return False
    return bool(
        getattr(message, "photo", None)
        or getattr(message, "document", None)
        or isinstance(media, (types.MessageMediaPhoto, types.MessageMediaDocument))
    )


def group_comments_in_order(messages: list[Any]) -> list[list[Any]]:
    units: list[list[Any]] = []
    grouped_index: dict[int, int] = {}
    for msg in messages:
        grouped_id = getattr(msg, "grouped_id", None)
        if grouped_id is not None:
            idx = grouped_index.get(grouped_id)
            if idx is None:
                grouped_index[grouped_id] = len(units)
                units.append([msg])
            else:
                units[idx].append(msg)
        else:
            units.append([msg])
    return units


async def resolve_target_comment_destination(
    user_client: Any,
    delivery_client: Any,
    target_entity: Any,
    target_root_msg_id: int,
) -> tuple[Any, int | None, str]:
    """Determine where and how comments should be attached on the target side."""
    if getattr(target_entity, "broadcast", False):
        lookup_client = user_client or delivery_client
        linked_chat_id = await get_channel_linked_chat_id(lookup_client, target_entity)
        if linked_chat_id:
            retry_delays = (0.6, 1.2, 2.0)
            for attempt in range(len(retry_delays) + 1):
                try:
                    discussion = await lookup_client(
                        functions.messages.GetDiscussionMessageRequest(
                            peer=target_entity,
                            msg_id=int(target_root_msg_id),
                        )
                    )
                    msgs = getattr(discussion, "messages", None) or []
                    if msgs:
                        root_msg = msgs[0]
                        chats = getattr(discussion, "chats", None) or []
                        peer_cid = getattr(getattr(root_msg, "peer_id", None), "channel_id", None)
                        dest_chat = next(
                            (chat for chat in chats if getattr(chat, "id", None) == peer_cid),
                            next((chat for chat in chats if getattr(chat, "megagroup", False)), None),
                        )
                        if dest_chat is None:
                            dest_chat = await lookup_client.get_entity(peer_cid or linked_chat_id)
                        return dest_chat, int(root_msg.id), "channel_discussion"
                except (MsgIdInvalidError, ChannelInvalidError, PeerIdInvalidError):
                    if attempt < len(retry_delays):
                        await asyncio.sleep(retry_delays[attempt])
                        continue
                except Exception as exc:
                    logger.warning("定位目标频道评论线程失败，降级为正文顺序附带: %s", exc)
                    break
        return target_entity, None, "channel_inline"

    return target_entity, int(target_root_msg_id), "group_reply"


async def _run_throttled(throttle: Any, fn):
    for attempt in range(2):
        if throttle:
            await throttle.wait()
        try:
            result = await fn()
            if throttle:
                throttle.on_success()
            return result
        except FloodWaitError as exc:
            if throttle:
                throttle.on_flood_wait(exc.seconds)
            if exc.seconds < 60 and attempt == 0:
                await asyncio.sleep(exc.seconds)
                continue
            raise
        except Exception:
            if throttle:
                throttle.on_failure()
            raise


def _extract_unit_text(unit: list[Any]) -> str:
    texts = [
        (getattr(msg, "text", None) or getattr(msg, "message", None) or "").strip()
        for msg in unit
    ]
    non_empty = [t for t in texts if t]
    return "\n".join(non_empty)


async def forward_existing_comments(
    user_client: Any,
    delivery_client: Any,
    rule: Any,
    source_channel_entity: Any,
    source_post_id: int,
    target_entity: Any,
    target_root_msg_id: int,
    parse_mode: str = "Markdown",
    throttle: Any = None,
    discussion_context: DiscussionContext | None = None,
    source_message: Any = None,
) -> dict[str, int]:
    """Forward existing comments of a channel post under a strict zero-download boundary."""
    stats = {"sent": 0, "protected_fallback": 0, "skipped": 0, "errors": 0}
    if not getattr(rule, "enable_comment_forward", False):
        return stats

    with download_scope(False):
        discussion_ctx = discussion_context or await resolve_discussion_context(
            user_client,
            source_channel_entity,
            int(source_post_id),
            message=source_message,
        )
        if discussion_ctx is None:
            return stats

        scope = normalize_comment_forward_scope(getattr(rule, "comment_forward_scope", None))
        max_count = normalize_comment_forward_max_count(getattr(rule, "comment_forward_max_count", None))
        admin_user_ids: set[int] = set()
        if scope == COMMENT_SCOPE_OWNER_ONLY:
            admin_user_ids = await get_channel_admin_ids(
                user_client,
                source_channel_entity,
                discussion_ctx.discussion_chat,
            )

        scan_limit = max(200, max_count * 10) if max_count > 0 else 1000
        collected: list[Any] = []
        try:
            async for comment_msg in user_client.iter_messages(
                source_channel_entity,
                reply_to=int(source_post_id),
                reverse=True,
                limit=scan_limit,
            ):
                if comment_msg is None:
                    continue
                if is_auto_forwarded_root_post(
                    comment_msg,
                    discussion_ctx.channel_id,
                    int(source_post_id),
                    discussion_ctx.discussion_top_msg_id,
                ):
                    continue
                if scope == COMMENT_SCOPE_OWNER_ONLY and not is_owner_or_admin_comment(
                    comment_msg,
                    discussion_ctx.channel_id,
                    discussion_ctx.discussion_chat_id,
                    admin_user_ids,
                ):
                    stats["skipped"] += 1
                    continue
                collected.append(comment_msg)
        except (MsgIdInvalidError, ChannelInvalidError, PeerIdInvalidError):
            return stats
        except Exception as exc:
            logger.warning("拉取帖子 %s 的评论失败: %s", source_post_id, exc)
            stats["errors"] += 1
            return stats

        if not collected:
            return stats

        units = group_comments_in_order(collected)
        if max_count > 0 and len(units) > max_count:
            stats["skipped"] += len(units) - max_count
            units = units[:max_count]

        dest_entity, reply_to_id, dest_kind = await resolve_target_comment_destination(
            user_client,
            delivery_client,
            target_entity,
            int(target_root_msg_id),
        )

        text_sender = delivery_client or user_client
        media_sender = user_client or delivery_client
        inline_prefix = "💬 评论：" if dest_kind == "channel_inline" else ""

        for idx, unit in enumerate(units, start=1):
            unit_text = _extract_unit_text(unit)
            media_msgs = [msg for msg in unit if has_transferable_media(msg)]
            is_protected = discussion_ctx.discussion_noforwards or any(
                bool(getattr(msg, "noforwards", False)) for msg in unit
            )
            comment_url = build_comment_link(
                source_channel_entity,
                int(source_post_id),
                int(unit[0].id),
            )

            try:
                if not media_msgs:
                    if not unit_text:
                        stats["skipped"] += 1
                        continue
                    payload_text = f"{inline_prefix}{unit_text}" if inline_prefix else unit_text
                    await _run_throttled(
                        throttle,
                        lambda text=payload_text: text_sender.send_message(
                            dest_entity,
                            text,
                            parse_mode=parse_mode,
                            reply_to=reply_to_id,
                        ),
                    )
                    stats["sent"] += 1
                    continue

                if not is_protected:
                    caption = f"{inline_prefix}{unit_text}" if (inline_prefix and unit_text) else unit_text
                    try:
                        await _run_throttled(
                            throttle,
                            lambda msgs=media_msgs, cap=caption: copy_media_references(
                                media_sender,
                                user_client,
                                discussion_ctx.discussion_chat,
                                dest_entity,
                                msgs,
                                cap,
                                parse_mode,
                                reply_to=reply_to_id,
                            ),
                        )
                        stats["sent"] += 1
                        continue
                    except (ChatForwardsRestrictedError, MediaReferenceUnsupported) as exc:
                        logger.info(
                            "评论 %s 无法走服务端零下载媒体引用，转为文字+链接兜底: %s",
                            unit[0].id,
                            exc,
                        )
                    except Exception as exc:
                        if media_sender is not delivery_client and delivery_client is not None:
                            try:
                                await _run_throttled(
                                    throttle,
                                    lambda msgs=media_msgs, cap=caption: copy_media_references(
                                        delivery_client,
                                        user_client,
                                        discussion_ctx.discussion_chat,
                                        dest_entity,
                                        msgs,
                                        cap,
                                        parse_mode,
                                        reply_to=reply_to_id,
                                    ),
                                )
                                stats["sent"] += 1
                                continue
                            except (ChatForwardsRestrictedError, MediaReferenceUnsupported):
                                pass
                            except Exception:
                                raise exc
                        else:
                            raise

                link_markup = format_comment_link_text("🔗 查看原评论", comment_url, parse_mode)
                notice = f"⚠️ 原评论含受保护媒体，已按零下载策略跳过（{link_markup}）"
                fallback_text = f"{inline_prefix}{unit_text}\n\n{notice}" if unit_text else f"{inline_prefix}{notice}"
                await _run_throttled(
                    throttle,
                    lambda text=fallback_text: text_sender.send_message(
                        dest_entity,
                        text,
                        parse_mode=parse_mode,
                        reply_to=reply_to_id,
                        link_preview=False,
                    ),
                )
                stats["protected_fallback"] += 1
            except FloodWaitError as exc:
                logger.warning("搬运评论 %s/%s 触发长限流 (%ss)，停止本帖剩余评论搬运", idx, len(units), exc.seconds)
                stats["errors"] += 1
                break
            except Exception as exc:
                logger.error("搬运帖子 %s 的评论 %s 失败: %s", source_post_id, unit[0].id, exc)
                stats["errors"] += 1

        logger.info(
            "规则 %s 帖子 %s 评论搬运完成 (scope=%s, dest=%s): sent=%s, protected_fallback=%s, skipped=%s, errors=%s",
            getattr(rule, "id", "?"),
            source_post_id,
            scope,
            dest_kind,
            stats["sent"],
            stats["protected_fallback"],
            stats["skipped"],
            stats["errors"],
        )
        return stats
