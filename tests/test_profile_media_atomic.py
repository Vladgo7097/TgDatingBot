import asyncio
from types import SimpleNamespace

from store import Store
from telegram.user.handlers.profile import _finalize_profile

UID = 990000000001


class State:
    async def get_data(self):
        return {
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

    async def set_state(self, state=None):
        return None

    async def clear(self):
        return None


class Bot:
    async def get_file(self, file_id):
        return SimpleNamespace(
            file_path="photo.jpg" if file_id == "first" else "bad.exe"
        )

    async def download(self, file, destination):
        with open(destination, "wb") as output:
            output.write(b"x")


def test_invalid_media_does_not_create_profile():
    answers = []

    async def answer(text=None, **kwargs):
        answers.append(text)

    update = SimpleNamespace(bot=Bot(), answer=answer)
    try:
        asyncio.run(_finalize_profile(update, State(), UID))
        assert Store.user.get_by_user_id(UID) is None
        assert any("Неподдерживаемый тип файла" in text for text in answers)
    finally:
        from telegram.user.handlers.profile import delete_user_data

        delete_user_data(UID)
