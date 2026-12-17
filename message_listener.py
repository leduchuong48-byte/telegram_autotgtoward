from telethon import events
from models.models import get_session, Chat, ForwardRule
import logging
from handlers import user_handler, bot_handler
from handlers.prompt_handlers import handle_prompt_setting
import os
from dotenv import load_dotenv
from telethon.tl.types import ChannelParticipantsAdmins
from managers.state_manager import state_manager
from telethon.tl import types
from web.app.core import bot_runtime
from web.app.core.runtime_registry import listener_registry
from forwarding.service import get_forwarding_runtime
from utils.chat_id import normalize_chat_peer_key, build_chat_id_aliases
# 加载环境变量
load_dotenv()

# 获取logger
logger = logging.getLogger(__name__)

BOT_ID = None

def reset_listener_registration() -> None:
    listener_registry.unregister_prefix("message_listener:")


async def setup_listeners(
    user_client,
    bot_client,
    register_bot_handlers: bool = True,
    capture_only: bool = False,
):
    """
    设置消息监听器
    
    Args:
        user_client: 用户客户端（用于监听消息和转发）
        bot_client: 机器人客户端（用于处理命令和转发）
    """
    global BOT_ID
    # 直接获取机器人ID
    try:
        me = await bot_client.get_me()
        BOT_ID = me.id
        logger.info(f"获取到机器人ID: {BOT_ID} (类型: {type(BOT_ID)})")
    except Exception as e:
        logger.error(f"获取机器人ID时出错: {str(e)}")
    
    # 过滤器，排除机器人自己的消息
    async def not_from_bot(event):
        if BOT_ID is None:
            return True  # 如果未获取到机器人ID，不进行过滤
        
        sender = event.sender_id
        try:
            sender_id = int(sender) if sender is not None else None
            is_not_bot = sender_id != BOT_ID
            if not is_not_bot:
                logger.info(f"过滤器识别到机器人消息，忽略处理: {sender_id}")
            return is_not_bot
        except (ValueError, TypeError):
            return True  # 转换失败时不过滤
    
    # 用户客户端监听器 - 使用过滤器，避免处理机器人消息
    async def user_message_handler(event):
        if capture_only:
            bot_runtime.increment_message_count()
            await handle_forwarding_event(event)
        else:
            await handle_user_message(event, user_client, bot_client)

    listener_registry.register(
        "message_listener:user",
        user_client,
        user_message_handler,
        events.NewMessage(func=not_from_bot),
    )
    
    if register_bot_handlers:
        # 机器人客户端监听器 - 使用过滤器
        async def bot_message_handler(event):
            # logger.info(f"机器人收到非自身消息, 发送者ID: {event.sender_id}")
            await handle_bot_message(event, bot_client)

        listener_registry.register(
            "message_listener:bot",
            bot_client,
            bot_message_handler,
            events.NewMessage(func=not_from_bot),
        )

        # 注册机器人回调处理器
        listener_registry.register(
            "message_listener:bot_callback",
            bot_client,
            bot_handler.callback_handler,
            events.CallbackQuery(),
        )

async def handle_user_message(event, user_client, bot_client):
    """处理用户客户端收到的消息"""
    bot_runtime.increment_message_count()
    # logger.info("handle_user_message:开始处理用户消息")
    
    chat = await event.get_chat()
    raw_chat_id = getattr(chat, 'id', None)
    chat_id = normalize_chat_peer_key(raw_chat_id)
    # logger.info(f"handle_user_message:获取到聊天ID: {chat_id}")

    # 检查是否频道消息
    if isinstance(event.chat, types.Channel) and state_manager.check_state():
        # logger.info("handle_user_message:检测到频道消息且存在状态")
        sender_id = os.getenv('USER_ID')
        # 频道ID需要加上100前缀
        chat_id = int(f"100{chat_id}")
        # logger.info(f"handle_user_message:频道消息处理: sender_id={sender_id}, chat_id={chat_id}")
    else:
        sender_id = event.sender_id
        # logger.info(f"handle_user_message:非频道消息处理: sender_id={sender_id}")

    # 检查用户状态
    current_state, message, state_type = state_manager.get_state(sender_id, chat_id)
    # logger.info(f'handle_user_message：当前是否有状态: {state_manager.check_state()}')
    # logger.info(f"handle_user_message：当前用户ID和聊天ID: {sender_id}, {chat_id}")
    # logger.info(f"handle_user_message：获取当前聊天窗口的用户状态: {current_state}")
    
    if current_state:
        # logger.info(f"检测到用户状态: {current_state}")
        # 处理提示词设置
        # logger.info("准备处理提示词设置")
        if await handle_prompt_setting(event, bot_client, sender_id, chat_id, current_state, message):
            # logger.info("提示词设置处理完成，返回")
            return
        # logger.info("提示词设置处理未完成，继续执行")

    await handle_forwarding_event(event)


