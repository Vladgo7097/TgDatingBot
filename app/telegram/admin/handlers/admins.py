import asyncio
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.fsm.context import FSMContext

import json
from pathlib import Path

from config import LIST_ADMIN_USER_ID
import config
from store import Store
from telegram.admin.states.admin import AdminManageStates
from telegram.commands import set_admin_commands
from utilits.dt import utc_now
from telegram.utilits.custom_emoji import plain_text
from telegram.utilits.audit import log_admin_action
from telegram.utilits.tg_safe import safe_delete

router = Router()


def _is_super_admin(user_id: int) -> bool:
    if isinstance(LIST_ADMIN_USER_ID, list):
        if user_id in LIST_ADMIN_USER_ID:
            return True
    elif user_id == LIST_ADMIN_USER_ID:
        return True
    admins = Store.admin.list(user_id=user_id, limit=1)
    return bool(admins and admins[0].level == 0)


@router.message(Command("addadmin"))
async def cmd_add_admin(message: Message, state: FSMContext):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    await state.set_state(AdminManageStates.waiting_add_contact)
    await message.answer("Отправьте контакт пользователя для добавления администратора")


@router.message(Command("deladmin"))
async def cmd_del_admin(message: Message, state: FSMContext):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    await state.set_state(AdminManageStates.waiting_remove_contact)
    await message.answer("Отправьте контакт администратора для удаления")


