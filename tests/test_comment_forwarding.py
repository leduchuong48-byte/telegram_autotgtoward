import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from telethon import utils
from telethon.errors import ChatForwardsRestrictedError, MsgIdInvalidError
from telethon.tl import functions, types

from enums.enums import HandleMode, MessageMode
from filters.comment_button_filter import CommentButtonFilter
from filters.comment_forward_filter import CommentForwardFilter
from filters.context import MessageContext
from filters.reply_filter import ReplyFilter
from forwarding.comment_transport import (
    COMMENT_SCOPE_ALL,
    COMMENT_SCOPE_OWNER_ONLY,
    clear_comment_caches,
    forward_existing_comments,
    normalize_comment_forward_scope,
    resolve_discussion_context,
)
from forwarding.media_policy import DownloadForbidden, require_download_permission


def _make_doc(mid: int):
    return types.Document(
        id=mid,
        access_hash=1000 + mid,
        file_reference=b"ref",
        date=datetime.now(timezone.utc),
        mime_type="video/mp4",
        size=4096,
        dc_id=2,
        attributes=[types.DocumentAttributeFilename(f"clip_{mid}.mp4")],
    )


def _make_comment_msg(
    mid: int,
    text: str = "",
    from_id=None,
    sender_id=None,
    with_media: bool = False,
    grouped_id=None,
    noforwards: bool = False,
    fwd_from=None,
):
    doc = _make_doc(mid) if with_media else None
    media = types.MessageMediaDocument(document=doc) if doc else None

    async def _forbidden_download(*args, **kwargs):
        require_download_permission()
        raise AssertionError("comment forwarding must never download media")

    return NS(
        id=mid,
        text=text,
        message=text,
        from_id=from_id,
        sender_id=sender_id,
        media=media,
        document=doc,
        photo=None,
        grouped_id=grouped_id,
        noforwards=noforwards,
        fwd_from=fwd_from,
        date=datetime.now(timezone.utc) - timedelta(hours=2),
        download_media=AsyncMock(side_effect=_forbidden_download),
    )


class FakeMTProtoClient:
    def __init__(self, *, is_bot: bool = False, discussion_map=None, replies=None, full_channel_map=None, admin_ids=None, restrict_send_media: bool = False):
        self._is_bot = is_bot
        self.discussion_map = discussion_map or {}
        self.replies = replies or []
        self.full_channel_map = full_channel_map or {}
        self.admin_ids = admin_ids or []
        self.restrict_send_media = restrict_send_media
        self.sent_messages = []
        self.media_requests = []
        self.download_media = AsyncMock(side_effect=AssertionError("download_media must not be called"))
        self.download_file = AsyncMock(side_effect=AssertionError("download_file must not be called"))
        self.upload_file = AsyncMock(side_effect=AssertionError("upload_file must not be called"))

    async def is_bot(self):
        return self._is_bot

    async def get_me(self):
        return NS(id=999 if self._is_bot else 888, bot=self._is_bot)

    async def get_entity(self, peer):
        if isinstance(peer, NS) or isinstance(peer, types.Channel):
            return peer
        return self.discussion_map.get(("entity", peer), peer)

    async def get_input_entity(self, peer):
        cid = getattr(peer, "id", peer)
        return types.InputPeerChannel(abs(int(cid)), 12345)

    async def _parse_message_text(self, text, parse_mode):
        return text, []

    def build_reply_markup(self, buttons):
        return buttons

    def _get_response_message(self, random_ids, updates, target_peer):
        return [NS(id=5000 + i) for i, _ in enumerate(random_ids)]

    async def send_message(self, entity, message, **kwargs):
        self.sent_messages.append((entity, message, kwargs))
        return NS(id=6000 + len(self.sent_messages))

    async def iter_participants(self, peer, filter=None):
        for uid in self.admin_ids:
            yield NS(id=uid)

    async def iter_messages(self, entity, reply_to=None, reverse=False, limit=None):
        items = list(self.replies)
        for item in items[: limit or len(items)]:
            yield item

    async def __call__(self, request):
        if isinstance(request, functions.messages.GetDiscussionMessageRequest):
            key = (getattr(request.peer, "id", request.peer), int(request.msg_id))
            result = self.discussion_map.get(key)
            if isinstance(result, Exception):
                raise result
            if result is None:
                raise MsgIdInvalidError(request=request)
            return result
        if isinstance(request, functions.channels.GetFullChannelRequest):
            cid = getattr(request.channel, "id", request.channel)
            linked = self.full_channel_map.get(cid)
            return NS(full_chat=NS(linked_chat_id=linked))
        if isinstance(request, (functions.messages.SendMediaRequest, functions.messages.SendMultiMediaRequest)):
            if self.restrict_send_media:
                raise ChatForwardsRestrictedError(request=request)
            self.media_requests.append(request)
            return NS(updates=[])
        raise AssertionError(f"Unexpected request: {type(request)}")


