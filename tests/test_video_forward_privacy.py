"""Exercise the actual historical-video task through serialized MTProto requests."""
import asyncio
import logging
import os
import struct
import unittest
from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import MemorySession
from telethon.tl import functions, types
from managers import backfill_manager as manager


class RequestRecorder(TelegramClient):
    def __init__(self, flood=False):
        super().__init__(MemorySession(), 1, '0' * 32)
        self.requests = []
        self.flood = flood
        self.download_media = AsyncMock(side_effect=AssertionError('download forbidden'))
        self.upload_file = AsyncMock(side_effect=AssertionError('upload forbidden'))

    async def get_input_entity(self, entity):
        return types.InputPeerSelf()

    async def get_peer_id(self, entity):
        return 1

    async def __call__(self, request):
        self.requests.append(request)
        if self.flood:
            self.flood = False
            raise FloodWaitError(request=None, capture=0)
        return object()

    def _get_response_message(self, request, result, entity):
        ids = request.id if hasattr(request, 'id') else request
        return [NS(id=999 + i) for i, _ in enumerate(ids)]


def video(mid=10, grouped=None, caption=''):
    doc = types.Document(id=mid, access_hash=111, file_reference=b'reference',
        date=None, mime_type='video/mp4', size=1234, dc_id=2,
        attributes=[types.DocumentAttributeVideo(duration=1, w=10, h=10)])
    return NS(id=mid, chat_id=1, grouped_id=grouped, video=doc, document=doc,
        media=types.MessageMediaDocument(document=doc), message=caption, text=caption,
        approved=True)


async def run_fixture(hide, messages, *, actor='bot', over=False, flood=False, privacy_values=None):
    rule = NS(id=43, enable_rule=True, strict_hide_sender=hide, hide_forward_source=not hide,
        message_mode=NS(value='HTML'),
        source_chat=NS(telegram_chat_id='1', name='synthetic source'),
        target_chat=NS(telegram_chat_id='2', name='synthetic target'))
    user = RequestRecorder(flood=flood if actor == 'user' or over else False)
    bot = RequestRecorder(flood=flood if actor == 'bot' and not over else False)
    sender = bot if actor == 'bot' else user
    async def iterator(*args):
        for msg in messages:
            yield msg
    async def group(*args):
        return [messages[0], video(11, messages[0].grouped_id)]
    with ExitStack() as stack:
        stack.enter_context(patch.object(manager, '_load_rule_for_processing', return_value=rule))
        privacy = stack.enter_context(patch.object(manager, '_load_privacy_mode', create=True,
            side_effect=privacy_values, return_value=hide))
        stack.enter_context(patch.object(manager, '_iter_last_messages', iterator))
        stack.enter_context(patch.object(manager, '_collect_media_group_messages', group))
        stack.enter_context(patch.object(manager, 'build_dedup_key', side_effect=lambda e: str(e.id)))
        stack.enter_context(patch.object(manager, 'is_processed', return_value=False))
        claims = stack.enter_context(patch.object(manager, 'claim_processed', return_value=True))
        stack.enter_context(patch.object(manager, '_passes_media_filters', new_callable=AsyncMock, return_value=not over))
        stack.enter_context(patch.object(manager, 'check_keywords', new_callable=AsyncMock, return_value=True))
        stack.enter_context(patch.object(manager.asyncio, 'sleep', new_callable=AsyncMock))
        stack.enter_context(patch.dict(os.environ, VIDEO_FORWARD_OVER_LIMIT_FALLBACK_TO_USER='true' if over else 'false'))
        await manager.run_video_forward(bot_client=bot, user_client=user, forward_client=sender,
            rule_id=43, params=manager.BackfillParams(mode='last', limit=len(messages), adaptive_throttle=False))
    return user, bot, privacy, claims


