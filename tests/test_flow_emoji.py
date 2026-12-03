import asyncio
from types import SimpleNamespace

import config
from telegram.user.handlers.search import _empty_feed
from telegram.user.keyboards.main_menu import start_continue_keyboard
from telegram.user.keyboards.profile import (
    family_status_keyboard,
    media_done_keyboard,
    publish_type_keyboard,
)
from telegram.user.keyboards.profile_menu import (
    delete_confirm_keyboard,
    profile_edit_menu,
    reset_confirm_keyboard,
)
from telegram.user.keyboards.search import limit_keyboard

EXPECTED = {
    "continue": "5219873543822552796",
    "done": "5219918031093804250",
    "publish_open": "5219996328347611350",
    "publish_anonymous": "5219799605960551982",
    "publish_type": "5219946884684098154",
    "reset_confirm": "5219918031093804250",
    "reset_cancel": "5219820844573830099",
    "delete_confirm": "5220218773293805620",
    "delete_cancel": "5219820844573830099",
    "subscription": "5217430763993082249",
    "pay": "5219842345180115294",
    "pay_stars": "5219842345180115294",
    "invite": "5411350246804461567",
    "create_profile": "5413844214054166858",
}


def _flat(keyboard):
    return [
        button
        for row in keyboard.inline_keyboard
        for button in row
    ]


def test_flow_keyboards_emoji():
    checks = [
        (start_continue_keyboard(), EXPECTED["continue"]),
        (media_done_keyboard(), EXPECTED["done"]),
        (limit_keyboard(), EXPECTED["subscription"]),
    ]
    for keyboard, emoji in checks:
        assert _flat(keyboard)[0].icon_custom_emoji_id == emoji

    publish = _flat(publish_type_keyboard())
    assert publish[0].icon_custom_emoji_id == EXPECTED["publish_open"]
    assert publish[1].icon_custom_emoji_id == EXPECTED["publish_anonymous"]

    edit = {b.callback_data: b for b in _flat(profile_edit_menu())}
    assert edit["user:profile_edit:publish_type"].icon_custom_emoji_id == EXPECTED["publish_type"]

    reset = _flat(reset_confirm_keyboard())
    assert reset[0].icon_custom_emoji_id == EXPECTED["reset_confirm"]
    assert reset[1].icon_custom_emoji_id == EXPECTED["reset_cancel"]

    delete = _flat(delete_confirm_keyboard())
    assert delete[0].icon_custom_emoji_id == EXPECTED["delete_confirm"]
    assert delete[1].icon_custom_emoji_id == EXPECTED["delete_cancel"]


def test_family_status_keyboard_emoji():
    buttons = {b.callback_data: b for b in _flat(family_status_keyboard(True))}
    assert buttons["user:createprofile:family:married"].icon_custom_emoji_id == "5222151792044843897"
    assert buttons["user:createprofile:family:nevermarried"].icon_custom_emoji_id == "5222208107656028259"
    assert buttons["user:createprofile:family:havechildren"].icon_custom_emoji_id == "5219822115884150876"
    assert buttons["user:createprofile:family:havenochildren"].icon_custom_emoji_id == "5222151792044843897"


def test_empty_feed_buttons_emoji():
    answers = []

    class Message:
        async def answer(self, text=None, **kwargs):
            answers.append(kwargs.get("reply_markup"))

    class Bot:
        async def get_me(self):
            return SimpleNamespace(username="test_bot")

    callback = SimpleNamespace(
        bot=Bot(),
        message=Message(),
        from_user=SimpleNamespace(id=1),
        answer=lambda *a, **k: asyncio.sleep(0),
    )
    asyncio.run(_empty_feed(callback, None))
    buttons = _flat(answers[0])
    assert buttons[0].icon_custom_emoji_id == EXPECTED["invite"]
    assert buttons[1].icon_custom_emoji_id == EXPECTED["create_profile"]


def test_pay_buttons_use_flow_emoji():
    from telegram.user.handlers.profile import st_profile_states
    from telegram.user.handlers.subscription import cb_buy_auto_subscription

    assert EXPECTED["pay"] == config.FLOW_EMOJI["pay"]
    assert EXPECTED["pay_stars"] == config.FLOW_EMOJI["pay_stars"]
