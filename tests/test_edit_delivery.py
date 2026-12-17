import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
from telethon.tl import types
from enums.enums import HandleMode
from filters.base_filter import BaseFilter
from filters.edit_filter import EditFilter
from filters.filter_chain import FilterChain
from test_zero_download import message, rule


class EditDeliveryTests(unittest.TestCase):
    def test_successful_edit_is_completed_once_and_never_forwarded(self):
        async def run():
            m=message();job=NS(id=1,primary_delivery_started=False,primary_delivered=False)
            chat=types.Channel(id=123,title='test',photo=types.ChatPhotoEmpty(),date=datetime.now(timezone.utc))
            event=NS(message=m,chat_id=-100123,chat=chat,forward_job=job,get_chat=AsyncMock(return_value=chat))
            client=NS(edit_message=AsyncMock())
            store=Mock()
            class ChangeText(BaseFilter):
                async def _process(self,context):context.message_text='rewritten';return True
            class MustNotForward(BaseFilter):
                async def _process(self,context):raise AssertionError('Editing must stop the forwarding chain')
            with patch('filters.edit_filter.get_main_module',new_callable=AsyncMock,return_value=NS(user_client=client)), patch('filters.edit_filter.get_forwarding_runtime',return_value=NS(store=store),create=True):
                chain=FilterChain().add_filter(ChangeText()).add_filter(EditFilter()).add_filter(MustNotForward())
                first=await chain.process(NS(),event,-100123,rule(handle_mode=HandleMode.EDIT))
                self.assertTrue(first['ok'],first)
                job.primary_delivered=True
                second=await chain.process(NS(),event,-100123,rule(handle_mode=HandleMode.EDIT))
                self.assertTrue(second['ok'],second)
                self.assertEqual(1,client.edit_message.await_count)
                store.mark_primary_delivered.assert_called()
                m.download_media.assert_not_awaited()
        asyncio.run(run())

    def test_strict_mode_blocks_existing_forward_header_or_signature_before_edit(self):
        async def run():
            for grouped in (None, 123):
                for attribute in ('fwd_from', 'post_author'):
                    m = message(grouped=grouped)
                    other = message(11, grouped=grouped)
                    setattr(other if grouped else m, attribute, 'Alice')
                    event = NS(message=m, chat_id=-100123, get_chat=AsyncMock())
                    context = NS(rule=rule(handle_mode=HandleMode.EDIT, strict_hide_sender=True),
                                 event=event, should_forward=True, is_media_group=bool(grouped),
                                 media_group_messages=[m, other] if grouped else [])
                    self.assertFalse(await EditFilter()._process(context))
                    self.assertEqual('filter_chain_blocked', context.stop_reason)
                    self.assertIn('请改用转发模式', context.stop_reason_detail)
                    event.get_chat.assert_not_awaited()
        asyncio.run(run())

    def test_partial_album_edit_stops_with_ambiguous_delivery_instead_of_retry(self):
        async def run():
            m=message(grouped=123);other=message(11,grouped=123)
            job=NS(id=1,primary_delivery_started=False,primary_delivered=False)
            chat=types.Channel(id=123,title='test',photo=types.ChatPhotoEmpty(),date=datetime.now(timezone.utc))
            event=NS(message=m,chat_id=-100123,chat=chat,forward_job=job,get_chat=AsyncMock(return_value=chat))
            client=NS(edit_message=AsyncMock(side_effect=[NS(),RuntimeError('second edit interrupted')]))
            store=Mock()
            class Prepare(BaseFilter):
                async def _process(self,context):
                    context.message_text='rewritten';context.media_group_messages=[m,other];return True
            with patch('filters.edit_filter.get_main_module',new_callable=AsyncMock,return_value=NS(user_client=client)), patch('filters.edit_filter.get_forwarding_runtime',return_value=NS(store=store),create=True):
                result=await FilterChain().add_filter(Prepare()).add_filter(EditFilter()).process(NS(),event,-100123,rule(handle_mode=HandleMode.EDIT))
                self.assertFalse(result['ok'])
                self.assertEqual('delivery_ambiguous',result['stop_reason'])
                store.mark_primary_delivery_started.assert_called_once_with(1)
                store.mark_primary_delivered.assert_not_called()
                m.download_media.assert_not_awaited();other.download_media.assert_not_awaited()
        asyncio.run(run())


if __name__=='__main__':unittest.main()
