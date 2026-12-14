import asyncio

from aiogram import Router, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, BufferedInputFile
from aiogram.fsm.context import FSMContext

from telegram.admin.keyboards.main_menu import get_admin_panel
from telegram.admin.handlers.reports import subscription
from telegram.utilits.dashboard import PAGES, PERIODS, keyboard, screen
from telegram.admin.states.admin import AdminManageStates, AdminBroadcastStates
from telegram.utilits.tg_safe import safe_delete, safe_send
from config import LIST_ADMIN_USER_ID
from store import Store

router = Router()
_last_screen: dict[int, int] = {}


async def _replace_screen(callback: CallbackQuery, text: str, reply_markup=None) -> None:
    """Показать новый экран вместо старого, не засорая чат лишними сообщениями."""
    chat_id = callback.message.chat.id
    try:
        await callback.message.edit_text(text, reply_markup=reply_markup)
        _last_screen[chat_id] = callback.message.message_id
        return
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
    await safe_delete(callback.bot, chat_id, callback.message.message_id)
    sent = await callback.bot.send_message(
        chat_id=chat_id, text=text, reply_markup=reply_markup
    )
    _last_screen[chat_id] = sent.message_id


def _is_super_admin(user_id: int) -> bool:
    if isinstance(LIST_ADMIN_USER_ID, list):
        if user_id in LIST_ADMIN_USER_ID:
            return True
    elif user_id == LIST_ADMIN_USER_ID:
        return True
    admins = Store.admin.list(user_id=user_id, limit=1)
    return bool(admins and admins[0].level == 0)


@router.message(Command("admin"))
async def admin_panel(message: Message):
    is_super = _is_super_admin(message.from_user.id)
    await safe_delete(message.bot, message.chat.id, _last_screen.get(message.chat.id))
    await safe_delete(message.bot, message.chat.id, message.message_id)
    sent = await message.answer(
        "Админ панель:",
        reply_markup=get_admin_panel(is_super),
    )
    _last_screen[message.chat.id] = sent.message_id


@router.callback_query(F.data == "admin:panel:main")
async def cb_panel_main(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    for key in ("participants_detail_ids", "admin_stats_photo_id",
                "participants_prompt_id", "admin_prompt_id"):
        value = data.get(key)
        if isinstance(value, list):
            for message_id in value:
                await safe_delete(callback.bot, callback.message.chat.id, message_id)
        else:
            await safe_delete(callback.bot, callback.message.chat.id, value)
    await _replace_screen(
        callback,
        "Админ панель:",
        get_admin_panel(_is_super_admin(callback.from_user.id)),
    )


@router.callback_query(F.data == "admin:panel:stats")
@router.callback_query(F.data.startswith("stats:"))
async def cb_panel_stats(callback: CallbackQuery, state: FSMContext):
    uid = callback.from_user.id
    owner = _is_super_admin(uid) and callback.message.chat.id == uid
    page, period = "home", "today"
    if callback.data != "admin:panel:stats":
        parts = callback.data.split(":")
        if len(parts) != 3 or parts[2] not in PERIODS:
            await callback.answer("Неизвестный период")
            return
        page, period = parts[1:]
    if page in ("subscribe", "unsubscribe", "money") and not owner:
        await callback.answer("Только для супер-администратора в личном чате", show_alert=True)
        return
    if page not in PAGES and page not in ("subscribe", "unsubscribe"):
        await callback.answer("Неизвестный раздел")
        return
    await callback.answer()
    subscribed = owner and await asyncio.to_thread(subscription, uid, page)
    if page in ("subscribe", "unsubscribe"):
        page = "home"
    text, chart = await asyncio.to_thread(screen, page, period, owner)
    data = await state.get_data()
    await safe_delete(callback.bot, callback.message.chat.id, data.get("admin_stats_photo_id"))
    await _replace_screen(callback, text, keyboard(page, period, owner, subscribed))
    if chart:
        photo = await callback.bot.send_photo(
            chat_id=callback.message.chat.id,
            photo=BufferedInputFile(chart, filename="stats.png"),
            caption=f"📈 {PERIODS[period]} · Киев",
        )
        await state.update_data(admin_stats_photo_id=photo.message_id)
    else:
        await state.update_data(admin_stats_photo_id=None)


@router.callback_query(F.data == "admin:panel:add_admin")
async def cb_panel_add_admin(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if not _is_super_admin(callback.from_user.id):
        await _replace_screen(callback, "Недостаточно прав.", get_admin_panel(False))
        return
    await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
    prompt = await callback.bot.send_message(
        chat_id=callback.message.chat.id,
        text="Отправьте контакт пользователя для добавления администратора.",
    )
    await state.update_data(admin_prompt_id=prompt.message_id)
    await state.set_state(AdminManageStates.waiting_add_contact)


@router.callback_query(F.data == "admin:panel:remove_admin")
async def cb_panel_remove_admin(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if not _is_super_admin(callback.from_user.id):
        await _replace_screen(callback, "Недостаточно прав.", get_admin_panel(False))
        return
    await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
    prompt = await callback.bot.send_message(
        chat_id=callback.message.chat.id,
        text="Отправьте контакт администратора для удаления.",
    )
    await state.update_data(admin_prompt_id=prompt.message_id)
    await state.set_state(AdminManageStates.waiting_remove_contact)


@router.callback_query(F.data == "admin:panel:create_thread")
async def cb_panel_broadcast(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
    prompt = await callback.bot.send_message(
        chat_id=callback.message.chat.id,
        text="Отправьте сообщение для рассылки.",
    )
    await state.update_data(admin_prompt_id=prompt.message_id)
    await state.set_state(AdminBroadcastStates.waiting_message)


@router.message(AdminBroadcastStates.waiting_message)
async def st_broadcast_message(message: Message, state: FSMContext):
    data = await state.get_data()
    await safe_delete(message.bot, message.chat.id, data.get("admin_prompt_id"))
    await state.clear()
    sent = 0
    failed = 0
    limit = 100
    offset = 0
    while True:
        users = Store.user.list(is_enabled=True, limit=limit, offset=offset)
        if not users:
            break
        # Пачки по 10 + пауза: укладываемся в лимиты Telegram (≈30msg/sec)
        for start in range(0, len(users), 10):
            chunk = users[start:start + 10]
            results = await asyncio.gather(
                *(
                    safe_send(
                        message.bot.copy_message,
                        chat_id=user.user_id,
                        from_chat_id=message.chat.id,
                        message_id=message.message_id,
                    )
                    for user in chunk
                ),
                return_exceptions=True,
            )
            sent += sum(1 for result in results if not isinstance(result, Exception))
            failed += sum(1 for result in results if isinstance(result, Exception))
            await asyncio.sleep(0.4)
        offset += limit
    await message.answer(f"Рассылка завершена\nОтправлено: {sent}\nНе отправлено (возможно эти аккаунты были удалены): {failed}.")