@router.message(Command("setadminlevel"))
async def cmd_set_admin_level(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    parts = message.text.strip().split()
    if len(parts) != 3:
        await message.answer("Использование: /setadminlevel <user_id> <0|1>")
        return
    try:
        user_id = int(parts[1])
        level = int(parts[2])
    except ValueError:
        await message.answer("user_id и уровень должны быть числами")
        return
    if level not in (0, 1):
        await message.answer("Уровень может быть только 0 или 1")
        return
    if isinstance(LIST_ADMIN_USER_ID, list):
        is_super_admin = user_id in LIST_ADMIN_USER_ID
    else:
        is_super_admin = user_id == LIST_ADMIN_USER_ID
    if is_super_admin and level != 0:
        await message.answer("Нельзя менять уровень главного администратора")
        return

    admins = Store.admin.list(user_id=user_id, limit=1)
    if admins:
        Store.admin.update(admins[0].id, level=level)
    else:
        Store.admin.create(user_id=user_id, level=level)
    await set_admin_commands(message.bot, user_id)
    await log_admin_action(
        message.from_user.id, "set_admin_level", user_id, f"level={level}"
    )
    await message.answer("Уровень администратора обновлен")


@router.message(Command("setprice"))
async def cmd_set_price(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав.")
        return
    parts = message.text.strip().split()
    if len(parts) != 3:
        await message.answer("Использование: /setprice <3|7|30> <цена в звёздах>")
        return
    try:
        plan_id = int(parts[1])
        price_rub = int(parts[2])
    except ValueError:
        await message.answer("Цена и дни подписки должны быть числами.")
        return
    if plan_id not in (3, 7, 30):
        await message.answer("Длитель подписки может быть только 3, 7 или 30 дней.")
        return
    if price_rub <= 0:
        await message.answer("Цена подписки должна быть больше 0.")
        return

    price_stars = price_rub
    config_path = Path(config.config_path)
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if plan_id == 3:
        data["subscription_price_3_days"] = price_stars
        config.SUBSCRIPTION_PRICE_3_DAYS = price_stars
    elif plan_id == 7:
        data["subscription_price_7_days"] = price_stars
        config.SUBSCRIPTION_PRICE_7_DAYS = price_stars
    else:
        data["subscription_price_30_days"] = price_stars
        config.SUBSCRIPTION_PRICE_30_DAYS = price_stars
    config_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    await log_admin_action(
        message.from_user.id, "set_price", None, f"plan={plan_id},stars={price_stars}"
    )
    await message.answer(f"Цена подписки {plan_id} дня обновлена до {price_stars} ⭐.")


@router.message(Command("queue"))
async def cmd_queue(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    total = Store.user.count(moderation_status="pending")
    users = Store.user.list(moderation_status="pending", limit=5)
    lines = [f"В очереди модерации: {total}"]
    for user in users:
        lines.append(
            f"• {user.user_id} — {plain_text(user.name)} "
            f"({user.age} лет, {plain_text(user.city)})"
        )
    if total > len(users):
        lines.append(f"… и ещё {total - len(users)}")
    await message.answer("\n".join(lines))


@router.message(Command("refund"))
async def cmd_refund(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    parts = message.text.strip().split()
    if len(parts) != 2:
        await message.answer("Использование: /refund <user_id>")
        return
    try:
        user_id = int(parts[1])
    except ValueError:
        await message.answer("user_id должен быть числом")
        return

    payment = await asyncio.to_thread(Store.payment.latest_refundable, user_id)
    if not payment:
        await message.answer("У пользователя нет невозвращённого платежа Stars.")
        return

    try:
        ok = await message.bot.refund_star_payment(user_id, payment.charge_id)
    except Exception as e:
        if "already refunded" in str(e).lower() or "CHARGE_ALREADY_REFUNDED" in str(e):
            ok = True
        else:
            await message.answer(f"Не удалось вернуть Stars: {e}")
            return

    if ok:
        await asyncio.to_thread(Store.payment.mark_refunded, payment.id)
        await log_admin_action(
            message.from_user.id,
            "refund",
            user_id,
            f"payment={payment.id},type={payment.payment_type}",
        )
        if payment.payment_type == "sub_auto":
            try:
                for charge_id in await asyncio.to_thread(Store.payment.active_subscription_ids, user_id, payment.payload):
                    if await message.bot.edit_user_star_subscription(user_id, charge_id, True):
                        await asyncio.to_thread(Store.payment.mark_subscription_cancelled, user_id, charge_id)
            except Exception:
                pass
        was_subscription = payment.payment_type in ("sub", "sub_auto")
        await message.answer(
            "Stars возвращены, доступ пересчитан по оставшимся покупкам."
            if was_subscription
            else "Stars возвращены."
        )
    else:
        await message.answer("Telegram не подтвердил возврат.")


@router.message(Command("cancelsub"))
async def cmd_cancel_sub(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    parts = message.text.strip().split()
    if len(parts) != 2:
        await message.answer("Использование: /cancelsub <user_id>")
        return
    try:
        user_id = int(parts[1])
    except ValueError:
        await message.answer("user_id должен быть числом")
        return
    charge_ids = await asyncio.to_thread(Store.payment.active_subscription_charge_ids, user_id)
    if not charge_ids:
        await message.answer("У пользователя нет активной Stars-подписки.")
        return
    try:
        ok = True
        for charge_id in charge_ids:
            cancelled = await message.bot.edit_user_star_subscription(user_id, charge_id, True)
            if cancelled:
                await asyncio.to_thread(Store.payment.mark_subscription_cancelled, user_id, charge_id)
            ok = ok and bool(cancelled)
    except Exception as e:
        await message.answer(f"Не удалось отменить подписку: {e}")
        return
    if ok:
        await log_admin_action(message.from_user.id, "cancel_sub", user_id)
    await message.answer("Подписка отменена." if ok else "Telegram не подтвердил отмену.")


@router.message(Command("stats"))
async def cmd_stats(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    from telegram.utilits.rich_dashboard import show_dashboard
    from telegram.admin.handlers.reports import subscription
    owner = message.chat.id == message.from_user.id
    subscribed = owner and await asyncio.to_thread(subscription, message.from_user.id)
    await show_dashboard(message.bot, message.chat.id, "home", "today", owner=owner, subscribed=subscribed)


@router.message(AdminManageStates.waiting_add_contact)
async def st_add_admin_contact(message: Message, state: FSMContext):
    data = await state.get_data()
    await safe_delete(message.bot, message.chat.id, data.get("admin_prompt_id"))
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        await state.clear()
        return
    if not message.contact or not message.contact.user_id:
        await message.answer("Нужно отправить контакт пользователя")
        return

    user_id = message.contact.user_id
    if isinstance(LIST_ADMIN_USER_ID, list):
        is_super_admin = user_id in LIST_ADMIN_USER_ID
    else:
        is_super_admin = user_id == LIST_ADMIN_USER_ID
    if is_super_admin:
        await message.answer("Удалить разработчика или владельца бота невозможно")
        await state.clear()
        return
    admins = Store.admin.list(user_id=user_id, limit=1)
    if admins:
        Store.admin.update(admins[0].id, level=1)
    else:
        Store.admin.create(user_id=user_id, level=1)

    await set_admin_commands(message.bot, user_id)
    await log_admin_action(message.from_user.id, "add_admin", user_id)
    await state.clear()
    await message.answer("Администратор добавлен")


@router.message(AdminManageStates.waiting_remove_contact)
async def st_remove_admin_contact(message: Message, state: FSMContext):
    data = await state.get_data()
    await safe_delete(message.bot, message.chat.id, data.get("admin_prompt_id"))
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        await state.clear()
        return
    if not message.contact or not message.contact.user_id:
        await message.answer("Нужно отправить контакт пользователя")
        return

    user_id = message.contact.user_id
    admins = Store.admin.list(user_id=user_id, limit=1)
    if not admins:
        await message.answer("Администратор не найден")
        await state.clear()
        return

    Store.admin.delete(admins[0].id)
    await set_admin_commands(message.bot, user_id, remove=True)
    await log_admin_action(message.from_user.id, "remove_admin", user_id)
    await state.clear()
    await message.answer("Администратор удален")
