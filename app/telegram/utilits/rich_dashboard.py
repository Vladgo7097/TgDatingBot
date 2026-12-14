"""Native Telegram statistics cards, including controls and the trend image."""
import asyncio

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
    InputRichBlockButtons, InputRichBlockDetails, InputRichBlockDivider,
    InputRichBlockFooter, InputRichBlockParagraph, InputRichBlockPhoto,
    InputRichBlockSectionHeading, InputRichBlockTable, InputRichMessage,
    RichBlockTableCell, RichMessageButton,
)

from store import Store
from store.reports import PERIODS, STAGES, load, local
from telegram.utilits.dashboard import PAGES, chart, keyboard, rate, render
from telegram.utilits.tg_safe import safe_delete


def number(value):
    return f"{value:,}".replace(",", "\u202f") if isinstance(value, int) else str(value)


def table(headers, rows):
    cells = [[RichBlockTableCell(
        text=number(value), align="right" if col else "left", valign="middle",
        is_header=True if i == 0 else None,
    ) for col, value in enumerate(row)] for i, row in enumerate([headers, *rows])]
    return InputRichBlockTable(cells=cells, is_compact=True, is_striped=True)


def metrics(title, *rows):
    return table((title, "Всего"), rows)


def details(title, *blocks):
    return InputRichBlockDetails(summary=title, blocks=list(blocks))


def content(page, period, data, owner):
    if page == "personal":
        views, seen, likes, received, matches, active = data
        yield metrics("Ваша анкета", ("👀 Показы", seen), ("❤️ Получено лайков", received),
                      ("💞 Новые мэтчи", matches))
        yield metrics("Ваши действия", ("Просмотрено анкет", views), ("Поставлено лайков", likes))
        yield InputRichBlockParagraph(text=f"Активных мэтчей сейчас — {number(active)}")
        return

    if data["hi"] <= data["since"] and page != "moderation":
        yield InputRichBlockParagraph(text="За этот период ещё нет истории.")
        return
    c = data.get("counts")
    if page in ("home", "audience"):
        starts, profiles, enabled, male, female, pending = data["people"]
        day, week, month, online = data["active"]
        current = metrics("Сейчас", ("Участники с /start", starts), ("Все анкеты", profiles),
                          ("Доступны в поиске", enabled), ("Активны за 15 мин", online),
                          ("На модерации", pending))
        yield InputRichBlockParagraph(text=f"Активных за период — {number(data['period_active'])}")
    if page == "home":
        previous = data.get("previous")
        headers = ("За период", "Всего", "Δ") if previous is not None else ("За период", "Всего")
        rows = []
        for kind, title in [("start", "Новые участники"), ("profile", "Новые анкеты"),
                            ("deleted", "Удалено анкет"), ("view", "Показы"), ("like", "Лайки"),
                            ("match", "Мэтчи"), ("contacts", "Обмены контактами")]:
            row = [title, c[kind]]
            if previous is not None:
                delta = c[kind] - previous[kind]
                row.append(f"{delta:+d}" if delta else "0")
            rows.append(row)
        yield table(headers, rows)
        if previous is not None:
            yield InputRichBlockFooter(text="Δ — изменение к предыдущему периоду")
        if owner:
            yield InputRichBlockParagraph(text=f"⭐ Получено {number(c['purchase_sum'])} Stars  ·  Покупок {number(c['purchase'])}")
        yield details(f"👥 Аудитория сейчас · {number(enabled)} анкет в поиске", current)
    elif page == "audience":
        yield current
        yield metrics("Активность на сегодня", ("За день", day), ("За 7 дней", week),
                      ("За 30 дней", month), ("DAU / MAU", rate(day, month)))
        demographics = [InputRichBlockParagraph(text=f"Мужчины {number(male)} · Женщины {number(female)}")]
        if data["ages"]:
            demographics.append(table(("Возраст", "Анкет", "Доля"), [
                (band, n, rate(n, profiles)) for band, n in data["ages"]]))
        yield details("Пол и возраст", *demographics)
        yield details("Источники первых запусков", metrics("Метка", *(data["sources"] or [("Запусков", 0)])))
    elif page == "dating":
        yield metrics("Реакции", ("Показы анкет", c['view']), ("Лайки", c['like']), ("Пропуски", c['skip']),
                      ("Доля лайков", rate(c['like'], c['like'] + c['skip'])))
        yield metrics("Знакомства", ("Новые пары", c['match']), ("Раскрытие по согласию", c['confirmed']),
                      ("Контакты отправлены обоим", c['contacts']), ("Ошибки отправки", c['contact_error']))
        yield details("Ограничения поиска", metrics("Поиск", ("Пустые выдачи", c['empty']),
                      ("Не нашли анкет, чел.", c['empty_users']), ("Достигли лимита, чел.", c['paywall_users'])))
    elif page == "funnel":
        steps = data["steps"]
        yield table(("Этап", "Чел.", "Доля"), [(name, n, rate(n, steps[0])) for name, n in zip(STAGES.values(), steps)])
        drop, i = max((a-b, i) for i, (a, b) in enumerate(zip(steps, steps[1:])))
        if drop:
            yield InputRichBlockParagraph(text=f"Больше всего ушло после этапа «{list(STAGES.values())[i]}» — {drop} чел.")
        yield InputRichBlockFooter(text="Первый запуск за период, следующие шаги по порядку до сегодня.")
    elif page == "retention":
        yield InputRichBlockParagraph(text="Сколько новых участников вернулись в указанный день после запуска")
        yield table(("День", "Вернулись", "Доля"), [(f"D{n}", f"{active} из {total}" if total else "Нет данных", rate(active, total))
                                               for n, total, active in data["retention"]])
        yield InputRichBlockFooter(text="Учитываются только завершённые дни по Киеву.")
    elif page == "geo":
        if data["cities"]:
            yield table(("Город", "Анкет", "Нет выдачи"), [(" ".join(name.split())[:45] or "—", count, rate(empty, total))
                                                       for name, count, empty, total in data["cities"]])
        else:
            yield InputRichBlockParagraph(text="В поиске пока нет анкет.")
        yield InputRichBlockFooter(text="Анкеты по текущему городу. Доля пустых выдач за период без учёта лимитов.")
    elif page == "money" and owner:
        yield metrics("Баланс", ("Получено", c['purchase_sum']), ("Возвраты", c['refund_sum']),
                      ("Итого ⭐", c['purchase_sum']-c['refund_sum']))
        yield metrics("Покупки", ("Транзакции", c['purchase']), ("Покупатели", c['purchase_users']),
                      ("Купили после лимита", f"{data['converted']} из {c['paywall_users']}"),
                      ("Подписки сейчас", data['subscribers']))
        names = {"sub": "Подписка", "sub_auto": "Автопродление", "anon": "Анонимная анкета"}
        if data["payments"]:
            yield details("По видам покупок", table(("Вид", "Кол-во", "Stars"), [
                (names.get(kind, 'Другие'), count, amount) for kind, count, amount in data["payments"]]))
    elif page == "moderation":
        new, claimed, complaints, reviewed, failed, pending = data["queue"]
        yield metrics("За период", ("Жалобы на анкеты", complaints), ("Проверено ИИ", reviewed))
        yield metrics("Сейчас", ("Жалобы в очереди", new), ("В работе", claimed),
                      ("Ошибки ИИ", failed), ("Анкеты на проверке", pending))
    elif page == "system":
        waiting, failed = data["outbox"]
        yield metrics("За период", ("Ошибки обмена", c['contact_error']), ("Блокировки бота", c['blocked']),
                      ("Разблокировки", c['unblocked']))
        yield metrics("Синхронизация", ("В очереди", waiting), ("Ошибки", failed))
        counters = sorted(Store.metrics.get_all().items())
        if counters:
            yield details("Счётчики за всё время", metrics("Событие", *counters))
    elif page == "trend" and data["buckets"]:
        fmt = {"hour": "%H:%M", "day": "%d.%m", "month": "%m.%y"}[data["grain"]]
        picture = BufferedInputFile(chart(data), filename="stats.png")
        yield InputRichBlockPhoto(photo=InputMediaPhoto(media=picture))
        rows = [(stamp.strftime(fmt), a, b, m, d) for stamp, a, b, m, d in data["buckets"]]
        yield details("Данные графика", table(("Час" if data["grain"] == "hour" else "Дата", "Старт", "Анкеты", "Пары", "Обмен"), rows))
        if len(rows) == 31 and period == "all":
            yield InputRichBlockFooter(text="Последние 31 месяц")


