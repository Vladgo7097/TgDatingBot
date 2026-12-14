"""Атомарная регистрация свайпов и создание мэтча."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from store import Store
from store.analytics import record
from store.models import MatchTable, SwipeTable, UsersTable
from telegram.utilits.metrics import track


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

    if impression_id and not Store.view.belongs(
        impression_id, user_id, target_user_id
    ):
        return False, False, None

    with Store.session_scope() as session:
        viewer_row = session.execute(
            select(UsersTable.consent_version, UsersTable.moderation_status).where(
                UsersTable.user_id == user_id
            )
        ).first()
        if viewer_row is None:
            return False, False, None
        viewer_consent, viewer_status = viewer_row
        if viewer_status == "rejected":
            return False, False, None

        # Старые кнопки могли прийти после удаления/отключения/изменения анкеты.
        # Проверяем target прямо в транзакции свайпа, а не только при показе карточки.
        target = session.execute(
            select(UsersTable).where(UsersTable.user_id == target_user_id)
        ).scalar_one_or_none()
        if (
            not target
            or not target.is_approved
            or not target.is_enabled
            or (target.age or 0) < 18
        ):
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
                target_consent_version=target_consent_version,
            )
            .on_conflict_do_nothing()
            .returning(SwipeTable.id)
        )
        swipe_id = session.execute(swipe_stmt).scalar_one_or_none()
        created = swipe_id is not None
        if created:
            record(session, "like" if action == 1 else "skip", user_id, peer_id=target_user_id)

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

        if action == 1 and reverse is not None and reverse.action == 1:
            first, second = sorted((user_id, target_user_id))
            versions = dict(
                session.execute(
                    select(UsersTable.user_id, UsersTable.profile_version).where(
                        UsersTable.user_id.in_((first, second))
                    )
                ).all()
            )
            match_stmt = (
                pg_insert(MatchTable)
                .values(
                    first_user_id=first,
                    second_user_id=second,
                    first_version=versions.get(first) or 1,
                    second_version=versions.get(second) or 1,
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
