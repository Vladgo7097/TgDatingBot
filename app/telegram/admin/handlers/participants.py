from html import escape
from pathlib import Path

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from store import Store
from telegram.admin.states.admin import AdminParticipantsStates
from telegram.utilits.rich_messages import EditRichMessageText, SendRichMessage

router = Router()
PAGE_SIZE = 8
FILTERS = {"all": "Все", "profile": "С анкетой", "no_profile": "Без анкеты"}
MODERATION_LABELS = {
    "pending": "⏳ Ожидает модерации",
    "approved": "✅ Одобрена",
    "rejected": "🚫 Заблокирована",
}

# Кастомные эмодзи для карточки участника.
EMOJI_ALL = "5413740297320440148"
EMOJI_PROFILE = "5411126895620167819"
EMOJI_NO_PROFILE = "5411532233158726966"
EMOJI_DATE = "5436214375121691453"


def _ce(emoji_id: str, fallback: str) -> str:
    """Кастомное эмодзи в Rich Markdown."""
    return f"![{fallback}](tg://emoji?id={emoji_id})"


def _ce_html(emoji_id: str, fallback: str) -> str:
    """Кастомное эмодзи в HTML-фолбэке."""
    return f'<tg-emoji emoji-id="{emoji_id}">{escape(fallback)}</tg-emoji>'


def _rich_safe(value) -> str:
    value = str(value or '—')
    for char in ('\\', '*', '_', '[', ']', '(', ')', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!'):
        value = value.replace(char, '\\' + char)
    return value

async def _send_rich_or_fallback(target, markdown: str, html_text: str, reply_markup=None):
    try:
        return await target.bot(SendRichMessage(
            chat_id=target.chat.id,
            rich_message={'markdown': markdown},
            reply_markup=reply_markup,
        ))
    except TelegramBadRequest:
        return await target.answer(html_text, parse_mode='HTML', reply_markup=reply_markup)

def _rich_list_text(status, total, all_count, profile_count, search, rows):
    lines = [
        '## 👥 Участники',
        '_Управление анкетами и регистрациями_',
        '',
        f'{_ce(EMOJI_ALL, "👤")} Всего: **{all_count}** · '
        f'{_ce(EMOJI_PROFILE, "✅")} С анкетой: **{profile_count}** · '
        f'{_ce(EMOJI_NO_PROFILE, "📭")} Без анкеты: **{all_count - profile_count}**',
        '',
        f'**Фильтр:** {FILTERS[status]} · **Найдено:** {total}',
    ]
    if search:
        lines.append(f'🔎 Поиск: **{_rich_safe(search)}**')
    lines.extend(['', '**Список участников**', ''])
    for participant, user in rows:
        username = f"@{participant.username}" if participant.username else "без username"
        created = (
            participant.created_at.strftime("%d.%m.%Y")
            if participant.created_at else "дата неизвестна"
        )
        if not user:
            state = '📭 без анкеты'
        elif user.moderation_status == 'pending':
            state = '⏳ ожидает модерации'
        elif user.moderation_status == 'rejected':
            state = '🚫 заблокирован'
        elif not user.is_enabled:
            state = '⏸ анкета выключена'
        else:
            state = '✅ активен'
        lines.append(
            f'• **{participant.user_id}** · {_rich_safe(username)} · {state}\n'
            f'  {_ce(EMOJI_DATE, "📅")} {created}'
        )
    if not rows:
        lines.append('_Ничего не найдено. Измените фильтр или поиск._')
    return '\n'.join(lines)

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
        if not user:
            state = "📝 без анкеты"
        elif user.moderation_status == "pending":
            state = "⏳ модерация"
        elif user.moderation_status == "rejected":
            state = "🚫 заблокирован"
        elif not user.is_enabled:
            state = "⏸ анкета выключена"
        else:
            state = "✅ активен"
        keyboard.append([InlineKeyboardButton(
            text=f"{'👤' if user else '📭'} {participant.user_id} · {username} · {state}"[:64],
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
            text="🧹 Сбросить поиск",
            callback_data="admin:panel:participants:clear_search",
        ),
    ])
    keyboard.append([
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=f"admin:panel:participants:page:{status}:{page}",
        ),
    ])
    keyboard.append([
        InlineKeyboardButton(
            text="🏠 В админ-панель",
            callback_data="admin:panel:main",
        ),
    ])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def _participant_list_text(status: str, page: int, total: int, all_count: int,
                           profile_count: int, search: str | None,
                           rows) -> str:
    lines = [
        "👥 <b>Участники</b>",
        "<i>Управление анкетами и регистрациями</i>",
        "",
        f"{_ce_html(EMOJI_ALL, '👤')} Всего: <b>{all_count}</b>",
        f"{_ce_html(EMOJI_PROFILE, '✅')} С анкетой: <b>{profile_count}</b>",
        f"{_ce_html(EMOJI_NO_PROFILE, '📭')} Без анкеты: <b>{all_count - profile_count}</b>",
        "",
        f"Фильтр: <b>{FILTERS[status]}</b> · Найдено: <b>{total}</b>",
    ]
    if search:
        lines.append(f"🔎 Поиск: <code>{escape(search)}</code>")
    lines.append("")
    if rows:
        lines.append("<b>Список участников</b>")
        for participant, user in rows:
            username = f"@{participant.username}" if participant.username else "без username"
            created = (
                participant.created_at.strftime("%d.%m.%Y")
                if participant.created_at else "дата неизвестна"
            )
            if not user:
                state = "📭 без анкеты"
            elif user.moderation_status == "pending":
                state = "⏳ ожидает модерации"
            elif user.moderation_status == "rejected":
                state = "🚫 заблокирован"
            elif not user.is_enabled:
                state = "⏸ анкета выключена"
            else:
                state = "✅ активен"
            lines.append(
                f"• <b>{escape(str(participant.user_id))}</b> · "
                f"{escape(username)}\n  {state} · {_ce_html(EMOJI_DATE, '📅')} {created}"
            )
    else:
        lines.append("Ничего не найдено. Попробуйте изменить фильтр или поисковый запрос.")
    return "\n".join(lines)


