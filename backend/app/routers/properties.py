import uuid
from datetime import timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import schemas
from app.config import get_settings
from app.deps import DB, WRITE_ROLES, Auth, load_property
from app.models import Membership, Property, RatePlan, RoomType
from app.services import ari
from app.services.audit import audit
from app.timeutil import today

router = APIRouter(prefix="/api/properties", tags=["properties"])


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
    start = today()
    end = start + timedelta(days=get_settings().sync_horizon_days - 1)
    await ari.seed_inventory(db, room_type.id, room_type.total_units, start, end)
    audit(db, prop.organization_id, auth.user.id, "room_type.create", body.model_dump())
    await db.commit()
    return room_type


@router.post(
    "/{property_id}/rate-plans",
    response_model=schemas.RatePlanOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_rate_plan(
    property_id: uuid.UUID, body: schemas.RatePlanIn, auth: Auth, db: DB
) -> RatePlan:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    room_type = await db.get(RoomType, body.room_type_id)
    if room_type is None or room_type.property_id != prop.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Room type not found on this property.")
    plan = RatePlan(property_id=prop.id, room_type_id=room_type.id, code=body.code, name=body.name)
    db.add(plan)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"A rate plan with code {body.code} already exists."
        ) from None
    start = today()
    end = start + timedelta(days=get_settings().sync_horizon_days - 1)
    await ari.seed_rates(db, plan.id, body.base_price, start, end)
    audit(db, prop.organization_id, auth.user.id, "rate_plan.create", body.model_dump(mode="json"))
    await db.commit()
    return plan
