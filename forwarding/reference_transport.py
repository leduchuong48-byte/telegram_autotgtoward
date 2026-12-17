"""Server-side media copies with durable MTProto random IDs and no file IO."""
from __future__ import annotations
import logging
import secrets
from telethon import utils
from telethon.errors import FileReferenceExpiredError, FileReferenceInvalidError
from telethon.tl import types, functions
from forwarding.telethon_transport import stable_random_ids

logger = logging.getLogger(__name__)


class MediaReferenceUnsupported(RuntimeError):
    pass


def _build_reply_to(reply_to):
    if reply_to is None:
        return None
    if isinstance(reply_to, int):
        return types.InputReplyToMessage(reply_to_msg_id=reply_to)
    return reply_to


async def copy_media_references(client, source_client, source_peer, target, messages,
                                caption, parse_mode, buttons=None, random_ids=None,
                                preserve_remaining_captions=True, reply_to=None):
    messages = sorted(messages, key=lambda message: message.id)
    ids = tuple(message.id for message in messages)
    seed = tuple(random_ids) if random_ids else (secrets.randbits(63) or 1,)
    request_ids = stable_random_ids(seed, ids)
    target_peer = await client.get_input_entity(target)
    reply_to_obj = _build_reply_to(reply_to)
    captions = [caption] + [(message.text or '') if preserve_remaining_captions else '' for message in messages[1:]]
    reader = source_client
    refresh_peer = source_peer
    if client is not source_client:
        # Media access_hash and file_reference are account-specific. Drop the
        # reading account's peer access hash, then refetch as the sending account.
        try:
            marked_peer = utils.get_peer_id(source_peer)
        except (TypeError, ValueError):
            marked_peer = source_peer
        try:
            refresh_peer = await client.get_input_entity(marked_peer)
            if not isinstance(refresh_peer, types.InputPeerChannel):
                raise MediaReferenceUnsupported('跨账号复制仅支持消息 ID 稳定的频道/超级群组，请使用用户转发模式')
            fetched = await client.get_messages(refresh_peer, ids=list(ids))
        except MediaReferenceUnsupported:
            raise
        except Exception as exc:
            raise MediaReferenceUnsupported('发送账号无法读取源消息，请将机器人加入来源或使用用户转发模式') from exc
        found = {message.id: message for message in fetched if message is not None and getattr(message, 'media', None)}
        for original in messages:
            current = found.get(original.id)
            if current is None:
                raise MediaReferenceUnsupported('发送账号无法读取源媒体，请使用用户转发模式')
            for kind in ('document', 'photo'):
                old = getattr(original.media, kind, None)
                fresh = getattr(current.media, kind, None)
                if old is not None and (fresh is None or old.id != fresh.id):
                    raise MediaReferenceUnsupported('跨账号源媒体不一致，停止发送')
        messages = [found[message_id] for message_id in ids]
        reader = client
    for attempt in range(2):
        items = []
        for message, text, random_id in zip(messages, captions, request_ids):
            try:
                media = utils.get_input_media(message.media)
            except TypeError as exc:
                raise MediaReferenceUnsupported('该媒体类型无法无下载复制；请使用原生转发') from exc
            parsed, entities = await client._parse_message_text(text, parse_mode)
            items.append(types.InputSingleMedia(media=media, random_id=random_id,
                                               message=parsed, entities=entities))
        if len(items) == 1:
            item = items[0]
            request = functions.messages.SendMediaRequest(
                peer=target_peer, media=item.media, message=item.message,
                random_id=item.random_id, entities=item.entities,
                reply_to=reply_to_obj,
                reply_markup=client.build_reply_markup(buttons) if buttons else None)
        else:
            request = functions.messages.SendMultiMediaRequest(
                peer=target_peer, multi_media=items, reply_to=reply_to_obj)
        try:
            updates = await client(request)
            response = client._get_response_message(list(request_ids), updates, target_peer)
            # Telegram albums do not natively support inline keyboards; best-effort edit only
            # so durable media delivery is never failed or retried by a markup error.
            if len(items) > 1 and buttons:
                valid = [message for message in (response or []) if message is not None]
                if valid:
                    try:
                        await client.edit_message(target_peer, valid[0].id, buttons=buttons)
                    except Exception as exc:
                        logger.warning('相册不支持直接挂载按钮，已跳过按钮编辑: %s', exc)
            return response
        except (FileReferenceExpiredError, FileReferenceInvalidError):
            if attempt:
                raise
            refreshed = await reader.get_messages(refresh_peer, ids=list(ids))
            refreshed = {message.id: message for message in refreshed if message is not None}
            if any(message_id not in refreshed for message_id in ids):
                raise MediaReferenceUnsupported('刷新媒体引用时源消息已不可用')
            for original in messages:
                for kind in ('document', 'photo'):
                    old = getattr(original.media, kind, None)
                    fresh = getattr(refreshed[original.id].media, kind, None)
                    if old is not None and (fresh is None or old.id != fresh.id):
                        raise MediaReferenceUnsupported('刷新引用时源媒体已改变，停止发送以保留筛选结果')
            messages = [refreshed[message_id] for message_id in ids]
