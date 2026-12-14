from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Router, F, Bot
from utilits.dt import utc_now
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from store import Store
from store.analytics import observe
from store.elastic import find_next_profile
from telegram.user.keyboards.search import limit_keyboard, search_keyboard
from telegram.utilits.send_profile import format_text
from telegram.utilits.anon_media import get_anonymous_media_path
from telegram.utilits.send import _send_with_files
import config
from config import FREE_VIEW_LIMIT, MATCH_MESSAGE_EFFECT_ID, logger
from telegram.utilits.matching import register_swipe
from telegram.utilits.metrics import track
from telegram.utilits.rich_match import send_rich_match
from telegram.utilits.rich_profile import send_rich_profile

router = Router()

FREE_VIEW_LIMIT_TOTAL = FREE_VIEW_LIMIT


def _has_active_subscription(user) -> bool:
    expires = user.expire_subscription_date
    return bool(expires and expires > utc_now())


def _utc_day_start() -> datetime:
    # Лимит сбрасывается в 00:00 по Москве, а не по UTC
    now_msk = datetime.now(ZoneInfo("Europe/Moscow"))
    start_msk = now_msk.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_msk.astimezone(timezone.utc).replace(tzinfo=None)



async def _build_contact_link(bot: Bot, user_id: int) -> str:
    try:
        chat = await bot.get_chat(user_id)
    except Exception:
        return f"tg://user?id={user_id}"

    if chat.username:
        return f"https://t.me/{chat.username}"
    return f"tg://user?id={user_id}"


async def _send_match_messages(
    bot: Bot,
    user_id: int,
    target_user_id: int,
    match_id: int | None = None,
) -> None:
    user = Store.user.get_by_user_id(user_id)
    target = Store.user.get_by_user_id(target_user_id)
    awaiting_reveal = bool(
        match_id and ((user and user.is_anonymous) or (target and target.is_anonymous))
    )

    if awaiting_reveal:
        for recipient_id in (user_id, target_user_id):
            try:
                await send_rich_match(
                    bot, recipient_id, match_id=match_id, awaiting_reveal=True
                )
            except Exception as e:
                logger.warning(f"[match] Не удалось отправить карточку {recipient_id}: {e}")
                try:
                    await bot.send_message(
                        recipient_id,
                        "У вас мэтч! Подтвердите раскрытие контакта, чтобы начать общение.",
                        message_effect_id=MATCH_MESSAGE_EFFECT_ID,
                    )
                except Exception:
                    pass
        return

    user_link = await _build_contact_link(bot, user_id)
    target_link = await _build_contact_link(bot, target_user_id)
    sent = 0
    for recipient_id, link in ((user_id, target_link), (target_user_id, user_link)):
        try:
            await send_rich_match(bot, recipient_id, link)
        except Exception as e:
            logger.warning(f"[match] Не удалось отправить rich-карточку {recipient_id}: {e}")
            try:
                await bot.send_message(
                    recipient_id,
                    f"У вас мэтч! Можно знакомиться: {link}",
                    message_effect_id=MATCH_MESSAGE_EFFECT_ID,
                )
            except Exception:
                continue
        sent += 1
    await observe("contacts" if sent == 2 else "contact_error", user_id, peer_id=target_user_id)


async def _empty_feed(callback: CallbackQuery, viewer) -> None:
    """Понятный cold-start: пригласить друзей и/или создать свою анкету."""
    buttons: list[list[InlineKeyboardButton]] = []
    try:
        me = await callback.bot.get_me()
        if me.username:
            share_url = (
                f"https://t.me/share/url?url=https://t.me/{me.username}"
                "&text=%D0%9F%D1%80%D0%B8%D1%81%D0%BE%D0%B5%D0%B4%D0%B8%D0%BD%D1%8F%D0%B9%D1%81%D1%8F%20"
                "%D0%BD%D0%B0%205%20%D0%BC%D0%B5%D1%82%D1%80%D0%BE%D0%B2%20%D0%97%D0%BD%D0%B0%D0%BA%D0%BE%D0%BC%D1%81%D1%82%D0%B2%D0%B0"
            )
            buttons.append([InlineKeyboardButton(
                text="Пригласить друзей", url=share_url,
                icon_custom_emoji_id=config.FLOW_EMOJI.get("invite") or None,
            )])
    except Exception:
        pass

    if viewer is None:
        buttons.append([
            InlineKeyboardButton(
                text="Создать анкету",
                callback_data="user:main_menu:createprofile",
                icon_custom_emoji_id=config.FLOW_EMOJI.get("create_profile") or None,
            )
        ])
        text = (
            "Пока нет анкет рядом. Создайте свою анкету — и другие смогут "
            "найти вас, а вы — пригласить друзей."
        )
    else:
        text = (
            "Пока нет подходящих анкет рядом. Пригласите друзей — "
            "как только они создадут анкеты, они появятся здесь."
        )

    await callback.message.answer(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None,
    )


async def _send_next_profile(callback: CallbackQuery):
    viewer_id = callback.from_user.id
    viewer = Store.user.get_by_user_id(viewer_id)
    if not viewer:
        await callback.message.answer("Профиль не найден.")
        return

    # Сначала проверяем, есть ли вообще анкета: лимит не должен срабатывать на пустом поиске
    candidate = find_next_profile(viewer_id)
    if not candidate:
        await observe("empty", viewer_id, key=getattr(callback, "id", None))
        await _empty_feed(callback, viewer)
        return

    limit = None if _has_active_subscription(viewer) else FREE_VIEW_LIMIT_TOTAL
    since = None if limit is None else _utc_day_start()
    impression_id = Store.view.reserve(viewer_id, candidate.user_id, limit, since)
    if impression_id is None:
        await callback.message.answer(
            "Хочешь увидеть все анкеты и узнать, кто ставит тебе лайки?\nТогда приглашаем в нашу Премиум версию",
            reply_markup=limit_keyboard(),
        )
        track("search_paywall")
        await observe("paywall", viewer_id, key=getattr(callback, "id", None), source="search")
        return

    medias = Store.media.list(user_id=candidate.user_id)
    file_paths = [media.path for media in medias] if medias else []
    if candidate.is_anonymous and viewer_id != candidate.user_id:
        file_paths = [get_anonymous_media_path(candidate.sex)]
    try:
        await callback.message.delete()
    except Exception:
        pass
    keyboard = search_keyboard(candidate.user_id, impression_id)
    try:
        try:
            await send_rich_profile(
                callback.bot,
                viewer_id,
                candidate,
                file_paths,
                keyboard,
            )
        except Exception as e:
            logger.warning(f"[search] Не удалось отправить Rich Message: {e}")
            await _send_with_files(
                bot=callback.bot,
                user_id=viewer_id,
                text=format_text(candidate),
                reply_markup=keyboard,
                file_paths=file_paths,
            )
        track("search_shown")
        await observe("view", viewer_id, peer_id=candidate.user_id, key=impression_id, source="search")
    except Exception as e:
        # Если показать анкету не удалось — квота возвращается
        logger.warning(f"[search] Не удалось показать анкету: {e}")
        Store.view.release(impression_id)


@router.callback_query(F.data == "user:main_menu:search")
async def cb_search(callback: CallbackQuery):
    await callback.answer()
    user = Store.user.get_by_user_id(callback.from_user.id)
    if not user:
        await callback.message.answer("Сначала создайте анкету.")
        return
    await observe("search", callback.from_user.id, key=getattr(callback, "id", None))
    await _send_next_profile(callback)


@router.callback_query(F.data.startswith("user:search:like:"))
async def cb_like(callback: CallbackQuery):
    await callback.answer()
    viewer_id = callback.from_user.id
    viewer = Store.user.get_by_user_id(viewer_id)
    if not viewer:
        await _send_next_profile(callback)
        return

    parts = callback.data.split(":")
    try:
        target_user_id = int(parts[3])
    except (ValueError, IndexError):
        await _send_next_profile(callback)
        return
    impression_id = parts[4] if len(parts) > 4 else None
    target = Store.user.get_by_user_id(target_user_id)
    if not target:
        await _send_next_profile(callback)
        return

    _, is_match, match_id = register_swipe(
        viewer_id,
        target_user_id,
        target.profile_version,
        action=1,
        impression_id=impression_id,
        target_consent_version=target.consent_version,
    )
    if is_match:
        await _send_match_messages(callback.bot, viewer_id, target_user_id, match_id)
    await _send_next_profile(callback)


@router.callback_query(F.data.startswith("user:search:dislike:"))
async def cb_dislike(callback: CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    try:
        target_user_id = int(parts[3])
    except (ValueError, IndexError):
        await _send_next_profile(callback)
        return
    impression_id = parts[4] if len(parts) > 4 else None
    target = Store.user.get_by_user_id(target_user_id)
    if not target:
        await _send_next_profile(callback)
        return

    register_swipe(
        callback.from_user.id,
        target_user_id,
        target.profile_version,
        action=0,
        impression_id=impression_id,
        target_consent_version=target.consent_version,
    )

    await _send_next_profile(callback)
