from pathlib import Path
import os
import shutil

import sys

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
os.environ.setdefault("BASE_PATH", str(APP_DIR) + os.sep)


LIBPQ_OVERRIDE_ENV = ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS")
TEST_TARGET_ERROR = (
    "Seed requires tgdating_test on a loopback host or the Docker Compose alias postgres, "
    "a tgdating_test_* index, and no URL query or libpq overrides"
)


def require_test_targets(database_url: str | None, elastic_index: str | None) -> None:
    """Allow loopback or this project's explicit Docker Compose service alias."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    if any(name in os.environ for name in LIBPQ_OVERRIDE_ENV):
        raise RuntimeError(TEST_TARGET_ERROR)
    try:
        url = make_url(database_url)
    except (ArgumentError, TypeError, ValueError):
        raise RuntimeError(TEST_TARGET_ERROR) from None
    if (
        url.get_backend_name() != "postgresql"
        or url.host not in {"localhost", "127.0.0.1", "::1", "postgres"}
        or url.database != "tgdating_test"
        or url.query
        or (isinstance(database_url, str) and "?" in database_url)
        or not isinstance(elastic_index, str)
        or not elastic_index.startswith("tgdating_test_")
    ):
        raise RuntimeError(TEST_TARGET_ERROR)


def seed() -> None:
    from config import DATABASE_URL, DOWNLOADS_PATH, ELASTIC_INDEX

    # Validate both destinations before importing Store or performing any I/O.
    require_test_targets(DATABASE_URL, ELASTIC_INDEX)
    from store import Store
    from store.elastic.indexer import index_profile
    from utilits.dt import utc_now

    base_image = Path(DOWNLOADS_PATH) / "test_image.png"
    if not base_image.is_file():
        raise RuntimeError("test_image.png not found")
    Store.init_db()

    profiles = [
        (100000001, "Анна", 18, "Ростов-на-Дону"),
        (100000002, "Мария", 19, "Ростов-на-Дону"),
        (100000003, "Екатерина", 18, "Ростов-на-Дону"),
        (100000004, "Ольга", 20, "Ростов-на-Дону"),
        (100000005, "София", 22, "Ростов-на-Дону"),
        (100000006, "Дарья", 19, "Таганрог"),
        (100000007, "Полина", 24, "Москва"),
        (100000008, "Алиса", 27, "Сочи"),
        (100000009, "Виктория", 21, "Казань"),
        (100000010, "Наталья", 23, "Минск"),
    ]

    for user_id, name, age, city in profiles:
        if age < 18:
            raise ValueError("Published seed profiles must be adults")
        existing = Store.user.get_by_user_id(user_id)
        if existing:
            Store.user.update(
                existing.id,
                name=name,
                age=age,
                city=city,
                sex=False,
                text="Тестовая анкета",
                is_approved=True,
                moderation_status="approved",
                is_enabled=True,
                is_anonymous=True,
                profile_version=(existing.profile_version or 1) + 1,
            )
            user = Store.user.get_by_user_id(user_id)
        else:
            Store.user.create(
                user_id=user_id,
                name=name,
                age=age,
                city=city,
                sex=False,
                text="Тестовая анкета",
                is_approved=True,
                moderation_status="approved",
                is_enabled=True,
                is_anonymous=True,
                profile_version=1,
                expire_subscription_date=utc_now(),
            )
            user = Store.user.get_by_user_id(user_id)

        media_name = f"{user_id}_test_image.png"
        media_path = base_image.parent / media_name
        if not media_path.exists():
            shutil.copyfile(base_image, media_path)

        existing_media = Store.media.list(user_id=user_id, limit=1)
        if not existing_media:
            Store.media.create(user_id=user_id, path=str(media_path))

        if user:
            index_profile(user)


if __name__ == "__main__":
    seed()
