import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.config import get_settings
from app.deps import DB, WRITE_ROLES, Auth, load_property
from app.models import (
    ChannelConnection,
    ChannelMapping,
    Membership,
    Property,
    RateDay,
    RatePlan,
    Reservation,
    RoomType,
)
from app.services import ari
from app.services.audit import audit
from app.timeutil import today

router = APIRouter(prefix="/api/properties", tags=["properties"])

# Days that still follow the old room count move to the new one; days the hotel set by hand
# are only lowered if they would exceed it.
_RESCALE_ALLOTMENT = text(
    """
    UPDATE inventory_days
    SET allotment = CASE WHEN allotment = :old THEN :new ELSE LEAST(allotment, :new) END,
        updated_at = now()
    WHERE room_type_id = :rt AND stay_date >= :today
    """
)


_OCCUPANCY_FIELDS = ("base_occupancy", "max_adults", "max_children")
_GUEST_CHARGES = ("single_discount", "extra_adult", "extra_child", "min_price", "max_price")


def _check_single_discount(discount: Decimal, lowest_price: Decimal | None) -> None:
    if discount > 0 and lowest_price is not None and discount >= lowest_price:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The 1-guest discount ({discount}) must be less than the lowest nightly price "
            f"({lowest_price}).",
        )


def _horizon() -> tuple[date, date]:
    start = today()
    return start, start + timedelta(days=get_settings().sync_horizon_days - 1)


async def _load_room_type(db: AsyncSession, prop: Property, room_type_id: uuid.UUID) -> RoomType:
    room_type = await db.get(RoomType, room_type_id)
    if room_type is None or room_type.property_id != prop.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Room type not found on this property.")
    return room_type


async def _load_rate_plan(db: AsyncSession, prop: Property, rate_plan_id: uuid.UUID) -> RatePlan:
    plan = await db.get(RatePlan, rate_plan_id)
    if plan is None or plan.property_id != prop.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rate plan not found on this property.")
    return plan


async def _channels_mapping(db: AsyncSession, condition) -> list[str]:
    rows = await db.execute(
        select(ChannelConnection.display_name)
        .join(ChannelMapping, ChannelMapping.connection_id == ChannelConnection.id)
        .where(condition)
        .distinct()
        .order_by(ChannelConnection.display_name)
    )
    return list(rows.scalars())


@router.get("", response_model=list[schemas.PropertyOut])
async def list_properties(auth: Auth, db: DB) -> list[Property]:
    rows = await db.execute(
        select(Property)
        .join(Membership, Membership.organization_id == Property.organization_id)
        .where(Membership.user_id == auth.user.id)
        .order_by(Property.name)
    )
    return list(rows.scalars())


@router.post("", response_model=schemas.PropertyOut, status_code=status.HTTP_201_CREATED)
async def create_property(body: schemas.PropertyIn, auth: Auth, db: DB) -> Property:
    membership = await db.get(Membership, (auth.user.id, body.organization_id))
    if membership is None or membership.role not in WRITE_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You can't add properties to this organization."
        )
    prop = Property(**body.model_dump())
    db.add(prop)
    await db.flush()
    audit(db, prop.organization_id, auth.user.id, "property.create", {"name": prop.name})
    await db.commit()
    return prop


@router.get("/{property_id}", response_model=schemas.PropertyDetail)
async def get_property(property_id: uuid.UUID, auth: Auth, db: DB) -> schemas.PropertyDetail:
    prop = await load_property(db, property_id, auth.user.id)
    room_types = (
        await db.execute(
            select(RoomType).where(RoomType.property_id == prop.id).order_by(RoomType.name)
        )
    ).scalars()
    rate_plans = (
        await db.execute(
            select(RatePlan).where(RatePlan.property_id == prop.id).order_by(RatePlan.name)
        )
    ).scalars()
    return schemas.PropertyDetail(
        **schemas.PropertyOut.model_validate(prop).model_dump(),
        room_types=[schemas.RoomTypeOut.model_validate(rt) for rt in room_types],
        rate_plans=[schemas.RatePlanOut.model_validate(rp) for rp in rate_plans],
    )


@router.patch("/{property_id}", response_model=schemas.PropertyOut)
async def update_property(
    property_id: uuid.UUID, body: schemas.PropertyPatch, auth: Auth, db: DB
) -> Property:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    changes = body.model_dump(exclude_none=True)
    for key, value in changes.items():
        setattr(prop, key, value)
    audit(db, prop.organization_id, auth.user.id, "property.update", changes)
    await db.commit()
    return prop


