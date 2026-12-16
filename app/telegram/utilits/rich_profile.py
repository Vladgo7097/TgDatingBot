import os
import re

from aiogram import Bot
from aiogram.types import (
    FSInputFile,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    InputRichBlockCollage,
    InputRichBlockDetails,
    InputRichBlockDivider,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichBlockSectionHeading,
    InputRichBlockVideo,
    InputRichMessage,
    RichBlockCaption,
)

from config import PREMIUM_BADGE_EMOJI, PROFILE_SECTION_EMOJI
from utilits.dt import utc_now
from .custom_emoji import decode_segments, plain_text
from .send import _get_file_type, _normalize_file_path

PROFILE_SECTIONS = {
    "Сфера деятельности": "Сфера деятельности",
    "Увлечения и хобби": "Увлечения и хобби",
    "Какого партнера хочется встретить": "Какого партнера хочется встретить",
    # старые анкеты с опечаткой всё ещё должны открываться
    "Какого партнера хочеться встретить": "Какого партнера хочется встретить",
    "Семейное положение": "Семейное положение",
}

SECTION_EMOJI_KEYS = {
    "Сфера деятельности": "about",
    "Увлечения и хобби": "activity",
    "Какого партнера хочется встретить": "partner",
    "Семейное положение": "family",
}


def _profile_header(user):
    expires = getattr(user, "expire_subscription_date", None)
    badge = ""
    if PREMIUM_BADGE_EMOJI and expires and expires > utc_now():
        # Бейдж подписчика ставим в конце строки «имя, возраст»
        badge = f" ⟦ce:{PREMIUM_BADGE_EMOJI}:⭐⟧"

    if user.is_anonymous:
        title = "Мистер" if user.sex else "Мисс"
        base = f"{title} X, {user.age} лет"
    else:
        base = f"{plain_text(user.name)}, {user.age} лет"

    segments = [base]
    if badge:
        segments.extend(decode_segments(badge))
    return segments


def _profile_sections(text: str | None) -> list[tuple[str, str]]:
    if not text:
        return []
    # Only a known heading at a section boundary starts a new answer. Blank
    # lines within an answer remain part of that answer, including legacy text.
    headings = "|".join(re.escape(title) for title in PROFILE_SECTIONS)
    matches = list(re.finditer(rf"(?:\A|\n\n)({headings}):[ \t]*", text))
    result: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        result.append((PROFILE_SECTIONS[match[1]], text[match.end():end].strip()))
    return result


def profile_media_blocks(file_paths: list[str] | None, *, single_photo: bool = False):
    photo_blocks: list[InputRichBlockPhoto] = []
    video_blocks: list[InputRichBlockVideo] = []

    for raw_path in file_paths or []:
        path = _normalize_file_path(raw_path)
        if not os.path.exists(path):
            continue
        file_type = _get_file_type(path)

        if file_type == "photo":
            photo_blocks.append(
                InputRichBlockPhoto(photo=InputMediaPhoto(media=FSInputFile(path)))
            )
        elif file_type == "video":
            video_blocks.append(
                InputRichBlockVideo(video=InputMediaVideo(media=FSInputFile(path)))
            )
        else:
            # Rich Message не поддерживает этот тип файла — уходим на старую отправку
            raise ValueError(f"unsupported profile media: {file_type}")

    blocks = []
    if single_photo and len(photo_blocks) == 1:
        blocks.extend(photo_blocks)
    elif photo_blocks:
        blocks.append(
            InputRichBlockCollage(
                blocks=photo_blocks,
                caption=RichBlockCaption(text="Фото анкеты"),
            )
        )
    blocks.extend(video_blocks)
    return blocks


def build_profile_card(
    user,
    file_paths: list[str] | None,
    notice: str | None = None,
) -> InputRichMessage:
    """Карточка анкеты на Rich Message (Bot API 10.1-10.3)."""
    blocks = [InputRichBlockSectionHeading(text=_profile_header(user), size=2)]
    if notice:
        blocks.append(InputRichBlockParagraph(text=notice))
    if not user.is_anonymous and user.city:
        blocks.append(InputRichBlockParagraph(text=decode_segments(f"📍 {user.city}")))
    blocks.extend(profile_media_blocks(file_paths))
    blocks.append(InputRichBlockDivider())

    sections = _profile_sections(user.text)
    if sections:
        for title, value in sections:
            if value:
                summary = title
                emoji_key = SECTION_EMOJI_KEYS.get(title)
                emoji = PROFILE_SECTION_EMOJI.get(emoji_key) if emoji_key else None
                if emoji:
                    summary = decode_segments(f"⟦ce:{emoji}:✨⟧ {title}")
                blocks.append(
                    InputRichBlockDetails(
                        summary=summary,
                        blocks=[InputRichBlockParagraph(text=decode_segments(value))],
                    )
                )
    elif user.text:
        blocks.append(InputRichBlockParagraph(text=decode_segments(user.text)))

    return InputRichMessage(blocks=blocks)


async def send_rich_profile(
    bot: Bot,
    chat_id: int,
    user,
    file_paths: list[str] | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
    notice: str | None = None,
) -> None:
    await bot.send_rich_message(
        chat_id=chat_id,
        rich_message=build_profile_card(user, file_paths, notice),
        reply_markup=reply_markup,
        protect_content=True,
    )
