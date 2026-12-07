"""Turns pending work in the database into queued jobs, once per second.

- Connections with pending pushes get a push_ari job, unless they are backing off.
  The queueing lock keeps at most one waiting job per connection, so a burst of
  changes becomes a single push.
- Stored inbound webhooks get a process_inbound job. The lock serialises processing
  per connection so modifications and cancellations apply in order.
"""

import asyncio
import contextlib
import logging

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.worker import tasks
from app.worker.procrastinate_app import app as procrastinate_app

log = logging.getLogger("dispatcher")

_DUE_PUSHES = text(
    """
    SELECT DISTINCT p.connection_id
    FROM pending_pushes p
    JOIN channel_connections c ON c.id = p.connection_id
    WHERE c.status = 'active' AND (c.next_attempt_at IS NULL OR c.next_attempt_at <= now())
    """
)

_RECEIVED = text(
    """
    SELECT id, connection_id FROM inbound_messages
    WHERE status = 'received' AND connection_id IS NOT NULL
    ORDER BY received_at
    LIMIT 500
    """
)


async def _defer(task, *, lock: str, queueing_lock: str, **kwargs: str) -> None:
    with contextlib.suppress(AlreadyEnqueued):
        await task.configure(lock=lock, queueing_lock=queueing_lock).defer_async(**kwargs)


async def tick() -> None:
    async with SessionLocal() as db:
        pushes = (await db.execute(_DUE_PUSHES)).scalars().all()
        inbound = (await db.execute(_RECEIVED)).all()
    for connection_id in pushes:
        key = f"push:{connection_id}"
        await _defer(tasks.push_ari, lock=key, queueing_lock=key, connection_id=str(connection_id))
    for message_id, connection_id in inbound:
        await _defer(
            tasks.process_inbound,
            lock=f"inbound:{connection_id}",
            queueing_lock=f"inbound:{message_id}",
            message_id=str(message_id),
        )


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    interval = get_settings().dispatcher_interval_seconds
    async with procrastinate_app.open_async():
        log.info("Dispatcher started, checking every %.1fs", interval)
        while True:
            try:
                await tick()
            except Exception:
                log.exception("Dispatcher tick failed")
            await asyncio.sleep(interval)


if __name__ == "__main__":
    asyncio.run(main())
