from aiogram import Bot as Aiobot
from aiogram.types import InlineKeyboardMarkup

from config import logger
from store import Store, UsersTable
from .send import _send_with_files
from .rich_profile import send_rich_profile
from .custom_emoji import plain_text


async def send_profile(
        bot: Aiobot,
        user_id: int,
        reply_markup: InlineKeyboardMarkup = None,
    ):
    """Для отправки профиля карточкой Rich Message с фолбэком на обычные сообщения."""
    user = Store.user.get_by_user_id(user_id)
    
    if not user:
        raise Exception("[send_profile] Пользователь не найден")
    
    text = format_text(user)
    medias = Store.media.list(user_id=user_id, profile_version=user.profile_version)
    file_paths = [media.path for media in medias] if medias else []

    try:
        await send_rich_profile(bot, user_id, user, file_paths, reply_markup)
    except Exception as e:
        logger.warning(f"[send_profile] Не удалось отправить Rich Message: {e}")
        await _send_with_files(
            bot=bot,
            user_id=user_id,
            text=text,
            reply_markup=reply_markup,
            file_paths=file_paths,
        )
    
def format_text(user: UsersTable):
    """Форматирование текста профиля"""
    if user.is_anonymous:
        title = "Мистер" if user.sex else "Мисс"
        return "\n".join([
            f"{title} X, {user.age} лет",
            plain_text(user.text)
        ])
    return "\n".join([
        f"{plain_text(user.name)}, {user.age} лет",
        f"📍 {plain_text(user.city)}",
        plain_text(user.text)
    ])
