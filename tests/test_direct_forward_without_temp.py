import asyncio
import importlib
import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def stub_module(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    return module


class _BaseFilter:
    def __init__(self, name=None):
        self.name = name or self.__class__.__name__


class _DummySession:
    def query(self, *args, **kwargs):
        return SimpleNamespace(filter_by=lambda **kw: SimpleNamespace(first=lambda: None))

    def close(self):
        return None


class _DummyThrottle:
    async def wait(self):
        return None

    def on_success(self):
        return None

    def on_failure(self):
        return None

    def on_flood_wait(self, seconds):
        return None


stub_module("dotenv", load_dotenv=lambda: None)
stub_module("pytz")
stub_module("apprise", Apprise=object)
stub_module("sqlalchemy", text=lambda value: value)
stub_module("filters.base_filter", BaseFilter=_BaseFilter)
stub_module("utils.constants", TEMP_DIR=str(ROOT / "temp"))


async def _fake_media_size(media):
    return getattr(getattr(media, "document", None), "size", 0)


stub_module("utils.media", get_media_size=_fake_media_size, get_max_media_size=lambda: 15 * 1024 * 1024)
stub_module("utils.common", get_db_ops=lambda: None)
stub_module("utils.throttle", get_realtime_throttle=lambda key: _DummyThrottle())
stub_module(
    "models.models",
    MediaTypes=object,
    PushConfig=object,
    get_session=lambda: _DummySession(),
)


class _FloodWaitError(Exception):
    def __init__(self, seconds=0):
        self.seconds = seconds


stub_module("telethon")
stub_module("telethon.errors", FloodWaitError=_FloodWaitError)
stub_module(
    "telethon.errors.rpcerrorlist",
    ChannelPrivateError=Exception,
    ChatWriteForbiddenError=Exception,
    UserNotParticipantError=Exception,
)


class _DocumentAttributeAudio:
    def __init__(self, duration=None, voice=False):
        self.duration = duration
        self.voice = voice


class _DocumentAttributeVideo:
    def __init__(self, duration=None):
        self.duration = duration


stub_module(
    "telethon.tl.types",
    DocumentAttributeAudio=_DocumentAttributeAudio,
    DocumentAttributeVideo=_DocumentAttributeVideo,
)


from enums.enums import AddMode, HandleMode, PreviewMode  # noqa: E402

stub_module("forwarding.reference_transport", copy_media_references=AsyncMock(), MediaReferenceUnsupported=RuntimeError)

InitFilter = importlib.import_module("filters.init_filter").InitFilter  # noqa: E402
MediaFilter = importlib.import_module("filters.media_filter").MediaFilter  # noqa: E402
SenderFilter = importlib.import_module("filters.sender_filter").SenderFilter  # noqa: E402
PushFilter = importlib.import_module("filters.push_filter").PushFilter  # noqa: E402


def make_rule(**overrides):
    values = {
        "use_bot": True,
        "hide_forward_source": True,
        "enable_media_type_filter": True,
        "is_replace": False,
        "is_ai": False,
        "enable_comment_button": False,
        "is_original_link": False,
        "is_original_sender": False,
        "is_original_time": False,
        "enable_extension_filter": False,
        "enable_media_size_filter": False,
        "enable_media_duration_filter": False,
        "enable_push": False,
        "enable_only_push": False,
        "media_allow_text": False,
        "handle_mode": HandleMode.FORWARD,
        "is_preview": PreviewMode.FOLLOW,
        "max_media_size": 15,
        "media_size_filter_mode": "less",
        "media_duration_minutes": 10,
        "media_duration_filter_mode": "less",
        "is_send_over_media_size_message": True,
        "extension_filter_mode": AddMode.BLACKLIST,
        "message_mode": SimpleNamespace(value="Markdown"),
        "target_chat": SimpleNamespace(telegram_chat_id="123", name="target", username=None),
        "id": 1,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def make_document_message(file_name="video.mp4", grouped_id=None, duration=60, size=5 * 1024 * 1024, msg_id=101):
    download_media = AsyncMock(side_effect=AssertionError("download_media should not be called"))
    document = SimpleNamespace(
        size=size,
        mime_type="video/mp4",
        attributes=[
            SimpleNamespace(file_name=file_name),
            _DocumentAttributeVideo(duration=duration),
        ],
    )
    media = SimpleNamespace(document=document)
    return SimpleNamespace(
        id=msg_id,
        text="hello",
        caption=None,
        buttons=None,
        media=media,
        document=document,
        photo=None,
        video=None,
        audio=None,
        voice=None,
        grouped_id=grouped_id,
        download_media=download_media,
    )


def make_context(rule=None, message=None):
    message = message or make_document_message()
    event = SimpleNamespace(message=message, chat_id=999, client=SimpleNamespace(iter_messages=None))
    return SimpleNamespace(
        rule=rule or make_rule(),
        event=event,
        client=SimpleNamespace(forward_messages=AsyncMock()),
        media_files=[],
        skipped_media=[],
        media_group_messages=[],
        forwarded_messages=[],
        errors=[],
        sender_info="",
        time_info="",
        original_link="",
        message_text=message.text or "",
        original_message_text=message.text or "",
        check_message_text=message.text or "",
        buttons=None,
        should_forward=True,
        forward_via_forward_messages=False,
        media_blocked=False,
        is_media_group=message.grouped_id is not None,
        stop_reason=None,
        stop_reason_detail="",
    )


class DirectForwardWithoutTempTests(unittest.TestCase):
    def test_sender_checkpoints_primary_delivery_before_post_delivery_filters(self):
        source = (ROOT / "filters/sender_filter.py").read_text(encoding="utf-8")
        push = (ROOT / "filters/push_filter.py").read_text(encoding="utf-8")

        self.assertIn("primary_delivery_started", source)
        self.assertIn("primary_delivered", source)
        self.assertIn("mark_primary_delivered", source)
        self.assertIn("push_delivery_started", push)
        self.assertIn("mark_push_delivered", push)

    def test_all_materialized_media_uses_the_dedicated_runtime_temp_directory(self):
        sender = (ROOT / "filters/sender_filter.py").read_text(encoding="utf-8")
        push = (ROOT / "filters/push_filter.py").read_text(encoding="utf-8")
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")

        self.assertNotIn("os.path.join(os.getcwd(), 'temp')", sender)
        self.assertNotIn("os.path.join(os.getcwd(), 'temp')", push)
        self.assertIn("/app/runtime/temp", dockerfile)
        self.assertIn("/runtime/temp/*", dockerignore)

    def test_single_media_push_does_not_suppress_delivery_errors(self):
        async def run():
            media_path = ROOT / "test-push-media.tmp"
            media_path.write_bytes(b"payload")
            self.addCleanup(media_path.unlink, missing_ok=True)
            context = make_context(rule=make_rule(), message=make_document_message())
            context.media_files = [str(media_path)]
            push_filter = PushFilter()
            push_filter._send_push_notification = AsyncMock(
                side_effect=RuntimeError("push failed")
            )
            config = SimpleNamespace(media_send_mode="Single", push_channel="json://")

            with self.assertRaisesRegex(RuntimeError, "push failed"):
                await push_filter._push_single_media(context, [config])

        asyncio.run(run())

    def test_push_notification_raises_when_apprise_reports_failure(self):
        async def run():
            apprise_client = SimpleNamespace(
                add=Mock(return_value=True),
                notify=Mock(return_value=False),
            )
            push_module = importlib.import_module("filters.push_filter")
            original_apprise = push_module.apprise.Apprise
            push_module.apprise.Apprise = Mock(return_value=apprise_client)
            self.addCleanup(setattr, push_module.apprise, "Apprise", original_apprise)
            config = SimpleNamespace(media_send_mode="Single", push_channel="json://")

            with self.assertRaisesRegex(RuntimeError, "push delivery failed"):
                await PushFilter()._send_push_notification(
                    [config],
                    "message",
                )

        asyncio.run(run())

    def test_push_filter_cleans_sender_media_after_failure(self):
        async def run():
            media_path = ROOT / "test-push-cleanup.tmp"
            media_path.write_bytes(b"payload")
            self.addCleanup(media_path.unlink, missing_ok=True)
            context = make_context(
                rule=make_rule(enable_push=True),
                message=make_document_message(),
            )
            context.media_files = [str(media_path)]

            query = SimpleNamespace(
                filter=lambda *args: SimpleNamespace(
                    all=lambda: [SimpleNamespace(
                        media_send_mode="Single",
                        push_channel="json://",
                    )]
                )
            )
            session = SimpleNamespace(query=lambda *args: query, close=lambda: None)
            push_module = importlib.import_module("filters.push_filter")
            original_get_session = push_module.get_session
            original_push_config = push_module.PushConfig
            push_module.get_session = lambda: session
            push_module.PushConfig = SimpleNamespace(
                rule_id=SimpleNamespace(),
                enable_push_channel=SimpleNamespace(),
            )
            self.addCleanup(setattr, push_module, "get_session", original_get_session)
            self.addCleanup(setattr, push_module, "PushConfig", original_push_config)

            push_filter = PushFilter()
            push_filter._push_single_media = AsyncMock(
                side_effect=RuntimeError("push failed")
            )

            self.assertFalse(await push_filter._process(context))
            self.assertFalse(media_path.exists())

        asyncio.run(run())

    def test_direct_forward_predicate_allows_metadata_only_filters(self):
        rule = make_rule(
            enable_media_size_filter=True,
            enable_media_duration_filter=True,
            enable_extension_filter=True,
        )

        self.assertTrue(InitFilter()._should_forward_without_download(rule))

    def test_single_media_direct_forward_skips_temp_download(self):
        async def run():
            message = make_document_message()
            context = make_context(rule=make_rule(enable_media_duration_filter=True), message=message)
            context.forward_via_forward_messages = InitFilter()._should_forward_without_download(context.rule)

            media_filter = MediaFilter()
            media_filter._get_media_duration_seconds = lambda msg: 60
            media_filter._is_media_extension_allowed = AsyncMock(return_value=True)
            media_filter._is_media_type_blocked = AsyncMock(return_value=False)

            await media_filter._process_single_media(context)

            self.assertTrue(context.forward_via_forward_messages)
            self.assertEqual([], context.media_files)
            message.download_media.assert_not_awaited()

        asyncio.run(run())

    def test_sender_filter_uses_forward_messages_for_direct_media_group(self):
        async def run():
            message = make_document_message(grouped_id=555, msg_id=100)
            grouped = [
                make_document_message(file_name="a.mp4", grouped_id=555, msg_id=100),
                make_document_message(file_name="b.mp4", grouped_id=555, msg_id=101),
            ]
            context = make_context(rule=make_rule(enable_media_duration_filter=True), message=message)
            context.is_media_group = True
            context.media_group_messages = grouped
            context.forward_via_forward_messages = True

            sender = SenderFilter()
            forward_mock = AsyncMock()
            context.client.forward_messages = forward_mock

            await sender._forward_original_message(context, "target", None)

            forward_mock.assert_awaited_once_with("target", [100, 101], 999, drop_author=True)
            for item in grouped:
                item.download_media.assert_not_awaited()

        asyncio.run(run())


    def test_sender_filter_respects_visible_source_for_single_and_album(self):
        async def run():
            for grouped_id in (None, 555):
                for hide in (True, False):
                    message = make_document_message(grouped_id=grouped_id, msg_id=100)
                    context = make_context(rule=make_rule(hide_forward_source=hide), message=message)
                    context.is_media_group = bool(grouped_id)
                    context.media_group_messages = [message] if grouped_id else []
                    forward = AsyncMock()
                    context.client.forward_messages = forward
                    await SenderFilter()._forward_original_message(context, "target", None)
                    self.assertEqual(hide, forward.await_args.kwargs['drop_author'])
                    with patch('filters.sender_filter.forward_messages_idempotent', new_callable=AsyncMock) as send:
                        context.event.forward_job = SimpleNamespace(random_ids=(123,))
                        await SenderFilter()._forward_original_message(context, "target", None)
                        self.assertEqual(hide, send.await_args.kwargs['hide_forward_source'])
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
