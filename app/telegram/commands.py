from aiogram import Bot
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

from config import LIST_ADMIN_USER_ID, logger
from store import Store

USER_COMMANDS = [
    BotCommand(command="start", description="Начать работу с ботом"),
    BotCommand(command="unblock", description="Разблокировать пользователя"),
    BotCommand(
        command="cancelsubscription",
        description="Отключить автопродление подписки",
    ),
]

ADMIN_COMMANDS = [
    BotCommand(command="admin", description="Открыть панель администратора"),
    BotCommand(command="moderate", description="Следующая анкета на модерацию"),
    BotCommand(command="support", description="Следующее обращение в поддержку"),
    BotCommand(command="addadmin", description="Добавить администратора"),
    BotCommand(command="deladmin", description="Удалить администратора"),
    BotCommand(command="setadminlevel", description="Изменить уровень администратора"),
    BotCommand(command="setprice", description="Изменить цену подписки"),
    BotCommand(command="stats", description="Показать метрики бота"),
    BotCommand(command="refund", description="Вернуть Stars за последний платёж"),
    BotCommand(command="queue", description="Очередь модерации"),
    BotCommand(command="cancelsub", description="Отменить Stars-подписку"),
]


def admin_ids() -> list[int]:
    """ID супер-админов из конфига и админов из БД."""
    configured = (
        LIST_ADMIN_USER_ID
        if isinstance(LIST_ADMIN_USER_ID, list)
        else [LIST_ADMIN_USER_ID]
    )
    ids = [int(user_id) for user_id in configured]
    ids.extend(admin.user_id for admin in Store.admin.list(limit=1000))
    return list(dict.fromkeys(ids))


async def set_default_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeDefault())
    except Exception as e:
        logger.warning(f"[commands] Не удалось установить базовое меню: {e}")


async def set_admin_commands(bot: Bot, admin_id: int, *, remove: bool = False) -> None:
    """Выдать или убрать персональное меню администратора без перезапуска бота."""
    try:
        if remove:
            await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=admin_id))
        else:
            await bot.set_my_commands(
                USER_COMMANDS + ADMIN_COMMANDS,
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
    except Exception as e:
        logger.warning(f"[commands] Не удалось обновить меню для {admin_id}: {e}")


async def setup_commands(bot: Bot) -> None:
    await set_default_commands(bot)
    ids = admin_ids()
    for admin_id in ids:
        await set_admin_commands(bot, admin_id)
    logger.info(f"[commands] Меню команд обновлено: базовое + {len(ids)} админ(ов)")
