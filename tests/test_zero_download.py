import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telethon import TelegramClient
from telethon.sessions import MemorySession
from telethon.tl import types, functions
from telethon.errors import FileReferenceExpiredError, ChatForwardsRestrictedError
from enums.enums import HandleMode, PreviewMode, MessageMode
from forwarding.controlled_client import DownloadControlledTelegramClient
from forwarding.media_policy import (DownloadForbidden, download_scope, materialize_media,
                                      cleanup_media_directory, source_requires_download)
from forwarding.reference_transport import copy_media_references, MediaReferenceUnsupported
from filters.context import MessageContext
from filters.media_filter import MediaFilter
from filters.sender_filter import SenderFilter
from filters.filter_chain import FilterChain
from filters.base_filter import BaseFilter
from filters.download_policy_filter import DownloadPolicyFilter


def message(mid=10, grouped=None, reference=b'reference'):
    document = types.Document(id=mid, access_hash=111, file_reference=reference,
        date=datetime.now(timezone.utc), mime_type='video/mp4', size=1234, dc_id=2,
        attributes=[types.DocumentAttributeFilename('video.mp4')])
    return NS(id=mid, grouped_id=grouped, media=types.MessageMediaDocument(document=document),
              document=document, photo=None, video=document, audio=None, voice=None,
              text='original', buttons=None, date=datetime.now(timezone.utc),
              download_media=AsyncMock(side_effect=AssertionError('download forbidden')))


def rule(**changes):
    defaults=dict(id=1,use_bot=True,is_replace=False,is_ai=False,enable_ai_upload_image=False,
        enable_comment_button=False,is_original_sender=False,is_original_time=False,
        is_original_link=False,enable_push=False,enable_only_push=False,media_allow_text=False,
        hide_forward_source=True,handle_mode=HandleMode.FORWARD,is_preview=PreviewMode.FOLLOW,
        message_mode=MessageMode.MARKDOWN,enable_media_type_filter=False,
        enable_extension_filter=False,enable_media_size_filter=False,
        enable_media_duration_filter=False,is_send_over_media_size_message=False,max_media_size=100,
        target_chat=NS(telegram_chat_id='123',username=None,name='test'))
    defaults.update(changes)
    return NS(**defaults)


class RecordingClient(DownloadControlledTelegramClient):
    def __init__(self):
        super().__init__(MemorySession(), 1, '0'*32)
        self.requests=[]
        self.fail_once=None
        self.download_media=AsyncMock(side_effect=AssertionError('download forbidden'))
        self.upload_file=AsyncMock(side_effect=AssertionError('upload forbidden'))
        self.edit_message=AsyncMock()
        self.forward_messages=AsyncMock()
    async def get_input_entity(self, value):return types.InputPeerSelf()
    async def __call__(self, request):
        self.requests.append(request)
        if self.fail_once:
            exc=self.fail_once;self.fail_once=None;raise exc
        return object()
    def _get_response_message(self, ids, result, peer):return [NS(id=100+index) for index,_ in enumerate(ids)]


