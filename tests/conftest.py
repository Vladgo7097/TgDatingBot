import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

sys.path.insert(0, str(APP))
os.environ.setdefault("BASE_PATH", str(APP) + os.sep)

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _init_db():
    from store import Store

    Store.init_db()
