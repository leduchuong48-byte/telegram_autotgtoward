import re
import os
import logging
from utils.common import get_main_module, get_user_id, reply_and_delete
from utils.constants import TEMP_DIR

logger = logging.getLogger(__name__)

async def handle_message_link(client, event):
    """处理 Telegram 消息链接"""
    if not event.message.text:
        return

    # 解析消息链接
    match = re.match(r'https?://t\.me/(?:c/(\d+)|([^/]+))/(\d+)', event.message.text)
    if not match:
        return

    try:
        chat_id = None
        message_id = int(match.group(3))

        if match.group(1):  # 私有频道格式
            chat_id = int('-100' + match.group(1))
        else:  # 公开频道格式
            chat_name = match.group(2)
            try:
                entity = await client.get_entity(chat_name)
                chat_id = entity.id
            except Exception as e:
                logger.error(f'获取频道信息失败: {str(e)}')
                await reply_and_delete(event,'⚠️ 无法访问该频道，请确保已关注该频道。')
                return

        # 获取用户客户端
        main = await get_main_module()
        user_client = main.user_client

        # 获取原始消息
        message = await user_client.get_messages(chat_id, ids=message_id)
        if not message:
            await reply_and_delete(event,'⚠️ 无法获取该消息，可能是消息已被删除或无权限访问。')
            return

        # 检查是否是媒体组消息
        if message.grouped_id:
            await handle_media_group(client, user_client, chat_id, message, event)
        else:
            await handle_single_message(client, message, event)


    except Exception as e:
        logger.error(f'处理消息链接时出错: {str(e)}')
        await reply_and_delete(event,'⚠️ 处理消息时出错，请确保链接正确且有权限访问该消息。')

async def handle_media_group(client, user_client, chat_id, message, event):
    from forwarding.reference_transport import copy_media_references
    messages = []
    async for item in user_client.iter_messages(chat_id, limit=20,
            min_id=message.id - 10, max_id=message.id + 10):
        if item.grouped_id == message.grouped_id and item.media:
            messages.append(item)
    messages.sort(key=lambda item: item.id)
    if messages:
        await copy_media_references(client, user_client, chat_id, event.chat_id,
            messages, messages[0].text or '', 'Markdown', buttons=message.buttons)


async def handle_single_message(client, message, event):
    from forwarding.reference_transport import copy_media_references
    if message.media and not getattr(message, 'web_preview', None):
        await copy_media_references(client, getattr(message, '_client', client),
            message.chat_id, event.chat_id, [message], message.text or '',
            'Markdown', buttons=message.buttons)
    else:
        await client.send_message(event.chat_id, message.message or '',
            formatting_entities=message.entities, parse_mode=None,
            link_preview=True, buttons=message.buttons)
