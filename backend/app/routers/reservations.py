import uuid

from fastapi import APIRouter, Query
from sqlalchemy import select

from app import schemas
from app.deps import DB, Auth, load_property
from app.models import ChannelConnection, InventoryDay, RatePlan, Reservation, RoomType
from app.timeutil import today

router = APIRouter(prefix="/api/properties/{property_id}", tags=["reservations"])


@router.get("/reservations", response_model=list[schemas.ReservationOut])
async def list_reservations(
    property_id: uuid.UUID, auth: Auth, db: DB, limit: int = Query(default=100, ge=1, le=500)
) -> list[schemas.ReservationOut]:
    prop = await load_property(db, property_id, auth.user.id)
    rows = (
        await db.execute(
            select(
                Reservation,
                ChannelConnection.display_name,
                RoomType.name,
                RatePlan.name,
                RatePlan.meal_plan,
            )
            .join(ChannelConnection, ChannelConnection.id == Reservation.connection_id)
            .join(RoomType, RoomType.id == Reservation.room_type_id)
            .outerjoin(RatePlan, RatePlan.id == Reservation.rate_plan_id)
            .where(Reservation.property_id == prop.id)
            .order_by(Reservation.updated_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        schemas.ReservationOut(
            id=r.id,
            external_id=r.external_id,
            channel=channel,
            status=r.status,
            room_type=room_type,
            rate_plan=rate_plan,
            meal_plan=meal_plan,
            check_in=r.check_in,
            check_out=r.check_out,
            rooms=r.rooms,
            adults=r.adults,
            children=r.children,
            guest_name=r.guest_name,
            total_amount=None if r.total_amount is None else float(r.total_amount),
            currency=r.currency,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
        for r, channel, room_type, rate_plan, meal_plan in rows
    ]


@router.get("/alerts", response_model=list[schemas.AlertOut])
async def list_alerts(property_id: uuid.UUID, auth: Auth, db: DB) -> list[schemas.AlertOut]:
    prop = await load_property(db, property_id, auth.user.id)
    rows = (
        await db.execute(
            select(InventoryDay, RoomType)
            .join(RoomType, RoomType.id == InventoryDay.room_type_id)
            .where(
                RoomType.property_id == prop.id,
                InventoryDay.stay_date >= today(),
                InventoryDay.sold > RoomType.total_units,
            )
            .order_by(InventoryDay.stay_date)
            .limit(50)
        )
    ).all()
    return [
        schemas.AlertOut(
            room_type_id=rt.id,
            room_type=rt.name,
            stay_date=inv.stay_date,
            total_units=rt.total_units,
            sold=inv.sold,
        )
        for inv, rt in rows
    ]
