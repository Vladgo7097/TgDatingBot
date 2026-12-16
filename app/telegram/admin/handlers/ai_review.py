from aiogram import Router, F
from aiogram.types import CallbackQuery

from store import Store
from telegram.utilits.audit import log_admin_action
from telegram.utilits.custom_emoji import plain_text

router = Router()


@router.callback_query(F.data.startswith("admin:ai:ban:"))
async def cb_ai_ban(callback: CallbackQuery):
    await callback.answer()
    try:
        complaint_id = int(callback.data.split(":")[-1])
    except ValueError:
        return
    complaint = Store.complaint.get(complaint_id)
    if not complaint or not complaint.target_user_id:
        return
    user = Store.user.get_by_user_id(complaint.target_user_id)
    if not user:
        return
    Store.user.update(
        user.id,
        is_enabled=False,
        is_approved=False,
        moderation_status="rejected",
    )
    Store.match.deactivate_for_user(user.user_id)
    from telegram.utilits.es_sync import enqueue_sync

    enqueue_sync(user.user_id, "delete")
    Store.complaint.update(complaint_id, status=2)
    await log_admin_action(
        callback.from_user.id,
        "ai_ban",
        user.user_id,
        f"complaint={complaint_id},verdict={complaint.ai_verdict}",
    )
    await callback.message.answer(
        f"Анкета {plain_text(user.name)} отключена по жалобе #{complaint_id}."
    )


@router.callback_query(F.data.startswith("admin:ai:dismiss:"))
async def cb_ai_dismiss(callback: CallbackQuery):
    await callback.answer()
    try:
        complaint_id = int(callback.data.split(":")[-1])
    except ValueError:
        return
    Store.complaint.update(complaint_id, status=2)
    await log_admin_action(
        callback.from_user.id, "ai_dismiss", None, f"complaint={complaint_id}"
    )
    await callback.message.answer(f"Жалоба #{complaint_id} отклонена.")