async def _show(target, state: FSMContext, status: str = "all", page: int = 0,
                *, edit: bool = False):
    data = await state.get_data()
    search = data.get("participants_search")
    all_count = Store.start.count_participants()
    profile_count = Store.start.count_participants(status="profile")
    total = Store.start.count_participants(status=status, search=search)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    rows = Store.start.list_participants(
        status=status, search=search, limit=PAGE_SIZE, offset=page * PAGE_SIZE
    )
    text = _participant_list_text(
        status, page, total, all_count, profile_count, search, rows
    )
    markup = _keyboard(status, page, total, rows)
    rich_text = _rich_list_text(
        status, total, all_count, profile_count, search, rows
    )
    if edit:
        try:
            await target.bot(EditRichMessageText(
                chat_id=target.chat.id,
                message_id=target.message_id,
                rich_message={"markdown": rich_text},
                reply_markup=markup,
            ))
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
            try:
                await target.edit_text(text, parse_mode="HTML", reply_markup=markup)
                return
            except TelegramBadRequest as fallback_exc:
                if "message is not modified" in str(fallback_exc).lower():
                    return
    await _send_rich_or_fallback(target, rich_text, text, markup)


@router.callback_query(F.data == "admin:panel:participants")
async def open_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(participants_search=None)
    await _show(callback.message, state, edit=True)


@router.callback_query(F.data.startswith("admin:panel:participants:filter:"))
async def filter_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    status = callback.data.rsplit(":", 1)[-1]
    if status in FILTERS:
        await _show(callback.message, state, status=status, edit=True)


@router.callback_query(F.data.startswith("admin:panel:participants:page:"))
async def page_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 6:
        return
    status, page = parts[4], int(parts[5])
    if status in FILTERS:
        await _show(callback.message, state, status=status, page=max(0, page), edit=True)


