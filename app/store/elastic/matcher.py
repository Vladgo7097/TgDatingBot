"""Rank the first eligible search tier from the current PostgreSQL data."""
import random
import re
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from store import Store
from store.models import UsersTable
from utilits.dt import utc_now


VIEW_DELAY = timedelta(days=7)
SKIP_DELAY = timedelta(days=30)

# Legacy profiles only have a name. Resolve it only when the verified center
# is unambiguous. Never treat a visitor's old location as a city center.
_CANDIDATES = text('''
    WITH centers AS (
        SELECT id, lower(name) AS city, lat, lon FROM "Cities" WHERE country IS NOT NULL
    ), aliases AS (
        SELECT city, id FROM centers
        UNION
        SELECT lower(city), city_id FROM "Users" WHERE city_id IS NOT NULL
    ), names AS (
        SELECT city, min(id) AS id FROM aliases GROUP BY city HAVING count(*) = 1
    ), origin AS (
        SELECT coalesce(CAST(:city_id AS integer), (SELECT id FROM names WHERE city = lower(:city))) AS id
    ), distances AS (
        SELECT c.id, 6371 * acos(least(1.0, greatest(-1.0,
            sin(radians(v.lat)) * sin(radians(c.lat)) +
            cos(radians(v.lat)) * cos(radians(c.lat)) * cos(radians(c.lon - v.lon))
        ))) AS km
        FROM centers c CROSS JOIN origin o JOIN centers v ON v.id = o.id
    ), eligible AS (
        SELECT u.user_id, u.age, u.text, u.created_at,
               abs(u.age - :age) AS gap,
               CASE WHEN o.id IS NULL AND u.city_id IS NULL THEN lower(u.city) = lower(:city)
                    ELSE coalesce(u.city_id, n.id) = o.id END AS local,
               d.km
        FROM "Users" u CROSS JOIN origin o
        LEFT JOIN names n ON u.city_id IS NULL AND n.city = lower(u.city)
        LEFT JOIN distances d ON d.id = coalesce(u.city_id, n.id)
        WHERE u.user_id <> :viewer AND u.is_enabled AND u.is_approved
          AND u.moderation_status = 'approved' AND u.age >= 18
          AND (:expanded OR u.age BETWEEN :age - 10 AND :age + 10)
          AND (:wanted = 'any' OR u.sex = (:wanted = 'male'))
          AND (u.find_sex IN ('any', :my_sex) OR (u.find_sex IS NULL AND u.sex <> :sex))
          AND NOT EXISTS (
              SELECT 1 FROM "Blocks" b WHERE
                (b.user_id = :viewer AND b.blocked_user_id = u.user_id) OR
                (b.blocked_user_id = :viewer AND b.user_id = u.user_id))
          AND NOT EXISTS (
              SELECT 1 FROM "PersistentBlocks" b WHERE
                (b.user_id = :viewer AND b.blocked_user_id = u.user_id) OR
                (b.blocked_user_id = :viewer AND b.user_id = u.user_id))
          AND NOT EXISTS (
              SELECT 1 FROM "Matches" m WHERE m.first_user_id = least(:viewer, u.user_id)
                AND m.second_user_id = greatest(:viewer, u.user_id))
          AND NOT EXISTS (
              SELECT 1 FROM "Views" v WHERE v.user_id = :viewer AND v.target_user_id = u.user_id
                AND v.created_at > :view_cutoff
                AND coalesce(v.target_consent_version, u.consent_version) = u.consent_version)
          AND NOT EXISTS (
              SELECT 1 FROM "Swipes" s WHERE s.user_id = :viewer AND s.target_user_id = u.user_id
                AND (s.action = 1 OR (s.created_at > :skip_cutoff
                     AND coalesce(s.target_consent_version, s.target_version) = u.consent_version)))
    ), tiers AS (
        SELECT *, CASE
            WHEN local AND gap <= 2 THEN 1
            WHEN local AND gap <= 5 THEN 2
            WHEN km <= 25 AND gap <= 5 THEN 3
            WHEN km <= 50 AND gap <= 5 THEN 4
            WHEN km <= 100 AND gap <= 7 THEN 5
            WHEN km <= 200 AND gap <= 10 THEN 6
            WHEN :expanded THEN 7 END AS tier
        FROM eligible
    ), pool AS (
        SELECT * FROM tiers WHERE tier IS NOT NULL
        ORDER BY tier FETCH FIRST 1 ROW WITH TIES
    )
    SELECT p.*,
           (SELECT a.last_activity FROM "UserDailyActivity" a WHERE a.user_id = p.user_id
            ORDER BY a.day DESC LIMIT 1) AS active,
           EXISTS (SELECT 1 FROM "Swipes" s WHERE s.user_id = p.user_id AND s.target_user_id = :viewer
                   AND s.action = 1 AND s.target_consent_version = :version) AS liked
    FROM pool p
''')


