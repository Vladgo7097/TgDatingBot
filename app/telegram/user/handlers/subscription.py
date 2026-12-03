import math
from datetime import timedelta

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
    )


def _apply_subscription(user_id: int, plan_id: int) -> bool:
    user = Store.user.get_by_user_id(user_id)
    if not user:
        return False

    plan = SUBSCRIPTION_PLANS.get(plan_id)
    if not plan:
        return False

    now = utc_now()
    expires = user.expire_subscription_date
    base = expires if expires and expires > now else now
    new_expires = base + timedelta(days=plan["days"])
    Store.user.update(
        user.id,
        expire_subscription_date=new_expires,
        subscription_plan=plan_id,
    )
    return True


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
        await callback.bot.send_invoice(
            chat_id=user_id,
            title=f"Подписка «5 метров Знакомства» — {plan['title']}",
            description=plan["description"],
            payload=f"sub:{plan_id}:{user_id}",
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
        link = await callback.bot.create_invoice_link(
            title="Подписка «5 метров Знакомства» — 30 дней",
            description="Автопродление каждые 30 дней",
            payload=f"sub_auto:{user_id}",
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
async def pre_checkout(query: PreCheckoutQuery):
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

    await query.answer(
        ok=valid,
        error_message=None if valid else "Платёж недействителен, обратитесь в поддержку.",
    )


@router.message(F.subscription)
async def subscription_updated(message: Message):
    subscription = message.subscription
    parts = (subscription.invoice_payload or "").split(":")
    plan_id = 30
    try:
        if len(parts) == 2 and parts[0] == "sub_auto":
            user_id = int(parts[1])
        elif len(parts) == 3 and parts[0] == "sub":
            plan_id = int(parts[1])
            user_id = int(parts[2])
        else:
            return
    except ValueError:
        return
    if not message.from_user or user_id != message.from_user.id:
        return
    user = Store.user.get_by_user_id(user_id)
    if not user:
        return

    state = (subscription.state or "").lower()
    if "cancel" in state:
        # Telegram сообщает только об отключении будущих списаний:
        # уже оплаченный период остаётся доступным.
        answer = "Автопродление отключено. Доступ сохраняется до конца оплаченного периода."
    elif "active" in state or "renew" in state:
        _apply_subscription(user_id, plan_id)
        answer = "Состояние подписки обновлено."
    else:
        answer = "Состояние подписки обновлено."
    await message.answer(answer)


@router.message(F.successful_payment)
async def successful_payment(message: Message, state: FSMContext):
    payment = message.successful_payment
    parts = payment.invoice_payload.split(":")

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
            if not _record_stars_payment(
                message, "anon", None, config.ANONYMOUS_PROFILE_PRICE
            ):
                await message.answer("Этот платёж уже обработан.")
                return
        except ValueError:
            await message.answer("Неверная сумма или валюта платежа.")
            return
        charge_user = Store.user.get_by_user_id(target_user_id)
        if charge_user:
            Store.user.update(
                charge_user.id,
                last_star_charge_id=payment.telegram_payment_charge_id,
                last_star_payment_type="anon",
            )
        Store.anon_access.grant(
            target_user_id, payment.telegram_payment_charge_id
        )
        fsm_data = await state.get_data()
        if (
            fsm_data.get("edit_mode")
            and fsm_data.get("edit_field") == "publish_type"
        ):
            if charge_user:
                Store.user.update(charge_user.id, is_anonymous=True)
            await state.clear()
            await message.answer(
                "Оплата принята. Анкета стала анонимной: имя, фото и город скрыты."
            )
            try:
                await send_profile(message.bot, target_user_id)
            except Exception:
                pass
            return
        await state.update_data(is_anonymous=True, anonymous_verification=True)
        await state.set_state(ProfileStates.waiting_photo)
        await message.answer("Оплата подтверждена.")
        await message.answer("Пришлите фото для верификации.")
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
            if not _record_stars_payment(
                message, "sub_auto", 30, config.SUBSCRIPTION_PRICE_30_DAYS
            ):
                await message.answer("Этот платёж уже обработан.")
                return
        except ValueError:
            await message.answer("Неверная сумма или валюта платежа.")
            return
        charge_user = Store.user.get_by_user_id(target_user_id)
        if charge_user:
            Store.user.update(
                charge_user.id,
                last_star_charge_id=payment.telegram_payment_charge_id,
                last_star_payment_type="sub_auto",
            )
        if not _apply_subscription(target_user_id, 30):
            await message.answer("Не удалось активировать подписку")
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
        if not _record_stars_payment(message, "sub", plan_id, expected):
            await message.answer("Этот платёж уже обработан.")
            return
    except ValueError:
        await message.answer("Неверная сумма или валюта платежа.")
        return

    charge_user = Store.user.get_by_user_id(target_user_id)
    if charge_user:
        Store.user.update(
            charge_user.id,
            last_star_charge_id=payment.telegram_payment_charge_id,
            last_star_payment_type="sub",
        )

    if not _apply_subscription(target_user_id, plan_id):
        await message.answer("Не удалось активировать подписку")
        return

    await message.answer("Подписка активирована ✅", reply_markup=_stars_keyboard())


@router.message(Command("cancelsubscription"))
async def cmd_cancel_subscription(message: Message):
    """Пользователь сам отключает автопродление Stars-подписки."""
    user = Store.user.get_by_user_id(message.from_user.id)
    if (
        not user
        or not user.last_star_charge_id
        or user.last_star_payment_type not in ("sub", "sub_auto")
    ):
        await message.answer("У вас нет активной Stars-подписки.")
        return

    try:
        ok = await message.bot.edit_user_star_subscription(
            message.from_user.id, user.last_star_charge_id, True
        )
    except Exception as e:
        await message.answer(f"Не удалось отключить автопродление: {e}")
        return

    if ok:
        # Тип платежа оставляем: по нему /refund понимает, что нужно снять подписку
        await message.answer(
            "Автопродление отключено. Доступ к подписке сохраняется до конца "
            "уже оплаченного периода."
        )
    else:
        await message.answer("Telegram не подтвердил отключение автопродления.")
