from telegram.user.keyboards.likes import likes_queue_keyboard
from telegram.user.keyboards.search import search_keyboard

EXPECTED = {
    "like": "5220205699413354141",
    "dislike": "5219811545969636235",
    "complaint": "5411101937565214389",
    "block": "5411337207283749733",
}


def _ids(keyboard):
    result = {}
    for row in keyboard.inline_keyboard:
        for button in row:
            parts = button.callback_data.split(":")
            if parts[:2] == ["user", "complaint"]:
                key = "complaint"
            elif parts[:2] == ["user", "block"]:
                key = "block"
            else:
                key = parts[2]
            result[key] = button.icon_custom_emoji_id
    return result


def test_search_keyboard_action_emoji():
    ids = _ids(search_keyboard(42))
    assert ids["like"] == EXPECTED["like"]
    assert ids["dislike"] == EXPECTED["dislike"]
    assert ids["complaint"] == EXPECTED["complaint"]
    assert ids["block"] == EXPECTED["block"]


def test_likes_keyboard_action_emoji():
    ids = _ids(likes_queue_keyboard(42))
    assert ids["like"] == EXPECTED["like"]
    assert ids["dislike"] == EXPECTED["dislike"]
    assert ids["complaint"] == EXPECTED["complaint"]
    assert ids["block"] == EXPECTED["block"]
