import math
import asyncio

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

import config
from config import logger
from utilits.dt import utc_now
from store import Store
from telegram.user.keyboards.subscription import subscription_keyboard
from telegram.user.states.profile import ProfileStates
from telegram.utilits.rich_subscription import send_subscription_card
from telegram.utilits.send_profile import send_profile

router = Router()

SUBSCRIPTION_PLANS = {
    3: {
        "title": "3 дня",
        "description": "пробный период на 3 дня чтобы попробовать возможности",
        "days": 3,
    },
    7: {
        "title": "7 дней",
        "description": "продление подписки на 7 дней",
        "days": 7,
    },
    30: {
        "title": "30 дней",
        "description": "продление подписки на 30 дней",
        "days": 30,
    },
}


def _stars_keyboard() -> object:
    return subscription_keyboard(
        config.SUBSCRIPTION_PRICE_3_DAYS,
        config.SUBSCRIPTION_PRICE_7_DAYS,
        config.SUBSCRIPTION_PRICE_30_DAYS,
    )


def _build_subscription_text(user) -> str:
    now = utc_now()
    expires = user.expire_subscription_date
    lines = ["✨ <b>5 метров Знакомства — Premium</b>", ""]

    if expires and expires > now:
        days_left = max(0, math.ceil((expires - now).total_seconds() / 86400))
        lines.extend([
            f"Активен ещё <b>{days_left} дн.</b> · до {expires:%d.%m.%Y}",
            "",
            "Продлить или сменить тариф:",
        ])
    else:
        lines.extend([
            "∞ Анкеты и лайки без лимита",
            "👀 Кто смотрел вашу анкету",
            "⭐ Бейдж подписчика в анкете",
            "",
            "<b>Тарифы · Telegram Stars</b>",
        ])

    lines.extend([
        f"3 дня — {config.SUBSCRIPTION_PRICE_3_DAYS}⭐",
        f"7 дней — {config.SUBSCRIPTION_PRICE_7_DAYS}⭐",
        f"30 дней — {config.SUBSCRIPTION_PRICE_30_DAYS}⭐",
        f"30 дней с автопродлением — {config.SUBSCRIPTION_PRICE_30_DAYS}⭐",
    ])
    return "\n".join(lines)


def _record_stars_payment(
    message: Message, payment_type: str, plan_id: int | None, expected_amount: int
) -> bool:
    """Проверить сумму/валюту и атомарно записать платёж. False — дубликат."""
    payment = message.successful_payment
    order = Store.payment.get_order(payment.invoice_payload)
    if (order is None and payment_type == "sub_auto"
            and getattr(payment, "is_recurring", False)
            and Store.payment.active_subscription_charge_ids(message.from_user.id)
            and payment.currency == "XTR" and payment.total_amount > 0):
        # A legacy contract may predate order snapshots. Telegram's recurring
        # receipt carries its actual contracted price, independent of today's tariff.
        Store.payment.create_order(message.from_user.id, payment_type, plan_id,
                                   payment.total_amount, payload=payment.invoice_payload)
        order = Store.payment.get_order(payment.invoice_payload)
    if order:
        expected_amount = order.amount
    if payment.currency != "XTR" or payment.total_amount != expected_amount:
        raise ValueError("invalid payment")
    return Store.payment.register_stars(
        user_id=message.from_user.id,
        charge_id=payment.telegram_payment_charge_id,
        payment_type=payment_type,
        payload=payment.invoice_payload,
        amount=payment.total_amount,
        currency=payment.currency,
        plan_id=plan_id,
        is_first_recurring=bool(getattr(payment, "is_first_recurring", False)),
    )


@router.callback_query(F.data == "user:main_menu:paysub")
async def cb_subscription(callback: CallbackQuery):
    await callback.answer()
    user = Store.user.get_by_user_id(callback.from_user.id)
    if not user:
        await callback.message.answer("Сначала создайте анкету")
        return

    try:
        await send_subscription_card(
            callback.bot,
            callback.from_user.id,
            user,
            _stars_keyboard(),
        )
    except Exception as exc:
        logger.warning(f"[subscription] Rich Message недоступен: {exc}")
        await callback.message.answer(
            _build_subscription_text(user),
            parse_mode="HTML",
            reply_markup=_stars_keyboard(),
        )


