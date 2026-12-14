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
    log_admin_action(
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
    log_admin_action(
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

    user = Store.user.get_by_user_id(user_id)
    payment = Store.payment.latest_refundable(user_id)
    if not user or not payment:
        await message.answer("У пользователя нет невозвращённого платежа Stars.")
        return

    try:
        ok = await message.bot.refund_star_payment(user_id, payment.charge_id)
    except Exception as e:
        await message.answer(f"Не удалось вернуть Stars: {e}")
        return

    if ok:
        Store.payment.mark_refunded(payment.id)
        if payment.payment_type == "anon":
            # Возвращённая анонимная публикация больше не даёт права
            Store.anon_access.revoke(user_id)
        log_admin_action(
            message.from_user.id,
            "refund",
            user_id,
            f"payment={payment.id},type={payment.payment_type}",
        )
        if payment.payment_type == "sub_auto":
            try:
                await message.bot.edit_user_star_subscription(
                    user_id, payment.charge_id, True
                )
            except Exception:
                pass
        was_subscription = payment.payment_type in ("sub", "sub_auto")
        update_fields = {}
        if payment.payment_type == "anon":
            # Право отозвано — анкета не должна оставаться анонимной бесплатно
            update_fields["is_anonymous"] = False
        if was_subscription:
            update_fields.update(
                expire_subscription_date=utc_now(),
                subscription_plan=None,
            )
        if user.last_star_charge_id == payment.charge_id:
            update_fields.update(
                last_star_charge_id=None,
                last_star_payment_type=None,
            )
        if update_fields:
            Store.user.update(user.id, **update_fields)
        await message.answer(
            "Stars возвращены, подписка деактивирована."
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
    user = Store.user.get_by_user_id(user_id)
    if (
        not user
        or not user.last_star_charge_id
        or user.last_star_payment_type not in ("sub", "sub_auto")
    ):
        await message.answer("У пользователя нет активной Stars-подписки.")
        return
    try:
        ok = await message.bot.edit_user_star_subscription(
            user_id, user.last_star_charge_id, True
        )
    except Exception as e:
        await message.answer(f"Не удалось отменить подписку: {e}")
        return
    if ok:
        Store.user.update(
            user.id,
            expire_subscription_date=utc_now(),
            subscription_plan=None,
            last_star_payment_type=None,
        )
        log_admin_action(message.from_user.id, "cancel_sub", user_id)
    await message.answer("Подписка отменена." if ok else "Telegram не подтвердил отмену.")


def build_stats_text() -> str:
    metrics = Store.metrics.get_all()
    lines = [
        "📊 Наши цели:",
        f"всего пользователей: {Store.user.count()}",
        f"запусков /start: {int(metrics.get('bot_starts', 0))}",
        f"ошибок доступа Telegram (403): {int(metrics.get('bot_blocked', 0))}",
        "Примечание: 403 — это ответы Forbidden на отправку, а не число уникальных людей, заблокировавших бота.",
        "",
        "Метрики бота:",
    ]
    if not metrics:
        lines.append("счётчиков пока нет")
    for name, value in sorted(metrics.items()):
        lines.append(f"{name}: {value}")
    pending = Store.outbox.count(status="pending")
    moderation_pending = Store.user.count(moderation_status="pending")
    lines.append(f"outbox pending: {pending}")
    lines.append(f"на модерации: {moderation_pending}")
    return "\n".join(lines)


@router.message(Command("stats"))
async def cmd_stats(message: Message):
    if not _is_super_admin(message.from_user.id):
        await message.answer("Недостаточно прав")
        return
    await message.answer(build_stats_text())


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
    log_admin_action(message.from_user.id, "add_admin", user_id)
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
    log_admin_action(message.from_user.id, "remove_admin", user_id)
    await state.clear()
    await message.answer("Администратор удален")
