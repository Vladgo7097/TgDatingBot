import asyncio

from aiogram import Router, F
from aiogram.types import CallbackQuery

from store import Store
from store.analytics import observe
from telegram.user.keyboards.likes import likes_queue_keyboard
from telegram.user.handlers.search import (
    _send_match_messages,
    _has_active_subscription,
    _utc_day_start,
    FREE_VIEW_LIMIT_TOTAL,
)
from telegram.user.keyboards.search import limit_keyboard
from config import logger
from telegram.utilits.send_profile import format_text
from telegram.utilits.anon_media import get_anonymous_media_path
from telegram.utilits.send import _send_with_files
from telegram.utilits.rich_profile import send_rich_profile
from telegram.utilits.matching import register_swipe
from telegram.utilits.metrics import track
from telegram.utilits.rich_match import reveal_keyboard
from telegram.utilits.contact_delivery import deliver_match_contacts, pending_reveal_matches

router = Router()


def _is_valid_incoming_like(viewer, swipe) -> bool:
    return swipe.user_id != viewer.user_id


async def _send_next_like(callback: CallbackQuery) -> None:
    viewer_id = callback.from_user.id
    viewer = Store.user.get_by_user_id(viewer_id)
    if not viewer:
        await callback.message.answer("Профиль не найден.")
        return
    if viewer.moderation_status == "rejected":
        await callback.message.answer("Ваша анкета заблокирована.")
        return

    # Фильтрация по одобрению, мэтчам и блокировкам делается одним SQL-запросом
    incoming_swipes = Store.swipe.incoming_like_candidates(viewer_id, limit=30)
    for swipe in incoming_swipes:
        if not _is_valid_incoming_like(viewer, swipe):
            continue

        liker = Store.user.get_by_user_id(swipe.user_id)
        if not liker:
            continue

        existing = Store.swipe.get_by_user_target_version(
            user_id=viewer_id,
            target_user_id=liker.user_id,
            target_version=liker.profile_version,
        )
        if existing:
            continue

        is_stale = (
            swipe.target_consent_version is not None
            and swipe.target_consent_version != viewer.consent_version
        )
        notice = (
            "⚠️ Анкета обновилась с момента лайка — подтвердите знакомство заново."
            if is_stale
            else None
        )

        limit = None if _has_active_subscription(viewer) else FREE_VIEW_LIMIT_TOTAL
        since = None if limit is None else _utc_day_start()
        impression_id = Store.view.reserve(viewer_id, liker.user_id, limit, since, liker.consent_version)
        if impression_id is None:
            await callback.message.answer(
                "Хочешь увидеть все анкеты и узнать, кто ставит тебе лайки?\nТогда приглашаем в нашу Премиум версию",
                reply_markup=limit_keyboard(),
            )
            track("search_paywall")
            await observe("paywall", viewer_id, key=getattr(callback, "id", None), source="likes")
            return

        medias = Store.media.list(user_id=liker.user_id)
        file_paths = [media.path for media in medias] if medias else []
        if liker.is_anonymous and viewer_id != liker.user_id:
            file_paths = [get_anonymous_media_path(liker.sex)]

        try:
            await callback.message.delete()
        except Exception:
            pass

        keyboard = likes_queue_keyboard(liker.user_id, impression_id)
        try:
            try:
                await send_rich_profile(
                    callback.bot,
                    viewer_id,
                    liker,
                    file_paths,
                    keyboard,
                    notice=notice,
                )
            except Exception as e:
                logger.warning(f"[likes] Не удалось отправить Rich Message: {e}")
                await _send_with_files(
                    bot=callback.bot,
                    user_id=viewer_id,
                    text=(notice + "\n\n" if notice else "") + format_text(liker),
                    reply_markup=keyboard,
                    file_paths=file_paths,
                )
            track("search_shown")
            await observe("view", viewer_id, peer_id=liker.user_id, key=impression_id, source="likes")
        except Exception as e:
            logger.warning(f"[likes] Не удалось показать анкету: {e}")
            Store.view.release(impression_id)
        return

    await callback.message.answer("Пока нет новых лайков.")


