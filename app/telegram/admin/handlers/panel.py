import asyncio

from aiogram import Router, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext

import config

from telegram.admin.keyboards.main_menu import get_admin_panel
from telegram.admin.states.admin import AdminManageStates, AdminBroadcastStates
from telegram.utilits.tg_safe import safe_send
from telegram.admin.handlers.moderation import send_next_profile, send_profiles_by_status
from config import LIST_ADMIN_USER_ID
from store import Store
from telegram.admin.handlers.widget_stats import (
    build_stats_widget_state,
    load_stats_widget_html,
)

router = Router()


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
    await message.answer(
        "Админ панель:",
        reply_markup=get_admin_panel(is_super),
    )


@router.callback_query(F.data == "admin:panel:stats")
async def cb_panel_stats(callback: CallbackQuery):
    await callback.answer()
    if callback.message.chat.type != "private":
        await callback.message.answer(
            "📊 Интерактивная статистика доступна в личном чате с ботом. "
            "Откройте бота напрямую и отправьте /admin."
        )
        return

    try:
        html = load_stats_widget_html()
        initial_state = await asyncio.to_thread(build_stats_widget_state, "7d")
        await callback.bot.send_widget(
            chat_id=callback.message.chat.id,
            html=html,
            chat_data=initial_state,
            allow_queries=True,
            height=560,
            caption="📊 Статистика TgDatingBot · выберите период или нажмите «Обновить».",
        )
    except TelegramBadRequest as exc:
        config.logger.warning(f"[admin] sendWidget недоступен: {exc}")
        if "INPUT_MEDIA_WIDGET_NOT_ALLOWED" in str(exc):
            # Telegram пока не разрешил этому боту отправлять виджеты —
            # показываем тот же отчёт текстом без ошибки для пользователя.
            from telegram.admin.handlers.admins import build_stats_text

            await callback.message.answer(
                "⚠️ Интерактивный виджет недоступен для этого бота. "
                "Показываю текстовый отчёт:\n\n" + build_stats_text(),
                reply_markup=get_admin_panel(_is_super_admin(callback.from_user.id)),
            )
            return
        await callback.message.answer(
            "Не удалось открыть интерактивную статистику. "
            "Попробуйте ещё раз или используйте /stats для текстового отчёта."
        )
    except Exception as exc:
        config.logger.exception(f"[admin] Не удалось отправить виджет статистики: {exc}")
        await callback.message.answer(
            "Не удалось открыть интерактивную статистику. "
            "Попробуйте ещё раз или используйте /stats для текстового отчёта."
        )


@router.callback_query(F.data == "admin:panel:profiles")
async def cb_panel_profiles(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer("Открываю модерацию анкет...")
    await send_next_profile(callback.bot, callback.from_user.id)


@router.callback_query(F.data == "admin:panel:profiles:approved")
async def cb_panel_approved_profiles(callback: CallbackQuery):
    await callback.answer()
    await send_profiles_by_status(callback.bot, callback.from_user.id, "approved")


@router.callback_query(F.data == "admin:panel:profiles:rejected")
async def cb_panel_rejected_profiles(callback: CallbackQuery):
    await callback.answer()
    await send_profiles_by_status(callback.bot, callback.from_user.id, "rejected")


@router.callback_query(F.data == "admin:panel:add_admin")
async def cb_panel_add_admin(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if not _is_super_admin(callback.from_user.id):
        await callback.message.answer("Недостаточно прав.")
        return
    await state.set_state(AdminManageStates.waiting_add_contact)
    await callback.message.answer("Отправьте контакт пользователя для добавления администратора.")


@router.callback_query(F.data == "admin:panel:remove_admin")
async def cb_panel_remove_admin(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if not _is_super_admin(callback.from_user.id):
        await callback.message.answer("Недостаточно прав.")
        return
    await state.set_state(AdminManageStates.waiting_remove_contact)
    await callback.message.answer("Отправьте контакт администратора для удаления.")

@router.callback_query(F.data == "admin:panel:create_thread")
async def cb_panel_broadcast(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(AdminBroadcastStates.waiting_message)
    await callback.message.answer("Отправьте сообщение для рассылки.")


@router.message(AdminBroadcastStates.waiting_message)
async def st_broadcast_message(message: Message, state: FSMContext):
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
