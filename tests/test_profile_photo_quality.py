import asyncio
from types import SimpleNamespace

from telegram.user.handlers.profile import st_profile_states

UID = 960000000001


class State:
    def __init__(self):
        self.state = "ProfileStates:waiting_photo"
        self.data = {"medias": []}

    async def get_state(self):
        return self.state

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)


def _message(photo=None, video=None):
    async def answer(text=None, **kwargs):
        return None

    update = SimpleNamespace(
        from_user=SimpleNamespace(id=UID),
        text=None,
        photo=photo,
        video=video,
        answer=answer,
        bot=SimpleNamespace(),
    )
    return update


def test_photo_profile_keeps_largest_size():
    state = State()
    update = _message(photo=[
        SimpleNamespace(file_id="thumb_90"),
        SimpleNamespace(file_id="medium_720"),
        SimpleNamespace(file_id="large_1280"),
    ])

    asyncio.run(st_profile_states(update, state))

    assert state.data["medias"] == ["large_1280"]


def test_video_profile_uses_video_file():
    state = State()
    update = _message(video=SimpleNamespace(file_id="video_file"))

    asyncio.run(st_profile_states(update, state))

    assert state.data["medias"] == ["video_file"]
