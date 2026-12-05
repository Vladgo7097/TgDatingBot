from html import escape

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from store import Store

router = Router()


def _menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🆕 Недавно присоединились",
                callback_data="admin:panel:new_features:recent",
            )
        ],
        [
            InlineKeyboardButton(
                text="📝 Без анкеты",
                callback_data="admin:panel:participants:filter:no_profile",
            ),
            InlineKeyboardButton(
                text="⏳ На модерации",
                callback_data="admin:panel:profiles",
            ),
        ],
        [
            InlineKeyboardButton(
                text="👥 Все участники",
                callback_data="admin:panel:participants",
            ),
            InlineKeyboardButton(
                text="🔄 Обновить",
                callback_data="admin:panel:new_features",
            ),
        ],
    ])


@router.callback_query(F.data == "admin:panel:new_features")
async def open_new_features(callback: CallbackQuery):
    await callback.answer()
    total = Store.start.count_participants()
    with_profile = Store.start.count_participants(status="profile")
    without_profile = total - with_profile
    pending = Store.user.count(moderation_status="pending")

    text = (
        "✨ <b>Новые функции</b>\n"
        "<i>Быстрые инструменты для работы с участниками</i>\n\n"
        "👥 Всего участников: <b>{total}</b>\n"
        "📝 С анкетой: <b>{with_profile}</b>\n"
        "📭 Без анкеты: <b>{without_profile}</b>\n"
        "⏳ Ожидают модерации: <b>{pending}</b>\n\n"
        "Выберите, что хотите посмотреть:"
    ).format(
        total=total,
        with_profile=with_profile,
        without_profile=without_profile,
        pending=pending,
    )
    await callback.message.answer(
        text, parse_mode="HTML", reply_markup=_menu_keyboard()
    )


@router.callback_query(F.data == "admin:panel:new_features:recent")
async def show_recent_participants(callback: CallbackQuery):
    await callback.answer()
    rows = Store.start.list_participants(limit=10, offset=0)
    if not rows:
        await callback.message.answer(
            "🆕 <b>Новые участники</b>\n\nПока никто не зарегистрировался.",
            parse_mode="HTML",
            reply_markup=_menu_keyboard(),
        )
        return

    lines = ["🆕 <b>Недавно присоединились</b>", ""]
    buttons = []
    for participant, user in rows:
        username = f"@{participant.username}" if participant.username else "без username"
        created = (
            participant.created_at.strftime("%d.%m.%Y %H:%M")
            if participant.created_at else "дата неизвестна"
        )
        profile = "есть анкета" if user else "без анкеты"
        lines.append(
            f"• <b>{escape(str(participant.user_id))}</b> · "
            f"{escape(username)} · {profile}\n  {created}"
        )
        buttons.append([InlineKeyboardButton(
            text=f"Открыть {participant.user_id}",
            callback_data=f"admin:panel:participants:user:{participant.user_id}",
        )])

    buttons.append([InlineKeyboardButton(
        text="↩️ К новым функциям",
        callback_data="admin:panel:new_features",
    )])
    await callback.message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )
