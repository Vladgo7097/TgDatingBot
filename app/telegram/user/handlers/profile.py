import asyncio
import os
import uuid
from dataclasses import asdict
from datetime import datetime
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    Message,
    FSInputFile,
    LabeledPrice,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    MessageEntity,
    ReplyKeyboardRemove,
)
from aiogram.fsm.context import FSMContext

from telegram.user.keyboards.main_menu import (
    main_menu,
    LABEL_CREATE,
    LABEL_MATCHES,
    LABEL_PROFILE,
    LABEL_SEARCH,
    LABEL_SUBSCRIPTION,
    LABEL_SUPPORT,
    LABEL_ABOUT,
)
from telegram.user.keyboards.profile import (
    sex_keyboard,
    find_sex_keyboard,
    city_keyboard,
    city_confirmation,
    anon_terms_keyboard,
    media_done_keyboard,
    publish_type_keyboard,
    family_status_keyboard,
)
from telegram.user.keyboards.search import limit_keyboard
from telegram.user.keyboards.profile_menu import (
    profile_menu,
    profile_edit_menu,
    reset_confirm_keyboard,
    delete_confirm_keyboard,
)
from telegram.user.filters.profile_states import InAnyProfileState
from telegram.user.states.profile import ProfileStates

import config
from config import DOWNLOADS_PATH, ANONYMOUS_PROFILE_PRICE, logger
from utilits.city import Settlement, resolve_city, city_from_location
from utilits.dt import utc_now
from store import Store
from store.analytics import observe
from telegram.utilits.send_profile import format_text, send_profile
from telegram.utilits.es_sync import enqueue_sync
from telegram.utilits.custom_emoji import encode_text, plain_text
from telegram.utilits.edit_or_send import edit_or_send
from telegram.utilits.rich_profile import send_rich_profile, _profile_sections
from telegram.utilits.profile_persistence import (
    AnonymousAccessRequired, save_profile, delete_profile,
)

router = Router()

MAIN_MENU_LABELS = {
    LABEL_SEARCH,
    LABEL_PROFILE,
    LABEL_MATCHES,
    LABEL_SUBSCRIPTION,
    LABEL_SUPPORT,
    LABEL_CREATE,
    LABEL_ABOUT,
    "ℹ️ " + LABEL_ABOUT,
    "🔍 " + LABEL_SEARCH,
    "👤 " + LABEL_PROFILE,
    "❤️ " + LABEL_MATCHES,
    "💎 " + LABEL_SUBSCRIPTION,
    "💬 " + LABEL_SUPPORT,
    "👤 " + LABEL_CREATE,
}

ANON_TERMS_TEXT = "\n".join([
    "<b>Анонимная анкета — что это?</b>",
    "",
    "<b>Будет доступно:</b>",
    "• публикация без имени и реальных фото;",
    "• другие увидят только факты, которые ты укажешь;",
    "• верификация по фото — только для администрации.",
    "",
    "<b>Будет скрыто:</b>",
    "• твоё имя;",
    "• твои фотографии;",
    "• город.",
    "",
    f"<b>Оплата: {ANONYMOUS_PROFILE_PRICE} ⭐ один раз</b>",
    "Редактирование анкеты и «Заполнить заново» — повторно платить не нужно.",
    "Если удалишь анкету, при создании новой анонимной анкеты оплата потребуется снова.",
])


def _sex_value(value: str) -> bool:
    return value == "male"

