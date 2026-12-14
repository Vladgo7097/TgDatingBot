from functools import lru_cache
from io import BytesIO

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from store import Store
from store.reports import PERIODS, STAGES, load, local

PAGES = {
    "home": "📊 Обзор", "trend": "📈 Динамика", "audience": "👥 Аудитория",
    "dating": "❤️ Знакомства", "funnel": "🎯 Воронка", "geo": "🌍 Города",
    "retention": "🔁 Удержание", "moderation": "🛡 Модерация",
    "system": "⚙️ Система", "money": "⭐ Финансы",
}


def keyboard(page, period, owner=False, subscribed=False):
    def button(label, action, selected=False):
        return InlineKeyboardButton(text=("✓ " if selected else "") + label, callback_data=action)

    periods = [button(label, f"stats:{page}:{key}", key == period) for key, label in PERIODS.items()]
    rows = [periods[:3], periods[3:]]
    if page == "personal":
        rows.append([button("← Моя анкета", "user:main_menu:myprofile")])
    else:
        pages = [button(title, f"stats:{key}:{period}", key == page)
                 for key, title in PAGES.items() if owner or key != "money"]
        rows.extend(pages[i:i + 2] for i in range(0, len(pages), 2))
        if owner:
            action = "unsubscribe" if subscribed else "subscribe"
            rows.append([button("🔕 Отключить отчёт" if subscribed else "🔔 Отчёт в 09:00",
                                f"stats:{action}:{period}")])
        rows.append([button("🔄 Обновить", f"stats:{page}:{period}"), button("← Панель", "admin:panel:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def rate(n, total):
    return f"{n / total:.1%}" if total else "—"


def render(page, period, data, owner=False):
    if page == "personal":
        views, seen, likes, received, matches, active = data
        return "\n".join([
            f"📊 Моя статистика · {PERIODS[period]}", "",
            f"👀 Показов вашей анкеты   {seen}", f"❤️ Получено лайков   {received}",
            f"💞 Новых мэтчей   {matches}", "", f"Вы посмотрели анкет   {views}",
            f"Вы поставили лайков   {likes}", "", f"Активных мэтчей сейчас   {active}",
        ])
    lines = [f"{PAGES[page]} · {PERIODS[period]}", f"{local(data['now']):%d.%m.%Y %H:%M} · Киев"]
    since = data["since"]
    if data["lo"] < since:
        lines.append(f"Сбор событий с {local(since):%d.%m.%Y %H:%M}")
    if data["hi"] <= since and page != "moderation":
        return "\n".join(lines + ["", "За этот период ещё нет истории."])
    c = data.get("counts")
    if page in ("home", "audience"):
        starts, profiles, enabled, male, female, pending = data["people"]
        day, week, month, online = data["active"]
        lines += ["", "Сейчас", f"Участников с /start   {starts}", f"Анкет   {profiles}  ·  доступно   {enabled}",
                  f"Активны за 15 минут   {online}", "", f"Активны за период   {data['period_active']}"]
    if page == "home":
        previous = data.get("previous")
        for kind, title in [("start", "Новые участники"), ("profile", "Новые анкеты"),
                            ("deleted", "Удалённые анкеты"), ("view", "Показы"), ("like", "Лайки"),
                            ("match", "Мэтчи"), ("contacts", "Обмены контактами")]:
            delta = f"  ({c[kind]-previous[kind]:+d})" if previous is not None else ""
            lines.append(f"{title}   {c[kind]}{delta}")
        if previous is not None:
            lines.append("В скобках изменение к предыдущему периоду.")
        if owner:
            lines += ["", f"⭐ {c['purchase']} покупок  ·  {c['purchase_sum']} Stars"]
        lines += ["", f"Сейчас на модерации   {pending}"]
    elif page == "audience":
        lines += ["", "Активность на сегодня", f"День / 7 дней / 30 дней   {day} / {week} / {month}",
                  f"DAU / MAU   {rate(day, month)}", "", "Все текущие анкеты",
                  f"Мужчины   {male}  ·  Женщины   {female}"]
        lines.extend(f"{band} лет   {count}  ·  {rate(count, profiles)}" for band, count in data["ages"])
        lines += ["", "Первые запуски по меткам за период"]
        lines.extend(f"{name}   {count}" for name, count in data["sources"] or [("Всего", 0)])
    elif page == "dating":
        lines += ["", f"Показы анкет   {c['view']}", f"Лайки   {c['like']}  ·  Пропуски   {c['skip']}",
                  f"Положительных реакций   {rate(c['like'], c['like'] + c['skip'])}", "",
                  f"Новых пар   {c['match']}", f"Пар с анонимной анкетой, где оба согласились   {c['confirmed']}",
                  f"Отправлено обоим   {c['contacts']}", f"Ошибок обмена   {c['contact_error']}", "",
                  f"Пустая выдача   {c['empty']} раз у {c['empty_users']} чел.",
                  f"Достигли лимита   {c['paywall_users']} чел."]
    elif page == "funnel":
        steps = data["steps"]
        lines += ["", "Первый запуск за период, дальнейшие шаги по порядку до сегодня.", ""]
        lines.extend(f"{name}   {value}  ·  {rate(value, steps[0])}" for name, value in zip(STAGES.values(), steps))
        if steps[0]:
            drop, i = max((a-b, i) for i, (a,b) in enumerate(zip(steps, steps[1:])))
            if drop:
                lines += ["", f"Наибольшая потеря после «{list(STAGES.values())[i]}» — {drop} чел."]
    elif page == "retention":
        lines += ["", "Из впервые запустивших бота за период вернулись в указанный день", ""]
        lines.extend(f"D{n}   {active} из {total}  ·  {rate(active, total)}" if total else f"D{n}   Нет данных"
                     for n, total, active in data["retention"])
        lines += ["", "Учитываются только завершённые дни по Киеву."]
    elif page == "geo":
        lines += ["", "Город · доступно сейчас · доля пустых выдач", ""]
        for name, count, empty, total in data["cities"]:
            lines.append(f"{' '.join(name.split())[:45]}   {count}  ·  {rate(empty, total)}")
        lines.append("\nПо текущему городу анкеты. Лимиты исключены.")
    elif page == "money":
        lines += ["", f"Получено   {c['purchase_sum']} ⭐", f"Возвраты   {c['refund_sum']} ⭐",
                  f"Итого   {c['purchase_sum']-c['refund_sum']} ⭐", "",
                  f"Покупок   {c['purchase']}  ·  Покупателей   {c['purchase_users']}",
                  f"Купили после лимита   {data['converted']} из {c['paywall_users']}",
                  f"Действующих подписок сейчас   {data['subscribers']}", ""]
        names = {"sub": "Подписка", "sub_auto": "Автопродление", "anon": "Анонимная анкета"}
        lines.extend(f"{names.get(kind, 'Другие')}   {count}  ·  {amount} ⭐" for kind, count, amount in data["payments"])
    elif page == "moderation":
        new, claimed, complaints, reviewed, failed, pending = data["queue"]
        lines += ["", f"Жалоб на анкеты за период   {complaints}", f"Проверено ИИ   {reviewed}", "",
                  "Сейчас", f"В очереди жалоб   {new}", f"В работе   {claimed}",
                  f"Ошибок ИИ   {failed}", f"Анкет на проверке   {pending}"]
    elif page == "system":
        waiting, failed = data["outbox"]
        lines += ["", f"Ошибки обмена контактами   {c['contact_error']}",
                  f"Блокировали бота   {c['blocked']} раз", f"Разблокировали   {c['unblocked']} раз",
                  "", f"Синхронизация сейчас   {waiting} в очереди  ·  {failed} ошибок", "", "Счётчики за всё время"]
        lines.extend(f"{k}   {v}" for k,v in sorted(Store.metrics.get_all().items()))
    elif page == "trend":
        lines += ["", "Запуски · анкеты · мэтчи · обмены контактами"]
        fmt = {"hour": "%H:%M", "day": "%d.%m", "month": "%m.%y"}[data["grain"]]
        lines.extend(f"{stamp:{fmt}}    {a}  ·  {b}  ·  {m}  ·  {d}" for stamp,a,b,m,d in data["buckets"])
        if len(data["buckets"]) == 31 and period == "all":
            lines.append("Последние 31 месяц")
    return "\n".join(lines)


def chart(data):
    return _draw_chart(data["grain"], tuple(tuple(row) for row in data["buckets"]))


@lru_cache(maxsize=12)
def _draw_chart(grain, rows):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (960, 800), "#101521")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 24)
    except OSError:
        font = ImageFont.truetype("arial.ttf", 24)
    fmt = {"hour": "%H:%M", "day": "%d.%m", "month": "%m.%y"}[grain]
    colors = ["#72ADFF", "#46DEC1", "#BE99FF", "#FF86AA"]
    for i, name in enumerate(["Первые запуски", "Новые анкеты", "Мэтчи", "Обмены контактами"]):
        y = i * 190 + 12
        values = [row[i+1] for row in rows]
        peak = max(values)
        draw.rounded_rectangle((16,y,944,y+176), radius=16, fill="#1B2333")
        draw.text((38,y+12), f"{name}   {sum(values)}", fill=colors[i], font=font)
        draw.text((920,y+12), f"Пик   {peak}", anchor="ra", fill="#CBD5E1", font=font)
        step = 880 / len(rows)
        for j, value in enumerate(values):
            x = 40 + step * (j + .5)
            w = min(32, step * .35)
            height = round(100 * value / peak) if peak else 0
            draw.rectangle((x-w,y+152-height,x+w,y+153), fill=colors[i] if value else "#56647D")
    draw.text((36,762), format(rows[0][0],fmt), font=font)
    draw.text((920,762), format(rows[-1][0],fmt), font=font, anchor="ra")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def screen(page, period, owner=False, user_id=None):
    with Store.engine.connect() as conn:
        data = load(conn, page, period, user_id=user_id)
    picture = chart(data) if page == "trend" and data["buckets"] else None
    return render(page, period, data, owner), picture