class VideoPrivacyTests(unittest.TestCase):
    def test_task_serializes_mode_for_single_album_accounts_fallback_and_retry(self):
        async def run():
            for hide in (False, True):
                for kind in ('single', 'album-empty', 'album-caption'):
                    for actor in ('user', 'bot'):
                        for over in (False, True):
                            for flood in (False, True):
                                with self.subTest(hide=hide, kind=kind, actor=actor, over=over, flood=flood):
                                    msg = video(grouped=123 if kind.startswith('album') else None,
                                                caption='synthetic caption' if kind.endswith('caption') else '')
                                    user, bot, privacy, claims = await run_fixture(hide, [msg], actor=actor, over=over, flood=flood)
                                    actual = user if actor == 'user' or over else bot
                                    self.assertEqual(2 if flood else 1, len(actual.requests))
                                    for request in actual.requests:
                                        self.assertIsInstance(request, functions.messages.ForwardMessagesRequest)
                                        self.assertEqual(hide, request.drop_author)
                                        self.assertEqual(hide, bool(struct.unpack('<I', bytes(request)[4:8])[0] & 2048))
                                        self.assertEqual([10, 11] if msg.grouped_id else [10], request.id)
                                    if flood:
                                        self.assertEqual(actual.requests[0].random_id, actual.requests[1].random_id)
                                    privacy.assert_called_once_with(43)
                                    claims.assert_called_once()
                                    for client in (user, bot):
                                        client.download_media.assert_not_awaited()
                                        client.upload_file.assert_not_awaited()
        asyncio.run(run())

    def test_excluded_item_caption_copy_only_when_hidden_and_without_download(self):
        async def run():
            for hide in (False, True):
                extra = video(12, 123, 'caption from excluded photo')
                extra.video = None
                extra.document = None
                extra.media = types.MessageMediaPhoto(photo=types.PhotoEmpty(id=12))
                async def group(*args):
                    return [video(10,123), video(11,123), extra]
                # run_fixture patches the collector itself, so invoke a direct task fixture.
                client = RequestRecorder()
                client.get_messages = AsyncMock(return_value=[video(10,123),video(11,123)])
                rule = NS(id=43,enable_rule=True,source_chat=NS(telegram_chat_id='1',name='source'),
                          target_chat=NS(telegram_chat_id='2',name='target'))
                async def iterator(*args):
                    yield video(10,123)
                with patch.object(manager,'_load_rule_for_processing',return_value=rule), patch.object(manager,'_load_privacy_mode',return_value=hide), patch.object(manager,'_iter_last_messages',iterator), patch.object(manager,'_collect_media_group_messages',group), patch.object(manager,'build_dedup_key',return_value='synthetic-key'), patch.object(manager,'is_processed',return_value=False), patch.object(manager,'claim_processed',return_value=True), patch.object(manager,'_passes_media_filters',new_callable=AsyncMock,return_value=True), patch.object(manager,'check_keywords',new_callable=AsyncMock,return_value=True):
                    await manager.run_video_forward(bot_client=client,user_client=client,forward_client=client,
                        rule_id=43,params=manager.BackfillParams(mode='last',limit=1,adaptive_throttle=False))
                self.assertEqual(1,len(client.requests))
                request = client.requests[0]
                if hide:
                    self.assertIsInstance(request,functions.messages.SendMultiMediaRequest)
                    self.assertEqual('caption from excluded photo',request.multi_media[0].message)
                    self.assertEqual('',request.multi_media[1].message)
                else:
                    self.assertIsInstance(request,functions.messages.ForwardMessagesRequest)
                    self.assertFalse(request.drop_author)
                client.download_media.assert_not_awaited()
                client.upload_file.assert_not_awaited()
        asyncio.run(run())

    def test_missing_privacy_configuration_fails_without_send_or_receipt(self):
        async def run():
            user, bot, privacy, claims = await run_fixture(False, [video(10)],
                privacy_values=[RuntimeError('configuration unavailable')])
            self.assertEqual([], user.requests)
            self.assertEqual([], bot.requests)
            claims.assert_not_called()
        asyncio.run(run())

    def test_next_unsent_batch_reads_new_mode(self):
        async def run():
            user, bot, privacy, claims = await run_fixture(False, [video(10), video(11)], privacy_values=[False, True])
            self.assertEqual([False, True], [r.drop_author for r in bot.requests])
            self.assertEqual(2, privacy.call_count)
            self.assertEqual(2, claims.call_count)
        asyncio.run(run())


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    unittest.main()
