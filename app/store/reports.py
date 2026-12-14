"""Read-only Telegram statistics. All timestamp ranges are half-open UTC."""
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from store.analytics import KYIV
from utilits.dt import utc_now

PERIODS = {"today": "Сегодня", "yesterday": "Вчера", "7d": "7 дней",
           "30d": "30 дней", "month": "Месяц", "all": "Всё время"}
STAGES = {"start": "Первый запуск", "consent": "Приняли условия",
          "registration": "Начали анкету", "media": "Добавили фото или видео",
          "profile": "Создали анкету", "view": "Посмотрели анкету",
          "like": "Поставили лайк", "match": "Получили мэтч", "contacts": "Обменялись контактами"}


def local(stamp):
    return stamp.replace(tzinfo=timezone.utc).astimezone(KYIV)


def bounds(period, now):
    if period not in PERIODS:
        raise ValueError(period)
    today = local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    start = {"today": today, "yesterday": today - timedelta(days=1),
             "7d": today - timedelta(days=6), "30d": today - timedelta(days=29),
             "month": today.replace(day=1), "all": today.replace(year=1970, month=1, day=1)}[period]
    end = today if period == "yesterday" else local(now)
    return tuple(t.astimezone(timezone.utc).replace(tzinfo=None) for t in (start, end))


def funnel(conn, params):
    # Each step requires the preceding one, including when the user was the
    # second participant in a match. Follow the selected cohort through now.
    query = '''WITH people AS (
        SELECT user_id, kind, created_at FROM "AnalyticsEvents"
        WHERE created_at >= :lo AND created_at < :now AND user_id IS NOT NULL
        UNION ALL
        SELECT peer_id, kind, created_at FROM "AnalyticsEvents"
        WHERE created_at >= :lo AND created_at < :now AND peer_id IS NOT NULL
          AND kind IN ('match','contacts')
    ), step0 AS (
        SELECT user_id, created_at AS reached FROM people WHERE kind='start' AND created_at < :hi
    )'''
    for i, kind in enumerate(list(STAGES)[1:], 1):
        query += f''', step{i} AS (
            SELECT p.user_id, min(p.created_at) AS reached FROM people p
            JOIN step{i-1} s ON p.user_id=s.user_id AND p.created_at >= s.reached
            WHERE p.kind='{kind}' GROUP BY p.user_id)'''
    query += " SELECT " + ", ".join(f"(SELECT count(*) FROM step{i})" for i in range(len(STAGES)))
    return conn.execute(text(query), params).one()


