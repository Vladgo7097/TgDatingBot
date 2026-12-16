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
    InputMediaVideo,
    InputRichBlockDivider,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichMessage,
    Message,
)

from store import Store
from telegram.admin.states.admin import AdminParticipantsStates
from telegram.utilits.custom_emoji import plain_text
from telegram.utilits.rich_profile import profile_media_blocks, PROFILE_SECTIONS
from telegram.utilits.send import _get_file_type, _normalize_file_path
from telegram.utilits.rich_messages import EditRichMessageText, SendRichMessage
from telegram.utilits.tg_safe import safe_delete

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
            reply_markup=reply_markup, protect_content=True,
        ))
    except TelegramBadRequest:
        return await target.answer(html_text, parse_mode='HTML', reply_markup=reply_markup, protect_content=True)

def _summary(participant, user):
    account = f"@{participant.username}" if participant.username else f"ID {participant.user_id}"
    if not user:
        return account, "📭 без анкеты"
    name = ' '.join(plain_text(user.name).split()) or account
    city = ' '.join(plain_text(user.city).split())
    title = f"{name[:32]}, {user.age}" if user.age else name[:32]
    if city:
        title += f" · {city[:32]}"
    if user.moderation_status == 'pending':
        state = '⏳ ожидает модерации'
    elif user.moderation_status == 'rejected':
        state = '🚫 заблокирована'
    elif not user.is_enabled:
        state = '⏸ выключена'
    else:
        state = '✅ активна'
    return title, state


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
        title, state = _summary(participant, user)
        lines.append(
            f'**{_rich_safe(title)}** · {state}\n'
            f'{participant.user_id} · {_rich_safe(username)} · {_ce(EMOJI_DATE, "📅")} {created}'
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
        title, state = _summary(participant, user)
        keyboard.append([InlineKeyboardButton(
            text=f"{state.split()[0]} {title}"[:64],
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
            title, state = _summary(participant, user)
            lines.append(
                f"<b>{escape(title)}</b> · {state}\n"
                f"<code>{participant.user_id}</code> · {escape(username)} · {_ce_html(EMOJI_DATE, '📅')} {created}"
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
    await state.update_data(participants_status=status, participants_page=page)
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
    if edit:
        await safe_delete(target.bot, target.chat.id, target.message_id)
    await _send_rich_or_fallback(target, rich_text, text, markup)


@router.callback_query(F.data == "admin:panel:participants:back")
@router.callback_query(F.data == "admin:panel:participants")
async def open_participants(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    for message_id in data.get("participants_detail_ids", []):
        await safe_delete(callback.bot, callback.message.chat.id, message_id)
    await state.update_data(participants_detail_ids=[])
    if callback.data.endswith(":back"):
        await _show(callback.message, state, data.get("participants_status", "all"),
                    data.get("participants_page", 0), edit=True)
        return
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
    await safe_delete(callback.bot, callback.message.chat.id, callback.message.message_id)
    prompt = await callback.bot.send_message(
        chat_id=callback.message.chat.id,
        text="🔎 Отправьте Telegram ID или username для поиска.",
    )
    await state.update_data(participants_prompt_id=prompt.message_id)
    await state.set_state(AdminParticipantsStates.waiting_search)


@router.callback_query(F.data == "admin:panel:participants:clear_search")
async def clear_search(callback: CallbackQuery, state: FSMContext):
    await callback.answer("Поиск сброшен")
    await state.update_data(participants_search=None)
    await _show(callback.message, state, edit=True)


@router.message(AdminParticipantsStates.waiting_search)
async def receive_search(message: Message, state: FSMContext):
    data = await state.get_data()
    query = (message.text or "").strip().lstrip("@")
    if not query:
        await message.answer("Введите Telegram ID или username текстом.")
        return
    await safe_delete(message.bot, message.chat.id, data.get("participants_prompt_id"))
    await state.set_state(None)
    await state.update_data(participants_search=query, participants_prompt_id=None)
    await _show(message, state)
    await safe_delete(message.bot, message.chat.id, message.message_id)


@router.callback_query(F.data == "admin:panel:participants:noop")
async def participants_noop(callback: CallbackQuery):
    await callback.answer()


@router.callback_query(F.data.startswith("admin:panel:participants:user:"))
async def participant_detail(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if callback.message.chat.type != "private":
        return
    user_id = int(callback.data.rsplit(":", 1)[-1])
    row = Store.start.get_participant(user_id)
    if not row:
        await callback.message.answer("Участник не найден.")
        return

    data = await state.get_data()
    for message_id in data.get("participants_detail_ids", []):
        await safe_delete(callback.bot, callback.message.chat.id, message_id)
    extra_ids: list[int] = []
    chat_id = callback.from_user.id

    participant, user = row
    username = f"@{participant.username}" if participant.username else "без username"
    registered = (
        participant.created_at.strftime("%d.%m.%Y %H:%M")
        if participant.created_at else "неизвестно"
    )
    buttons = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="↩️ К списку участников",
            callback_data="admin:panel:participants:back",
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
        await safe_delete(callback.bot, chat_id, callback.message.message_id)
        await state.update_data(participants_detail_ids=extra_ids)
        return

    media = Store.media.list(user_id=user_id, profile_version=user.profile_version)
    paths = []
    for item in media:
        path = _normalize_file_path(item.path)
        if path and Path(path).is_file() and _get_file_type(path) in {"photo", "video"}:
            paths.append(path)

    sections = _card_sections(user, username, registered)
    blocks = []
    for index, (title, body) in enumerate(sections):
        if index == 1:
            blocks.extend(profile_media_blocks(paths, single_photo=True))
        if index == len(sections) - 1:
            blocks.append(InputRichBlockDivider())
        blocks.append(InputRichBlockSectionHeading(text=title, size=3 if index else 2))
        blocks.append(InputRichBlockParagraph(text=body))
    try:
        await callback.bot.send_rich_message(
            chat_id=chat_id, rich_message=InputRichMessage(blocks=blocks),
            reply_markup=buttons, protect_content=True,
        )
    except TelegramBadRequest:
        extra_ids = await _fallback_card(callback.bot, chat_id, sections, paths, buttons)
    await state.update_data(participants_detail_ids=extra_ids)
    await safe_delete(callback.bot, chat_id, callback.message.message_id)


def _card_sections(user, username, registered):
    name = plain_text(user.name) or 'Без имени'
    title = f"{name}, {user.age}" if user.age else name
    sex = 'Мужчина' if user.sex else 'Женщина'
    looking_for = {'male': 'мужчину', 'female': 'женщину', 'any': 'без предпочтений'}
    info = f"📍 {plain_text(user.city) or 'Город не указан'} · {sex}"
    if user.find_sex in looking_for:
        info += f"\nИщет: {looking_for[user.find_sex]}"
    sections = [(title, info)]
    for part in plain_text(user.text).split('\n\n'):
        if not part.strip():
            continue
        label, separator, value = part.strip().partition(':')
        if separator and label in PROFILE_SECTIONS:
            sections.append((PROFILE_SECTIONS[label], value.strip() or '—'))
        elif len(sections) == 1:
            sections.append(('О себе', part.strip()))
        else:
            heading, previous = sections[-1]
            sections[-1] = (heading, f'{previous}\n\n{part.strip()}')

    moderation = MODERATION_LABELS.get(user.moderation_status, 'Статус неизвестен')
    enabled = 'включена' if user.is_enabled else 'выключена'
    anonymous = ' · анонимная' if user.is_anonymous else ''
    sections.append(('Данные участника', (
        f'{username} · ID {user.user_id}\n'
        f'{moderation} · анкета {enabled}{anonymous}\n'
        f'📅 Регистрация: {registered}\nВерсия анкеты: {user.profile_version}'
    )))
    return sections


async def _fallback_card(bot, chat_id, sections, paths, buttons):
    extra_ids = []
    for start in range(0, len(paths), 10):
        album = []
        for path in paths[start:start + 10]:
            kind = InputMediaPhoto if _get_file_type(path) == 'photo' else InputMediaVideo
            album.append(kind(media=FSInputFile(path)))
        try:
            if len(album) > 1:
                sent = await bot.send_media_group(chat_id=chat_id, media=album, protect_content=True)
                extra_ids.extend(message.message_id for message in sent)
            elif isinstance(album[0], InputMediaPhoto):
                photo = await bot.send_photo(chat_id=chat_id, photo=album[0].media, protect_content=True)
                extra_ids.append(photo.message_id)
            else:
                video = await bot.send_video(chat_id=chat_id, video=album[0].media, protect_content=True)
                extra_ids.append(video.message_id)
        except TelegramBadRequest:
            sections = [*sections, ('Медиа', 'Не удалось загрузить часть файлов.')]
            break

    text = '\n\n'.join(f'{title}\n{body}' for title, body in sections)
    from telegram.utilits.send import _text_chunks
    chunks = _text_chunks(text)
    for index, chunk in enumerate(chunks):
        last = index == len(chunks) - 1
        message = await bot.send_message(
            chat_id=chat_id, text=chunk, parse_mode=None,
            reply_markup=buttons if last else None, protect_content=True,
        )
        if not last:
            extra_ids.append(message.message_id)
    return extra_ids
