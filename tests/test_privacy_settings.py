import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from models.models import Base, Chat, ForwardRule, RuleSync
from forwarding.telethon_transport import should_hide_forward_source, set_privacy_mode
from storage.privacy_migration import migrate_privacy_mode


class PrivacySettingsTests(unittest.TestCase):
    def make_database(self):
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine)
        with factory() as session:
            session.add_all([Chat(id=i, telegram_chat_id=str(i)) for i in range(1, 5)])
            session.add_all([ForwardRule(id=1, source_chat_id=1, target_chat_id=2, enable_sync=True,
                strict_hide_sender=False, hide_forward_source=True, is_original_sender=True,
                userinfo_template='{name}'),
                ForwardRule(id=2, source_chat_id=1, target_chat_id=3, strict_hide_sender=True),
                ForwardRule(id=3, source_chat_id=1, target_chat_id=4, strict_hide_sender=False, hide_forward_source=False)])
            session.add(RuleSync(rule_id=1, sync_rule_id=2))
            session.commit()
        self.addCleanup(engine.dispose)
        return engine, factory

    def test_canonical_false_cannot_be_overridden_by_old_field_or_environment(self):
        with patch.dict('os.environ', HIDE_FORWARD_SOURCE='true'):
            rule = NS(strict_hide_sender=False, hide_forward_source=True)
            self.assertFalse(should_hide_forward_source(rule))
            set_privacy_mode(rule, True)
            self.assertTrue(rule.strict_hide_sender and rule.hide_forward_source)
            set_privacy_mode(rule, False)
            self.assertFalse(rule.strict_hide_sender or rule.hide_forward_source)

    def test_migration_combines_legacy_states_once_and_keeps_sender_preferences(self):
        engine, factory = self.make_database()
        with factory() as s:
            s.get(ForwardRule, 2).hide_forward_source = False
            s.commit()
        migrate_privacy_mode(engine)
        with factory() as s:
            self.assertTrue(s.get(ForwardRule, 1).strict_hide_sender)
            self.assertTrue(s.get(ForwardRule, 2).strict_hide_sender)
            self.assertFalse(s.get(ForwardRule, 3).strict_hide_sender)
            self.assertTrue(s.get(ForwardRule, 1).is_original_sender)
            self.assertEqual('{name}', s.get(ForwardRule, 1).userinfo_template)
            set_privacy_mode(s.get(ForwardRule, 1), False)
            s.commit()
        migrate_privacy_mode(engine)
        with factory() as s:
            self.assertFalse(s.get(ForwardRule, 1).strict_hide_sender)
            self.assertFalse(s.get(ForwardRule, 1).hide_forward_source)
        with engine.connect() as c:
            self.assertEqual(1, c.execute(text('SELECT count(*) FROM schema_migrations WHERE version=401')).scalar())

    def test_failed_migration_rolls_back_flags_and_marker(self):
        from sqlalchemy import event
        engine, factory = self.make_database()
        def fail_before_marker(conn, cursor, statement, parameters, context, executemany):
            if 'INSERT INTO schema_migrations' in statement:
                raise RuntimeError('simulated migration failure')
        event.listen(engine, 'before_cursor_execute', fail_before_marker)
        try:
            with self.assertRaises(RuntimeError):
                migrate_privacy_mode(engine)
        finally:
            event.remove(engine, 'before_cursor_execute', fail_before_marker)
        with factory() as s:
            self.assertFalse(s.get(ForwardRule, 1).strict_hide_sender)
            self.assertTrue(s.get(ForwardRule, 1).hide_forward_source)
        with engine.connect() as c:
            self.assertEqual(0, c.execute(text('SELECT count(*) FROM schema_migrations WHERE version=401')).scalar())

    def test_web_old_new_and_conflicting_fields_sync_and_isolate_rules(self):
        from web.app.routes import dashboard
        engine, factory = self.make_database()
        cases = [({'strict_hide_sender': False}, False),
                 ({'hide_forward_source': 'true'}, True),
                 ({'strict_hide_sender': False, 'hide_forward_source': True}, False),
                 ({'strict_hide_sender': True, 'hide_forward_source': False}, True)]
        with patch.object(dashboard, 'get_session', factory), patch.object(dashboard, 'init_db_ops', new_callable=AsyncMock, return_value=None):
            for style, expected in cases:
                result = asyncio.run(dashboard._apply_rule_settings(1, {'style': style}))
                self.assertTrue(result[0], result)
                with factory() as s:
                    for rid in (1, 2):
                        rule = s.get(ForwardRule, rid)
                        self.assertEqual(expected, rule.strict_hide_sender)
                        self.assertEqual(expected, rule.hide_forward_source)
                        serialized = dashboard._serialize_rule_detail(rule, s)['style']
                        self.assertEqual(expected, serialized['strict_hide_sender'])
                        self.assertEqual(expected, serialized['hide_forward_source'])
                    self.assertFalse(s.get(ForwardRule, 3).strict_hide_sender)
                    self.assertFalse(s.get(ForwardRule, 3).hide_forward_source)

    def test_bot_new_and_stale_legacy_buttons_update_canonical_state_and_sync(self):
        from handlers.button.callback import callback_handlers as callbacks
        from handlers.button.settings_manager import RULE_SETTINGS
        _, factory = self.make_database()
        async def run():
            event = NS(answer=AsyncMock())
            message = NS(edit=AsyncMock())
            with patch.object(callbacks, 'create_buttons', new_callable=AsyncMock, return_value=[]), patch.object(callbacks, 'create_settings_text', new_callable=AsyncMock, return_value='settings'):
                for field in ('strict_hide_sender', 'hide_forward_source'):
                    with factory() as s:
                        before = should_hide_forward_source(s.get(ForwardRule, 1))
                        self.assertTrue(await callbacks.update_rule_setting(event, '1', s, message, field, RULE_SETTINGS[field], 'rule'))
                    with factory() as s:
                        for rid in (1, 2):
                            self.assertEqual(not before, s.get(ForwardRule, rid).strict_hide_sender)
                            self.assertEqual(not before, s.get(ForwardRule, rid).hide_forward_source)
                        self.assertFalse(s.get(ForwardRule, 3).strict_hide_sender)
        asyncio.run(run())

    def test_loader_reads_only_selected_rule_and_missing_rule_fails(self):
        from managers import backfill_manager as manager
        _, factory = self.make_database()
        with patch.object(manager, 'get_session', factory):
            self.assertFalse(manager._load_privacy_mode(1))
            self.assertTrue(manager._load_privacy_mode(2))
            with factory() as s:
                set_privacy_mode(s.get(ForwardRule, 1), True)
                s.commit()
            self.assertTrue(manager._load_privacy_mode(1))
            with self.assertRaises(ValueError):
                manager._load_privacy_mode(999)


if __name__ == '__main__':
    unittest.main()
