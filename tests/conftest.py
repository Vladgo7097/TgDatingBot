"""Isolated test configuration; validate targets before importing application code."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

TEST_CONFIG = ROOT / "tests" / "fixtures" / "config.test.json"
TEST_BOT_TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijk"
DATABASE_SAFETY_ERROR = (
    "Unsafe test DATABASE_URL: use PostgreSQL database tgdating_test on "
    "localhost, 127.0.0.1 or ::1 with no URL options. Value omitted."
)


def _guard_test_database(database_url):
    """Reject ambiguous targets without exposing credentials in parse errors."""
    try:
        if not isinstance(database_url, str) or not database_url:
            raise ValueError
        if any(char.isspace() or ord(char) < 32 for char in database_url):
            raise ValueError
        parsed = urlsplit(database_url)
        if (
            parsed.scheme not in {"postgresql", "postgresql+psycopg"}
            or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.path != "/tgdating_test"
            or parsed.query
            or parsed.fragment
            or "\\" in database_url
            # urllib and SQLAlchemy split unescaped @ in credentials differently.
            or database_url.count("@") > 1
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)
        ):
            raise ValueError
    except (TypeError, ValueError):
        raise pytest.UsageError(DATABASE_SAFETY_ERROR) from None


def _guard_database_environment(environment):
    _guard_test_database(environment.get("DATABASE_URL"))
    # libpq can override an explicit URL host with a host address/service.
    if any(environment.get(key) for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS")):
        raise pytest.UsageError(
            "Unsafe PostgreSQL environment override during tests. "
            "Unset PGHOSTADDR, PGSERVICE, PGSERVICEFILE and PGOPTIONS. Values omitted."
        )


def _prepare_test_environment(environment, base_path):
    """Use only the checked-in test fixture, never an incoming BASE_PATH config."""
    settings = json.loads(TEST_CONFIG.read_text(encoding="utf-8"))
    _guard_test_database(settings.get("database_url"))
    database_url = environment.get("DATABASE_URL", settings["database_url"])
    _guard_database_environment({**environment, "DATABASE_URL": database_url})
    settings.update(
        database_url=database_url,
        bot_token=TEST_BOT_TOKEN,
        db_path="store/db.sqlite",
        downloads_path="assets/downloads/",
        deepseek_enabled=False,
        deepseek_profile_dir=str(base_path / "deepseek-profile"),
    )
    (base_path / "store").mkdir(parents=True, exist_ok=True)
    (base_path / "assets" / "downloads").mkdir(parents=True, exist_ok=True)
    (base_path / "config.json").write_text(
        json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    environment.update(
        BASE_PATH=str(base_path) + os.sep,
        DATABASE_URL=database_url,
        BOT_TOKEN=TEST_BOT_TOKEN,
        DEEPSEEK_ENABLED="false",
    )


# Execute before test collection: test modules import config/store at module scope.
# An invalid incoming URL is rejected before even creating temporary settings.
if "DATABASE_URL" in os.environ:
    _guard_database_environment(os.environ)
_test_directory = TemporaryDirectory(prefix="tgdating-pytest-")
_prepare_test_environment(os.environ, Path(_test_directory.name))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(APP))


def pytest_configure(config):
    config.addinivalue_line("markers", "no_database: test does not import or initialize Store")


def pytest_unconfigure(config):
    _test_directory.cleanup()


@pytest.fixture(autouse=True)
def _init_db(request):
    if request.node.get_closest_marker("no_database"):
        return
    _guard_database_environment(os.environ)
    request.getfixturevalue("_test_database")


@pytest.fixture(scope="session")
def _test_database():
    _guard_database_environment(os.environ)
    from config import DATABASE_URL

    _guard_test_database(DATABASE_URL)
    from store import Store

    _guard_test_database(Store.db_url)
    _guard_test_database(str(Store.engine.url))
    Store.init_db()