@router.callback_query(F.data == "user:main_menu:matches")
async def cb_matches(callback: CallbackQuery):
    await callback.answer()
    # A match has left the likes queue, so its consent button needs a durable
    # entry point even when both original Telegram notifications failed.
    for match_id in await asyncio.to_thread(pending_reveal_matches, callback.from_user.id):
        await callback.bot.send_message(
            chat_id=callback.from_user.id,
            text="У вас есть мэтч. Подтвердите раскрытие или проверьте доставку контакта.",
            reply_markup=reveal_keyboard(match_id), protect_content=True,
        )
    await _send_next_like(callback)


@router.callback_query(F.data.startswith("user:likes:like:"))
async def cb_like_from_likes(callback: CallbackQuery):
    await callback.answer()
    viewer_id = callback.from_user.id
    viewer = Store.user.get_by_user_id(viewer_id)
    if not viewer:
        return

    parts = callback.data.split(":")
    try:
        target_user_id = int(parts[3])
    except (ValueError, IndexError):
        return
    impression_id = parts[4] if len(parts) > 4 else None
    if not impression_id:
        return

    target = Store.user.get_by_user_id(target_user_id)
    if not target:
        return

    created, is_match, match_id = await asyncio.to_thread(
        register_swipe,
        viewer_id,
        target_user_id,
        target.profile_version,
        action=1,
        impression_id=impression_id,
        target_consent_version=target.consent_version,
        allow_stale_reverse=True,
    )
    if not created:
        return
    if is_match:
        await _send_match_messages(callback.bot, viewer_id, target_user_id, match_id)

    await _send_next_like(callback)


@router.callback_query(F.data.startswith("user:likes:dislike:"))
async def cb_dislike_from_likes(callback: CallbackQuery):
    await callback.answer()
    viewer_id = callback.from_user.id
    viewer = Store.user.get_by_user_id(viewer_id)
    if not viewer:
        return

    parts = callback.data.split(":")
    try:
        target_user_id = int(parts[3])
    except (ValueError, IndexError):
        return
    impression_id = parts[4] if len(parts) > 4 else None
    if not impression_id:
        return

    target = Store.user.get_by_user_id(target_user_id)
    if not target:
        return

    created, _, _ = await asyncio.to_thread(
        register_swipe,
        viewer_id,
        target_user_id,
        target.profile_version,
        action=0,
        impression_id=impression_id,
        target_consent_version=target.consent_version,
    )
    if not created:
        return

    await _send_next_like(callback)


@router.callback_query(F.data.startswith("user:block:"))
async def cb_block_user(callback: CallbackQuery):
    await callback.answer()
    try:
        target_id = int(callback.data.split(":")[-1])
    except ValueError:
        return
    if target_id == callback.from_user.id:
        await callback.message.answer("Нельзя заблокировать себя.")
        return
    created = Store.block.block(callback.from_user.id, target_id)
    # Блокировка должна сразу закрывать мэтч — иначе контакт остаётся доступным
    Store.match.deactivate_pair(callback.from_user.id, target_id)
    await callback.message.answer(
        "Пользователь заблокирован." if created else "Пользователь уже заблокирован."
    )


@router.callback_query(F.data.startswith("user:match:reveal:"))
async def cb_match_reveal(callback: CallbackQuery):
    await callback.answer()
    try:
        match_id = int(callback.data.split(":")[-1])
    except ValueError:
        return

    result = Store.match.confirm_reveal(match_id, callback.from_user.id)
    if result is None:
        return
    both_confirmed, other_id = result

    if not both_confirmed:
        await callback.message.answer(
            "Вы подтвердили раскрытие контакта. Ждём согласия второй стороны."
        )
        try:
            await callback.bot.send_message(
                other_id,
                "Собеседник подтвердил раскрытие контакта. "
                "Подтвердите и вы, чтобы получить контакт.",
                reply_markup=reveal_keyboard(match_id),
                protect_content=True,
            )
        except Exception:
            pass
        return

    delivered = await deliver_match_contacts(callback.bot, match_id)
    if delivered:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    else:
        await callback.message.answer(
            "Доставка контактов продолжается. Можно проверить повторно этой кнопкой.",
            reply_markup=reveal_keyboard(match_id), protect_content=True,
        )
