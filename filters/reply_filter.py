import logging
import traceback
from telethon import Button
from filters.base_filter import BaseFilter
from forwarding.comment_transport import is_bot_client

logger = logging.getLogger(__name__)


class ReplyFilter(BaseFilter):
    """
    回复过滤器，用于处理媒体组消息的评论区按钮。
    Telegram 协议不支持直接给相册挂载 Inline Button，因此对 Bot 发送的媒体组补发一条回复按钮。
    """

    async def _process(self, context):
        try:
            if not context.rule or not context.rule.enable_comment_button:
                return True

            if not context.is_media_group:
                return True

            if getattr(context, "comment_link_embedded", False):
                return True

            if not context.comment_link or not context.forwarded_messages:
                logger.info("没有评论区链接或已转发消息，无法添加评论区按钮回复")
                return True

            client = context.client
            if not await is_bot_client(client):
                logger.info("非机器人客户端不支持 Inline 按钮，跳过 ReplyFilter")
                return True

            rule = context.rule
            target_entity = getattr(context, "resolved_target_entity", None)
            if target_entity is None:
                target_entity = int(rule.target_chat.telegram_chat_id)

            first_forwarded_msg = context.forwarded_messages[0]
            label = getattr(context, "comment_button_label", None) or "💬 查看评论区"
            comment_button = Button.url(label, context.comment_link)
            buttons = [[comment_button]]

            logger.info("正在使用Bot给已转发的媒体组消息 %s 发送评论区按钮回复", first_forwarded_msg.id)
            await client.send_message(
                entity=target_entity,
                message="💬 评论区",
                buttons=buttons,
                reply_to=first_forwarded_msg.id,
            )
            logger.info("成功发送评论区按钮回复")
            return True

        except Exception as exc:
            logger.error("ReplyFilter处理消息时出错: %s", exc)
            logger.error(traceback.format_exc())
            return True
