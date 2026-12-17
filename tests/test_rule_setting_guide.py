"""The help view must stay read-only and recover the active rule."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from handlers.button.callback.callback_handlers import callback_rule_setting_guide
from utils.rule_setting_guide import GUIDE, SECTIONS, guide_text


class RuleSettingGuideTests(unittest.TestCase):
    def test_each_topic_has_the_five_sections(self):
        self.assertEqual(4, len(GUIDE))
        for topic in GUIDE:
            text = guide_text(topic)
            for section in SECTIONS:
                self.assertIn(section + "：", text)

    def test_menu_restores_two_columns_and_preserves_actions(self):
        from unittest.mock import patch
        from handlers.button.settings_manager import RULE_SETTINGS, create_buttons
        from handlers.button.button_helpers import create_other_settings_buttons

        async def run():
            required = {
                "toggle_current", "toggle_enable_rule", "toggle_add_mode",
                "toggle_filter_user_info", "toggle_handle_mode", "toggle_forward_mode",
                "toggle_bot", "rule_setting_guide",
                "toggle_replace", "toggle_message_mode", "toggle_preview",
                "toggle_original_link", "toggle_original_sender", "toggle_original_time",
                "toggle_delete_original", "toggle_enable_comment_button",
                "toggle_enable_delay", "toggle_strict_hide_sender", "toggle_enable_sync",
                "set_sync_rule", "ai_settings", "media_settings", "other_settings",
                "push_settings", "forward_all_videos", "perform_delete_rule",
                "settings", "close_settings",
            }
            for use_bot in (True, False):
                values = {name: next(iter(config["values"])) for name, config in RULE_SETTINGS.items() if "values" in config}
                values.update(id=41, use_bot=use_bot, delay_seconds=5,
                              target_chat=SimpleNamespace(current_add_id="1"),
                              source_chat=SimpleNamespace(telegram_chat_id="1"))
                rule = SimpleNamespace(**values)
                with patch("handlers.button.settings_manager.get_session"):
                    rows = await create_buttons(rule)
                actions = [button.data.decode().split(":")[0] for row in rows for button in row]
                self.assertTrue(required <= set(actions), required - set(actions))
                self.assertEqual(len(actions), len(set(actions)))
                self.assertTrue(any(len(row) == 2 for row in rows))
                self.assertLessEqual(len(rows), 17)
                self.assertTrue(all(len(row) <= 2 for row in rows))
                self.assertNotIn("toggle_hide_forward_source", actions)
                self.assertNotIn("set_delay_time", actions)
                self.assertEqual("toggle_strict_hide_sender", next(
                    row[1].data.decode().split(":")[0] for row in rows
                    if row[0].data.decode().startswith("toggle_enable_delay:")))
                for row in rows:
                    if len(row) == 2:
                        for button in row:
                            self.assertLessEqual(len(button.text), 18)
                with patch("handlers.button.button_helpers.get_session"):
                    other = await create_other_settings_buttons(rule)
                self.assertIn("set_delay_time", [button.data.decode().split(":")[0] for row in other for button in row])
        asyncio.run(run())

    def test_strict_mode_shows_effective_privacy_state_and_keeps_layout(self):
        from unittest.mock import patch
        from handlers.button.settings_manager import RULE_SETTINGS, create_buttons, create_settings_text

        async def run():
            values = {name: next(iter(config["values"])) for name, config in RULE_SETTINGS.items() if "values" in config}
            values.update(id=41, use_bot=False, hide_forward_source=False,
                          is_original_sender=True, strict_hide_sender=False,
                          target_chat=SimpleNamespace(current_add_id="1", name="目标"),
                          source_chat=SimpleNamespace(telegram_chat_id="1", name="来源"))
            rule = SimpleNamespace(**values)
            for strict in (False, True, False):
                rule.strict_hide_sender = strict
                with patch("handlers.button.settings_manager.UFB_ENABLED", "true"):
                    rows = await create_buttons(rule)
                actions = {button.data.decode().split(":")[0]: button for row in rows for button in row}
                self.assertEqual(15, len(rows))
                self.assertTrue(all(len(row) <= 2 for row in rows))
                self.assertIn("toggle_ufb", actions)
                self.assertEqual(strict, "强制隐藏" in actions["toggle_original_sender"].text)
                self.assertIn("隐藏转发模式", actions["toggle_strict_hide_sender"].text)
                self.assertEqual(strict, "强制隐藏" in await create_settings_text(rule))
                self.assertFalse(rule.hide_forward_source)
                self.assertTrue(rule.is_original_sender)
                for row in rows:
                    for button in row:
                        if len(row) == 2:
                            self.assertLessEqual(len(button.text), 18)
                body_rows = [tuple(button.data.decode().split(":")[0] for button in row) for row in rows]
                self.assertEqual([
                    ("toggle_replace", "toggle_message_mode"),
                    ("toggle_preview", "toggle_original_link"),
                    ("toggle_original_sender", "toggle_original_time"),
                    ("toggle_delete_original", "toggle_enable_comment_button"),
                    ("toggle_enable_delay", "toggle_strict_hide_sender"),
                    ("toggle_enable_sync", "set_sync_rule"),
                ], body_rows[4:10])
        asyncio.run(run())

    def test_old_page_callback_and_toggle_return_to_main_menu(self):
        from unittest.mock import patch
        from handlers.button.callback.callback_handlers import callback_rule_settings, update_rule_setting
        from handlers.button.settings_manager import RULE_SETTINGS

        async def run():
            rule = SimpleNamespace(id=41, enable_rule=True, enable_sync=False)
            session = Mock()
            session.query.return_value.get.return_value = rule
            event = SimpleNamespace(answer=AsyncMock())
            message = SimpleNamespace(edit=AsyncMock())
            with patch("handlers.button.callback.callback_handlers.create_buttons", new_callable=AsyncMock, return_value=[]) as menu, patch(
                "handlers.button.callback.callback_handlers.create_settings_text", new_callable=AsyncMock, return_value="设置"
            ):
                await callback_rule_settings(event, "41:2", session, message, "")
                session.query.return_value.get.assert_called_with("41")
                menu.assert_awaited_with(rule)
                result = await update_rule_setting(event, "41:2", session, message,
                                                    "enable_rule", RULE_SETTINGS["enable_rule"], "rule")
                self.assertTrue(result)
                self.assertFalse(rule.enable_rule)
                menu.assert_awaited_with(rule)
                session.commit.assert_called()
        asyncio.run(run())

    def test_bot_help_navigation_and_missing_rule(self):
        async def run():
            rule = SimpleNamespace(id=41, use_bot=False)
            session = Mock()
            session.query.return_value.get.return_value = rule
            event = SimpleNamespace(answer=AsyncMock())
            message = SimpleNamespace(edit=AsyncMock())
            await callback_rule_setting_guide(event, "41", session, message, "")
            directory = message.edit.await_args
            self.assertIn("四项设置说明", directory.args[0])
            self.assertEqual(5, len(directory.kwargs["buttons"]))
            await callback_rule_setting_guide(event, "41:sender", session, message, "")
            topic = message.edit.await_args
            self.assertIn("用户账号", topic.args[0])
            self.assertEqual("返回规则设置", topic.kwargs["buttons"][-1][0].text)
            session.query.return_value.get.return_value = None
            message.edit.reset_mock()
            await callback_rule_setting_guide(event, "41", session, message, "")
            event.answer.assert_awaited_with("规则不存在")
            message.edit.assert_not_awaited()
            session.commit.assert_not_called()
            session.add.assert_not_called()
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
