from aiogram.types import MessageEntity, RichTextCustomEmoji

from telegram.utilits.custom_emoji import decode_segments, encode_text, plain_text


def test_encode_and_plain_text():
    text = "Привет 😀 мир"
    entity = MessageEntity(
        type="custom_emoji", offset=7, length=2, custom_emoji_id="123456"
    )
    encoded = encode_text(text, [entity])
    assert "⟦ce:" not in encoded
    assert "😀" not in encoded
    assert encoded.replace("  ", " ") == "Привет мир"


def test_decode_segments():
    encoded = "Привет ⟦ce:123456:😀⟧ мир"
    segments = decode_segments(encoded)
    assert any(isinstance(part, RichTextCustomEmoji) for part in segments)
    assert any(part == "Привет " for part in segments)


def test_plain_text_without_markers():
    assert plain_text("обычный текст") == "обычный текст"
