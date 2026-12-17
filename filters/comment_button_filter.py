import logging
import traceback
from telethon import Button
from filters.base_filter import BaseFilter
from forwarding.comment_transport import (
    format_comment_link_text,
    is_bot_client,
    resolve_discussion_context,
)
from utils.common import get_main_module

logger = logging.getLogger(__name__)


class CommentButtonFilter(BaseFilter):
    """
    评论区按钮过滤器：基于 Telegram 官方 messages.getDiscussionMessage 获取精准讨论线程链接。
    - Bot + 普通/单媒体消息：添加 Inline URL 按钮；
    - Bot + 媒体组（相册）：交由 ReplyFilter 附带回复按钮；
    - 非 Bot 客户端（如 User 账号降级）：自动降级为正文末尾可点击超链接，避免按钮被服务端丢弃。
    """

    @staticmethod
    def _select_primary_channel_message(context):
        event = context.event
        if getattr(context, "media_group_messages", None):
            return min(context.media_group_messages, key=lambda msg: msg.id)
        return event.message

    async def _process(self, context):
        try:
            if not context.rule or not context.rule.enable_comment_button:
                return True

            if not context.original_message_text and not getattr(context.event.message, "media", None):
                return True

            try:
                main = await get_main_module()
                user_client = (
                    main.user_client
                    if (main and getattr(main, "user_client", None))
                    else getattr(context.event, "client", None) or context.client
                )
                event = context.event
                channel_entity = await user_client.get_entity(event.chat_id)
                if not getattr(channel_entity, "broadcast", False):
                    return True

                primary_msg = self._select_primary_channel_message(context)
                channel_msg_id = int(primary_msg.id)

                discussion_ctx = await resolve_discussion_context(
                    user_client,
                    channel_entity,
                    channel_msg_id,
                    message=primary_msg,
                )
                if discussion_ctx is None:
                    logger.info(
                        "频道 %s 帖子 %s 没有可用的评论区线程，跳过评论区按钮",
                        getattr(channel_entity, "id", event.chat_id),
                        channel_msg_id,
                    )
                    return True

                comment_link = discussion_ctx.comment_link
                label = (
                    f"💬 查看评论区 ({discussion_ctx.replies_count})"
                    if discussion_ctx.replies_count > 0
                    else "💬 查看评论区"
                )
                context.discussion_context = discussion_ctx
                context.comment_link = comment_link
                context.comment_button_label = label

                delivery_is_bot = await is_bot_client(context.client)
                if not delivery_is_bot:
                    parse_mode = getattr(getattr(context.rule, "message_mode", None), "value", "Markdown")
                    link_markup = format_comment_link_text(label, comment_link, parse_mode)
                    prefix = "\n\n" if not context.original_link else "\n"
                    context.original_link = f"{context.original_link}{prefix}{link_markup}"
                    context.comment_link_embedded = True
                    logger.info("当前为非机器人发送，已将精准评论区链接嵌入正文: %s", comment_link)
                    return True

                if context.is_media_group:
                    logger.info("媒体组消息的精准评论区按钮将由 ReplyFilter 处理: %s", comment_link)
                    return True

                comment_button = Button.url(label, comment_link)
                if not context.buttons:
                    context.buttons = [[comment_button]]
                else:
                    context.buttons.insert(0, [comment_button])
                logger.info("为消息添加了精准评论区按钮: %s", comment_link)

            except Exception as exc:
                logger.error("添加评论区按钮时出错: %s", exc)
                logger.error(traceback.format_exc())

            return True
        finally:
            pass
