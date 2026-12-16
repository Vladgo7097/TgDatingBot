"""Однократная авторизация DeepSeek в постоянном профиле браузера.

Запуск на сервере:
    python app/scripts/deepseek_login.py

Откроется окно Chromium (нужен графический доступ или Xvfb). Войдите в
DeepSeek вручную и закройте окно — профиль сохранится и воркер будет
использовать его при DEEPSEEK_ENABLED=true.
"""

import asyncio
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
os.environ.setdefault("BASE_PATH", str(APP_DIR) + os.sep)

import config


async def main() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("Playwright не установлен: pip install -r app/requirements.txt")
        return

    profile = Path(config.DEEPSEEK_PROFILE_DIR)
    if not profile.is_absolute():
        profile = Path(config.BASE_PATH) / profile
    profile.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=False,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
            ),
            locale="ru-RU",
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
            proxy={"server": os.environ.get("DEEPSEEK_PROXY")}
            if os.environ.get("DEEPSEEK_PROXY")
            else None,
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(config.DEEPSEEK_URL)
        print("Авторизуйтесь в DeepSeek и Закройте окно браузера.")
        await page.wait_for_event("close", timeout=0)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
