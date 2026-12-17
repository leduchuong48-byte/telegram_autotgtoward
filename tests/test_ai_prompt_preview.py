import unittest

from utils.common import format_bot_prompt_preview


class BotPromptPreviewTests(unittest.TestCase):
    def test_long_bot_prompt_preview_is_bounded_and_directs_to_webui(self):
        prompt = "a" * 501

        preview = format_bot_prompt_preview(prompt)

        self.assertIn("a" * 500, preview)
        self.assertNotIn("a" * 501, preview)
        self.assertIn("501", preview)
        self.assertIn("WebUI", preview)

    def test_short_bot_prompt_preview_keeps_full_text(self):
        self.assertEqual(format_bot_prompt_preview("short prompt"), "short prompt")