def controls(row):
    return InputRichBlockButtons(align="center", buttons=[
        RichMessageButton(text=button.text.removeprefix("✓ "), callback_data=button.callback_data,
                          style="primary" if button.text.startswith("✓ ") else None)
        for button in row
    ])


def build_card(page, period, data, markup, *, owner=False, daily=False):
    title = "📊 Моя статистика" if page == "personal" else PAGES[page]
    if daily:
        title = f"📊 Итоги за {local(data['lo']):%d.%m.%Y}"
    else:
        title = f"{title} · {PERIODS[period]}"
    blocks = [InputRichBlockSectionHeading(text=title, size=2)]
    rows = markup.inline_keyboard
    if not daily:
        blocks.extend(controls(row) for row in rows[:2])
    blocks.extend(content(page, period, data, owner))
    if page != "personal":
        stamp = f"Обновлено {local(data['now']):%d.%m в %H:%M} · Киев"
        if data["lo"] < data["since"]:
            stamp += f"\nСбор событий с {local(data['since']):%d.%m.%Y %H:%M}"
        blocks.append(InputRichBlockFooter(text=stamp))
    blocks.append(InputRichBlockDivider())
    if not daily and page != "personal":
        sections = [controls(row) for row in rows[2:-1]]
        blocks.append(InputRichBlockDetails(summary="Разделы статистики", blocks=sections, is_open=page == "home"))
    blocks.append(controls(rows[-1]))
    return InputRichMessage(blocks=blocks, skip_entity_detection=True)


def prepare(page, period, owner, subscribed, daily, user_id):
    if page == "money" and not owner:
        raise PermissionError("Finance requires a private owner chat")
    if daily:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📊 Открыть статистику", callback_data="stats:home:yesterday")
        ]])
    else:
        markup = keyboard(page, period, owner, subscribed)
    with Store.engine.connect() as conn:
        data = load(conn, page, period, user_id=user_id)
    return build_card(page, period, data, markup, owner=owner, daily=daily), markup, data


async def show_dashboard(bot, chat_id, page, period, *, message_id=None, owner=False,
                         subscribed=False, daily=False, user_id=None):
    card, markup, data = await asyncio.to_thread(
        prepare, page, period, owner, subscribed, daily, user_id
    )
    if message_id is not None:
        try:
            await bot.edit_message_text(chat_id=chat_id, message_id=message_id, rich_message=card)
            return message_id
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return message_id
    try:
        sent = await bot.send_rich_message(chat_id=chat_id, rich_message=card)
    except TelegramBadRequest:
        # Keep all actions usable if this Bot API server rejects a rich block.
        text = await asyncio.to_thread(render, page, period, data, owner)
        sent = await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)
    if message_id is not None:
        await safe_delete(bot, chat_id, message_id)
    return sent.message_id