@router.callback_query(F.data.startswith("user:subscription:buy:"))
async def cb_buy_subscription(callback: CallbackQuery):
    await callback.answer()
    user_id = callback.from_user.id
    user = Store.user.get_by_user_id(user_id)
    if not user:
        await callback.message.answer("Сначала создайте анкету")
        return

    try:
        plan_id = int(callback.data.split(":")[-1])
    except ValueError:
        await callback.message.answer("Что-то пошло не так, обратитесь к администратору")
        return

    plan = SUBSCRIPTION_PLANS.get(plan_id)
    if not plan:
        await callback.message.answer("Такого тарифа больше нет")
        return

    prices = {
        3: config.SUBSCRIPTION_PRICE_3_DAYS,
        7: config.SUBSCRIPTION_PRICE_7_DAYS,
        30: config.SUBSCRIPTION_PRICE_30_DAYS,
    }
    try:
        payload = await asyncio.to_thread(Store.payment.create_order, user_id, "sub", plan_id, int(prices[plan_id]))
        await callback.bot.send_invoice(
            chat_id=user_id,
            title=f"Подписка «5 метров Знакомства» — {plan['title']}",
            description=plan["description"],
            payload=payload,
            currency="XTR",
            prices=[
                LabeledPrice(
                    label=f"Подписка {plan['title']}",
                    amount=int(prices[plan_id]),
                )
            ],
        )
    except Exception as e:
        logger.warning(f"[subscription] Не удалось выставить счёт в Stars: {e}")
        await callback.message.answer("Не удалось создать счёт. Попробуйте позже.")
        return

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data == "user:subscription:auto")
async def cb_buy_auto_subscription(callback: CallbackQuery):
    await callback.answer()
    user_id = callback.from_user.id
    if not Store.user.get_by_user_id(user_id):
        await callback.message.answer("Сначала создайте анкету")
        return

    try:
        payload = await asyncio.to_thread(Store.payment.create_order, user_id, "sub_auto", 30, int(config.SUBSCRIPTION_PRICE_30_DAYS))
        link = await callback.bot.create_invoice_link(
            title="Подписка «5 метров Знакомства» — 30 дней",
            description="Автопродление каждые 30 дней",
            payload=payload,
            currency="XTR",
            prices=[
                LabeledPrice(
                    label="Подписка 30 дней с автопродлением",
                    amount=int(config.SUBSCRIPTION_PRICE_30_DAYS),
                )
            ],
            subscription_period=2592000,
        )
    except Exception as e:
        logger.warning(f"[subscription] Не удалось создать автоподписку: {e}")
        await callback.message.answer("Не удалось создать ссылку на оплату. Попробуйте позже.")
        return

    await callback.message.answer(
        "Подписка с автопродлением каждые 30 дней. "
        "Отключить можно командой /cancelsubscription.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"Оплатить {config.SUBSCRIPTION_PRICE_30_DAYS} ⭐",
                        url=link,
                        icon_custom_emoji_id=config.FLOW_EMOJI.get("pay_stars") or None,
                    )
                ]
            ]
        ),
    )
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery, state: FSMContext = None):
    order = await asyncio.to_thread(Store.payment.get_order, query.invoice_payload)
    if order:
        valid = (order.user_id == query.from_user.id and order.currency == query.currency
                 and order.amount == query.total_amount)
        if valid and order.payment_type == "anon":
            await _bind_anonymous_checkout(query, state)
        await query.answer(ok=valid, error_message=None if valid else "Параметры платежа не совпадают со счётом.")
        return
    parts = query.invoice_payload.split(":")
    valid = False

    if len(parts) == 3 and parts[0] == "sub":
        try:
            plan_id = int(parts[1])
            user_id = int(parts[2])
        except ValueError:
            pass
        else:
            valid = (
                plan_id in SUBSCRIPTION_PLANS
                and user_id == query.from_user.id
                and Store.user.get_by_user_id(user_id) is not None
            )
    elif len(parts) == 2 and parts[0] in ("anon", "sub_auto"):
        try:
            user_id = int(parts[1])
        except ValueError:
            pass
        else:
            valid = user_id == query.from_user.id and (
                parts[0] == "anon"
                or Store.user.get_by_user_id(user_id) is not None
            )

    if valid:
        payment_type = parts[0]
        plan_id = int(parts[1]) if payment_type == "sub" else (30 if payment_type == "sub_auto" else None)
        expected = (config.ANONYMOUS_PROFILE_PRICE if payment_type == "anon" else {
            3: config.SUBSCRIPTION_PRICE_3_DAYS, 7: config.SUBSCRIPTION_PRICE_7_DAYS,
            30: config.SUBSCRIPTION_PRICE_30_DAYS,
        }.get(plan_id))
        # Legacy links get an immutable snapshot before authorizing the charge.
        valid = query.currency == "XTR" and query.total_amount == expected
        if valid:
            await asyncio.to_thread(Store.payment.create_order, query.from_user.id,
                                    payment_type, plan_id, expected, payload=query.invoice_payload)
            valid = await asyncio.to_thread(Store.payment.validate_order, query.invoice_payload,
                                            query.from_user.id, query.total_amount, query.currency)
            if valid and payment_type == "anon":
                await _bind_anonymous_checkout(query, state)
    await query.answer(
        ok=valid,
        error_message=None if valid else "Платёж недействителен, обратитесь в поддержку.",
    )