@router.delete("/{property_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_property(property_id: uuid.UUID, auth: Auth, db: DB) -> Response:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    connections = (
        await db.execute(
            select(func.count())
            .select_from(ChannelConnection)
            .where(ChannelConnection.property_id == prop.id)
        )
    ).scalar_one()
    if connections:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Disconnect this hotel's channels first (Channels tab), so no OTA keeps selling it.",
        )
    audit(db, prop.organization_id, auth.user.id, "property.delete", {"name": prop.name})
    await db.execute(delete(Property).where(Property.id == prop.id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{property_id}/room-types",
    response_model=schemas.RoomTypeOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_room_type(
    property_id: uuid.UUID, body: schemas.RoomTypeIn, auth: Auth, db: DB
) -> RoomType:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    room_type = RoomType(property_id=prop.id, **body.model_dump())
    db.add(room_type)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"A room type with code {body.code} already exists."
        ) from None
    start, end = _horizon()
    await ari.seed_inventory(db, room_type.id, room_type.total_units, start, end)
    audit(db, prop.organization_id, auth.user.id, "room_type.create", body.model_dump())
    await db.commit()
    return room_type


@router.patch("/{property_id}/room-types/{room_type_id}", response_model=schemas.RoomTypeOut)
async def update_room_type(
    property_id: uuid.UUID,
    room_type_id: uuid.UUID,
    body: schemas.RoomTypePatch,
    auth: Auth,
    db: DB,
) -> RoomType:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    room_type = await _load_room_type(db, prop, room_type_id)
    changes = body.model_dump(exclude_none=True)
    try:
        schemas.check_occupancy(
            changes.get("base_occupancy", room_type.base_occupancy),
            changes.get("max_adults", room_type.max_adults),
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    old_units = room_type.total_units
    occupancy_changed = any(
        key in changes and changes[key] != getattr(room_type, key) for key in _OCCUPANCY_FIELDS
    )
    for key, value in changes.items():
        setattr(room_type, key, value)
    start, end = _horizon()
    if room_type.total_units != old_units:
        await db.execute(
            _RESCALE_ALLOTMENT,
            {"rt": room_type.id, "old": old_units, "new": room_type.total_units, "today": start},
        )
    if room_type.total_units != old_units or occupancy_changed:
        await ari.mark_dirty(db, prop.id, room_type.id, start, end)
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "room_type.update",
        {"room_type_id": str(room_type.id), **changes},
    )
    await db.commit()
    return room_type


@router.delete("/{property_id}/room-types/{room_type_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_room_type(
    property_id: uuid.UUID, room_type_id: uuid.UUID, auth: Auth, db: DB
) -> Response:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    room_type = await _load_room_type(db, prop, room_type_id)
    bookings = (
        await db.execute(
            select(func.count())
            .select_from(Reservation)
            .where(Reservation.room_type_id == room_type.id)
        )
    ).scalar_one()
    if bookings:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{room_type.name} has {bookings} reservation(s), so it can't be deleted. "
            "To stop selling it, set its rooms to sell to 0 in the Calendar.",
        )
    channels = await _channels_mapping(db, ChannelMapping.room_type_id == room_type.id)
    if channels:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{room_type.name} is still mapped on {', '.join(channels)}. "
            "Remove it from those channels' room mapping first.",
        )
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "room_type.delete",
        {"code": room_type.code, "name": room_type.name},
    )
    await db.execute(delete(RoomType).where(RoomType.id == room_type.id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{property_id}/rate-plans",
    response_model=schemas.RatePlanOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_rate_plan(
    property_id: uuid.UUID, body: schemas.RatePlanIn, auth: Auth, db: DB
) -> RatePlan:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    room_type = await _load_room_type(db, prop, body.room_type_id)
    _check_single_discount(body.single_discount, body.base_price)
    plan = RatePlan(
        property_id=prop.id,
        room_type_id=room_type.id,
        **body.model_dump(exclude={"room_type_id", "base_price"}),
    )
    db.add(plan)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"A rate plan with code {body.code} already exists."
        ) from None
    start, end = _horizon()
    await ari.seed_rates(db, plan.id, body.base_price, start, end)
    audit(db, prop.organization_id, auth.user.id, "rate_plan.create", body.model_dump(mode="json"))
    await db.commit()
    return plan


@router.patch("/{property_id}/rate-plans/{rate_plan_id}", response_model=schemas.RatePlanOut)
async def update_rate_plan(
    property_id: uuid.UUID,
    rate_plan_id: uuid.UUID,
    body: schemas.RatePlanPatch,
    auth: Auth,
    db: DB,
) -> RatePlan:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    plan = await _load_rate_plan(db, prop, rate_plan_id)
    changes = body.model_dump(exclude_none=True)
    if changes.get("single_discount"):
        lowest = (
            await db.execute(
                select(func.min(RateDay.price)).where(
                    RateDay.rate_plan_id == plan.id, RateDay.stay_date >= today()
                )
            )
        ).scalar()
        _check_single_discount(changes["single_discount"], lowest)
    min_price = changes.get("min_price", plan.min_price)
    max_price = changes.get("max_price", plan.max_price)
    if min_price and max_price and min_price > max_price:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The floor price cannot be greater than the ceiling price.",
        )
    charges_changed = any(
        key in changes and changes[key] != getattr(plan, key) for key in _GUEST_CHARGES
    )
    for key, value in changes.items():
        setattr(plan, key, value)
    if charges_changed:
        start, end = _horizon()
        await ari.mark_dirty(db, prop.id, plan.room_type_id, start, end)
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "rate_plan.update",
        {"rate_plan_id": str(plan.id), **body.model_dump(mode="json", exclude_none=True)},
    )
    await db.commit()
    return plan


@router.delete("/{property_id}/rate-plans/{rate_plan_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rate_plan(
    property_id: uuid.UUID, rate_plan_id: uuid.UUID, auth: Auth, db: DB
) -> Response:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    plan = await _load_rate_plan(db, prop, rate_plan_id)
    channels = await _channels_mapping(db, ChannelMapping.rate_plan_id == plan.id)
    if channels:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{plan.name} is still mapped on {', '.join(channels)}. "
            "Remove it from those channels' room mapping first.",
        )
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "rate_plan.delete",
        {"code": plan.code, "name": plan.name},
    )
    await db.execute(delete(RatePlan).where(RatePlan.id == plan.id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
