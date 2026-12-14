"""Атомарная регистрация свайпов и создание мэтча."""

from sqlalchemy import select, and_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from store import Store
from store.analytics import record
from store.elastic.matcher import SKIP_DELAY
from store.models import MatchTable, SwipeTable, UsersTable, ViewTable
from telegram.utilits.metrics import track
from utilits.dt import utc_now


def register_swipe(
    user_id: int,
    target_user_id: int,
    target_version: int,
    action: int,
    impression_id: str | None = None,
    target_consent_version: int | None = None,
    allow_stale_reverse: bool = False,
) -> tuple[bool, bool, int | None]:
    """Возвращает (свайп создан, мэтч создан, ID мэтча).

    Всё делается в одной транзакции. Уникальные индексы в БД защищают
    от повторных свайпов и повторных мэтчей при конкурентных запросах.
    """
    created = False
    matched = False
    match_id = None

    if user_id == target_user_id or Store.block.is_blocked(user_id, target_user_id):
        return False, False, None

    with Store.session_scope() as session:
        # Lock the pair in the same order for simultaneous reciprocal likes.
        pair = {u.user_id: u for u in session.scalars(
            select(UsersTable).where(UsersTable.user_id.in_((user_id, target_user_id)))
            .order_by(UsersTable.user_id).with_for_update()
        )}
        viewer = pair.get(user_id)
        if viewer is None or viewer.age < 18:
            return False, False, None
        viewer_consent, viewer_status = viewer.consent_version, viewer.moderation_status
        if viewer_status == "rejected":
            return False, False, None

        # Старые кнопки могли прийти после удаления/отключения/изменения анкеты.
        # Проверяем target прямо в транзакции свайпа, а не только при показе карточки.
        target = pair.get(target_user_id)
        if (
            not target
            or not target.is_approved
            or not target.is_enabled
            or target.moderation_status != 'approved'
            or target.profile_version != target_version
            or target_consent_version not in (None, target.consent_version)
            or (target.age or 0) < 18
        ):
            return False, False, None

        impression = None
        if impression_id:
            impression = session.scalar(select(ViewTable).where(
                ViewTable.impression_id == impression_id, ViewTable.user_id == user_id,
                ViewTable.target_user_id == target_user_id,
            ))
            if not impression or impression.target_consent_version != target.consent_version:
                return False, False, None
            if session.scalar(select(SwipeTable.id).where(SwipeTable.impression_id == impression_id)):
                return False, False, None

        # Вставляем свайп только после всех проверок: session_scope коммитит
        # транзакцию и при раннем return, поэтому свайп к невалидной цели
        # иначе оставался в БД и сжигал дневную квоту лайков.
        swipe_stmt = (
            pg_insert(SwipeTable)
            .values(
                user_id=user_id,
                target_user_id=target_user_id,
                target_version=target_version,
                action=action,
                impression_id=impression_id,
                target_consent_version=target.consent_version,
                created_at=utc_now(),
            )
        )
        if impression is not None:
            # A new impression after an expired skip can receive a new reaction.
            # Old buttons and duplicate callbacks cannot change the current choice.
            swipe_stmt = swipe_stmt.on_conflict_do_update(
                index_elements=[SwipeTable.user_id, SwipeTable.target_user_id, SwipeTable.target_version],
                set_={key: swipe_stmt.excluded[key] for key in (
                    'action', 'impression_id', 'target_consent_version', 'created_at'
                )},
                where=and_(SwipeTable.action == 0, SwipeTable.impression_id.is_distinct_from(impression_id),
                           SwipeTable.created_at <= impression.created_at - SKIP_DELAY),
            )
        else:
            swipe_stmt = swipe_stmt.on_conflict_do_nothing()
        swipe_id = session.execute(swipe_stmt.returning(SwipeTable.id)).scalar_one_or_none()
        created = swipe_id is not None
        if not created:
            return False, False, None
        record(session, "like" if action == 1 else "skip", user_id, peer_id=target_user_id)
        if action == 0:
            return True, False, None

        # Встречный лайк должен относиться к текущей версии согласия инициатора.
        # Из очереди лайков пользователь явно подтверждает даже обновлённую анкету.
        reverse_query = select(SwipeTable).where(
            SwipeTable.user_id == target_user_id,
            SwipeTable.target_user_id == user_id,
            SwipeTable.action == 1,
        )
        if not allow_stale_reverse:
            reverse_query = reverse_query.where(
                SwipeTable.target_consent_version == viewer_consent
            )
        # Пользователь мог лайкнуть несколько версий анкеты — берём последний лайк,
        # иначе scalar_one_or_none() упадёт с MultipleResultsFound.
        reverse = session.execute(
            reverse_query.order_by(SwipeTable.created_at.desc())
        ).scalars().first()

        if reverse is not None:
            first, second = sorted((user_id, target_user_id))
            match_stmt = (
                pg_insert(MatchTable)
                .values(
                    first_user_id=first,
                    second_user_id=second,
                    first_version=pair[first].profile_version,
                    second_version=pair[second].profile_version,
                )
                .on_conflict_do_nothing()
                .returning(MatchTable.id)
            )
            match_id = session.execute(match_stmt).scalar_one_or_none()
            matched = match_id is not None
            if matched:
                record(session, "match", first, peer_id=second)

    if matched:
        track("match_created")

    return created, matched, match_id