class CommentForwardingTests(unittest.TestCase):
    def setUp(self):
        clear_comment_caches()

    def test_exact_discussion_message_link_without_guessing_or_sleep(self):
        async def run():
            channel = NS(id=3352968142, username="gayhuang", broadcast=True, noforwards=False)
            discussion_chat = NS(id=3933483526, megagroup=True, noforwards=False)
            discussion_resp = NS(
                messages=[NS(id=1205, peer_id=types.PeerChannel(3933483526))],
                chats=[discussion_chat],
            )
            user_client = FakeMTProtoClient(
                is_bot=False,
                discussion_map={(3352968142, 42): discussion_resp, ("entity", -1003352968142): channel},
            )
            bot_client = FakeMTProtoClient(is_bot=True)
            old_msg = NS(
                id=42,
                text="历史旧帖",
                media=None,
                grouped_id=None,
                buttons=None,
                date=datetime.now(timezone.utc) - timedelta(days=90),
                replies=NS(comments=True, replies=7),
            )
            rule = NS(enable_comment_button=True, message_mode=MessageMode.MARKDOWN)
            event = NS(chat_id=-1003352968142, message=old_msg, client=user_client)
            ctx = MessageContext(bot_client, event, "-1003352968142", rule)

            with patch("filters.comment_button_filter.get_main_module", new=AsyncMock(return_value=NS(user_client=user_client))), \
                 patch("forwarding.comment_transport.asyncio.sleep", new=AsyncMock()) as sleep_mock:
                await CommentButtonFilter()._process(ctx)

            sleep_mock.assert_not_awaited()
            self.assertEqual("https://t.me/gayhuang/42?comment=1205", ctx.comment_link)
            self.assertEqual(1, len(ctx.buttons))
            self.assertEqual("💬 查看评论区 (7)", ctx.buttons[0][0].text)
            self.assertEqual("https://t.me/gayhuang/42?comment=1205", ctx.buttons[0][0].url)

        asyncio.run(run())

    def test_private_channel_and_user_client_fallback_embeds_link_instead_of_button(self):
        async def run():
            channel = NS(id=222333444, username=None, usernames=[], broadcast=True, noforwards=False)
            discussion_chat = NS(id=555666777, megagroup=True, noforwards=False)
            discussion_resp = NS(
                messages=[NS(id=901, peer_id=types.PeerChannel(555666777))],
                chats=[discussion_chat],
            )
            user_client = FakeMTProtoClient(
                is_bot=False,
                discussion_map={(222333444, 88): discussion_resp, ("entity", -100222333444): channel},
            )
            msg = NS(
                id=88,
                text="私有频道帖子",
                media=None,
                grouped_id=123456,
                buttons=None,
                date=datetime.now(timezone.utc) - timedelta(hours=3),
                replies=NS(comments=True, replies=2),
            )
            rule = NS(
                enable_comment_button=True,
                message_mode=MessageMode.MARKDOWN,
                target_chat=NS(telegram_chat_id="4343017191"),
            )
            event = NS(chat_id=-100222333444, message=msg, client=user_client)
            ctx = MessageContext(user_client, event, "-100222333444", rule)
            ctx.forwarded_messages = [NS(id=700)]

            with patch("filters.comment_button_filter.get_main_module", new=AsyncMock(return_value=NS(user_client=user_client))):
                await CommentButtonFilter()._process(ctx)
                await ReplyFilter()._process(ctx)

            self.assertEqual("https://t.me/c/222333444/88?comment=901", ctx.comment_link)
            self.assertTrue(ctx.comment_link_embedded)
            self.assertIsNone(ctx.buttons)
            self.assertIn("[💬 查看评论区 (2)](https://t.me/c/222333444/88?comment=901)", ctx.original_link)
            self.assertEqual([], user_client.sent_messages)

        asyncio.run(run())

    def test_post_without_discussion_thread_is_cleanly_skipped(self):
        async def run():
            channel = NS(id=3352968142, username="gayhuang", broadcast=True, noforwards=False)
            user_client = FakeMTProtoClient(is_bot=False, discussion_map={})
            old_msg = NS(
                id=5,
                text="无评论区帖子",
                date=datetime.now(timezone.utc) - timedelta(days=5),
                replies=NS(comments=False, replies=0),
            )
            ctx = await resolve_discussion_context(user_client, channel, 5, message=old_msg)
            self.assertIsNone(ctx)

        asyncio.run(run())

    def test_owner_only_default_forwards_owner_media_zero_download_to_target_discussion(self):
        async def run():
            src_channel = NS(id=1001, username="src_chan", broadcast=True, noforwards=True)
            src_discussion = NS(id=2002, megagroup=True, noforwards=False)
            tgt_channel = NS(id=3003, username="tgt_chan", broadcast=True, noforwards=False)
            tgt_discussion = NS(id=4004, megagroup=True, noforwards=False)

            root_auto_fwd = _make_comment_msg(
                mid=500,
                text="auto forwarded root",
                from_id=types.PeerChannel(1001),
                fwd_from=NS(from_id=types.PeerChannel(1001), channel_post=10),
            )
            owner_album_1 = _make_comment_msg(
                mid=501, text="完整版合集", from_id=types.PeerChannel(1001), with_media=True, grouped_id=777
            )
            owner_album_2 = _make_comment_msg(
                mid=502, text="", from_id=types.PeerChannel(1001), with_media=True, grouped_id=777
            )
            random_user_comment = _make_comment_msg(
                mid=503, text="路人评论", from_id=types.PeerUser(12345), sender_id=12345
            )
            admin_text_comment = _make_comment_msg(
                mid=504, text="管理员补充说明", from_id=types.PeerUser(7777), sender_id=7777
            )

            user_client = FakeMTProtoClient(
                is_bot=False,
                discussion_map={
                    (1001, 10): NS(messages=[NS(id=500, peer_id=types.PeerChannel(2002))], chats=[src_discussion]),
                    (3003, 900): NS(messages=[NS(id=8800, peer_id=types.PeerChannel(4004))], chats=[tgt_discussion]),
                },
                full_channel_map={3003: 4004},
                replies=[root_auto_fwd, owner_album_1, owner_album_2, random_user_comment, admin_text_comment],
                admin_ids=[7777],
            )
            bot_client = FakeMTProtoClient(is_bot=True)
            rule = NS(
                id=54,
                enable_comment_forward=True,
                comment_forward_scope=COMMENT_SCOPE_OWNER_ONLY,
                comment_forward_max_count=30,
            )

            stats = await forward_existing_comments(
                user_client=user_client,
                delivery_client=bot_client,
                rule=rule,
                source_channel_entity=src_channel,
                source_post_id=10,
                target_entity=tgt_channel,
                target_root_msg_id=900,
                parse_mode="Markdown",
            )

            self.assertEqual({"sent": 2, "protected_fallback": 0, "skipped": 1, "errors": 0}, stats)
            # Album sent via SendMultiMediaRequest with reply_to=8800 (target discussion root), zero download!
            self.assertEqual(1, len(user_client.media_requests))
            media_req = user_client.media_requests[0]
            self.assertIsInstance(media_req, functions.messages.SendMultiMediaRequest)
            self.assertEqual(2, len(media_req.multi_media))
            self.assertEqual(8800, media_req.reply_to.reply_to_msg_id)
            # Admin text comment sent with reply_to=8800
            self.assertEqual(1, len(bot_client.sent_messages))
            self.assertEqual("管理员补充说明", bot_client.sent_messages[0][1])
            self.assertEqual(8800, bot_client.sent_messages[0][2]["reply_to"])
            # Zero download invariants
            user_client.download_media.assert_not_awaited()
            user_client.upload_file.assert_not_awaited()
            owner_album_1.download_media.assert_not_awaited()
            owner_album_2.download_media.assert_not_awaited()

        asyncio.run(run())

    def test_protected_discussion_media_never_downloads_and_falls_back_to_exact_comment_link(self):
        async def run():
            src_channel = NS(id=1001, username="protected_chan", broadcast=True, noforwards=True)
            src_discussion = NS(id=2002, megagroup=True, noforwards=True)
            tgt_group = NS(id=4343017191, broadcast=False, megagroup=True)

            protected_video = _make_comment_msg(
                mid=601, text="受保护视频说明", from_id=types.PeerChannel(1001), with_media=True, noforwards=True
            )
            plain_user_comment = _make_comment_msg(
                mid=602, text="纯文本评论照常保留", from_id=types.PeerUser(555), sender_id=555
            )

            user_client = FakeMTProtoClient(
                is_bot=False,
                discussion_map={
                    (1001, 20): NS(messages=[NS(id=600, peer_id=types.PeerChannel(2002))], chats=[src_discussion]),
                },
                replies=[protected_video, plain_user_comment],
            )
            bot_client = FakeMTProtoClient(is_bot=True)
            rule = NS(
                id=55,
                enable_comment_forward=True,
                comment_forward_scope=COMMENT_SCOPE_ALL,
                comment_forward_max_count=30,
            )

            stats = await forward_existing_comments(
                user_client=user_client,
                delivery_client=bot_client,
                rule=rule,
                source_channel_entity=src_channel,
                source_post_id=20,
                target_entity=tgt_group,
                target_root_msg_id=1234,
                parse_mode="Markdown",
            )

            self.assertEqual({"sent": 1, "protected_fallback": 1, "skipped": 0, "errors": 0}, stats)
            self.assertEqual([], user_client.media_requests)
            user_client.download_media.assert_not_awaited()
            protected_video.download_media.assert_not_awaited()
            self.assertEqual(2, len(bot_client.sent_messages))
            fallback_msg = bot_client.sent_messages[0][1]
            self.assertIn("受保护视频说明", fallback_msg)
            self.assertIn("https://t.me/protected_chan/20?comment=601", fallback_msg)
            self.assertEqual(1234, bot_client.sent_messages[0][2]["reply_to"])
            self.assertEqual("纯文本评论照常保留", bot_client.sent_messages[1][1])
            self.assertEqual(1234, bot_client.sent_messages[1][2]["reply_to"])

        asyncio.run(run())

    def test_runtime_restricted_error_never_downloads_and_falls_back_cleanly(self):
        async def run():
            src_channel = NS(id=1001, username="chan_x", broadcast=True, noforwards=False)
            src_discussion = NS(id=2002, megagroup=True, noforwards=False)
            tgt_channel_no_group = NS(id=7007, broadcast=True, megagroup=False)

            restricted_video = _make_comment_msg(
                mid=701, text="服务端拒绝直转的视频", from_id=types.PeerChannel(1001), with_media=True
            )
            user_client = FakeMTProtoClient(
                is_bot=False,
                discussion_map={
                    (1001, 30): NS(messages=[NS(id=700, peer_id=types.PeerChannel(2002))], chats=[src_discussion]),
                },
                full_channel_map={7007: None},
                replies=[restricted_video],
                restrict_send_media=True,
            )
            bot_client = FakeMTProtoClient(is_bot=True)
            rule = NS(
                id=56,
                enable_comment_forward=True,
                comment_forward_scope=COMMENT_SCOPE_OWNER_ONLY,
                comment_forward_max_count=30,
            )

            stats = await forward_existing_comments(
                user_client=user_client,
                delivery_client=bot_client,
                rule=rule,
                source_channel_entity=src_channel,
                source_post_id=30,
                target_entity=tgt_channel_no_group,
                target_root_msg_id=888,
                parse_mode="Markdown",
            )

            self.assertEqual({"sent": 0, "protected_fallback": 1, "skipped": 0, "errors": 0}, stats)
            restricted_video.download_media.assert_not_awaited()
            self.assertEqual(1, len(bot_client.sent_messages))
            self.assertTrue(bot_client.sent_messages[0][1].startswith("💬 评论："))
            self.assertIn("https://t.me/chan_x/30?comment=701", bot_client.sent_messages[0][1])
            self.assertIsNone(bot_client.sent_messages[0][2]["reply_to"])

        asyncio.run(run())

    def test_bot_menu_other_settings_and_scope_toggle(self):
        from handlers.button.button_helpers import create_other_settings_buttons
        from handlers.button.callback.callback_handlers import update_rule_setting
        from handlers.button.settings_manager import OTHER_SETTINGS

        async def run():
            rule = NS(
                id=41,
                enable_comment_forward=False,
                comment_forward_scope="owner_only",
                enable_reverse_blacklist=False,
                enable_reverse_whitelist=False,
                delay_seconds=5,
                enable_sync=False,
            )
            rows = await create_other_settings_buttons(rule=rule)
            texts = [btn.text for row in rows for btn in row]
            actions = [btn.data.decode().split(":")[0] for row in rows for btn in row]
            self.assertIn("💬 搬运已有评论: 关闭", texts)
            self.assertIn("🎯 评论范围: 仅频道主/管理员", texts)
            self.assertIn("toggle_enable_comment_forward", actions)
            self.assertIn("toggle_comment_forward_scope", actions)

            session = Mock()
            session.query.return_value.get.return_value = rule
            event = NS(answer=AsyncMock(), edit=AsyncMock())
            message = NS(edit=AsyncMock())

            ok1 = await update_rule_setting(
                event, "41", session, message,
                "enable_comment_forward", OTHER_SETTINGS["enable_comment_forward"], "other"
            )
            self.assertTrue(ok1)
            self.assertTrue(rule.enable_comment_forward)

            ok2 = await update_rule_setting(
                event, "41", session, message,
                "comment_forward_scope", OTHER_SETTINGS["comment_forward_scope"], "other"
            )
            self.assertTrue(ok2)
            self.assertEqual("all", rule.comment_forward_scope)

            ok3 = await update_rule_setting(
                event, "41", session, message,
                "comment_forward_scope", OTHER_SETTINGS["comment_forward_scope"], "other"
            )
            self.assertTrue(ok3)
            self.assertEqual("owner_only", rule.comment_forward_scope)

        asyncio.run(run())

    def test_web_dashboard_roundtrip_and_scope_normalization(self):
        self.assertEqual("owner_only", normalize_comment_forward_scope(None))
        self.assertEqual("owner_only", normalize_comment_forward_scope("invalid"))
        self.assertEqual("all", normalize_comment_forward_scope("ALL"))

        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from models.models import Base, Chat, ForwardRule
        from web.app.routes.dashboard import _apply_rule_settings, _serialize_rule_detail

        async def run():
            engine = create_engine("sqlite:///:memory:")
            Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine)
            session = Session()
            try:
                src = Chat(telegram_chat_id="1001", name="源频道")
                tgt = Chat(telegram_chat_id="2002", name="目标群")
                session.add_all([src, tgt])
                session.flush()
                rule = ForwardRule(source_chat_id=src.id, target_chat_id=tgt.id)
                session.add(rule)
                session.commit()

                # Verify defaults
                detail = _serialize_rule_detail(rule, session)
                self.assertFalse(detail["style"]["enable_comment_forward"])
                self.assertEqual("owner_only", detail["style"]["comment_forward_scope"])
                self.assertEqual(30, detail["style"]["comment_forward_max_count"])

                # Update via Web dashboard settings handler
                with patch("web.app.routes.dashboard.get_session", return_value=Session()), patch("web.app.routes.dashboard.init_db_ops", new=AsyncMock()):
                    ok, msg, code = await _apply_rule_settings(
                        rule.id,
                        {
                            "style": {
                                "enable_comment_button": True,
                                "enable_comment_forward": True,
                                "comment_forward_scope": "all",
                                "comment_forward_max_count": 45,
                            }
                        },
                    )
                self.assertTrue(ok, msg)
                self.assertEqual(200, code)

                session.expire_all()
                reloaded = session.query(ForwardRule).get(rule.id)
                detail2 = _serialize_rule_detail(reloaded, session)
                self.assertTrue(detail2["style"]["enable_comment_button"])
                self.assertTrue(detail2["style"]["enable_comment_forward"])
                self.assertEqual("all", detail2["style"]["comment_forward_scope"])
                self.assertEqual(45, detail2["style"]["comment_forward_max_count"])
            finally:
                session.close()
                engine.dispose()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
