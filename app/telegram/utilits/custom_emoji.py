"""Сохранение кастомных эмодзи в текстовых полях анкеты."""

import re
from typing import Any

from aiogram.types import MessageEntity, RichTextCustomEmoji

_CE_PATTERN = re.compile(r"⟦ce:(\d+):(.*?)⟧")


def _offset_to_py(text: str, utf16_offset: int) -> int:
    units = 0
    for index, char in enumerate(text):
        if units >= utf16_offset:
            return index
        units += 2 if ord(char) > 0xFFFF else 1
    return len(text)


def encode_text(text: str | None, entities: list[MessageEntity] | None) -> str:
    """Убрать кастомные эмодзи из пользовательского текста анкеты."""
    if not text:
        return ""
    custom = sorted(
        (e for e in (entities or []) if e.type == "custom_emoji" and e.custom_emoji_id),
        key=lambda e: e.offset,
        reverse=True,
    )
    result = text
    for entity in custom:
        start = _offset_to_py(result, entity.offset)
        end = _offset_to_py(result, entity.offset + entity.length)
        if start >= end or start >= len(result):
            continue
        result = result[:start] + result[end:]
    # На всякий случай чистим старые маркеры, если они остались в тексте
    return plain_text(result).strip()


def decode_segments(text: str | None) -> Any:
    """Вернуть RichText-сегменты для rich-карточки или обычную строку."""
    if not text:
        return ""
    if not _CE_PATTERN.search(text):
        return text

    segments: list[Any] = []
    position = 0
    for match in _CE_PATTERN.finditer(text):
        if match.start() > position:
            segments.append(text[position:match.start()])
        segments.append(
            RichTextCustomEmoji(
                custom_emoji_id=match.group(1),
                alternative_text=match.group(2) or "✨",
            )
        )
        position = match.end()
    if position < len(text):
        segments.append(text[position:])
    return segments


def marker_suffix(text: str | None) -> str:
    """Только маркеры кастомных эмодзи из текста."""
    if not text:
        return ""
    return "".join(match.group(0) for match in _CE_PATTERN.finditer(text))


def plain_text(text: str | None) -> str:
    """Обычный текст без маркеров — для fallback-отправки и Elasticsearch."""
    if not text:
        return ""
    return _CE_PATTERN.sub(lambda m: m.group(2) or "", text)
