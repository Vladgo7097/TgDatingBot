import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText

from telegram.utilits.rich_dashboard import prepare, show_dashboard


def actions(blocks):
    for block in blocks:
        if block.type == 'buttons':
            yield from (button.callback_data for button in block.buttons)
        if block.type == 'details':
            yield from actions(block.blocks)


@pytest.mark.parametrize('owner', [True, False])
def test_rich_controls_preserve_period_and_permissions(owner):
    card, _, _ = prepare('audience', '7d', owner, False, False, None)
    buttons = set(actions(card.blocks))
    assert {'stats:home:7d', 'stats:audience:today', 'stats:trend:7d'} <= buttons
    assert ('stats:money:7d' in buttons) == owner
    assert ('stats:subscribe:7d' in buttons) == owner


def test_personal_and_daily_navigation():
    card, _, _ = prepare('personal', 'today', False, False, False, 123)
    assert all(action.startswith('stats:personal:') or action == 'user:main_menu:myprofile'
               for action in actions(card.blocks))
    daily, _, _ = prepare('home', 'yesterday', True, True, True, None)
    assert list(actions(daily.blocks)) == ['stats:home:yesterday']


def test_unchanged_card_does_not_create_or_delete_messages():
    bot = AsyncMock()
    bot.edit_message_text.side_effect = TelegramBadRequest(
        method=EditMessageText(chat_id=7, message_id=12), message='message is not modified')
    assert asyncio.run(show_dashboard(bot, 7, 'home', 'today', message_id=12)) == 12
    bot.send_rich_message.assert_not_awaited()
    bot.delete_message.assert_not_awaited()


def test_fallback_preserves_controls_when_rich_rejected():
    bot = AsyncMock()
    bot.send_rich_message.side_effect = TelegramBadRequest(
        method=EditMessageText(chat_id=7, message_id=12), message='unsupported block')
    bot.send_message.return_value = SimpleNamespace(message_id=18)
    assert asyncio.run(show_dashboard(bot, 7, 'personal', 'today', user_id=7)) == 18
    rows = bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard
    assert rows[0][0].callback_data == 'stats:personal:today'
