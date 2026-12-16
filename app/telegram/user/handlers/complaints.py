from datetime import timedelta

import config
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message
from aiogram.fsm.context import FSMContext
from sqlalchemy.exc import IntegrityError

from store import Store
from utilits.dt import utc_now
from telegram.user.states.complaint import ComplaintStates

router = Router()


@router.callback_query(F.data == "user:main_menu:complaint")
async def cb_complaint(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if not Store.user.get_by_user_id(callback.from_user.id):
        await state.clear()
        await callback.message.answer("Для обращения в поддержку сначала создайте анкету.")
        return
    await state.set_state(ComplaintStates.waiting_message)
    await state.update_data(complaint_target_user_id=None)
    await state.update_data(complaint_type=0)
    await callback.message.answer(
        "Опишите проблему одним сообщением. Мы передадим ее модератору."
    )


@router.message(ComplaintStates.waiting_message)
async def st_complaint_message(message: Message, state: FSMContext):
    # Роутер жалоб подключён раньше меню: кнопки главного меню не должны
    # превращаться в текст жалобы.
    from telegram.user.handlers.profile import MAIN_MENU_LABELS
    from telegram.user.keyboards.main_menu import main_menu

    if getattr(message, "text", None) in MAIN_MENU_LABELS:
        await state.clear()
        user = Store.user.get_by_user_id(message.from_user.id)
        await message.answer(
            "Выберите действие:",
            reply_markup=main_menu(
                user is not None,
                user.is_enabled if user else True,
            ),
        )
        return

    if not Store.user.get_by_user_id(message.from_user.id):
        await state.clear()
        await message.answer("Анкета удалена. Для обращения в поддержку сначала создайте анкету.")
        return

    recent = Store.complaint.count_recent_by_user(
        message.from_user.id,
        utc_now() - timedelta(hours=1),
    )
    if recent >= 2:
        await state.clear()
        await message.answer(
            "Слишком много обращений за короткое время. Пожалуйста, подождите час."
        )
        return

    data = await state.get_data()
    target_user_id = data.get("complaint_target_user_id")
    if target_user_id and not Store.user.get_by_user_id(target_user_id):
        await state.clear()
        await message.answer("Эта анкета уже удалена. Жалоба не отправлена.")
        return
    if target_user_id:
        recent_target = Store.complaint.count_recent_by_target(
            target_user_id, utc_now() - timedelta(hours=1)
        )
        if recent_target >= 5:
            await state.clear()
            await message.answer(
                "По этой анкете уже много жалоб. Мы проверяем её, спасибо."
            )
            return
    complaint_type = data.get("complaint_type", 0)
    try:
        complaint_id = Store.complaint.create(
            user_id=message.from_user.id,
            user_message_id=message.message_id,
            target_user_id=target_user_id,
            complaint_type=complaint_type,
            status=0,
        )
    except IntegrityError:
        # A profile can disappear in another process after the checks above.
        await state.clear()
        await message.answer("Анкета недоступна. Откройте обращение заново.")
        return
    if config.DEEPSEEK_ENABLED and complaint_type == 1 and target_user_id:
        Store.complaint.enqueue_ai(
            complaint_id,
            text=(getattr(message, "text", None) or "без текста")[:4000],
        )
    await state.clear()
    await message.answer(
        "Жалоба отправлена. Модератор ответит вам в этом чате."
    )

@router.callback_query(F.data.startswith("user:complaint:profile:"))
async def cb_profile_complaint(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        target_user_id = int(callback.data.split(":")[-1])
    except ValueError:
        target_user_id = None
    if (
          target_user_id is None
          or target_user_id == callback.from_user.id
          or not Store.user.get_by_user_id(callback.from_user.id)
        or not Store.user.get_by_user_id(target_user_id)
    ):
        await callback.answer("Некорректная жалоба", show_alert=True)
        return
    await state.set_state(ComplaintStates.waiting_message)
    await state.update_data(complaint_target_user_id=target_user_id)
    await state.update_data(complaint_type=1)
    await callback.message.answer(
        "Опишите проблему одним сообщением"
    )

