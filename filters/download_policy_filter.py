import logging
from filters.base_filter import BaseFilter
from models.models import get_session, PushConfig

logger = logging.getLogger(__name__)


class DownloadPolicyFilter(BaseFilter):
    async def _process(self, context):
        if context.downloads_allowed or not context.should_forward:
            return True
        messages = context.media_group_messages if context.is_media_group else [context.event.message]
        media = [message for message in messages
                 if getattr(message, "photo", None) or getattr(message, "document", None)]
        if getattr(context, 'media_blocked', False):
            media = []
        conflict = None
        images = any(getattr(message, 'photo', None) or
                     str(getattr(getattr(message, 'document', None), 'mime_type', '')).startswith('image/')
                     for message in media)
        if images and context.rule.is_ai and context.rule.enable_ai_upload_image:
            conflict = 'AI 看图需要读取媒体，和此来源禁止下载的策略冲突'
        if media and context.rule.enable_push:
            session = get_session()
            try:
                configured = session.query(PushConfig).filter_by(rule_id=context.rule.id, enable_push_channel=True).first()
            finally:
                session.close()
            if configured:
                conflict = '外部媒体推送需要下载附件，和此来源禁止下载的策略冲突'
        if conflict:
            context.stop_reason = 'download_policy'
            context.stop_reason_detail = conflict
            context.errors.append(conflict)
            logger.error('规则 %s: %s', context.rule.id, conflict)
            return False
        return True
