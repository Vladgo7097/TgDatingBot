import asyncio
from types import SimpleNamespace

from telegram.user.handlers.search import _empty_feed


class Message:
    def __init__(self):
        self.answers = []

    async def answer(self, text=None, reply_markup=None):
        self.answers.append((text, reply_markup))


class Bot:
    async def get_me(self):
        return SimpleNamespace(username="test_bot")


def callback():
    return SimpleNamespace(bot=Bot(), message=Message())


def test_empty_feed_offers_create_profile():
    cb = callback()
    asyncio.run(_empty_feed(cb, None))
    _, markup = cb.message.answers[0]
    data = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert "user:main_menu:createprofile" in data


def test_empty_feed_offers_invite_for_existing_profile():
    cb = callback()
    asyncio.run(_empty_feed(cb, SimpleNamespace(user_id=1)))
    _, markup = cb.message.answers[0]
    urls = [button.url for row in markup.inline_keyboard for button in row if button.url]
    assert any("t.me/share/url" in url for url in urls)
