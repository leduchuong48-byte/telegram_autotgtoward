import logging
import traceback
from enums.enums import HandleMode
from filters.base_filter import BaseFilter
from forwarding.comment_transport import forward_existing_comments
from utils.common import get_main_module
from utils.throttle import get_realtime_throttle

logger = logging.getLogger(__name__)


class CommentForwardFilter(BaseFilter):
    """
    评论内容搬运过滤器：
    在主帖投递成功后，严格在零下载边界下同步主帖当前已有的评论内容（默认仅频道主/管理员评论）。
    """

    @staticmethod
    def _select_primary_channel_message(context):
        if getattr(context, "media_group_messages", None):
            return min(context.media_group_messages, key=lambda msg: msg.id)
        return context.event.message

    async def _process(self, context):
        try:
            rule = context.rule
            if not rule or not getattr(rule, "enable_comment_forward", False):
                return True
            if not context.should_forward or getattr(rule, "enable_only_push", False):
                return True
            if getattr(rule, "handle_mode", None) == HandleMode.EDIT:
                return True
            if not getattr(context, "forwarded_messages", None):
                logger.info("主帖缺少已转发消息记录，跳过评论搬运")
                return True

            main = await get_main_module()
            user_client = (
                main.user_client
                if (main and getattr(main, "user_client", None))
                else getattr(context.event, "client", None) or context.client
            )
            discussion_ctx = getattr(context, "discussion_context", None)
            if discussion_ctx is not None:
                source_channel_entity = discussion_ctx.channel_entity
            else:
                source_channel_entity = await user_client.get_entity(context.event.chat_id)

            if not getattr(source_channel_entity, "broadcast", False):
                return True

            primary_msg = self._select_primary_channel_message(context)
            target_entity = getattr(context, "resolved_target_entity", None)
            if target_entity is None:
                target_entity = await context.client.get_entity(int(rule.target_chat.telegram_chat_id))

            parse_mode = getattr(getattr(rule, "message_mode", None), "value", "Markdown")
            throttle = get_realtime_throttle("bot" if rule.use_bot else "user")

            await forward_existing_comments(
                user_client=user_client,
                delivery_client=context.client,
                rule=rule,
                source_channel_entity=source_channel_entity,
                source_post_id=int(primary_msg.id),
                target_entity=target_entity,
                target_root_msg_id=int(context.forwarded_messages[0].id),
                parse_mode=parse_mode,
                throttle=throttle,
                discussion_context=discussion_ctx,
                source_message=primary_msg,
            )
            return True
        except Exception as exc:
            logger.error("CommentForwardFilter处理评论搬运时出错: %s", exc)
            logger.error(traceback.format_exc())
            # 主帖已投递成功，评论搬运异常不中断过滤链，避免触发主帖重复转发
            return True