@router.callback_query(F.data == "admin:panel:participants:search")
async def start_search(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(AdminParticipantsStates.waiting_search)
    await callback.message.answer("🔎 Отправьте Telegram ID или username для поиска.")


@router.callback_query(F.data == "admin:panel:participants:clear_search")
async def clear_search(callback: CallbackQuery, state: FSMContext):
    await callback.answer("Поиск сброшен")
    await state.update_data(participants_search=None)
    await _show(callback.message, state, edit=True)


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
    row = Store.start.get_participant(user_id)
    if not row:
        await callback.message.answer("Участник не найден.")
        return

    participant, user = row
    username = f"@{participant.username}" if participant.username else "без username"
    registered = (
        participant.created_at.strftime("%d.%m.%Y %H:%M")
        if participant.created_at else "неизвестно"
    )
    buttons = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="↩️ К списку участников",
            callback_data="admin:panel:participants",
        )],
        [InlineKeyboardButton(
            text="🏠 В админ-панель",
            callback_data="admin:panel:main",
        )],
    ])

    if not user:
        rich = (
            "## 👤 Участник без анкеты\n\n"
            f"**🆔 ID:** {user_id}\n"
            f"**Username:** {_rich_safe(username)}\n"
            f"**{_ce(EMOJI_DATE, '📅')} Регистрация:** {registered}\n\n"
            "_У пользователя пока нет заполненной анкеты._"
        )
        fallback = (
            "👤 <b>Участник без анкеты</b>\n\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"Username: {escape(username)}\n"
            f"{_ce_html(EMOJI_DATE, '📅')} Регистрация: {registered}\n\n"
            "У пользователя пока нет заполненной анкеты."
        )
        await _send_rich_or_fallback(callback.message, rich, fallback, buttons)
        return

    moderation = MODERATION_LABELS.get(
        user.moderation_status, escape(user.moderation_status or "неизвестно")
    )
    enabled = "включена" if user.is_enabled else "выключена"
    rich = (
        "## 👤 Карточка участника\n\n"
        f"**🆔 ID:** {user.user_id}\n"
        f"**🔗 Username:** {_rich_safe(username)}\n"
        f"**👤 Имя:** {_rich_safe(user.name)}\n"
        f"**🎂 Возраст:** {user.age if user.age is not None else '—'}\n"
        f"**📍 Город:** {_rich_safe(user.city)}\n"
        f"**📋 Статус:** {moderation}\n"
        f"**👁 Анкета:** {enabled}\n"
        f"**{_ce(EMOJI_DATE, '📅')} Регистрация:** {registered}\n"
        f"**🧩 Версия анкеты:** {user.profile_version}"
    )
    fallback = (
        "👤 <b>Карточка участника</b>\n\n"
        f"🆔 ID: <code>{user.user_id}</code>\n"
        f"🔗 Username: {escape(username)}\n"
        f"👤 Имя: {escape(user.name or '—')}\n"
        f"🎂 Возраст: {user.age if user.age is not None else '—'}\n"
        f"📍 Город: {escape(user.city or '—')}\n"
        f"📋 Статус: {moderation}\n"
        f"👁 Анкета: {enabled}\n"
        f"{_ce_html(EMOJI_DATE, '📅')} Регистрация: {registered}\n"
        f"🧩 Версия анкеты: {user.profile_version}"
    )
    await _send_rich_or_fallback(callback.message, rich, fallback, buttons)
    media = Store.media.list(user_id=user.user_id, limit=100)
    photos = [
        item for item in media
        if item.profile_version == user.profile_version
        and Path(item.path).is_file()
        and Path(item.path).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    ]
    if photos:
        album = [
            InputMediaPhoto(media=FSInputFile(item.path))
            for item in photos[:10]
        ]
        if len(album) == 1:
            await callback.message.answer_photo(album[0].media)
        else:
            await callback.message.answer_media_group(album)

    if user.text:
        rich_description = (
            "<b>📝 Описание анкеты</b>"
            f"<blockquote expandable>{escape(user.text)}</blockquote>"
        )
        try:
            await callback.bot(SendRichMessage(
                chat_id=callback.message.chat.id,
                rich_message={"html": rich_description},
            ))
        except TelegramBadRequest:
            await callback.message.answer(
                f"📝 <b>Описание анкеты</b>\n{escape(user.text)}",
                parse_mode="HTML",
            )
