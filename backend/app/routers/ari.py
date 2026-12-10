import uuid
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app import schemas
from app.deps import DB, Auth, load_property
from app.models import InventoryDay, RateDay, RatePlan, RateRule, RoomType
from app.services import ari
from app.services.audit import audit
from app.services.rules import Rule, apply_rules, occupancy_pct
from app.timeutil import today

router = APIRouter(prefix="/api/properties/{property_id}/ari", tags=["ari"])


@router.get("", response_model=schemas.ARIGrid)
async def get_grid(
    property_id: uuid.UUID,
    auth: Auth,
    db: DB,
    start: date | None = None,
    days: int = Query(default=14, ge=1, le=62),
) -> schemas.ARIGrid:
    prop = await load_property(db, property_id, auth.user.id)
    start = start or today()
    end = start + timedelta(days=days - 1)
    dates = [start + timedelta(days=i) for i in range(days)]

    room_types = list(
        (
            await db.execute(
                select(RoomType).where(RoomType.property_id == prop.id).order_by(RoomType.name)
            )
        ).scalars()
    )
    rate_plans = list(
        (
            await db.execute(
                select(RatePlan).where(RatePlan.property_id == prop.id).order_by(RatePlan.name)
            )
        ).scalars()
    )
    inventory = {
        (row.room_type_id, row.stay_date): row
        for row in (
            await db.execute(
                select(InventoryDay).where(
                    InventoryDay.room_type_id.in_([rt.id for rt in room_types]),
                    InventoryDay.stay_date.between(start, end),
                )
            )
        ).scalars()
    }
    rates = {
        (row.rate_plan_id, row.stay_date): row
        for row in (
            await db.execute(
                select(RateDay).where(
                    RateDay.rate_plan_id.in_([rp.id for rp in rate_plans]),
                    RateDay.stay_date.between(start, end),
                )
            )
        ).scalars()
    }
    rules = [
        Rule.from_row(row)
        for row in (
            await db.execute(
                select(RateRule).where(RateRule.property_id == prop.id, RateRule.active.is_(True))
            )
        ).scalars()
    ]

    def inventory_cell(rt: RoomType, d: date) -> schemas.InventoryCell:
        row = inventory.get((rt.id, d))
        if row is None:
            return schemas.InventoryCell(stay_date=d, allotment=None, sold=0, available=None)
        return schemas.InventoryCell(
            stay_date=d, allotment=row.allotment, sold=row.sold, available=row.allotment - row.sold
        )

    def rate_cell(rp: RatePlan, rt: RoomType, d: date) -> schemas.RateCell:
        row = rates.get((rp.id, d))
        if row is None:
            return schemas.RateCell(
                stay_date=d, price=None, final_price=None, min_stay=None, closed=True
            )
        inv = inventory.get((rt.id, d))
        sold = 0 if inv is None else inv.sold
        final = apply_rules(
            row.price,
            rules,
            stay_date=d,
            room_type_id=rt.id,
            occupancy=occupancy_pct(sold, rt.total_units),
            min_price=rp.min_price,
            max_price=rp.max_price,
        )
        return schemas.RateCell(
            stay_date=d,
            price=float(row.price),
            final_price=float(final),
            min_stay=row.min_stay,
            closed=row.closed,
        )

    return schemas.ARIGrid(
        start=start,
        days=days,
        dates=dates,
        currency=prop.currency,
        room_types=[
            schemas.RoomTypeRow(
                id=rt.id,
                code=rt.code,
                name=rt.name,
                total_units=rt.total_units,
                base_occupancy=rt.base_occupancy,
                max_adults=rt.max_adults,
                max_children=rt.max_children,
                inventory=[inventory_cell(rt, d) for d in dates],
                rate_plans=[
                    schemas.RatePlanRow(
                        id=rp.id,
                        code=rp.code,
                        name=rp.name,
                        meal_plan=rp.meal_plan,
                        single_discount=float(rp.single_discount),
                        extra_adult=float(rp.extra_adult),
                        extra_child=float(rp.extra_child),
                        min_price=None if rp.min_price is None else float(rp.min_price),
                        max_price=None if rp.max_price is None else float(rp.max_price),
                        cells=[rate_cell(rp, rt, d) for d in dates],
                    )
                    for rp in rate_plans
                    if rp.room_type_id == rt.id
                ],
            )
            for rt in room_types
        ],
    )


@router.put("", response_model=schemas.ARIUpdateResult)
async def update_ari(
    property_id: uuid.UUID, body: schemas.ARIUpdateRequest, auth: Auth, db: DB
) -> schemas.ARIUpdateResult:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    try:
        updated_days = await ari.apply_updates(db, prop, body.updates)
    except ari.ARIValidationError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "ari.update",
        {"updates": body.model_dump(mode="json")["updates"]},
    )
    await db.commit()
    return schemas.ARIUpdateResult(updated_days=updated_days)