async def _bind_anonymous_checkout(query, state):
    if state is not None and await state.get_state() == ProfileStates.waiting_anon_terms.state:
        data = await state.get_data()
        await asyncio.to_thread(Store.payment.bind_anonymous_operation,
                                query.from_user.id, query.invoice_payload, data.get("step_token"))


async def _resume_anonymous_operation(message, state):
    """Resume only the checkout's current step; completed purchases never reapply edits."""
    if state is None:
        return False
    current = await state.get_state()
    data = await state.get_data()
    is_edit = bool(data.get("edit_mode"))
    if is_edit and data.get("edit_field") != "publish_type":
        return False
    waiting_terms = current == ProfileStates.waiting_anon_terms.state
    partial_photo = (not is_edit and current == ProfileStates.waiting_photo.state
                     and data.get("anonymous_verification") is True)
    if not (waiting_terms or partial_photo):
        return False
    user_id = message.from_user.id
    charge_id = message.successful_payment.telegram_payment_charge_id
    token = data.get("step_token")
    status = await asyncio.to_thread(Store.payment.anonymous_operation_status, user_id, charge_id, token,
                                     require_no_profile=not is_edit)
    if status is None:
        return False
    if is_edit:
        if status == "pending":
            if not await asyncio.to_thread(Store.payment.apply_anonymous_profile, user_id, charge_id, token):
                return False
        # A crash after SQL commit can leave this exact edit's FSM uncleared.
        # The durable completion marker prevents repeating its profile mutation.
        await state.clear()
        await message.answer("Оплата принята. Анкета стала анонимной: имя, фото и город скрыты.")
        try:
            await send_profile(message.bot, user_id)
        except Exception as exc:
            logger.warning("[subscription] Не удалось показать оплаченную анкету: %s", type(exc).__name__)
        return True
    if status == "completed":
        return False
    await state.update_data(is_anonymous=True, anonymous_verification=True,
                            anonymous_charge_id=charge_id)
    await state.set_state(ProfileStates.waiting_photo)
    await asyncio.to_thread(Store.payment.complete_anonymous_operation, user_id, charge_id, token)
    await message.answer("Оплата подтверждена.")
    await message.answer("Пришлите фото для верификации.")
    return True


async def subscription_updated(message: Message):
    """Compatibility entry point; actual renewals arrive as successful_payment."""
    if message.successful_payment:
        await successful_payment(message, None)


