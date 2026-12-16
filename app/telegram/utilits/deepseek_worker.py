"""Очередь ИИ-проверки жалоб через авторизованный браузер DeepSeek.

Браузер запускается с постоянным профилем (один раз авторизуется вручную),
жалобы обрабатываются фоновым воркером. При выключенном DEEPSEEK_ENABLED
воркер просто спит и не трогает БД/браузер.
"""

import asyncio
import json
import os
import re
from pathlib import Path

import config
from store import Store
from telegram.utilits.alerts import notify_admins
from telegram.utilits.log_limiter import warn_limited
from telegram.admin.keyboards.complaints import ai_review_keyboard
from telegram.utilits.audit import run_sync

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
_DEEPSEEK_PROXY = os.environ.get("DEEPSEEK_PROXY") or None

_PROMPT = """Ты модератор чата знакомств. Проанализируй жалобу и верни СТРОГО JSON:
{"verdict": "violation|allowed|unclear", "reason": "краткое обоснование до 300 символов"}.

Жалоба: {complaint}
Анкета пользователя, на которого пожаловались: {profile}
"""


def build_prompt(complaint_text: str, profile_text: str) -> str:
    return (
        _PROMPT.replace("{complaint}", (complaint_text or "без текста")[:1000])
        .replace("{profile}", (profile_text or "профиль недоступен")[:1500])
    )


def parse_verdict(response: str) -> tuple[str, str]:
    """Accept one JSON object from an assistant message, never prompt keywords."""
    data = (response or "").strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", data, flags=re.DOTALL)
    if fenced:
        data = fenced.group(1)
    try:
        obj = json.loads(data)
    except (ValueError, TypeError):
        obj = None
    if isinstance(obj, dict):
        verdict, reason = obj.get("verdict"), obj.get("reason")
        if verdict in ("violation", "allowed", "unclear") and isinstance(reason, str):
            return verdict, reason[:2000]
    return "unclear", "Не удалось разобрать ответ DeepSeek"


def _profile_path() -> Path:
    path = Path(config.DEEPSEEK_PROFILE_DIR)
    if not path.is_absolute():
        path = Path(config.BASE_PATH) / path
    path.mkdir(parents=True, exist_ok=True)
    return path


async def review_with_browser(prompt: str) -> str:
    """Отправить промпт в DeepSeek и вернуть текст ответа."""
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(_profile_path()),
            headless=False,
            user_agent=_BROWSER_UA,
            locale="ru-RU",
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
            proxy={"server": _DEEPSEEK_PROXY} if _DEEPSEEK_PROXY else None,
            timeout=config.DEEPSEEK_TIMEOUT_SEC * 1000,
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(
                config.DEEPSEEK_URL,
                wait_until="domcontentloaded",
                timeout=config.DEEPSEEK_TIMEOUT_SEC * 1000,
            )
            box = page.get_by_role("textbox").first
            try:
                await box.wait_for(
                    state="visible", timeout=config.DEEPSEEK_TIMEOUT_SEC * 1000
                )
            except Exception as exc:
                raise RuntimeError(
                    f"DeepSeek поле ввода недоступно (url={page.url}): {exc}"
                ) from exc
            await box.fill(prompt)
            # Only newly generated assistant content is eligible. Never read
            # body: it contains the user prompt and its verdict instruction.
            selector = os.environ.get(
                "DEEPSEEK_ASSISTANT_SELECTOR",
                '[data-message-author-role="assistant"], .ds-markdown',
            )
            responses = page.locator(selector)
            previous = await responses.count()
            await box.press("Enter")
            deadline = asyncio.get_running_loop().time() + config.DEEPSEEK_TIMEOUT_SEC
            stable = None
            stable_since = 0.0
            while asyncio.get_running_loop().time() < deadline:
                if await responses.count() > previous:
                    answer = (await responses.last.inner_text()).strip()
                    verdict, reason = parse_verdict(answer)
                    if reason != "Не удалось разобрать ответ DeepSeek":
                        now = asyncio.get_running_loop().time()
                        if answer != stable:
                            stable, stable_since = answer, now
                        elif now - stable_since >= 2:
                            return answer
                await asyncio.sleep(0.25)
            raise TimeoutError("DeepSeek не вернул завершённый JSON ответ assistant")
        finally:
            await context.close()


async def _process_one(complaint, bot) -> None:
    if not await run_sync(Store.complaint.mark_ai_processing, complaint.id):
        return
    target = await run_sync(Store.user.get_by_user_id, complaint.target_user_id) if complaint.target_user_id else None
    prompt = build_prompt(
        f"Жалоба #{complaint.id} на пользователя {complaint.target_user_id}:\n{complaint.ai_input or 'без текста'}",
        (target.text if target else "") or "",
    )
    response = await review_with_browser(prompt)
    verdict, reason = parse_verdict(response)
    if reason == "Не удалось разобрать ответ DeepSeek":
        raise ValueError("DeepSeek assistant response is not valid verdict JSON")
    await run_sync(Store.complaint.save_ai_result, complaint.id, verdict, reason)
    text = (
        f"🤖 ИИ-проверка жалобы #{complaint.id}\n"
        f"Вердикт: {verdict}\n{reason}\n\n"
        "Решение остаётся за вами."
    )
    await notify_admins(
        bot, text, reply_markup=ai_review_keyboard(complaint.id)
    )


async def deepseek_worker(bot) -> None:
    if not config.DEEPSEEK_ENABLED:
        return
    while True:
        try:
            rows = await run_sync(Store.complaint.list_ai_pending, 5)
            for complaint in rows:
                try:
                    await _process_one(complaint, bot)
                except Exception as exc:
                    await run_sync(
                        Store.complaint.fail_ai,
                        complaint.id,
                        str(exc),
                        config.DEEPSEEK_MAX_ATTEMPTS,
                    )
                    warn_limited(
                        config.logger,
                        "deepseek:complaint",
                        f"[deepseek] Ошибка проверки жалобы {complaint.id}: {exc}",
                    )
        except Exception as exc:
            warn_limited(config.logger, "deepseek", f"[deepseek] Ошибка воркера: {exc}")
        await asyncio.sleep(config.DEEPSEEK_POLL_SEC)