class ZeroDownloadTests(unittest.TestCase):
    def test_controlled_client_blocks_disk_memory_and_iterator_and_allows_scoped_admin_import(self):
        async def run():
            client=DownloadControlledTelegramClient(MemorySession(),1,'0'*32)
            with patch.object(TelegramClient,'download_media',new_callable=AsyncMock) as download:
                for destination in ('/tmp/not-written',bytes):
                    with self.assertRaises(DownloadForbidden):await client.download_media(object(),destination)
                with self.assertRaises(DownloadForbidden):await client.download_file(object(),bytes)
                with self.assertRaises(DownloadForbidden):client._iter_download(object())
                download.assert_not_awaited()
                with download_scope(True):await client.download_media(object(),bytes)
                self.assertEqual(1,download.await_count)
                with self.assertRaises(DownloadForbidden):await client.download_media(object(),bytes)
        asyncio.run(run())

    def test_text_changes_and_edit_mode_never_download_single_media(self):
        async def run():
            for change in ({'is_original_sender':True},{'is_replace':True},
                           {'is_ai':True},{'enable_comment_button':True},
                           {'is_original_link':True},{'is_original_time':True},
                           {'is_preview':PreviewMode.OFF},{'handle_mode':HandleMode.EDIT}):
                m=message();r=rule(**change);client=RecordingClient()
                event=NS(message=m,chat_id=-100123,client=client)
                ctx=MessageContext(client,event,event.chat_id,r)
                await MediaFilter()._process_single_media(ctx)
                m.download_media.assert_not_awaited()
                self.assertEqual([],ctx.media_files)
        asyncio.run(run())

    def test_sender_uses_reference_for_changed_caption_single_and_album(self):
        async def run():
            for grouped in (None,123):
                r=rule(is_original_sender=True);m=message(grouped=grouped);client=RecordingClient()
                event=NS(message=m,chat_id=-100123,client=client)
                ctx=MessageContext(client,event,event.chat_id,r)
                ctx.message_text='changed';ctx.sender_info='sender\n'
                if grouped:ctx.media_group_messages=[m,message(11,grouped)]
                sender=SenderFilter()
                sender._resolve_target_entity=AsyncMock(return_value=(types.InputPeerSelf(),123))
                sender._check_target_access=AsyncMock(return_value=True)
                with patch('filters.sender_filter.get_realtime_throttle',return_value=None):
                    self.assertTrue(await sender._process(ctx))
                request=client.requests[0]
                self.assertIsInstance(request,functions.messages.SendMultiMediaRequest if grouped else functions.messages.SendMediaRequest)
                if grouped:
                    self.assertEqual('sender\nchanged',request.multi_media[0].message)
                    self.assertEqual('original',request.multi_media[1].message)
                else:self.assertEqual('sender\nchanged',request.message)
                m.download_media.assert_not_awaited();client.download_media.assert_not_awaited();client.upload_file.assert_not_awaited()
                self.assertTrue(ctx.primary_delivery_succeeded)
        asyncio.run(run())

    def test_album_refreshes_expired_reference_with_same_random_ids_and_no_download(self):
        async def run():
            client=RecordingClient();client.fail_once=FileReferenceExpiredError(request=None)
            client.get_messages=AsyncMock(return_value=[message(10,123,b'fresh'),message(11,123,b'fresh')])
            source=client
            for _ in range(2):
                await copy_media_references(client,source,-100123,types.InputPeerSelf(),
                    [message(11,123),message(10,123)],'changed','Markdown',random_ids=(123,))
            first,refreshed,retry=client.requests
            ids=lambda r:[item.random_id for item in r.multi_media]
            self.assertEqual(ids(first),ids(refreshed));self.assertEqual(ids(first),ids(retry))
            self.assertEqual(b'fresh',refreshed.multi_media[0].media.id.file_reference)
            source.get_messages.assert_awaited_once_with(-100123,ids=[10,11])
            client.download_media.assert_not_awaited();client.upload_file.assert_not_awaited()
        asyncio.run(run())

    def test_restricted_or_unsupported_media_never_falls_back_to_download(self):
        async def run():
            client=RecordingClient();client.fail_once=ChatForwardsRestrictedError(request=None)
            with self.assertRaises(ChatForwardsRestrictedError):
                await copy_media_references(client,client,-100123,types.InputPeerSelf(),[message()],'changed','Markdown')
            self.assertEqual(1,len(client.requests))
            m=message();m.media=object()
            with self.assertRaises(MediaReferenceUnsupported):
                await copy_media_references(client,client,-100123,types.InputPeerSelf(),[m],'changed','Markdown')
            client.download_media.assert_not_awaited();client.upload_file.assert_not_awaited()
        asyncio.run(run())

    def test_ai_image_and_external_media_push_conflicts_are_rejected(self):
        async def run():
            m=message();m.document.mime_type='image/png'
            for r in (rule(is_ai=True,enable_ai_upload_image=True),rule(enable_push=True)):
                ctx=MessageContext(NS(),NS(message=m,chat_id=-100123),-100123,r)
                fake_session=NS(query=lambda *a:NS(filter_by=lambda **k:NS(first=lambda:object())),close=lambda:None)
                with patch('filters.download_policy_filter.get_session',return_value=fake_session):
                    self.assertFalse(await DownloadPolicyFilter()._process(ctx))
                self.assertEqual('download_policy',ctx.stop_reason)
                m.download_media.assert_not_awaited()
        asyncio.run(run())

    def test_partial_download_is_cleaned_on_cancellation_using_real_chain(self):
        async def run():
            with tempfile.TemporaryDirectory() as directory:
                m=message()
                async def partial(destination):
                    Path(destination,'partial.bin').write_bytes(b'partial')
                    raise asyncio.CancelledError()
                m.download_media.side_effect=partial
                class MaterializingFilter(BaseFilter):
                    async def _process(self,ctx):await materialize_media(ctx,m)
                event=NS(message=m,chat_id=-100123,chat=NS(noforwards=True))
                with patch('utils.constants.TEMP_DIR',directory):
                    with self.assertRaises(asyncio.CancelledError):
                        await FilterChain().add_filter(MaterializingFilter()).process(NS(),event,-100123,rule())
                self.assertEqual([],list(Path(directory).iterdir()))
        asyncio.run(run())

    def test_download_permission_does_not_leak_between_concurrent_tasks(self):
        async def run():
            allowed=asyncio.Event();release=asyncio.Event()
            async def protected():
                with download_scope(True):
                    allowed.set();await release.wait()
                    from forwarding.media_policy import require_download_permission
                    require_download_permission()
            async def normal():
                await allowed.wait()
                from forwarding.media_policy import require_download_permission
                with self.assertRaises(DownloadForbidden):require_download_permission()
                release.set()
            await asyncio.gather(protected(),normal())
        asyncio.run(run())

    def test_only_positively_identified_protected_sources_allow_legacy_downloads(self):
        async def run():
            for flag in (True,False,None):
                event=NS(message=message(),chat=NS(noforwards=flag))
                self.assertEqual(flag is True,await source_requires_download(event))
        asyncio.run(run())


    def test_bot_source_fallback_preserves_rule_filter_pipeline(self):
        from unittest.mock import Mock
        from forwarding.worker import TelegramJobProcessor
        async def run():
            m=message();m.sender=NS(id=1)
            user=NS(get_messages=AsyncMock(return_value=m))
            bot=NS(get_entity=AsyncMock(side_effect=ValueError('source unavailable')))
            source_rule=rule(is_replace=True)
            fake_session=Mock();fake_session.query.return_value.options.return_value.filter.return_value.first.return_value=source_rule
            job=NS(rule_id=1,source_peer='-100123',target_peer='-100456',message_ids=(10,),use_bot=True)
            source_rule.enable_rule=True
            with patch('forwarding.worker.get_session',return_value=fake_session), patch('forwarding.worker.process_forward_rule',new_callable=AsyncMock,return_value={'ok':True}) as chain, patch('forwarding.worker.user_handler.process_forward_rule',new_callable=AsyncMock) as plain:
                result=await TelegramJobProcessor(user,bot)._process_job(job)
                self.assertTrue(result['ok']);chain.assert_awaited_once();plain.assert_not_awaited()
                self.assertIs(user,chain.await_args.args[0])
                self.assertTrue(chain.await_args.args[3].is_replace)
        asyncio.run(run())

    def test_owned_directory_is_cleaned_after_successful_download_then_filter_failure(self):
        async def run():
            with tempfile.TemporaryDirectory() as directory:
                m=message()
                async def complete(destination):
                    p=Path(destination,'complete.bin');p.write_bytes(b'complete');return str(p)
                m.download_media.side_effect=complete
                class FailingAfterDownload(BaseFilter):
                    async def _process(self,ctx):
                        await materialize_media(ctx,m)
                        raise RuntimeError('later filter fails')
                event=NS(message=m,chat_id=-100123,chat=NS(noforwards=True))
                with patch('utils.constants.TEMP_DIR',directory):
                    result=await FilterChain().add_filter(FailingAfterDownload()).process(NS(),event,-100123,rule())
                self.assertFalse(result['ok']);self.assertEqual([],list(Path(directory).iterdir()))
        asyncio.run(run())


    def test_link_preview_does_not_conflict_with_text_push(self):
        async def run():
            m=message();m.document=None;m.video=None;m.media=NS(webpage=object())
            ctx=MessageContext(NS(),NS(message=m,chat_id=-100123),-100123,rule(enable_push=True))
            with patch('filters.download_policy_filter.get_session',side_effect=AssertionError('No attachment query needed')):
                self.assertTrue(await DownloadPolicyFilter()._process(ctx))
            m.download_media.assert_not_awaited()
        asyncio.run(run())

    def test_filtered_media_does_not_download_for_ai_or_push(self):
        from filters.ai_filter import AIFilter
        from filters.push_filter import PushFilter
        from unittest.mock import Mock
        async def run():
            m=message(grouped=123);m.document.mime_type='image/png'
            r=rule(is_ai=True,enable_ai_upload_image=True,enable_push=True,is_keyword_after_ai=False)
            ctx=MessageContext(NS(),NS(message=m,chat_id=-100123),-100123,r)
            ctx.media_group_messages=[m];ctx.media_blocked=True
            self.assertTrue(await DownloadPolicyFilter()._process(ctx))
            with patch('filters.ai_filter._ai_handle',new_callable=AsyncMock,return_value='rewritten'):
                self.assertTrue(await AIFilter()._process(ctx))
            fake_session=Mock();fake_session.query.return_value.filter.return_value.all.return_value=[NS()]
            push=PushFilter();push._push_text_message=AsyncMock(return_value=[])
            push._push_media_group=AsyncMock(side_effect=AssertionError('Filtered media must not be materialized'))
            with patch('filters.push_filter.get_session',return_value=fake_session):
                self.assertTrue(await push._process(ctx))
            push._push_text_message.assert_awaited_once();push._push_media_group.assert_not_awaited()
            m.download_media.assert_not_awaited()
        asyncio.run(run())


    def test_message_protection_cannot_enable_downloads_in_a_forwardable_group(self):
        async def run():
            m=message();m.noforwards=True
            event=NS(message=m,chat=NS(noforwards=False))
            self.assertFalse(await source_requires_download(event))
        asyncio.run(run())


    def test_bot_copy_uses_sender_account_media_hash_and_reference(self):
        async def run():
            client=RecordingClient();source=NS()
            original=message();actor=message(reference=b'bot-reference');actor.document.access_hash=222
            client.get_input_entity=AsyncMock(side_effect=lambda peer: types.InputPeerChannel(123,999) if isinstance(peer,int) else types.InputPeerSelf())
            client.get_messages=AsyncMock(return_value=[actor])
            await copy_media_references(client,source,types.InputPeerChannel(123,111),types.InputPeerSelf(),[original],'changed','Markdown')
            request=client.requests[0]
            self.assertEqual(222,request.media.id.access_hash)
            self.assertEqual(b'bot-reference',request.media.id.file_reference)
            client.get_messages.assert_awaited_once()
            client.download_media.assert_not_awaited();client.upload_file.assert_not_awaited()
        asyncio.run(run())

    def test_cross_account_media_mismatch_is_rejected_before_send(self):
        async def run():
            client=RecordingClient();source=NS()
            client.get_input_entity=AsyncMock(side_effect=lambda peer: types.InputPeerChannel(123,999) if isinstance(peer,int) else types.InputPeerSelf())
            client.get_messages=AsyncMock(return_value=[message(mid=11)])
            with self.assertRaises(MediaReferenceUnsupported):
                await copy_media_references(client,source,types.InputPeerChannel(123,111),types.InputPeerSelf(),[message()],'changed','Markdown')
            self.assertEqual([],client.requests);client.download_media.assert_not_awaited()
        asyncio.run(run())

    def test_bot_without_source_read_permission_falls_back_before_delivery(self):
        from unittest.mock import Mock
        from forwarding.worker import TelegramJobProcessor
        async def run():
            m=message();m.sender=NS(id=1)
            user=NS(get_messages=AsyncMock(return_value=m))
            channel=types.Channel(id=123,title='test',photo=types.ChatPhotoEmpty(),date=datetime.now(timezone.utc))
            bot=NS(get_entity=AsyncMock(return_value=channel),get_messages=AsyncMock(return_value=None))
            source_rule=rule(is_replace=True,enable_rule=True)
            fake_session=Mock();fake_session.query.return_value.options.return_value.filter.return_value.first.return_value=source_rule
            job=NS(rule_id=1,source_peer='-100123',target_peer='-100456',message_ids=(10,),use_bot=True)
            with patch('forwarding.worker.get_session',return_value=fake_session), patch('forwarding.worker.process_forward_rule',new_callable=AsyncMock,return_value={'ok':True}) as chain:
                self.assertTrue((await TelegramJobProcessor(user,bot)._process_job(job))['ok'])
                self.assertIs(user,chain.await_args.args[0]);self.assertTrue(chain.await_args.args[3].is_replace)
        asyncio.run(run())


    def test_reference_refresh_cannot_change_media_after_filters(self):
        async def run():
            client=RecordingClient();client.fail_once=FileReferenceExpiredError(request=None)
            changed=message();changed.document.id=999
            client.get_messages=AsyncMock(return_value=[changed])
            with self.assertRaises(MediaReferenceUnsupported):
                await copy_media_references(client,client,-100123,types.InputPeerSelf(),[message()],'changed','Markdown')
            self.assertEqual(1,len(client.requests));client.download_media.assert_not_awaited()
        asyncio.run(run())


if __name__=='__main__':unittest.main()
