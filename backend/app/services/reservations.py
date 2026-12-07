"""Turns stored inbound OTA messages into reservations and inventory changes."""

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.connectors.base import ReservationEvent
from app.models import ChannelConnection, ChannelMapping, InboundMessage, Reservation, SyncEvent
from app.services import ari
from app.timeutil import utcnow

log = logging.getLogger(__name__)


class ReservationError(ValueError):
    pass


@dataclass
class EventOutcome:
    message: str
    overbooked: bool = False


def _guests(adults: int, children: int) -> str:
    text = f"{adults} adult{'s' if adults != 1 else ''}"
    if children:
        text += f" + {children} child{'ren' if children != 1 else ''}"
    return text


async def _resolve_mapping(
    db: AsyncSession, connection_id: uuid.UUID, room_code: str, rate_code: str | None
) -> tuple[uuid.UUID, uuid.UUID | None]:
    mappings = (
        (
            await db.execute(
                select(ChannelMapping).where(
                    ChannelMapping.connection_id == connection_id,
                    ChannelMapping.ext_room_code == room_code,
                )
            )
        )
        .scalars()
        .all()
    )
    if not mappings:
        raise ReservationError(f"Room code {room_code!r} is not mapped to any room type")
    for m in mappings:
        if m.ext_rate_code == rate_code:
            return m.room_type_id, m.rate_plan_id
    return mappings[0].room_type_id, None


async def apply_reservation_event(
    db: AsyncSession, conn: ChannelConnection, ev: ReservationEvent
) -> EventOutcome:
    existing = (
        await db.execute(
            select(Reservation)
            .where(
                Reservation.connection_id == conn.id,
                Reservation.external_id == ev.external_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if existing is not None and ev.revision <= existing.revision:
        return EventOutcome(f"Ignored duplicate of {ev.external_id} (revision {ev.revision})")

    if existing is not None and existing.status == "confirmed":
        await ari.adjust_sold(
            db, existing.room_type_id, existing.check_in, existing.check_out, -existing.rooms
        )
        await ari.mark_dirty(
            db, conn.property_id, existing.room_type_id, existing.check_in, existing.check_out
        )

    if ev.kind == "cancel":
        if existing is None:
            return EventOutcome(f"Cancellation for unknown booking {ev.external_id} ignored")
        existing.status = "cancelled"
        existing.revision = ev.revision
        await db.flush()
        return EventOutcome(f"Booking {ev.external_id} cancelled; rooms released")

    if ev.check_out <= ev.check_in:
        raise ReservationError("check_out must be after check_in")
    if ev.rooms < 1:
        raise ReservationError("rooms must be at least 1")

    room_type_id, rate_plan_id = await _resolve_mapping(db, conn.id, ev.room_code, ev.rate_code)
    await ari.adjust_sold(db, room_type_id, ev.check_in, ev.check_out, ev.rooms)
    await ari.mark_dirty(db, conn.property_id, room_type_id, ev.check_in, ev.check_out)

    fields = {
        "revision": ev.revision,
        "status": "confirmed",
        "room_type_id": room_type_id,
        "rate_plan_id": rate_plan_id,
        "check_in": ev.check_in,
        "check_out": ev.check_out,
        "rooms": ev.rooms,
        "adults": ev.adults,
        "children": ev.children,
        "guest_name": ev.guest_name,
        "guest_email": ev.guest_email,
        "total_amount": ev.total_amount,
        "currency": ev.currency,
    }
    if existing is None:
        db.add(
            Reservation(
                property_id=conn.property_id,
                connection_id=conn.id,
                external_id=ev.external_id,
                **fields,
            )
        )
        verb = "New booking"
    else:
        for key, value in fields.items():
            setattr(existing, key, value)
        verb = "Modified booking"
    await db.flush()

    remaining = await ari.min_remaining(db, room_type_id, ev.check_in, ev.check_out)
    nights = (ev.check_out - ev.check_in).days
    message = (
        f"{verb} {ev.external_id}: {ev.rooms} room(s), {ev.check_in:%d %b} for "
        f"{nights} night{'s' if nights != 1 else ''}"
    )
    if ev.adults is not None:
        message += f", {_guests(ev.adults, ev.children or 0)} per room"
    if remaining is not None and remaining < 0:
        return EventOutcome(f"{message}. OVERBOOKED by {-remaining}", overbooked=True)
    return EventOutcome(message)


async def process_inbound_message(db: AsyncSession, message_id: uuid.UUID) -> None:
    msg = await db.get(InboundMessage, message_id, with_for_update=True)
    if msg is None or msg.status != "received":
        await db.rollback()
        return
    conn = await db.get(ChannelConnection, msg.connection_id) if msg.connection_id else None
    if conn is None:
        msg.status = "failed"
        msg.error = "Connection no longer exists"
        await db.commit()
        return

    outcomes: list[EventOutcome] = []
    try:
        connector = registry.get(msg.connector_id)
        events = connector.parse_reservations(msg.payload)
        async with db.begin_nested():
            for ev in events:
                outcomes.append(await apply_reservation_event(db, conn, ev))
    except (ReservationError, ValueError, KeyError, TypeError) as exc:
        log.warning("Inbound message %s failed: %s", message_id, exc)
        msg.status = "failed"
        msg.error = str(exc)
        db.add(
            SyncEvent(
                connection_id=conn.id,
                direction="in",
                kind="reservation",
                status="error",
                message=f"Could not process reservation: {exc}",
            )
        )
    else:
        msg.status = "processed"
        for outcome in outcomes:
            db.add(
                SyncEvent(
                    connection_id=conn.id,
                    direction="in",
                    kind="overbooking" if outcome.overbooked else "reservation",
                    status="error" if outcome.overbooked else "ok",
                    item_count=1,
                    message=outcome.message,
                )
            )
    msg.processed_at = utcnow()
    await db.commit()