def load(conn, page, period, now=None, user_id=None):
    now = now or utc_now()
    lo, hi = bounds(period, now)
    params = dict(lo=lo, hi=hi, now=now, uid=user_id, today=local(now).date())

    def rows(sql):
        return conn.execute(text(sql), params).all()

    def one(sql):
        return conn.execute(text(sql), params).one()

    if page == "personal":
        return one('''SELECT
            (SELECT count(*) FROM "Views" WHERE user_id=:uid AND created_at>=:lo AND created_at<:hi),
            (SELECT count(*) FROM "Views" WHERE target_user_id=:uid AND created_at>=:lo AND created_at<:hi),
            (SELECT count(*) FROM "Swipes" WHERE user_id=:uid AND action=1 AND created_at>=:lo AND created_at<:hi),
            (SELECT count(*) FROM "Swipes" WHERE target_user_id=:uid AND action=1 AND created_at>=:lo AND created_at<:hi),
            count(*) FILTER (WHERE created_at>=:lo AND created_at<:hi),
            count(*) FILTER (WHERE is_active) FROM "Matches" WHERE first_user_id=:uid OR second_user_id=:uid''')

    since = one('''SELECT min(created_at) FROM "AnalyticsEvents" WHERE kind='collection_started' ''')[0] or now
    result = dict(now=now, since=since, lo=lo, hi=hi)
    if page in ("home", "audience"):
        result["people"] = one('''SELECT (SELECT count(*) FROM "BotStarts"), count(*),
            count(*) FILTER (WHERE is_enabled AND is_approved AND moderation_status='approved'),
            count(*) FILTER (WHERE sex), count(*) FILTER (WHERE NOT sex),
            count(*) FILTER (WHERE moderation_status='pending') FROM "Users"''')
        result["active"] = one('''SELECT count(DISTINCT user_id) FILTER (WHERE day=:today),
            count(DISTINCT user_id) FILTER (WHERE day>=CAST(:today AS date)-6), count(DISTINCT user_id),
            count(DISTINCT user_id) FILTER (WHERE last_activity>=CAST(:now AS timestamp)-interval '15 minutes')
            FROM "UserDailyActivity" WHERE day>=CAST(:today AS date)-29''')
        result["period_active"] = one('''SELECT count(DISTINCT user_id) FROM "UserDailyActivity"
            WHERE created_at>=:lo AND created_at<:hi''')[0]
    if page in ("home", "dating", "money", "system"):
        counts = Counter()
        for kind, count, amount, people in rows('''SELECT kind,count(*),sum(amount),count(DISTINCT user_id)
            FROM "AnalyticsEvents" WHERE created_at>=:lo AND created_at<:hi GROUP BY kind'''):
            counts[kind] = count
            counts[kind + "_sum"] = amount
            counts[kind + "_users"] = people
        result["counts"] = counts
    if page == "home" and period != "all":
        # Compare identical local clock intervals, even across daylight saving changes.
        days = (local(hi).date() - local(lo).date()).days + int(period != "yesterday")
        params["previous"] = (local(lo) - timedelta(days=days)).astimezone(timezone.utc).replace(tzinfo=None)
        params["until"] = (local(hi) - timedelta(days=days)).astimezone(timezone.utc).replace(tzinfo=None)
        if params["previous"] >= since:
            result["previous"] = Counter(dict(rows('''SELECT kind,count(*) FROM "AnalyticsEvents"
                WHERE created_at>=:previous AND created_at<:until GROUP BY kind''')))
    if page == "audience":
        result["ages"] = rows('''SELECT CASE WHEN age<21 THEN '18–20' WHEN age<=25 THEN '21–25'
            WHEN age<=30 THEN '26–30' WHEN age<=40 THEN '31–40' ELSE '41+' END AS band, count(*)
            FROM "Users" WHERE age>=18 GROUP BY band ORDER BY band''')
        result["sources"] = rows('''SELECT coalesce(source,'Без метки'),count(*) FROM "AnalyticsEvents"
            WHERE kind='start' AND created_at>=:lo AND created_at<:hi GROUP BY 1 ORDER BY 2 DESC LIMIT 8''')
    elif page == "funnel":
        result["steps"] = funnel(conn, params)
    elif page == "retention":
        result["retention"] = rows('''WITH cohort AS (
            SELECT user_id, ((created_at AT TIME ZONE 'UTC') AT TIME ZONE 'Europe/Kyiv')::date AS day
            FROM "AnalyticsEvents" WHERE kind='start' AND created_at>=:lo AND created_at<:hi AND user_id IS NOT NULL)
            SELECT n,count(c.user_id),count(a.user_id) FROM (VALUES (1),(7),(30)) AS d(n)
            LEFT JOIN cohort c ON c.day+n<:today
            LEFT JOIN "UserDailyActivity" a ON a.user_id=c.user_id AND a.day=c.day+n GROUP BY n ORDER BY n''')
    elif page == "geo":
        result["cities"] = rows('''WITH activity AS (
            SELECT user_id,count(*) FILTER (WHERE kind='empty') AS empty,count(*) AS attempts
            FROM "AnalyticsEvents" WHERE created_at>=:lo AND created_at<:hi
              AND (kind='empty' OR (kind='view' AND source='search')) GROUP BY user_id)
            SELECT u.city,count(*),sum(a.empty),sum(a.attempts) FROM "Users" u
            LEFT JOIN activity a USING (user_id) WHERE u.is_enabled AND u.is_approved AND u.moderation_status='approved'
            GROUP BY u.city ORDER BY 2 DESC,1 LIMIT 15''')
    elif page == "money":
        result["payments"] = rows('''SELECT source,count(*),sum(amount) FROM "AnalyticsEvents"
            WHERE kind='purchase' AND created_at>=:lo AND created_at<:hi GROUP BY source ORDER BY 3 DESC LIMIT 10''')
        result["subscribers"] = one('''SELECT count(*) FROM "Users" WHERE expire_subscription_date>:now''')[0]
        result["converted"] = one('''SELECT count(DISTINCT p.user_id) FROM "AnalyticsEvents" p
            WHERE p.kind='purchase' AND p.source IN ('sub','sub_auto') AND p.created_at>=:lo AND p.created_at<:hi AND EXISTS (
              SELECT 1 FROM "AnalyticsEvents" w WHERE w.kind='paywall' AND w.user_id=p.user_id
              AND w.created_at>=:lo AND w.created_at<=p.created_at)''')[0]
    elif page == "moderation":
        result["queue"] = one('''SELECT count(*) FILTER (WHERE status=0), count(*) FILTER (WHERE status=1),
            count(*) FILTER (WHERE created_at>=:lo AND created_at<:hi),
            count(*) FILTER (WHERE ai_reviewed_at>=:lo AND ai_reviewed_at<:hi),
            count(*) FILTER (WHERE ai_status='failed'),
            (SELECT count(*) FROM "Users" WHERE moderation_status='pending')
            FROM "Complaints" WHERE complaint_type=1''')
    elif page == "trend":
        grain = "hour" if period in ("today", "yesterday") else "month" if period == "all" else "day"
        result["grain"] = grain
        # Hourly buckets must follow elapsed time, including both occurrences of
        # the same local hour in autumn. Days and months follow Kyiv's calendar.
        params.update(grain=grain, first=max(since, lo), zone='UTC' if grain == 'hour' else 'Europe/Kyiv')
        result["buckets"] = rows('''WITH totals AS (
            SELECT date_trunc(:grain,(created_at AT TIME ZONE 'UTC') AT TIME ZONE :zone) AS bucket,
              count(*) FILTER (WHERE kind='start') AS starts, count(*) FILTER (WHERE kind='profile') AS profiles,
              count(*) FILTER (WHERE kind='match') AS matches, count(*) FILTER (WHERE kind='contacts') AS contacts
            FROM "AnalyticsEvents" WHERE created_at>=:first AND created_at<:hi GROUP BY 1)
            SELECT bucket, coalesce(starts,0),coalesce(profiles,0),coalesce(matches,0),coalesce(contacts,0)
            FROM generate_series(date_trunc(:grain,(CAST(:first AS timestamp) AT TIME ZONE 'UTC') AT TIME ZONE :zone),
              ((CAST(:hi AS timestamp)-interval '1 microsecond') AT TIME ZONE 'UTC') AT TIME ZONE :zone,
              CAST('1 ' || :grain AS interval)) AS series(bucket) LEFT JOIN totals USING(bucket)
            ORDER BY bucket DESC LIMIT 31''')[::-1]
        if grain == 'hour':
            result['buckets'] = [(local(stamp), *values) for stamp, *values in result['buckets']]
    elif page == "system":
        result["outbox"] = one('''SELECT count(*) FILTER (WHERE status='pending'),
            count(*) FILTER (WHERE status='failed') FROM "Outbox"''')
    return result
