import asyncio

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    InputRichBlockDivider,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichMessage,
    Message,
)

from config import ABOUT_EMOJI, logger
from store import Store
from telegram.user.keyboards.main_menu import LABEL_ABOUT
from telegram.utilits.custom_emoji import decode_segments
from telegram.utilits.online import online_count

router = Router()


def _marked(key: str, text: str, fallback: str):
    emoji_id = ABOUT_EMOJI.get(key)
    if not emoji_id:
        return f"{fallback} {text}"
    return decode_segments(f"⟦ce:{emoji_id}:{fallback}⟧ {text}")


def build_about_card() -> InputRichMessage:
    total = Store.user.count()
    active = Store.user.count(
        is_approved=True, is_enabled=True, moderation_status="approved"
    )
    matches = Store.match.count_active()
    likes = Store.swipe.count(action=1)
    views = Store.view.count()

    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                text=_marked("title", "О боте «5 метров Знакомства»", "ℹ️"),
                size=2,
            ),
            InputRichBlockParagraph(
                text="Здесь можно найти людей рядом и начать общение. "
                "Контакт раскрывается только после взаимного согласия."
            ),
            InputRichBlockDivider(),
            InputRichBlockParagraph(text="Статистика бота:"),
            InputRichBlockParagraph(
                text=_marked("online", f"Сейчас онлайн: {online_count()}", "🟢")
            ),
            InputRichBlockParagraph(
                text=_marked("total", f"Всего анкет: {total}", "👥")
            ),
            InputRichBlockParagraph(
                text=_marked("active", f"Активных анкет: {active}", "✅")
            ),
            InputRichBlockParagraph(
                text=_marked("likes", f"Поставлено лайков: {likes}", "❤️")
            ),
            InputRichBlockParagraph(
                text=_marked("matches", f"Мэтчей: {matches}", "💞")
            ),
            InputRichBlockParagraph(
                text=_marked("views", f"Просмотров анкет: {views}", "👀")
            ),
        ]
    )


@router.message(F.text.in_({LABEL_ABOUT, "ℹ️ " + LABEL_ABOUT}))
async def cmd_about(message: Message, state: FSMContext):
    # Роутер about подключён раньше profile: без этого хендлер съедал кнопку
    # отмены во время заполнения анкеты и сценарий оставался зависшим.
    if (await state.get_state() or "").startswith("ProfileStates:"):
        raise SkipHandler
    try:
        await message.bot.send_rich_message(
            chat_id=message.chat.id,
            rich_message=await asyncio.to_thread(build_about_card),
            protect_content=True,
        )
    except Exception as exc:
        logger.warning(f"[about] Rich Message недоступен: {exc}")
        total, active, online, likes, matches, views = await asyncio.to_thread(
            lambda: (
                Store.user.count(),
                Store.user.count(
                    is_approved=True, is_enabled=True, moderation_status="approved"
                ),
                online_count(),
                Store.swipe.count(action=1),
                Store.match.count_active(),
                Store.view.count(),
            )
        )
        await message.answer(
            "\n".join([
                "ℹ️ <b>О боте «5 метров Знакомства»</b>",
                "",
                "Здесь можно найти людей рядом и начать общение.",
                "Контакт раскрывается только после взаимного согласия.",
                "",
                "<b>Статистика бота:</b>",
                f"🟢 Сейчас онлайн: {online}",
                f"👥 Всего анкет: {total}",
                f"✅ Активных анкет: {active}",
                f"❤️ Поставлено лайков: {likes}",
                f"💞 Мэтчей: {matches}",
                f"👀 Просмотров анкет: {views}",
            ]),
            parse_mode="HTML",
        )
