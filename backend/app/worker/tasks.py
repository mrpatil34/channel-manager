import logging
import uuid
from datetime import timedelta

from sqlalchemy import delete, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import ChannelConnection, SyncEvent
from app.services import ari, reservations, sync
from app.timeutil import utcnow
from app.worker.procrastinate_app import app

log = logging.getLogger(__name__)

SYNC_EVENT_RETENTION = timedelta(days=30)


@app.task(name="push_ari", queue="outbound")
async def push_ari(connection_id: str) -> None:
    await sync.push_connection(uuid.UUID(connection_id))


@app.task(name="process_inbound", queue="inbound")
async def process_inbound(message_id: str) -> None:
    async with SessionLocal() as db:
        await reservations.process_inbound_message(db, uuid.UUID(message_id))


@app.periodic(cron="0 2 * * *")
@app.task(name="nightly_reconciliation", queue="maintenance")
async def nightly_reconciliation(timestamp: int) -> None:
    """Re-send every date to every active OTA, fixing any drift, and prune old history."""
    horizon = get_settings().sync_horizon_days
    async with SessionLocal() as db:
        ids = (
            (
                await db.execute(
                    select(ChannelConnection.id).where(ChannelConnection.status == "active")
                )
            )
            .scalars()
            .all()
        )
        for connection_id in ids:
            await ari.mark_connection_full(db, connection_id, horizon)
        await db.execute(
            delete(SyncEvent).where(SyncEvent.created_at < utcnow() - SYNC_EVENT_RETENTION)
        )
        await db.commit()
    log.info("Nightly reconciliation queued a full sync for %d connections", len(ids))
