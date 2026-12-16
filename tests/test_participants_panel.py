import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from telegram.admin.handlers import participants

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


def test_participant_card_includes_media_and_returns_to_filtered_page(monkeypatch, tmp_path):
    participant, _ = _rows()[0]
    user = SimpleNamespace(
        user_id=123, name='Анна', age=28, city='Москва', sex=False, find_sex='male',
        moderation_status='approved', is_enabled=True, is_anonymous=False, profile_version=3,
        text='Увлечения и хобби: книги\n\nИ ещё горы\n\nСемейное положение: не замужем',
    )
    photo = tmp_path / 'photo.jpg'
    photo.touch()
    store = Mock()
    store.start.get_participant.return_value = (participant, user)
    store.media.list.return_value = [SimpleNamespace(path=str(photo))]
    monkeypatch.setattr(participants, 'Store', store)
    bot = AsyncMock()
    message = SimpleNamespace(chat=SimpleNamespace(id=1, type="private"), message_id=2, bot=bot)
    callback = SimpleNamespace(message=message, bot=bot, answer=AsyncMock(),
                               data='admin:panel:participants:user:123', from_user=SimpleNamespace(id=1))
    state = AsyncMock()
    state.get_data.return_value = dict(participants_status='profile', participants_page=2,
                                       participants_search='123')
    asyncio.run(participants.participant_detail(callback, state))
    store.media.list.assert_called_once_with(user_id=123, profile_version=3)
    kwargs = bot.send_rich_message.await_args.kwargs
    blocks = kwargs['rich_message'].blocks
    assert blocks[0].text == 'Анна, 28'
    assert blocks[2].type == 'photo'
    assert any(getattr(b, 'text', '') == 'книги\n\nИ ещё горы' for b in blocks)
    assert 'ID 123' in blocks[-1].text
    callback.data = kwargs['reply_markup'].inline_keyboard[0][0].callback_data
    store.start.count_participants.return_value = 19
    store.start.list_participants.return_value = [(participant, user)]
    asyncio.run(participants.open_participants(callback, state))
    store.start.list_participants.assert_called_once_with(
        status='profile', search='123', limit=8, offset=16,
    )
