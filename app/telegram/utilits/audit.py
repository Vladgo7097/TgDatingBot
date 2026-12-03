"""Журнал административных действий (без платёжных секретов и персональных данных)."""

from store import Store


def log_admin_action(
    actor_id: int,
    action: str,
    target_id: int | None = None,
    details: str | None = None,
) -> None:
    Store.admin_action.log(
        actor_id=actor_id,
        action=action,
        target_id=target_id,
        details=details,
    )
