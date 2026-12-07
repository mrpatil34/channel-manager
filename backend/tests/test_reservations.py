from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.connectors.base import ReservationEvent
from app.models import InboundMessage, InventoryDay, Reservation, SyncEvent
from app.services.reservations import process_inbound_message
from app.timeutil import today
from tests.factories import make_setup


def _event(kind="new", revision=1, rooms=1, nights=2, offset=3) -> ReservationEvent:
    check_in = today() + timedelta(days=offset)
    return ReservationEvent(
        external_id="BK-1",
        kind=kind,
        revision=revision,
        room_code="DLX",
        rate_code="BAR",
        check_in=check_in,
        check_out=check_in + timedelta(days=nights),
        rooms=rooms,
        guest_name="Test Guest",
        total_amount=Decimal("2000"),
        currency="INR",
    )


async def _deliver(db, setup, fake_connector, event) -> None:
    fake_connector.events = [event]
    msg = InboundMessage(
        connector_id="fake_ota",
        external_hotel_id=setup.connection.external_hotel_id,
        connection_id=setup.connection.id,
        payload={},
    )
    db.add(msg)
    await db.commit()
    await process_inbound_message(db, msg.id)


async def _sold(db, setup, offset) -> int:
    row = await db.get(InventoryDay, (setup.room_type.id, today() + timedelta(days=offset)))
    await db.refresh(row)
    return row.sold


async def test_new_booking_lowers_inventory(db, fake_connector):
    s = await make_setup(db)
    await _deliver(db, s, fake_connector, _event())
    assert await _sold(db, s, 3) == 1
    assert await _sold(db, s, 4) == 1
    assert await _sold(db, s, 5) == 0  # check-out night is not sold


async def test_duplicate_delivery_is_ignored(db, fake_connector):
    s = await make_setup(db)
    await _deliver(db, s, fake_connector, _event())
    await _deliver(db, s, fake_connector, _event())
    assert await _sold(db, s, 3) == 1
    assert len((await db.execute(select(Reservation))).scalars().all()) == 1


async def test_cancellation_releases_rooms(db, fake_connector):
    s = await make_setup(db)
    await _deliver(db, s, fake_connector, _event())
    await _deliver(db, s, fake_connector, _event(kind="cancel", revision=2))
    assert await _sold(db, s, 3) == 0
    reservation = (await db.execute(select(Reservation))).scalar_one()
    assert reservation.status == "cancelled"


async def test_modification_moves_the_booking(db, fake_connector):
    s = await make_setup(db)
    await _deliver(db, s, fake_connector, _event(offset=3))
    await _deliver(db, s, fake_connector, _event(kind="modify", revision=2, offset=10))
    assert await _sold(db, s, 3) == 0
    assert await _sold(db, s, 10) == 1


async def test_overbooking_is_flagged(db, fake_connector):
    s = await make_setup(db)
    await _deliver(db, s, fake_connector, _event(rooms=6))
    event = (await db.execute(select(SyncEvent))).scalar_one()
    assert event.kind == "overbooking"
    assert "OVERBOOKED by 1" in event.message


async def test_unmapped_room_marks_message_failed(db, fake_connector):
    s = await make_setup(db)
    bad = _event()
    bad = ReservationEvent(**{**bad.__dict__, "room_code": "UNKNOWN"})
    await _deliver(db, s, fake_connector, bad)
    msg = (await db.execute(select(InboundMessage))).scalar_one()
    assert msg.status == "failed"
    assert "not mapped" in (msg.error or "")
    assert await _sold(db, s, 3) == 0
