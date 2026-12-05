from html import escape
from pathlib import Path

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from store import Store
from telegram.admin.states.admin import AdminParticipantsStates

router = Router()
PAGE_SIZE = 8
FILTERS = {"all": "Все", "profile": "С анкетой", "no_profile": "Без анкеты"}


def _keyboard(status: str, page: int, total: int, rows):
    keyboard = [[
        InlineKeyboardButton(
            text=("✓ " if status == key else "") + label,
            callback_data=f"admin:panel:participants:filter:{key}",
        )
        for key, label in FILTERS.items()
    ]]
    for participant, user in rows:
        username = f"@{participant.username}" if participant.username else "без username"
        profile_label = "анкета" if user else "без анкеты"
        keyboard.append([InlineKeyboardButton(
            text=f"{participant.user_id} · {username} · {profile_label}"[:64],
            callback_data=f"admin:panel:participants:user:{participant.user_id}",
        )])
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(
            text="← Назад",
            callback_data=f"admin:panel:participants:page:{status}:{page - 1}",
        ))
    navigation.append(InlineKeyboardButton(
        text=f"{page + 1}/{pages}", callback_data="admin:panel:participants:noop"
    ))
    if page + 1 < pages:
        navigation.append(InlineKeyboardButton(
            text="Вперёд →",
            callback_data=f"admin:panel:participants:page:{status}:{page + 1}",
        ))
    keyboard.append(navigation)
    keyboard.append([
        InlineKeyboardButton(text="🔎 Поиск", callback_data="admin:panel:participants:search"),
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=f"admin:panel:participants:page:{status}:{page}",
        ),
    ])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


async def _show(target, state: FSMContext, status: str = "all", page: int = 0):
    data = await state.get_data()
    search = data.get("participants_search")
    all_count = Store.start.count_participants()
    profile_count = Store.start.count_participants(status="profile")
    total = Store.start.count_participants(status=status, search=search)
    rows = Store.start.list_participants(
        status=status, search=search, limit=PAGE_SIZE, offset=page * PAGE_SIZE
    )
    message = (
        "👥 Участники\n"
        f"Всего: {all_count}\n"
        f"С анкетой: {profile_count}\n"
        f"Без анкеты: {all_count - profile_count}\n"
        f"Фильтр: {FILTERS[status]}\n"
        f"Найдено: {total}"
    )
    if search:
        message += f"\nПоиск: {escape(search)}"
    if not rows:
        message += "\n\nНичего не найдено."
    await target.answer(message, reply_markup=_keyboard(status, page, total, rows))


@router.callback_query(F.data == "admin:panel:participants")
async def open_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(participants_search=None)
    await _show(callback.message, state)


@router.callback_query(F.data.startswith("admin:panel:participants:filter:"))
async def filter_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    status = callback.data.rsplit(":", 1)[-1]
    if status in FILTERS:
        await _show(callback.message, state, status=status)


@router.callback_query(F.data.startswith("admin:panel:participants:page:"))
async def page_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 6:
        return
    status, page = parts[4], int(parts[5])
    if status in FILTERS:
        await _show(callback.message, state, status=status, page=max(0, page))


@router.callback_query(F.data == "admin:panel:participants:search")
async def start_search(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(AdminParticipantsStates.waiting_search)
    await callback.message.answer("Отправьте Telegram ID или username для поиска.")


@router.message(AdminParticipantsStates.waiting_search)
async def receive_search(message: Message, state: FSMContext):
    query = (message.text or "").strip().lstrip("@")
    if not query:
        await message.answer("Введите Telegram ID или username текстом.")
        return
    await state.set_state(None)
    await state.update_data(participants_search=query)
    await _show(message, state)


@router.callback_query(F.data == "admin:panel:participants:noop")
async def participants_noop(callback: CallbackQuery):
    await callback.answer()


@router.callback_query(F.data.startswith("admin:panel:participants:user:"))
async def participant_detail(callback: CallbackQuery):
    await callback.answer()
    user_id = int(callback.data.rsplit(":", 1)[-1])
    rows = Store.start.list_participants(search=str(user_id), limit=1)
    if not rows:
        await callback.message.answer("Участник не найден.")
        return

    participant, user = rows[0]
    username = f"@{participant.username}" if participant.username else "не указан"
    registered = (
        participant.created_at.strftime("%d.%m.%Y %H:%M")
        if participant.created_at else "неизвестно"
    )
    if not user:
        await callback.message.answer(
            f"👤 Участник без анкеты\nID: <code>{user_id}</code>\n"
            f"Username: {escape(username)}\nРегистрация: {registered}",
            parse_mode="HTML",
        )
        return

    summary = (
        "👤 <b>Карточка участника</b>\n"
        f"ID: <code>{user.user_id}</code>\n"
        f"Username: {escape(username)}\n"
        f"Имя: {escape(user.name or '—')}\n"
        f"Возраст: {user.age if user.age is not None else '—'}\n"
        f"Город: {escape(user.city or '—')}\n"
        f"Анкета: {'включена' if user.is_enabled else 'выключена'}\n"
        f"Модерация: {escape(user.moderation_status or '—')}\n"
        f"Регистрация: {registered}"
    )
    media = Store.media.list(user_id=user.user_id, limit=100)
    photo = next((
        item for item in media
        if item.profile_version == user.profile_version
        and Path(item.path).is_file()
        and Path(item.path).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    ), None)
    if photo:
        await callback.message.answer_photo(
            FSInputFile(photo.path), caption=summary, parse_mode="HTML"
        )
    else:
        await callback.message.answer(summary, parse_mode="HTML")
    if user.text:
        await callback.message.answer(escape(user.text), parse_mode="HTML")