def _interests(bio: str) -> set[str]:
    # Structured profiles share the same questions. Compare only the answers.
    answers = []
    for part in bio.split('\n\n'):
        label, _, value = part.partition(':')
        if label.strip() == 'Семейное положение':
            continue
        if label.strip() in ('Сфера деятельности', 'Увлечения и хобби',
                             'Какого партнера хочется встретить', 'Какого партнера хочеться встретить'):
            part = value
        answers.append(part)
    return set(re.findall(r'[^\W\d_]{4,}', ' '.join(answers).casefold().replace('ё', 'е')))


def _score(row, interests: set[str], now: datetime) -> float:
    km = 0 if row.local else row.km
    distance = max(0, 30 - km * 30 / 200) if km is not None else 0
    age = max(0, 20 - 2 * row.gap)
    activity = max(0, 20 - 2 * max(0, (now - row.active).days)) if row.active else 0
    common = min(15, 3 * len(interests & _interests(row.text)))
    recent = max(0, 5 - max(0, (now - row.created_at).days))
    return distance + age + activity + common + 10 * row.liked + recent


def _select_profile(session: Session, viewer_id: int, expanded: bool) -> UsersTable | None:
    viewer = session.scalar(select(UsersTable).where(UsersTable.user_id == viewer_id))
    if not viewer or viewer.moderation_status == "rejected":
        return None
    if viewer.age < 18 or not viewer.is_approved or viewer.moderation_status != 'approved':
        return None
    now = utc_now()
    rows = session.execute(_CANDIDATES, dict(
        viewer=viewer_id, city=viewer.city.strip(), city_id=viewer.city_id, age=viewer.age, sex=viewer.sex,
        wanted=viewer.find_sex or ('female' if viewer.sex else 'male'),
        my_sex='male' if viewer.sex else 'female', version=viewer.consent_version,
        view_cutoff=now - VIEW_DELAY, skip_cutoff=now - SKIP_DELAY, expanded=expanded,
    ), execution_options={'yield_per': 256})
    interests = _interests(viewer.text)
    # Shuffle exact ties without letting randomness override a higher score.
    best = max(rows, key=lambda row: (_score(row, interests, now), random.random()), default=None)
    if best is None:
        return None
    return session.scalar(select(UsersTable).where(UsersTable.user_id == best.user_id))


def find_next_profile(viewer_id: int, *, expanded: bool = False) -> UsersTable | None:
    with Session(Store.engine) as session:
        return _select_profile(session, viewer_id, expanded)


def reserve_next_profile(viewer_id: int, limit: int | None, since: datetime | None, *, expanded: bool):
    """Serialize selection and quota reservation for concurrent taps from the same viewer."""
    with Session(Store.engine, expire_on_commit=False) as session, session.begin():
        Store.view.lock_viewer(session, viewer_id)
        candidate = _select_profile(session, viewer_id, expanded)
        if candidate is None:
            return None, None
        impression = Store.view.reserve_locked(
            session, viewer_id, candidate.user_id, limit, since, candidate.consent_version,
        )
        return candidate, impression
