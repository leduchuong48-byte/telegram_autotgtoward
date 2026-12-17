import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from forwarding.telethon_transport import forward_messages_idempotent, should_hide_forward_source


class HideForwardSourceTests(unittest.TestCase):
    def test_rule_setting_overrides_legacy_environment(self):
        for environment in ('true', 'false'):
            with patch.dict(os.environ, HIDE_FORWARD_SOURCE=environment):
                for hide in (True, False):
                    self.assertEqual(hide, should_hide_forward_source(SimpleNamespace(hide_forward_source=hide)))
                self.assertEqual(environment == 'true', should_hide_forward_source())

    def test_strict_mode_overrides_legacy_source_setting(self):
        for strict in (False, True):
            rule = SimpleNamespace(hide_forward_source=False, strict_hide_sender=strict)
            self.assertEqual(strict, should_hide_forward_source(rule))

    def test_strict_mode_suppresses_generated_sender_name(self):
        from filters.info_filter import InfoFilter
        async def run():
            for strict in (False, True):
                rule = SimpleNamespace(is_original_link=False, is_original_sender=True,
                                       strict_hide_sender=strict, is_original_time=False)
                sender = SimpleNamespace(first_name="Alice", last_name="", id=42)
                event = SimpleNamespace(sender=sender, message=SimpleNamespace(sender_chat=None),
                                        chat_id=-100123, client=SimpleNamespace())
                context = SimpleNamespace(rule=rule, event=event, sender_info="", errors=[])
                await InfoFilter()._process(context)
                self.assertEqual(not strict, "Alice" in context.sender_info)
        asyncio.run(run())

    def test_strict_mode_clears_prepared_sender_name_without_loading_sender(self):
        from filters.info_filter import InfoFilter
        async def run():
            for add_sender in (False, True):
                rule = SimpleNamespace(is_original_link=False, is_original_sender=add_sender,
                                       strict_hide_sender=True, is_original_time=False)
                context = SimpleNamespace(rule=rule, event=SimpleNamespace(),
                                          sender_info="Alice\n\n", errors=[])
                self.assertTrue(await InfoFilter()._process(context))
                self.assertEqual("", context.sender_info)
        asyncio.run(run())

    def test_strict_mode_reaches_single_album_and_durable_sender_requests(self):
        from filters.sender_filter import SenderFilter
        async def run():
            for grouped in (False, True):
                for durable in (False, True):
                    client = SimpleNamespace(forward_messages=AsyncMock())
                    event = SimpleNamespace(message=SimpleNamespace(id=10), chat_id=-100123)
                    if durable:
                        event.forward_job = SimpleNamespace(random_ids=(123,))
                    context = SimpleNamespace(client=client, event=event,
                        rule=SimpleNamespace(strict_hide_sender=True, hide_forward_source=False),
                        is_media_group=grouped,
                        media_group_messages=[SimpleNamespace(id=11), SimpleNamespace(id=10)] if grouped else [])
                    with patch('filters.sender_filter.forward_messages_idempotent', new_callable=AsyncMock) as send:
                        await SenderFilter()._forward_original_message(context, 'target', None)
                        if durable:
                            self.assertTrue(send.await_args.kwargs['hide_forward_source'])
                            client.forward_messages.assert_not_awaited()
                            args = send.await_args.args
                            self.assertEqual([10, 11] if grouped else 10, args[3])
                        else:
                            self.assertTrue(client.forward_messages.await_args.kwargs['drop_author'])
                            self.assertEqual([10, 11] if grouped else 10, client.forward_messages.await_args.args[1])
        asyncio.run(run())

    def test_strict_mode_copies_media_without_header_or_generated_sender_caption(self):
        from filters.context import MessageContext
        from filters.info_filter import InfoFilter
        from filters.sender_filter import SenderFilter
        from test_zero_download import RecordingClient, message, rule
        from telethon.tl import functions, types
        async def run():
            for grouped in (None, 123):
                r = rule(strict_hide_sender=True, hide_forward_source=False, is_original_sender=True)
                client = RecordingClient()
                original = message(grouped=grouped)
                original.fwd_from = SimpleNamespace(from_name='Alice')
                original.post_author = 'Alice'
                event = SimpleNamespace(message=original, chat_id=-100123, client=client)
                context = MessageContext(client, event, event.chat_id, r)
                context.sender_info = 'Alice\n\n'
                if grouped:
                    context.media_group_messages = [original, message(11, grouped)]
                await InfoFilter()._process(context)
                sender = SenderFilter()
                sender._resolve_target_entity = AsyncMock(return_value=(types.InputPeerSelf(), 123))
                sender._check_target_access = AsyncMock(return_value=True)
                with patch('filters.sender_filter.get_realtime_throttle', return_value=None):
                    self.assertTrue(await sender._process(context))
                request = client.requests[0]
                if grouped:
                    self.assertIsInstance(request, functions.messages.SendMultiMediaRequest)
                    self.assertTrue(all(item.message == 'original' for item in request.multi_media))
                else:
                    self.assertIsInstance(request, functions.messages.SendMediaRequest)
                    self.assertEqual('original', request.message)
                client.download_media.assert_not_awaited()
                client.upload_file.assert_not_awaited()
                self.assertEqual('', context.sender_info)
        asyncio.run(run())

    def test_native_single_and_album_requests_preserve_setting_and_retry_ids(self):
        from telethon.tl.types import InputPeerSelf
        async def run():
            requests = []
            class Client:
                get_input_entity = AsyncMock(side_effect=lambda peer: peer)
                async def __call__(self, request):
                    requests.append(request)
            for ids in ((10,), (10, 11)):
                for hide in (True, False):
                    for _ in range(2):
                        await forward_messages_idempotent(Client(), InputPeerSelf(), InputPeerSelf(), ids, (123,), hide_forward_source=hide)
                    first, retry = requests[-2:]
                    self.assertEqual(hide, first.drop_author)
                    self.assertEqual(list(ids), first.id)
                    self.assertEqual(first.random_id, retry.random_id)
        asyncio.run(run())

    def test_user_transport_uses_rule_setting_in_both_delivery_paths(self):
        from handlers.user_handler import _forward_with_flood_wait
        from telethon.tl.types import InputPeerSelf
        async def run():
            for hide in (True, False):
                client = SimpleNamespace(forward_messages=AsyncMock())
                result = await _forward_with_flood_wait(client, 'target', [10, 11], 'source', 1, hide_forward_source=hide)
                self.assertTrue(result[0])
                self.assertEqual(hide, client.forward_messages.await_args.kwargs['drop_author'])
                with patch('handlers.user_handler.forward_messages_idempotent', new_callable=AsyncMock) as send:
                    result = await _forward_with_flood_wait(client, InputPeerSelf(), [10, 11], InputPeerSelf(), 1, persisted_random_ids=(123,), hide_forward_source=hide)
                    self.assertTrue(result[0])
                    self.assertEqual(hide, send.await_args.kwargs['hide_forward_source'])
        asyncio.run(run())

    def test_migration_defaults_existing_rules_and_keeps_explicit_false(self):
        from sqlalchemy import create_engine, text
        from models.models import Base, migrate_db
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(text('ALTER TABLE forward_rules DROP COLUMN hide_forward_source'))
            connection.execute(text("INSERT INTO forward_rules (id,source_chat_id,target_chat_id,forward_mode,message_mode,is_preview,add_mode,handle_mode,media_type_filter_mode,extension_filter_mode,media_size_filter_mode,media_duration_filter_mode) VALUES (1,1,2,'BLACKLIST','MARKDOWN','FOLLOW','BLACKLIST','FORWARD','BLACKLIST','BLACKLIST','less','less')"))
        migrate_db(engine)
        with engine.begin() as connection:
            self.assertEqual(1, connection.execute(text('SELECT hide_forward_source FROM forward_rules WHERE id=1')).scalar())
            connection.execute(text('UPDATE forward_rules SET hide_forward_source=0 WHERE id=1'))
        migrate_db(engine)
        with engine.connect() as connection:
            self.assertEqual(0, connection.execute(text('SELECT hide_forward_source FROM forward_rules WHERE id=1')).scalar())
        from models.models import ForwardRule
        self.assertIs(ForwardRule.__table__.c.hide_forward_source.default.arg, True)
        engine.dispose()


    def test_strict_mode_migration_preserves_old_hidden_source(self):
        from sqlalchemy import create_engine, text
        from models.models import Base, migrate_db
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(text('ALTER TABLE forward_rules DROP COLUMN strict_hide_sender'))
            connection.execute(text("INSERT INTO forward_rules (id,source_chat_id,target_chat_id,forward_mode,message_mode,is_preview,add_mode,handle_mode,media_type_filter_mode,extension_filter_mode,media_size_filter_mode,media_duration_filter_mode) VALUES (1,1,2,'BLACKLIST','MARKDOWN','FOLLOW','BLACKLIST','FORWARD','BLACKLIST','BLACKLIST','less','less')"))
        migrate_db(engine)
        with engine.connect() as connection:
            self.assertEqual(1, connection.execute(text('SELECT strict_hide_sender FROM forward_rules WHERE id=1')).scalar())
        engine.dispose()

    def test_web_round_trip_and_rule_sync(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from models.models import Base, Chat, ForwardRule, RuleSync
        from web.app.routes import dashboard
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine)
        with factory() as session:
            session.add_all([Chat(id=1, telegram_chat_id='1'), Chat(id=2, telegram_chat_id='2'), Chat(id=3, telegram_chat_id='3')])
            session.add_all([ForwardRule(id=1, source_chat_id=1, target_chat_id=2, enable_sync=True), ForwardRule(id=2, source_chat_id=1, target_chat_id=3)])
            session.add(RuleSync(rule_id=1, sync_rule_id=2))
            session.commit()
        with patch.object(dashboard, 'get_session', factory), patch.object(dashboard, 'init_db_ops', new_callable=AsyncMock, return_value=None):
            for hide in (False, True):
                result = asyncio.run(dashboard._apply_rule_settings(1, {'style': {'hide_forward_source': hide, 'strict_hide_sender': hide}}))
                self.assertTrue(result[0], result)
                with factory() as session:
                    for rule_id in (1, 2):
                        rule = session.get(ForwardRule, rule_id)
                        self.assertEqual(hide, rule.hide_forward_source)
                        self.assertEqual(hide, rule.strict_hide_sender)
                        style = dashboard._serialize_rule_detail(rule, session)['style']
                        self.assertEqual(hide, style['hide_forward_source'])
                        self.assertEqual(hide, style['strict_hide_sender'])
        engine.dispose()


if __name__ == '__main__':
    unittest.main()
