"""Журнал административных действий (без платёжных секретов и персональных данных)."""

import asyncio
from functools import partial

from store import Store


async def run_sync(func, /, *args, **kwargs):
    """Run synchronous IO without abandoning an executing thread on cancellation.

    The application bounds its default executor. Callers must also configure IO
    timeouts: cancelling a Python future cannot interrupt a database/socket call.
    """
    task = asyncio.create_task(asyncio.to_thread(partial(func, *args, **kwargs)))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
        except Exception:
            if cancelled:
                raise asyncio.CancelledError from None
            raise
    if cancelled:
        raise asyncio.CancelledError
    return result


async def log_admin_action(
    actor_id: int,
    action: str,
    target_id: int | None = None,
    details: str | None = None,
) -> None:
    await run_sync(
        Store.admin_action.log,
        actor_id=actor_id,
        action=action,
        target_id=target_id,
        details=details,
    )
