import logging
from filters.base_filter import BaseFilter
from enums.enums import HandleMode, PreviewMode
from utils.common import get_main_module
from forwarding.service import get_forwarding_runtime
from telethon.tl.types import Channel
from telethon.errors import MessageNotModifiedError

logger = logging.getLogger(__name__)


class EditFilter(BaseFilter):
    """Edit source captions without downloading; complete durable jobs exactly once."""

    @staticmethod
    def _complete(context):
        job = getattr(context.event, 'forward_job', None)
        if job is not None:
            get_forwarding_runtime().store.mark_primary_delivered(job.id)
        context.primary_delivery_succeeded = True
        context.edit_completed = True
        return False  # Stop the chain; editing must never reach the sender.

    async def _process(self, context):
        rule = context.rule
        event = context.event
        if rule.handle_mode != HandleMode.EDIT:
            return True
        if not context.should_forward:
            return False
        job = getattr(event, 'forward_job', None)
        if job is not None and job.primary_delivered:
            context.edit_completed = True
            context.primary_delivery_succeeded = True
            return False
        if job is not None and job.primary_delivery_started:
            context.stop_reason = 'delivery_ambiguous'
            context.stop_reason_detail = '原消息编辑已开始但未确认完成，停止自动重试'
            return False
        try:
            messages = sorted(context.media_group_messages, key=lambda message: message.id) if context.is_media_group else [event.message]
            if getattr(rule, 'strict_hide_sender', False) and any(
                getattr(message, 'fwd_from', None) or getattr(message, 'post_author', None)
                for message in [event.message, *messages]
            ):
                # Telegram cannot remove attribution by editing an existing post.
                context.stop_reason = 'filter_chain_blocked'
                context.stop_reason_detail = '隐藏转发模式无法通过编辑移除原消息的转发来源或署名，请改用转发模式'
                return False
            chat = await event.get_chat()
            if not isinstance(chat, Channel):
                context.stop_reason = 'filter_chain_blocked'
                context.stop_reason_detail = '编辑模式仅支持频道或超级群组'
                return False
            text = context.sender_info + context.message_text + context.time_info + context.original_link
            if text == event.message.text:
                return self._complete(context)
            main = await get_main_module()
            client = getattr(main, 'user_client', None) if main else None
            if client is None:
                context.stop_reason = 'edit_failed'
                context.stop_reason_detail = '用户客户端不可用，无法编辑原消息'
                return False
            if not messages:
                context.stop_reason = 'filter_chain_blocked'
                context.stop_reason_detail = '没有通过筛选的消息可供编辑'
                return False
            if job is not None:
                get_forwarding_runtime().store.mark_primary_delivery_started(job.id)
                context.primary_delivery_started = True
            first_id = messages[0].id
            for message in messages:
                caption = text if message.id == first_id else message.text or ''
                try:
                    await client.edit_message(event.chat_id, message.id, text=caption,
                        parse_mode=rule.message_mode.value,
                        link_preview={PreviewMode.ON: True, PreviewMode.OFF: False,
                                      PreviewMode.FOLLOW: event.message.media is not None}[rule.is_preview])
                except MessageNotModifiedError:
                    pass
            logger.info('规则 %s 原消息编辑完成，停止转发链', rule.id)
            return self._complete(context)
        except Exception as exc:
            context.errors.append('编辑原消息失败: ' + str(exc))
            if getattr(context, 'primary_delivery_started', False):
                context.stop_reason = 'delivery_ambiguous'
                context.stop_reason_detail = '原消息编辑中断且结果不明确，停止自动重试: ' + str(exc)
            else:
                context.stop_reason = 'edit_failed'
                context.stop_reason_detail = str(exc)
            logger.error('规则 %s 编辑失败: %s', rule.id, exc)
            return False
