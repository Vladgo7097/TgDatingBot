import asyncio
from types import SimpleNamespace

import pytest

from store import Store
from telegram.user.handlers.profile import _finalize_profile

UID = 990000000001


class State:
    def __init__(self):
        self.state = "ProfileStates:waiting_photo"
        self.data = {
            "name": "Тест",
            "age": "30",
            "city": "Киев",
            "sex": True,
            "about": "работа",
            "activity": "спорт",
            "partner": "добрый",
            "family": "Брака не было",
            "medias": ["first", "bad"],
        }

    async def get_data(self):
        return dict(self.data)

    async def get_state(self):
        return self.state

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def set_state(self, state=None):
        self.state = state.state if state else None

    async def clear(self):
        self.state = None
        self.data = {}


class Bot:
    async def get_file(self, file_id):
        return SimpleNamespace(
            file_path="photo.jpg" if file_id == "first" else "bad.exe"
        )

    async def download(self, file, destination):
        with open(destination, "wb") as output:
            output.write(b"x")


def test_invalid_media_does_not_create_profile(monkeypatch, tmp_path):
    import telegram.user.handlers.profile as profile

    monkeypatch.setattr(profile, "DOWNLOADS_PATH", str(tmp_path))
    answers = []

    async def answer(text=None, **kwargs):
        answers.append(text)

    update = SimpleNamespace(bot=Bot(), answer=answer)
    try:
        asyncio.run(_finalize_profile(update, State(), UID))
        assert Store.user.get_by_user_id(UID) is None
        assert any("Неподдерживаемый тип файла" in text for text in answers)
        assert list(tmp_path.iterdir()) == []
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(UID)


@pytest.mark.parametrize("editing", [False, True])
def test_second_download_error_removes_every_prepared_file(monkeypatch, tmp_path, editing):
    import telegram.user.handlers.profile as profile

    monkeypatch.setattr(profile, "DOWNLOADS_PATH", str(tmp_path))
    if editing:
        monkeypatch.setattr(profile, "CallbackQuery", SimpleNamespace)

    class FailingBot(Bot):
        async def get_file(self, file_id):
            return SimpleNamespace(file_path=f"{file_id}.jpg")

        async def download(self, file, destination):
            await super().download(file, destination)
            if file.file_path == "bad.jpg":
                raise OSError("second download failed")

    async def answer(*args, **kwargs):
        return None

    def unexpected_save(*args, **kwargs):
        pytest.fail("A failed batch must not write SQL")

    monkeypatch.setattr(profile, "save_profile", unexpected_save)
    state = State()
    message = SimpleNamespace(bot=FailingBot(), answer=answer, edit_reply_markup=answer)
    if editing:
        state.data.update(edit_mode=True, edit_field="photo", step_token="current",
                          step_state=state.state)
        callback = SimpleNamespace(
            bot=message.bot, message=message, from_user=SimpleNamespace(id=UID),
            data="user:createprofile:media:done:current", answer=answer,
        )
        asyncio.run(profile.st_profile_states(callback, state))
    else:
        asyncio.run(profile._finalize_profile(message, state, UID))
    assert list(tmp_path.iterdir()) == []
    assert state.state == "ProfileStates:waiting_photo"
