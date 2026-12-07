from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.connectors.base import ConnectorError
from app.models import ChannelConnection, PendingPush, SyncEvent
from app.schemas import ARIUpdate
from app.services import ari, sync
from app.timeutil import today
from tests.factories import make_setup


async def _pending(db, connection_id) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(PendingPush)
            .where(PendingPush.connection_id == connection_id)
        )
    ).scalar_one()


async def test_update_queues_pushes_only_for_active_connections(db, fake_connector):
    s = await make_setup(db)
    start = today() + timedelta(days=2)
    days = await ari.apply_updates(
        db,
        s.prop,
        [
            ARIUpdate(
                room_type_id=s.room_type.id,
                rate_plan_id=s.rate_plan.id,
                date_from=start,
                date_to=start + timedelta(days=2),
                allotment=4,
                price=Decimal("1500.00"),
            )
        ],
    )
    await db.commit()
    assert days == 3
    assert await _pending(db, s.connection.id) == 3
    assert await _pending(db, s.paused_connection.id) == 0


async def test_allotment_cannot_exceed_physical_rooms(db, fake_connector):
    s = await make_setup(db)
    with pytest.raises(ari.ARIValidationError):
        await ari.apply_updates(
            db,
            s.prop,
            [
                ARIUpdate(
                    room_type_id=s.room_type.id, date_from=today(), date_to=today(), allotment=6
                )
            ],
        )


async def test_push_sends_current_state_with_channel_rules(db, fake_connector):
    s = await make_setup(db)
    day = today() + timedelta(days=1)
    await ari.apply_updates(
        db,
        s.prop,
        [
            ARIUpdate(
                room_type_id=s.room_type.id,
                rate_plan_id=s.rate_plan.id,
                date_from=day,
                date_to=day + timedelta(days=2),
                allotment=3,
                price=Decimal("2000.00"),
                min_stay=2,
            )
        ],
    )
    await db.commit()

    await sync.push_connection(s.connection.id)

    # max_items_per_request is 2 for the fake connector, so 3 items arrive in 2 calls.
    assert [len(batch) for batch in fake_connector.pushes] == [2, 1]
    item = fake_connector.pushes[0][0]
    assert item.available == 2  # allotment 3 minus buffer 1
    assert item.price == Decimal("2200.00")  # 10% markup
    assert item.min_stay == 2
    async with sync.SessionLocal() as fresh:
        assert await _pending(fresh, s.connection.id) == 0
        conn = await fresh.get(ChannelConnection, s.connection.id)
        assert conn.sync_status == "ok"


async def test_failed_push_keeps_changes_and_backs_off(db, fake_connector):
    s = await make_setup(db)
    await ari.mark_dirty(db, s.prop.id, s.room_type.id, today(), today())
    await db.commit()
    fake_connector.fail_with = ConnectorError("OTA returned HTTP 503")

    await sync.push_connection(s.connection.id)

    async with sync.SessionLocal() as fresh:
        assert await _pending(fresh, s.connection.id) == 1
        conn = await fresh.get(ChannelConnection, s.connection.id)
        assert conn.sync_status == "error"
        assert conn.consecutive_failures == 1
        assert conn.next_attempt_at is not None
        event = (await fresh.execute(select(SyncEvent))).scalar_one()
        assert event.status == "error"