@router.message(F.successful_payment)
async def successful_payment(message: Message, state: FSMContext):
    payment = message.successful_payment
    parts = payment.invoice_payload.split(":")
    order = await asyncio.to_thread(Store.payment.get_order, payment.invoice_payload)
    if order:
        parts = (["sub", str(order.plan_id), str(order.user_id)] if order.payment_type == "sub"
                 else [order.payment_type, str(order.user_id)])

    if len(parts) == 2 and parts[0] == "anon":
        try:
            target_user_id = int(parts[1])
        except ValueError:
            await message.answer("Ошибка данных платежа.")
            return
        if target_user_id != message.from_user.id:
            await message.answer("Платёж предназначен другому пользователю.")
            return
        try:
            created = await asyncio.to_thread(_record_stars_payment,
                message, "anon", None, config.ANONYMOUS_PROFILE_PRICE
            )
        except ValueError:
            await message.answer("Неверная сумма или валюта платежа.")
            return
        if await _resume_anonymous_operation(message, state):
            return
        await message.answer(
            "Оплата подтверждена. Право на анонимную публикацию сохранено."
            if created else "Этот платёж уже обработан."
        )
        return

    if len(parts) == 2 and parts[0] == "sub_auto":
        try:
            target_user_id = int(parts[1])
        except ValueError:
            await message.answer("Ошибка данных платежа.")
            return
        if target_user_id != message.from_user.id:
            await message.answer("Платёж предназначен другому пользователю.")
            return
        try:
            if not await asyncio.to_thread(_record_stars_payment,
                message, "sub_auto", 30, config.SUBSCRIPTION_PRICE_30_DAYS
            ):
                await message.answer("Этот платёж уже обработан.")
                return
        except ValueError:
            await message.answer("Неверная сумма или валюта платежа.")
            return
        await message.answer(
            "Подписка с автопродлением активирована ✅",
            reply_markup=_stars_keyboard(),
        )
        return

    if len(parts) != 3 or parts[0] != "sub":
        await message.answer("Не удалось определить тариф оплаты.")
        return

    try:
        plan_id = int(parts[1])
        target_user_id = int(parts[2])
    except ValueError:
        await message.answer("Ошибка данных платежа.")
        return

    if target_user_id != message.from_user.id:
        await message.answer("Платёж предназначен другому пользователю.")
        return

    expected = {
        3: config.SUBSCRIPTION_PRICE_3_DAYS,
        7: config.SUBSCRIPTION_PRICE_7_DAYS,
        30: config.SUBSCRIPTION_PRICE_30_DAYS,
    }.get(plan_id)
    if expected is None:
        await message.answer("Неизвестный тариф.")
        return
    try:
        if not await asyncio.to_thread(_record_stars_payment, message, "sub", plan_id, expected):
            await message.answer("Этот платёж уже обработан.")
            return
    except ValueError:
        await message.answer("Неверная сумма или валюта платежа.")
        return

    await message.answer("Подписка активирована ✅", reply_markup=_stars_keyboard())


@router.message(Command("cancelsubscription"))
async def cmd_cancel_subscription(message: Message):
    """Пользователь сам отключает автопродление Stars-подписки."""
    user_id = message.from_user.id
    charge_ids = await asyncio.to_thread(Store.payment.active_subscription_charge_ids, user_id)
    if not charge_ids:
        await message.answer("У вас нет активной Stars-подписки.")
        return

    try:
        ok = True
        for charge_id in charge_ids:
            cancelled = await message.bot.edit_user_star_subscription(user_id, charge_id, True)
            if cancelled:
                await asyncio.to_thread(Store.payment.mark_subscription_cancelled, user_id, charge_id)
            ok = ok and bool(cancelled)
    except Exception as e:
        await message.answer(f"Не удалось отключить автопродление: {e}")
        return

    if ok:
        await message.answer(
            "Автопродление отключено. Доступ к подписке сохраняется до конца "
            "уже оплаченного периода."
        )
    else:
        await message.answer("Telegram не подтвердил отключение автопродления.")
