from types import SimpleNamespace

from telegram.admin.handlers.participants import (
    EMOJI_ALL,
    EMOJI_DATE,
    EMOJI_NO_PROFILE,
    EMOJI_PROFILE,
    _keyboard,
    _participant_list_text,
    _rich_list_text,
)


def _rows():
    participant = SimpleNamespace(user_id=123, username=None, created_at=None)
    return [(participant, None)]


def test_participants_keyboard_has_back_to_admin_panel():
    markup = _keyboard("all", 0, 1, _rows())
    texts = [button.text for row in markup.inline_keyboard for button in row]
    assert "🏠 В админ-панель" in texts
    assert "🔄 Обновить" in texts


def test_rich_participants_list_uses_custom_emojis_and_no_moderation_counter():
    rich = _rich_list_text("all", 1, 1, 0, None, _rows())
    assert f"tg://emoji?id={EMOJI_ALL}" in rich
    assert f"tg://emoji?id={EMOJI_PROFILE}" in rich
    assert f"tg://emoji?id={EMOJI_NO_PROFILE}" in rich
    assert f"tg://emoji?id={EMOJI_DATE}" in rich
    assert "На модерации" not in rich
    assert "\\n" not in rich


def test_html_fallback_uses_custom_emoji_tags():
    text = _participant_list_text("all", 0, 1, 1, 0, None, _rows())
    assert f'emoji-id="{EMOJI_ALL}"' in text
    assert f'emoji-id="{EMOJI_DATE}"' in text
    assert "На модерации" not in text