async def handle_forwarding_event(event):
    """Resolve enabled rules and durably enqueue forwarding work only."""
    chat = await event.get_chat()
    raw_chat_id = getattr(chat, 'id', None)
    chat_id = normalize_chat_peer_key(raw_chat_id)

    # 首先检查数据库中是否有该聊天的转发规则
    session = get_session()
    try:
        # 查询源聊天
        aliases = build_chat_id_aliases(chat_id)
        source_chats = session.query(Chat).filter(
            Chat.telegram_chat_id.in_(aliases or (str(chat_id),))
        ).all()

        if not source_chats:
            return

        source_chat = next((item for item in source_chats if item.telegram_chat_id == chat_id), source_chats[0])
        source_chat_ids = [item.id for item in source_chats]

        # 添加日志：查询转发规则
        logger.info(f'找到源聊天: {source_chat.name} (ID: {source_chat.id})')

        # 查找以当前聊天为源的规则（兼容历史ID别名）
        rules = session.query(ForwardRule).filter(
            ForwardRule.source_chat_id.in_(source_chat_ids)
        ).all()
        
        if not rules:
            logger.info(f'聊天 {source_chat.name} 没有转发规则')
            return
        
        # 有转发规则时，才记录消息信息
        if event.message.grouped_id:
            logger.info(f'[用户] 收到媒体组消息 来自聊天: {source_chat.name} ({chat_id}) 组ID: {event.message.grouped_id}')
        else:
            logger.info(f'[用户] 收到新消息 来自聊天: {source_chat.name} ({chat_id}) 内容: {event.message.text}')
            
        # 添加日志：处理规则
        logger.info(f'找到 {len(rules)} 条转发规则')
        
        forwarding_runtime = get_forwarding_runtime()

        # 事件监听器只负责入队，所有投递由持久化 worker 处理。
        for rule in rules:
            target_chat = rule.target_chat
            if not rule.enable_rule:
                logger.info(f'规则 {rule.id} 未启用')
                continue
            enqueue_result = forwarding_runtime.enqueue(rule, event)
            if enqueue_result.created:
                logger.info(
                    '转发任务已入队: job=%s rule=%s source=%s target=%s',
                    enqueue_result.job.id,
                    rule.id,
                    source_chat.name,
                    target_chat.name,
                )
            else:
                logger.info(
                    '重复转发任务已忽略: rule=%s key=%s',
                    rule.id,
                    enqueue_result.job.dedup_key if enqueue_result.job else 'receipt',
                )
        
    except Exception as e:
        logger.error(f'处理用户消息时发生错误: {str(e)}')
        logger.exception(e)  # 添加详细的错误堆栈
    finally:
        session.close()

async def handle_bot_message(event, bot_client):
    """处理机器人客户端收到的消息（命令）"""
    bot_runtime.increment_message_count()
    try:
            
        # logger.info("handle_bot_message:开始处理机器人消息")
        
        chat = await event.get_chat()
        chat_id = abs(chat.id)
        # logger.info(f"handle_bot_message:获取到聊天ID: {chat_id}")

        # 检查是否频道消息
        if isinstance(event.chat, types.Channel) and state_manager.check_state():
            # logger.info("handle_bot_message:检测到频道消息且存在状态")
            sender_id = os.getenv('USER_ID')
            # 频道ID需要加上100前缀
            chat_id = int(f"100{chat_id}")
            # logger.info(f"handle_bot_message:频道消息处理: sender_id={sender_id}, chat_id={chat_id}")
        else:
            sender_id = event.sender_id
            # logger.info(f"handle_bot_message:非频道消息处理: sender_id={sender_id}")

        # 检查用户状态
        current_state, message, state_type = state_manager.get_state(sender_id, chat_id)
        # logger.info(f'handle_bot_message：当前是否有状态: {state_manager.check_state()}')
        # logger.info(f"handle_bot_message：当前用户ID和聊天ID: {sender_id}, {chat_id}")
        # logger.info(f"handle_bot_message：获取当前聊天窗口的用户状态: {current_state}")

        
        
        # 处理提示词设置
        if current_state:
            await handle_prompt_setting(event, bot_client, sender_id, chat_id, current_state, message)
            return

        # 如果没有特殊状态，则处理常规命令
        await bot_handler.handle_command(bot_client, event)
    except Exception as e:
        logger.error(f'处理机器人命令时发生错误: {str(e)}')
        logger.exception(e)