def _parse_age(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None

MAX_MEDIA_BYTES = 20 * 1024 * 1024
_ALLOWED_MEDIA_EXT = {".jpg", ".jpeg", ".png", ".webp", ".mp4"}


async def _download_media(bot, user_id: int, file_id: str) -> str:
    os.makedirs(DOWNLOADS_PATH, exist_ok=True)
    file = await bot.get_file(file_id)
    ext = os.path.splitext(os.path.basename(file.file_path or ""))[1].lower()
    if ext not in _ALLOWED_MEDIA_EXT:
        raise ValueError("Неподдерживаемый тип файла")
    unique = uuid.uuid4().hex
    filename = f"{user_id}_{unique}_{os.path.basename(file.file_path)}"
    file_path = os.path.join(DOWNLOADS_PATH, filename)
    try:
        await bot.download(file, destination=file_path)
        if os.path.getsize(file_path) > MAX_MEDIA_BYTES:
            raise ValueError("Файл слишком большой")
    except BaseException:
        if os.path.exists(file_path):
            _remove_media_files([file_path])
        raise
    return file_path


def _remove_media_files(paths: list[str]) -> None:
    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("Could not remove profile media file %s", path)


async def _step_keyboard(state: FSMContext, keyboard):
    """Bind every profile callback to this particular rendering of the step."""
    if not isinstance(keyboard, InlineKeyboardMarkup):
        return keyboard
    token = uuid.uuid4().hex[:12]
    await state.update_data(step_token=token, step_state=await state.get_state())
    return keyboard.model_copy(update={"inline_keyboard": [
        [button.model_copy(update={"callback_data": f"{button.callback_data}:{token}"})
         if button.callback_data and button.callback_data.startswith("user:createprofile:")
         else button for button in row]
        for row in keyboard.inline_keyboard
    ]})


def _step_callback(callback_data: str, current_state: str | None, data: dict) -> str | None:
    allowed = {
        ProfileStates.waiting_sex.state: {"sex:male", "sex:female"},
        ProfileStates.waiting_find_sex.state: {"find_sex:male", "find_sex:female", "find_sex:any"},
        ProfileStates.waiting_family.state: {
            "family:married", "family:nevermarried", "family:never_married",
            "family:havechildren", "family:havenochildren",
        },
        ProfileStates.waiting_publish.state: {"publish:open", "publish:anonymous", "publish:back"},
        ProfileStates.waiting_anon_terms.state: {"anon_accept", "anon_cancel"},
        ProfileStates.waiting_photo.state: {"media:done"},
    }
    action, _, token = (callback_data or "").rpartition(":")
    if (
        not data.get("step_token") or token != data["step_token"]
        or data.get("step_state") != current_state
        or action.removeprefix("user:createprofile:") not in allowed.get(current_state, set())
        or not action.startswith("user:createprofile:")
    ):
        return None
    return action


async def _operation_current(state: FSMContext, token: str) -> bool:
    return (
        await state.get_state() == ProfileStates.waiting_photo.state
        and (await state.get_data()).get("media_operation") == token
    )


async def _prepare_profile_media(
    bot, state: FSMContext, user_id: int, media_ids: list[str], *, expected_step: str | None,
):
    if (
        await state.get_state() != ProfileStates.waiting_photo.state
        or (await state.get_data()).get("step_token") != expected_step
    ):
        return None
    token = uuid.uuid4().hex
    await state.update_data(media_operation=token)
    paths: list[str] = []
    try:
        for file_id in media_ids:
            paths.append(await _download_media(bot, user_id, file_id))
            if not await _operation_current(state, token):
                _remove_media_files(paths)
                return None
        if not await _operation_current(state, token):
            _remove_media_files(paths)
            return None
        return token, paths
    except BaseException:
        _remove_media_files(paths)
        raise


CITY_PROMPT = (
    "В каком городе хочешь встретить любовь?\n\n"
    "Нажми «Поделиться геопозицией» или напиши название города. "
    "Можно добавить область или страну через запятую.\n\n"
    "Для определения города отправим округлённую геопозицию в Photon. "
    "В анкете сохранится только выбранный город."
)


async def _suggest_city(update: Message, state: FSMContext) -> None:
    token = uuid.uuid4().hex[:16]
    await state.update_data(city_token=token, city_options=[])
    if update.location:
        place = await city_from_location(update.location.latitude, update.location.longitude)
        options = [place] if place else []
    else:
        options = await resolve_city(plain_text(update.text))

    # A second lookup or cancellation can arrive while the geocoder is busy.
    if (await state.get_state() != ProfileStates.waiting_city.state
            or (await state.get_data()).get('city_token') != token):
        return
    if not options:
        await update.answer(
            "Не удалось определить город. Напиши название и область через запятую "
            "или попробуй ещё раз позже.", reply_markup=city_keyboard(),
        )
        return
    await state.update_data(city_options=[asdict(place) for place in options])
    labels = [place.label for place in options]
    if len(options) == 1:
        prompt = f"📍 {labels[0]}\n\nЭто твой город?"
    else:
        prompt = "Выбери свой населённый пункт. Если его нет в списке, уточни область или страну."
    await update.answer(prompt, reply_markup=city_confirmation(token, labels))


@router.callback_query(F.data.startswith('user:city:'))
async def cb_confirm_city(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    parts = callback.data.split(':')
    options = data.get('city_options') or []
    if (await state.get_state() != ProfileStates.waiting_city.state or not options
            or len(parts) != 4 or parts[2] != data.get('city_token')
            or (parts[3] != 'retry' and parts[3] not in map(str, range(len(options))))):
        await callback.answer('Этот выбор уже неактуален.')
        return
    await state.update_data(city_token=None, city_options=[])
    await callback.answer()
    message = callback.message
    if parts[3] == 'retry':
        await message.answer(CITY_PROMPT, reply_markup=city_keyboard())
        return

    chosen = Settlement(**options[int(parts[3])])
    city_id = Store.city.upsert(**asdict(chosen))
    user_id = callback.from_user.id
    if data.get('edit_mode'):
        updated = _update_profile(user_id, city=chosen.name, city_id=city_id)
        if not updated:
            await state.clear()
            await message.answer('Анкета не найдена.', reply_markup=ReplyKeyboardRemove())
            return
        await message.answer(f'Город сохранён. 📍 {chosen.label}', reply_markup=ReplyKeyboardRemove())
        await _finalize_profile_edit(message, state, user_id, updated)
        return

    await state.update_data(city=chosen.name, city_id=city_id)
    await state.set_state(ProfileStates.waiting_about)
    await message.answer(f'Город выбран. 📍 {chosen.label}', reply_markup=ReplyKeyboardRemove())
    await message.bot.send_photo(
        chat_id=user_id, photo=FSInputFile('./assets/about.PNG'),
        caption='<b>Расскажи о себе:</b>\nКакая у тебя сфера деятельности?', parse_mode='HTML',
    )


PROFILE_TEXT_LABELS = {
    "about": "Сфера деятельности",
    "activity": "Увлечения и хобби",
    "partner": "Какого партнера хочется встретить",
    "family": "Семейное положение",
}


def _build_profile_text(about: str, activity: str, partner: str, family: str) -> str:
    return "\n\n".join([
        f"Сфера деятельности: {about}",
        f"Увлечения и хобби: {activity}",
        f"Какого партнера хочется встретить: {partner}",
        f"Семейное положение: {family}",
    ])


def _parse_profile_text(text: str | None) -> dict[str, str]:
    result = {key: "" for key in PROFILE_TEXT_LABELS}
    keys = {title: key for key, title in PROFILE_TEXT_LABELS.items()}
    for title, value in _profile_sections(text):
        if title in keys:
            result[keys[title]] = value
    return result


def _update_profile(user_id: int, *, update_media: bool = True, **fields):
    # Правка анкеты не должна снимать бан: заблокированный иначе становился
    # одобренным и снова проходил проверки в поиске/свайпах.
    updated, _ = save_profile(
        user_id, fields, require_existing=True, update_media=update_media,
    )
    return updated


async def _finalize_profile_edit(update: Message, state: FSMContext, user_id: int, updated) -> None:
    await state.clear()
    await _send_my_profile(update, user_id)
    await update.bot.send_message(
        chat_id=user_id,
        text="Анкета обновлена и уже видна другим пользователям.",
    )


async def _start_edit_flow(
    callback: CallbackQuery,
    state: FSMContext,
    field: str,
    next_state,
    prompt: str,
    reply_markup=None,
    extra_data: dict | None = None,
):
    await state.clear()
    await state.set_state(next_state)
    data = {"edit_mode": True, "edit_field": field}
    if extra_data:
        data.update(extra_data)
    await state.update_data(**data)
    reply_markup = await _step_keyboard(state, reply_markup)
    if field == 'city':
        # Telegram only accepts a location request on a new reply keyboard.
        await callback.message.answer(prompt, reply_markup=reply_markup)
        return
    await edit_or_send(
        message=callback.message,
        user_id=callback.from_user.id,
        text=prompt,
        reply_markup=reply_markup,
    )

async def _request_anon_access(update: Message, state: FSMContext) -> None:
    # Retain answers and Telegram file IDs so another purchase can resume the form.
    await state.update_data(anonymous_verification=False, media_operation=None)
    await state.set_state(ProfileStates.waiting_anon_terms)
    await update.answer(
        "Доступ к анонимной публикации больше не действует. "
        "Ответы сохранены. Подтвердите условия для повторной оплаты "
        "или выберите обычную анкету.\n\n" + ANON_TERMS_TEXT,
        parse_mode="HTML",
        reply_markup=await _step_keyboard(state, anon_terms_keyboard()),
    )


async def _finalize_profile(
    update: Message, state: FSMContext, user_id: int, *, expected_step: str | None = None,
):
    data = await state.get_data()
    if (
        await state.get_state() != ProfileStates.waiting_photo.state
        or (expected_step is not None and data.get("step_token") != expected_step)
    ):
        return

    name = data.get("name")
    age = _parse_age(str(data.get("age", "")).strip())
    city = data.get("city")
    city_id = data.get('city_id')
    about = data.get("about")
    activity = data.get("activity")
    partner = data.get("partner")
    family = data.get("family")
    text = _build_profile_text(about, activity, partner, family)

    sex = data.get("sex")

    if age is None:
        await update.answer("Возраст должен быть числом.")
        await state.set_state(ProfileStates.waiting_age)
        return

    try:
        prepared = await _prepare_profile_media(
            update.bot, state, user_id, data.get("medias", []),
            expected_step=data.get("step_token"),
        )
    except Exception as exc:
        await update.answer(f"Не удалось загрузить файл: {exc}")
        return
    if prepared is None:
        return
    token, downloaded_paths = prepared
    committed = False
    access_required = False
    try:
        if not await _operation_current(state, token):
            return
        updated, old_paths = save_profile(user_id, {
            "name": name, "age": age, "city": city, "city_id": city_id,
            "sex": sex, "find_sex": data.get("find_sex") or ("female" if sex else "male"),
            "text": text, "is_anonymous": bool(data.get("is_anonymous")),
        }, media_paths=downloaded_paths, publish=True)
        committed = True
    except AnonymousAccessRequired:
        access_required = True
    finally:
        if not committed:
            _remove_media_files(downloaded_paths)
    if access_required:
        if await _operation_current(state, token):
            await _request_anon_access(update, state)
        return
    _remove_media_files(old_paths)
    if not await _operation_current(state, token):
        return
    await state.clear()
    await send_profile(update.bot, user_id, reply_markup=main_menu(True, True))
    await update.bot.send_message(
        chat_id=user_id,
        text="Анкета обновлена и уже видна другим пользователям.",
    )

async def _send_my_profile(message: Message, user_id: int):
    user = Store.user.get_by_user_id(user_id)
    if not user:
        return
    medias = Store.media.list(user_id=user_id, profile_version=user.profile_version)
    file_paths = [media.path for media in medias]
    try:
        try:
            await message.delete()
        except Exception:
            pass
        await send_rich_profile(
            message.bot,
            user_id,
            user,
            file_paths,
            profile_menu(user.is_enabled),
        )
    except Exception as e:
        logger.warning(f"[profile] Не удалось отправить rich-карточку своей анкеты: {e}")
        await edit_or_send(
            message=message,
            user_id=user_id,
            text=format_text(user),
            reply_markup=profile_menu(user.is_enabled),
            file_paths=file_paths,
        )

@router.callback_query(F.data == "user:main_menu:myprofile")
async def cb_myprofile(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    user_id = callback.from_user.id
    
    user = Store.user.get_by_user_id(user_id)
    if not user:
        await cb_createprofile(callback, state)
        return
        
    await _send_my_profile(callback.message, user_id)


@router.callback_query(F.data == "user:profile_menu:back")
async def cb_profile_back(callback: CallbackQuery):
    await callback.answer()
    user = Store.user.get_by_user_id(callback.from_user.id)
    await edit_or_send(
        message=callback.message,
        user_id=callback.from_user.id,
        text="Главное меню",
        reply_markup=main_menu(user is not None, user.is_enabled if user else True),
    )


@router.callback_query(F.data == "user:profile_menu:edit")
async def cb_profile_edit(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    user = Store.user.get_by_user_id(callback.from_user.id)
    if not user:
        await cb_createprofile(callback, state)
        return
    await edit_or_send(
        message=callback.message,
        user_id=callback.from_user.id,
        text="Что хотите изменить?",
        reply_markup=profile_edit_menu(),
    )


@router.callback_query(F.data.startswith("user:profile_edit:"))
async def cb_profile_edit_menu(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    action = callback.data.split(":")[-1]
    current_state = await state.get_state()
    if current_state and not current_state.startswith("ProfileStates:"):
        await callback.answer("Кнопка устарела, откройте меню заново", show_alert=True)
        return
    user_id = callback.from_user.id
    user = Store.user.get_by_user_id(user_id)
    if not user:
        await cb_createprofile(callback, state)
        return

    if action == "back":
        await _send_my_profile(callback.message, user_id)
        return
    if action == "reset":
        await edit_or_send(
            message=callback.message,
            user_id=user_id,
            text="Анкета будет заполнена заново: все ответы и фото заменятся. Продолжить?",
            reply_markup=reset_confirm_keyboard(),
        )
        return
    if action == "reset_confirm":
        await state.clear()
        await cb_createprofile(callback, state)
        return
    if action == "reset_cancel":
        await _send_my_profile(callback.message, user_id)
        return
    if action == "photo":
        await _start_edit_flow(
            callback,
            state,
            field="photo",
            next_state=ProfileStates.waiting_photo,
            prompt="Отправьте новые фото. После загрузки нажмите «Готово».",
            reply_markup=media_done_keyboard(),
            extra_data={"medias": []},
        )
        return
    if action == "name":
        await _start_edit_flow(
            callback,
            state,
            field="name",
            next_state=ProfileStates.waiting_name,
            prompt="Как тебя зовут?",
        )
        return
    if action == "age":
        await _start_edit_flow(
            callback,
            state,
            field="age",
            next_state=ProfileStates.waiting_age,
            prompt="Сколько тебе лет?",
        )
        return
    if action == "sex":
        await _start_edit_flow(
            callback,
            state,
            field="sex",
            next_state=ProfileStates.waiting_sex,
            prompt="Укажи свой пол",
            reply_markup=sex_keyboard("sex"),
        )
        return
    if action == "publish_type":
        await state.update_data(edit_mode=True, edit_field="publish_type")
        if user.is_anonymous:
            updated = _update_profile(user_id, is_anonymous=False)
            await _finalize_profile_edit(callback.message, state, user_id, updated)
            await callback.message.answer(
                "Анкета стала открытой: имя и фото снова видны другим."
            )
            return
        await state.set_state(ProfileStates.waiting_anon_terms)
        await callback.bot.send_photo(
            chat_id=user_id,
            photo=FSInputFile("./assets/is_anon.PNG"),
            caption=ANON_TERMS_TEXT,
            parse_mode="HTML",
            reply_markup=await _step_keyboard(state, anon_terms_keyboard()),
        )
        return
    if action == "find_sex":
        await _start_edit_flow(
            callback,
            state,
            field="find_sex",
            next_state=ProfileStates.waiting_find_sex,
            prompt="Кто тебе интересен?",
            reply_markup=find_sex_keyboard(),
        )
        return
    if action == "city":
        await _start_edit_flow(
            callback,
            state,
            field="city",
            next_state=ProfileStates.waiting_city,
            prompt=CITY_PROMPT,
            reply_markup=city_keyboard(),
        )
        return
    if action == "q1":
        await _start_edit_flow(
            callback,
            state,
            field="about",
            next_state=ProfileStates.waiting_about,
            prompt="Расскажи о себе: какая у тебя сфера деятельности?",
        )
        return
    if action == "q2":
        await _start_edit_flow(
            callback,
            state,
            field="activity",
            next_state=ProfileStates.waiting_activity,
            prompt="Твои увлечения и хобби: как любишь проводить свободное время?",
        )
        return
    if action == "q3":
        await _start_edit_flow(
            callback,
            state,
            field="partner",
            next_state=ProfileStates.waiting_partner,
            prompt="Какого партнера видите рядом с собой? Опиши, что важно.",
        )
        return
    if action == "q4":
        await _start_edit_flow(
            callback,
            state,
            field="family",
            next_state=ProfileStates.waiting_family,
            prompt="Семейное положение:",
            reply_markup=family_status_keyboard(sex=user.sex),
        )
        return
@router.callback_query(F.data == "user:profile_menu:disable")
async def cb_profile_disable(callback: CallbackQuery):
    await callback.answer()
    user_id = callback.from_user.id
    user = Store.user.get_by_user_id(user_id)
    if not user:
        return

    new_status = not user.is_enabled
    Store.user.update(user.id, is_enabled=new_status)
    updated = Store.user.get_by_user_id(user_id)
    if updated:
        enqueue_sync(updated.user_id, "index")

    await _send_my_profile(callback.message, user_id)

    
def delete_user_data(user_id: int) -> None:
    """Delete SQL atomically, then remove files; financial history survives."""
    _remove_media_files(delete_profile(user_id))


@router.message(Command("unblock"))
async def cmd_unblock(message: Message):
    parts = message.text.strip().split()
    if len(parts) == 1:
        blocked = Store.block.blocked_by_user(message.from_user.id)
        if not blocked:
            await message.answer("У вас нет заблокированных пользователей.")
            return
        await message.answer(
            "Заблокированные ID:\n" + "\n".join(str(item) for item in sorted(blocked))
            + "\n\nРазблокировать: /unblock <user_id>"
        )
        return
    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("user_id должен быть числом.")
        return
    removed = Store.block.unblock(message.from_user.id, target_id)
    await message.answer(
        "Пользователь разблокирован." if removed else "Такой блокировки нет."
    )


@router.callback_query(F.data == "user:profile_menu:viewers")
async def cb_profile_viewers(callback: CallbackQuery):
    await callback.answer()
    user = Store.user.get_by_user_id(callback.from_user.id)
    if not user:
        return
    if not (user.expire_subscription_date and user.expire_subscription_date > utc_now()):
        await callback.message.answer(
            "👀 Узнать, кто смотрел вашу анкету, можно по подписке 💎",
            reply_markup=limit_keyboard(),
        )
        return

    views = Store.view.list(target_user_id=callback.from_user.id, limit=30)
    if not views:
        await callback.message.answer("Вашу анкету пока никто не смотрел.")
        return

    lines = ["👀 Кто смотрел вашу анкету:"]
    seen: set[int] = set()
    for view in views:
        if view.user_id in seen:
            continue
        seen.add(view.user_id)
        viewer = Store.user.get_by_user_id(view.user_id)
        if not viewer:
            continue
        name = "Аноним" if viewer.is_anonymous else plain_text(viewer.name)
        lines.append(f"• {name}")
    await callback.message.answer("\n".join(lines[:31]))


@router.callback_query(F.data == "user:profile_menu:stats")
@router.callback_query(F.data.startswith("stats:personal:"))
async def cb_profile_stats(callback: CallbackQuery):
    from store.reports import PERIODS
    from telegram.utilits.rich_dashboard import show_dashboard
    initial = callback.data == "user:profile_menu:stats"
    period = "all" if initial else callback.data.split(":")[-1]
    if period not in PERIODS:
        await callback.answer("Неизвестный период")
        return
    await callback.answer()
    await show_dashboard(
        callback.bot, callback.message.chat.id, "personal", period, user_id=callback.from_user.id,
        message_id=None if initial else callback.message.message_id,
    )


@router.callback_query(F.data == "user:profile_menu:delete")
async def cb_profile_delete_request(callback: CallbackQuery):
    await callback.answer()
    await edit_or_send(
        message=callback.message,
        user_id=callback.from_user.id,
        text="Анкета, фото и история лайков будут удалены без возможности восстановления. Удалить?",
        reply_markup=delete_confirm_keyboard(),
    )


@router.callback_query(F.data == "user:profile_menu:delete_cancel")
async def cb_profile_delete_cancel(callback: CallbackQuery):
    await callback.answer()
    await _send_my_profile(callback.message, callback.from_user.id)


@router.callback_query(F.data == "user:profile_menu:delete_confirm")
async def cb_profile_delete_confirm(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    user_id = callback.from_user.id
    deleted_user = Store.user.get_by_user_id(user_id)
    active_charges = getattr(Store.payment, "active_subscription_charge_ids", None)
    charge_ids = list(await asyncio.to_thread(active_charges, user_id)) if active_charges else []
    if (
        active_charges is None
        and not charge_ids
        and
        deleted_user
        and deleted_user.last_star_payment_type == "sub_auto"
        and deleted_user.last_star_charge_id
    ):
        charge_ids.append(deleted_user.last_star_charge_id)
    for charge_id in dict.fromkeys(charge_ids):
        try:
            cancelled = await callback.bot.edit_user_star_subscription(
                user_id, charge_id, True
            )
            if not cancelled:
                await callback.message.answer(
                    "Telegram не подтвердил отмену автопродления. Анкета сохранена; попробуйте ещё раз."
                )
                return
            mark_cancelled = getattr(Store.payment, "mark_subscription_cancelled", None)
            if mark_cancelled:
                await asyncio.to_thread(mark_cancelled, user_id, charge_id)
        except Exception:
            await callback.message.answer(
                "Не удалось отменить автопродление. Анкета сохранена; попробуйте удалить её ещё раз."
            )
            return
    await asyncio.to_thread(delete_user_data, user_id)
    await state.clear()

    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.bot.send_message(
        chat_id=user_id,
        text="Анкета удалена. При желании можно создать новую.",
        reply_markup=main_menu(False),
    )


@router.callback_query(F.data == "user:main_menu:createprofile")
async def cb_createprofile(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await state.set_state(ProfileStates.waiting_sex)
    await observe("registration", callback.from_user.id, key=getattr(callback, "id", None))
    await edit_or_send(
        message=callback.message,
        user_id=callback.from_user.id,
        text="Укажи свой пол",
        reply_markup=await _step_keyboard(state, sex_keyboard("sex")),
    )
    


@router.callback_query(F.data == "user:main_menu:disableprofile")
async def cb_disableprofile(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    user_id = callback.from_user.id
    user = Store.user.get_by_user_id(user_id)
    if not user:
        await cb_createprofile(callback, state)
        return

    new_status = not user.is_enabled
    Store.user.update(user.id, is_enabled=new_status)
    updated = Store.user.get_by_user_id(user_id)
    if updated:
        enqueue_sync(updated.user_id, "index")

    text = "Анкета включена." if new_status else "Анкета выключена и больше не будет показана другим пока вы не включите ее."
    await edit_or_send(
        message=callback.message,
        user_id=user_id,
        text=text,
        reply_markup=main_menu(True, new_status),
    )


@router.message(InAnyProfileState())
@router.callback_query(
    F.data.startswith("user:createprofile:sex:") |
    F.data.startswith("user:createprofile:find_sex:") |
    F.data.startswith("user:createprofile:publish:") |
    F.data.startswith("user:createprofile:family:") |
    F.data.startswith("user:createprofile:anon_accept:") |
    F.data.startswith("user:createprofile:anon_cancel:") |
    F.data.startswith("user:createprofile:media:done:") |
    (F.data == "user:createprofile:anon_accept") |
    (F.data == "user:createprofile:anon_cancel") |
    (F.data == "user:createprofile:media:done")
)
async def st_profile_states(update: Message | CallbackQuery, state: FSMContext):
    if isinstance(update, CallbackQuery):
        current_state = await state.get_state()
        data = await state.get_data()
        action = _step_callback(update.data, current_state, data)
        if action is None:
            await update.answer("Кнопка устарела. Используйте кнопки текущего шага.", show_alert=True)
            return
        value = action.split(":")[-1]
        await update.answer()

        if current_state == ProfileStates.waiting_sex.state:
            if data.get("edit_mode") and data.get("edit_field") == "sex":
                updated = _update_profile(update.from_user.id, sex=_sex_value(value))
                await _finalize_profile_edit(update.message, state, update.from_user.id, updated)
                return
            await state.update_data(sex=_sex_value(value))
            await state.set_state(ProfileStates.waiting_find_sex)
            try:
                await update.message.delete()
            except Exception:
                pass
            await update.bot.send_photo(
                chat_id=update.from_user.id,
                photo=FSInputFile("./assets/find_sex.jpg"),
                caption="Кто тебе интересен?",
                reply_markup=await _step_keyboard(state, find_sex_keyboard()),
            )
            return

        if current_state == ProfileStates.waiting_find_sex.state:
            if value not in ("male", "female", "any"):
                await update.answer("Выберите вариант кнопкой", show_alert=True)
                return
            if data.get("edit_mode") and data.get("edit_field") == "find_sex":
                updated = _update_profile(update.from_user.id, find_sex=value)
                await _finalize_profile_edit(
                    update.message, state, update.from_user.id, updated
                )
                return
            await state.update_data(find_sex=value)
            await state.set_state(ProfileStates.waiting_name)
            try:
                await update.message.delete()
            except Exception:
                pass
            photo = FSInputFile("./assets/whats_you_name.PNG")
            await update.bot.send_photo(
                chat_id=update.from_user.id,
                photo=photo,
                caption="Как тебя зовут?",
            )
            return

        if current_state == ProfileStates.waiting_anon_terms.state:
            if value in ("accept", "anon_accept"):
                try:
                    await update.message.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
                is_switch = (
                    data.get("edit_mode")
                    and data.get("edit_field") == "publish_type"
                )
                owner_free = config.is_bot_owner(update.from_user.id)
                if owner_free and not Store.anon_access.has(update.from_user.id):
                    # Владелец бота получает анонимную публикацию бесплатно:
                    # entitlement тот же, просто без списания Stars.
                    Store.anon_access.grant(
                        update.from_user.id, f"owner:{update.from_user.id}"
                    )
                if not Store.anon_access.has(update.from_user.id):
                    payload = await asyncio.to_thread(
                        Store.payment.create_order, update.from_user.id, "anon", None,
                        int(ANONYMOUS_PROFILE_PRICE),
                    )
                    await update.bot.send_message(
                        chat_id=update.from_user.id,
                        text=(
                            "Анонимная публикация без имени и фото.\n"
                            f"Стоимость — {ANONYMOUS_PROFILE_PRICE} ⭐.\n"
                            "После оплаты анкета останется анонимной; "
                            "редактирование и «Заполнить заново» бесплатны. "
                            "Если удалить анкету — следующая анонимная публикация "
                            "опять потребует оплаты."
                        ),
                    )
                    await update.bot.send_invoice(
                        chat_id=update.from_user.id,
                        title="Анонимная публикация анкеты",
                        description="Публикация анкеты без имени и фото",
                        payload=payload,
                        currency="XTR",
                        prices=[
                            LabeledPrice(
                                label="Анонимная публикация",
                                amount=int(ANONYMOUS_PROFILE_PRICE),
                            )
                        ],
                        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                            InlineKeyboardButton(
                                text="Оплатить", pay=True,
                                icon_custom_emoji_id=config.FLOW_EMOJI.get("pay") or None,
                            )
                        ]]),
                    )
                    await state.update_data(anonymous_verification=False)
                    return
                if is_switch:
                    try:
                        updated = _update_profile(
                            update.from_user.id, is_anonymous=True
                        )
                    except AnonymousAccessRequired:
                        await _request_anon_access(update.message, state)
                        return
                    await state.clear()
                    await update.message.answer(
                        "Анкета стала анонимной: имя, фото и город скрыты."
                    )
                    try:
                        await send_profile(update.bot, update.from_user.id)
                    except Exception:
                        pass
                    return
                await state.update_data(is_anonymous=True, anonymous_verification=True)
                await state.set_state(ProfileStates.waiting_photo)
                await update.bot.send_message(
                    chat_id=update.from_user.id,
                    text="Оплата не требуется — вы уже покупали анонимную публикацию. "
                         "Пришлите фото для верификации.",
                    reply_markup=await _step_keyboard(state, media_done_keyboard()),
                )
                return
            if value in ("cancel", "anon_cancel"):
                if data.get("edit_mode") and data.get("edit_field") == "publish_type":
                    await state.clear()
                    await update.message.answer("Изменения отменены.")
                    await _send_my_profile(update.message, update.from_user.id)
                    return
                await state.update_data(
                    is_anonymous=False, anonymous_verification=False
                )
                await state.set_state(ProfileStates.waiting_publish)
                try:
                    await update.message.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await update.message.answer(
                    "Как хочешь опубликовать свою анкету?",
                    reply_markup=await _step_keyboard(state, publish_type_keyboard()),
                )
            return

        if current_state == ProfileStates.waiting_family.state:
            family_type = {
                "nevermarried": "Брака не было",
                "never_married": "Брака не было",
                "havechildren": "Есть дети",
                "havenochildren": "Нет детей",
            }
            if data.get("edit_mode") and data.get("edit_field") == "family":
                user = Store.user.get_by_user_id(update.from_user.id)
                if not user:
                    await state.clear()
                    return
                value = ("Был в браке" if user.sex else "Была в браке") if value == "married" else family_type.get(value, value)
                answers = _parse_profile_text(user.text)
                answers["family"] = value
                new_text = _build_profile_text(
                    answers["about"], answers["activity"], answers["partner"], answers["family"]
                )
                updated = _update_profile(update.from_user.id, text=new_text)
                await _finalize_profile_edit(update.message, state, update.from_user.id, updated)
                return
            data = await state.get_data()
            value = ("Был в браке" if data.get("sex") else "Была в браке") if value == "married" else family_type.get(value, value)
            await state.update_data(family=value)
            await state.set_state(ProfileStates.waiting_publish)
            photo = FSInputFile("./assets/is_anon.PNG")
            await update.bot.send_photo(
                chat_id=update.from_user.id,
                photo=photo,
                caption="\n".join([
                    "<b>Как хочешь опубликовать свою анкету: </b>",
                    "",
                    "открыто (с фото и именем) или анонимно (без фото и имени)?",
                ]),
                parse_mode="HTML",
                reply_markup=await _step_keyboard(state, publish_type_keyboard()),
                )
            return
        if current_state == ProfileStates.waiting_photo.state and action == "user:createprofile:media:done":
            media_ids = data.get("medias", [])
            if not media_ids:
                await update.answer("Нужно добавить хотя бы одно фото или видео.")
                return
            if update.message:
                try:
                    await update.message.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
            if data.get("edit_mode") and data.get("edit_field") == "photo":
                user_id = update.from_user.id
                try:
                    prepared = await _prepare_profile_media(
                        update.bot, state, user_id, media_ids,
                        expected_step=data.get("step_token"),
                    )
                except Exception as exc:
                    await update.message.answer(f"Не удалось загрузить файл: {exc}")
                    return
                if prepared is None:
                    return
                token, downloaded_paths = prepared
                committed = False
                try:
                    if not await _operation_current(state, token):
                        return
                    updated, old_paths = save_profile(
                        user_id, {}, media_paths=downloaded_paths, require_existing=True,
                    )
                    committed = updated is not None
                finally:
                    if not committed:
                        _remove_media_files(downloaded_paths)
                if not updated:
                    if await _operation_current(state, token):
                        await state.clear()
                    return
                _remove_media_files(old_paths)
                if not await _operation_current(state, token):
                    return
                await _finalize_profile_edit(update.message, state, user_id, updated)
                return
            await _finalize_profile(
                update.message or update, state, update.from_user.id,
                expected_step=data.get("step_token"),
            )
            return

        if current_state == ProfileStates.waiting_publish.state:
            if value == "back":
                await state.update_data(is_anonymous=None, anonymous_verification=False)
                if update.message:
                    try:
                        await update.message.edit_reply_markup(reply_markup=None)
                    except Exception:
                        pass
                    await update.message.answer(
                        "\n".join([
                            "<b>Как хочешь опубликовать свою анкету: </b>",
                            "",
                            "открыто (с фото и именем) или анонимно (без фото и имени)?",
                        ]),
                        reply_markup=await _step_keyboard(state, publish_type_keyboard()),
                        parse_mode="HTML"
                    )
                else:
                    await update.bot.send_message(
                        chat_id=update.from_user.id,
                        text="\n".join([
                            "<b>Как хочешь опубликовать свою анкету: </b>",
                            "",
                            "открыто (с фото и именем) или анонимно (без фото и имени)?",
                        ]),
                        reply_markup=await _step_keyboard(state, publish_type_keyboard()),
                        parse_mode="HTML"
                    )
                return
            is_anonymous = value == "anonymous"
            await state.update_data(is_anonymous=is_anonymous)
            if update.message:
                try:
                    await update.message.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
            if not is_anonymous:
                await state.set_state(ProfileStates.waiting_photo)
                if update.message:
                    await update.message.answer(
                        "Отлично❤️ Загрузи 3 фотографии в хорошем качестве, где хорошо видно твое лицо. По желанию можно добавить 1 видео",
                        reply_markup=await _step_keyboard(state, media_done_keyboard()),
                    )
                else:
                    await update.bot.send_message(
                        chat_id=update.from_user.id,
                        text="Отлично❤️ Загрузи 3 фотографии в хорошем качестве, где хорошо видно твое лицо. По желанию можно добавить 1 видео",
                        reply_markup=await _step_keyboard(state, media_done_keyboard()),
                    )
                return
            await state.set_state(ProfileStates.waiting_anon_terms)
            await update.bot.send_photo(
                chat_id=update.from_user.id,
                photo=FSInputFile("./assets/is_anon.PNG"),
                caption=ANON_TERMS_TEXT,
                parse_mode="HTML",
                reply_markup=await _step_keyboard(state, anon_terms_keyboard()),
            )
        return

    # Неподходящий callback (устаревшая кнопка) не должен попадать в message-ветку
    if isinstance(update, CallbackQuery):
        await update.answer()
        return

    current_state = await state.get_state()
    data = await state.get_data()
    if update.text in MAIN_MENU_LABELS:
        await state.clear()
        user = Store.user.get_by_user_id(update.from_user.id)
        entities = None
        if config.FORM_CANCELLED_EMOJI:
            entities = [
                MessageEntity(
                    type="custom_emoji",
                    offset=0,
                    length=2,  # UTF-16 длина символа ❌
                    custom_emoji_id=config.FORM_CANCELLED_EMOJI,
                )
            ]
        await update.answer(
            "❌ Заполнение анкеты отменено.",
            entities=entities,
            reply_markup=main_menu(
                user is not None,
                user.is_enabled if user else True,
            ),
        )
        return
    if current_state == ProfileStates.waiting_city.state:
        await _suggest_city(update, state)
        return
    if data.get("edit_mode") and current_state != ProfileStates.waiting_photo.state:
        edit_field = data.get("edit_field")
        user_id = update.from_user.id
        user = Store.user.get_by_user_id(user_id)
        if not user:
            await state.clear()
            return
        if current_state == ProfileStates.waiting_family.state and edit_field == "family":
            await update.answer(
                "Выберите вариант кнопкой",
                reply_markup=await _step_keyboard(state, family_status_keyboard(sex=user.sex)),
            )
            return
        if not update.text:
            await update.answer("Пожалуйста, отправьте текст.")
            return
        if current_state == ProfileStates.waiting_name.state and edit_field == "name":
            updated = _update_profile(
                user_id, name=encode_text(update.text, update.entities).strip()
            )
            await _finalize_profile_edit(update, state, user_id, updated)
            return
        if current_state == ProfileStates.waiting_age.state and edit_field == "age":
            age = _parse_age(update.text)
            if age is None:
                await update.answer("Возраст должен быть числом.")
                return
            if age < 18:
                await update.answer("Вам должно быть 18+ для использования бота")
                return
            updated = _update_profile(user_id, age=age)
            await _finalize_profile_edit(update, state, user_id, updated)
            return
        if current_state == ProfileStates.waiting_about.state and edit_field == "about":
            answers = _parse_profile_text(user.text)
            answers["about"] = encode_text(update.text, update.entities)
            new_text = _build_profile_text(
                answers["about"], answers["activity"], answers["partner"], answers["family"]
            )
            updated = _update_profile(user_id, text=new_text)
            await _finalize_profile_edit(update, state, user_id, updated)
            return
        if current_state == ProfileStates.waiting_activity.state and edit_field == "activity":
            answers = _parse_profile_text(user.text)
            answers["activity"] = encode_text(update.text, update.entities)
            new_text = _build_profile_text(
                answers["about"], answers["activity"], answers["partner"], answers["family"]
            )
            updated = _update_profile(user_id, text=new_text)
            await _finalize_profile_edit(update, state, user_id, updated)
            return
        if current_state == ProfileStates.waiting_partner.state and edit_field == "partner":
            answers = _parse_profile_text(user.text)
            answers["partner"] = encode_text(update.text, update.entities)
            new_text = _build_profile_text(
                answers["about"], answers["activity"], answers["partner"], answers["family"]
            )
            updated = _update_profile(user_id, text=new_text)
            await _finalize_profile_edit(update, state, user_id, updated)
            return

    if current_state == ProfileStates.waiting_name.state:
        await state.update_data(name=encode_text(update.text, update.entities))
        await state.set_state(ProfileStates.waiting_age)
        photo = FSInputFile("./assets/age.PNG")
        await update.bot.send_photo(
            chat_id=update.from_user.id,
            photo=photo,
            caption="Сколько тебе лет?",
        )
        return
    elif current_state == ProfileStates.waiting_age.state:
        # MessageFilter пускает сюда фото/стикеры: int(None) падал с TypeError
        age = _parse_age(update.text or "")
        if age is None:
            await update.answer("Возраст должен быть числом.")
            return
        if age < 18:
            await update.answer("Вам должно быть 18+ для использования бота")
            return
        await state.update_data(age=age, city_token=None, city_options=[])
        await state.set_state(ProfileStates.waiting_city)
        photo = FSInputFile("./assets/city.PNG")
        await update.bot.send_photo(
            chat_id=update.from_user.id,
            photo=photo,
            caption=CITY_PROMPT,
            reply_markup=city_keyboard(),
        )
        return
    elif current_state == ProfileStates.waiting_about.state:
        await state.update_data(about=encode_text(update.text, update.entities))
        await state.set_state(ProfileStates.waiting_activity)
        photo = FSInputFile("./assets/hobbies.PNG")
        await update.bot.send_photo(
            chat_id=update.from_user.id,
            photo=photo,
            caption="<b>Твои увлечения и хобби:</b>\n\nКак любишь проводить свободное время? Можно подробно рассказать: какие фильмы нравятся? Что интересно читать/изучать?",
            parse_mode='HTML'
        )
        return
    elif current_state == ProfileStates.waiting_activity.state:
        await state.update_data(activity=encode_text(update.text, update.entities))
        await state.set_state(ProfileStates.waiting_partner)
        photo = FSInputFile("./assets/parnter.PNG")
        await update.bot.send_photo(
            chat_id=update.from_user.id,
            photo=photo,
            caption="<b>Какого партнера видишь рядом с собой?</b> Опиши, что важно",
            parse_mode='HTML'
        )
        return
    elif current_state == ProfileStates.waiting_partner.state:
        data = await state.get_data()
        await state.update_data(partner=encode_text(update.text, update.entities))
        await state.set_state(ProfileStates.waiting_family)
        await update.bot.send_message(
            chat_id=update.from_user.id,
            text="Семейное положение:",
            reply_markup=await _step_keyboard(state, family_status_keyboard(sex=data.get("sex"))),
        )
        return
    elif current_state == ProfileStates.waiting_family.state:
        data = await state.get_data()
        await update.answer(
            "Выберите вариант кнопкой",
            reply_markup=await _step_keyboard(state, family_status_keyboard(sex=data.get("sex"))),
        )
    elif current_state == ProfileStates.waiting_sex.state:
        await update.answer("Укажи свой пол", reply_markup=await _step_keyboard(state, sex_keyboard("sex")))
    elif current_state == ProfileStates.waiting_find_sex.state:
        await update.answer_photo(
            FSInputFile("./assets/find_sex.jpg"),
            caption="Кто тебе интересен?",
            reply_markup=await _step_keyboard(state, find_sex_keyboard()),
        )
    elif current_state == ProfileStates.waiting_anon_terms.state:
        await update.answer(
            "Нажмите «Принял, продолжить» или «Отмена» под информацией.",
            reply_markup=await _step_keyboard(state, anon_terms_keyboard()),
        )
    elif current_state == ProfileStates.waiting_photo.state:
        if not update.photo and not update.video:
            await update.answer("Пожалуйста, отправьте фото или видео. После отправки нажмите кнопку «Готово».")
            return
        data = await state.get_data()
        media_ids = list(data.get("medias", []))
        if update.photo:
            # message.photo отсортирован от меньшего размера к большему:
            # [-1] — максимальное доступное качество, [0] — превью ~90px.
            file_id = update.photo[-1].file_id
        else:
            file_id = update.video.file_id
        media_ids.append(file_id)
        await state.update_data(medias=media_ids)
        if len(media_ids) == 1 and not data.get("edit_mode"):
            await observe("media", update.from_user.id)
        await update.answer("Файл добавлен. Можно отправить еще или нажать «Готово».", reply_markup=await _step_keyboard(state, media_done_keyboard()))
