from datetime import timedelta
from types import SimpleNamespace

from telegram.utilits.rich_profile import _profile_header, build_profile_card
from utilits.dt import utc_now


def _user(**kwargs):
    defaults = dict(
        name="Анна",
        age=28,
        city="Москва",
        sex=False,
        is_anonymous=False,
        text=(
            "Сфера деятельности: маркетинг\n\n"
            "Увлечения и хобби: горы и книги\n\n"
            "Какого партнера хочется встретить: серьёзные отношения\n\n"
            "Семейное положение: не замужем"
        ),
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_sections_match_profile():
    card = build_profile_card(_user(), [])
    summaries = [
        block.summary if isinstance(block.summary, str) else "".join(
            part for part in block.summary if isinstance(part, str)
        ).strip()
        for block in card.blocks
        if hasattr(block, "summary")
    ]
    assert summaries == [
        "Сфера деятельности",
        "Увлечения и хобби",
        "Какого партнера хочется встретить",
        "Семейное положение",
    ]


def test_anonymous_hides_name():
    header = _profile_header(_user(is_anonymous=True))
    text = header if isinstance(header, str) else "".join(
        part for part in header if isinstance(part, str)
    )
    assert "Анна" not in text


def test_premium_badge():
    header = _profile_header(
        _user(expire_subscription_date=utc_now() + timedelta(days=1))
    )
    assert any(type(part).__name__ == "RichTextCustomEmoji" for part in header)
