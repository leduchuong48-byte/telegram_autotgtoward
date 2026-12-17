# TODO: 将旧 Handler 的文件读写迁移至 ConfigManager 以支持热重载
import logging
from telethon import events

from handlers import bot_handler
from handlers.commands import dashboard_command_handler, help_handler, start_handler
from web.app.core.runtime_registry import listener_registry


logger = logging.getLogger(__name__)
def reset_handler_registration() -> None:
    listener_registry.unregister_prefix("bot_handler:")


async def register_all_handlers(client) -> None:
    listener_registry.register(
        "bot_handler:start",
        client,
        start_handler,
        events.NewMessage(pattern=r"^/start(?:@\w+)?(?:\s.*)?$")
    )
    listener_registry.register(
        "bot_handler:help",
        client,
        help_handler,
        events.NewMessage(pattern=r"^/help(?:@\w+)?(?:\s.*)?$")
    )
    listener_registry.register(
        "bot_handler:web",
        client,
        dashboard_command_handler,
        events.NewMessage(pattern=r"^/web(?:@\w+)?(?:\s.*)?$")
    )
    listener_registry.register(
        "bot_handler:dashboard",
        client,
        dashboard_command_handler,
        events.NewMessage(pattern=r"^/dashboard(?:@\w+)?(?:\s.*)?$")
    )
    listener_registry.register(
        "bot_handler:messages",
        client,
        bot_handler.message_handler,
        events.NewMessage(incoming=True),
    )
    listener_registry.register(
        "bot_handler:callbacks",
        client,
        bot_handler.callback_handler,
        events.CallbackQuery(),
    )

    logger.info("Bot handlers registered")
