"""Availability, rates and inventory (ARI).

Every change also writes pending_pushes rows for each active channel connection in
the same transaction. The dispatcher turns those rows into push jobs.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Property, RatePlan, RoomType
from app.schemas import ARIUpdate
from app.timeutil import today


class ARIValidationError(ValueError):
    pass


_SERIES = "generate_series(CAST(:f AS date), CAST(:t AS date), interval '1 day') AS d"

_MARK_DIRTY = text(
    """
    INSERT INTO pending_pushes (connection_id, room_type_id, stay_date)
    SELECT c.id, :rt, CAST(d AS date)
    FROM channel_connections c
    CROSS JOIN generate_series(
        GREATEST(CAST(:f AS date), CURRENT_DATE), CAST(:t AS date), interval '1 day'
    ) AS d
    WHERE c.property_id = :pid AND c.status = 'active'
    """
)

_MARK_CONNECTION_FULL = text(
    """
    INSERT INTO pending_pushes (connection_id, room_type_id, stay_date)
    SELECT c.id, rt.id, CAST(d AS date)
    FROM channel_connections c
    JOIN room_types rt ON rt.property_id = c.property_id
    CROSS JOIN generate_series(
        CURRENT_DATE, CURRENT_DATE + CAST(:days AS integer) - 1, interval '1 day'
    ) AS d
    WHERE c.id = :cid
    """
)

_UPSERT_ALLOTMENT = text(
    f"""
    INSERT INTO inventory_days (room_type_id, stay_date, allotment, sold, updated_at)
    SELECT :rt, CAST(d AS date), :allotment, 0, now() FROM {_SERIES}
    ON CONFLICT (room_type_id, stay_date)
    DO UPDATE SET allotment = EXCLUDED.allotment, updated_at = now()
    """
)

_UPSERT_RATE = text(
    f"""
    INSERT INTO rate_days (rate_plan_id, stay_date, price, min_stay, closed, updated_at)
    SELECT :rp, CAST(d AS date), :price, COALESCE(:min_stay, 1), COALESCE(:closed, false), now()
    FROM {_SERIES}
    ON CONFLICT (rate_plan_id, stay_date) DO UPDATE SET
        price = EXCLUDED.price,
        min_stay = COALESCE(:min_stay, rate_days.min_stay),
        closed = COALESCE(:closed, rate_days.closed),
        updated_at = now()
    """
)

_UPDATE_RESTRICTIONS = text(
    """
    UPDATE rate_days SET
        min_stay = COALESCE(:min_stay, min_stay),
        closed = COALESCE(:closed, closed),
        updated_at = now()
    WHERE rate_plan_id = :rp AND stay_date BETWEEN :f AND :t
    """
)

_ADJUST_SOLD = text(
    """
    INSERT INTO inventory_days (room_type_id, stay_date, allotment, sold, updated_at)
    SELECT rt.id, CAST(d AS date), rt.total_units, :delta, now()
    FROM room_types rt
    CROSS JOIN generate_series(
        CAST(:ci AS date), CAST(:co AS date) - 1, interval '1 day'
    ) AS d
    WHERE rt.id = :rt
    ON CONFLICT (room_type_id, stay_date)
    DO UPDATE SET sold = inventory_days.sold + EXCLUDED.sold, updated_at = now()
    """
)

_MIN_REMAINING = text(
    """
    SELECT MIN(rt.total_units - i.sold)
    FROM inventory_days i JOIN room_types rt ON rt.id = i.room_type_id
    WHERE i.room_type_id = :rt AND i.stay_date >= :ci AND i.stay_date < :co
    """
)


async def mark_dirty(
    db: AsyncSession,
    property_id: uuid.UUID,
    room_type_id: uuid.UUID,
    date_from: date,
    date_to: date,
) -> None:
    await db.execute(
        _MARK_DIRTY, {"pid": property_id, "rt": room_type_id, "f": date_from, "t": date_to}
    )


async def mark_connection_full(db: AsyncSession, connection_id: uuid.UUID, days: int) -> None:
    await db.execute(_MARK_CONNECTION_FULL, {"cid": connection_id, "days": days})


async def mark_property_dirty(db: AsyncSession, property_id: uuid.UUID, days: int) -> None:
    """Mark every room type for every night in the horizon dirty on every active connection."""
    ids = (
        (await db.execute(select(RoomType.id).where(RoomType.property_id == property_id)))
        .scalars()
        .all()
    )
    start, end = today(), today() + timedelta(days=days - 1)
    for room_type_id in ids:
        await mark_dirty(db, property_id, room_type_id, start, end)


async def seed_inventory(
    db: AsyncSession, room_type_id: uuid.UUID, allotment: int, start: date, end: date
) -> None:
    await db.execute(
        text(
            f"""
            INSERT INTO inventory_days (room_type_id, stay_date, allotment, sold)
            SELECT :rt, CAST(d AS date), :allotment, 0 FROM {_SERIES}
            ON CONFLICT DO NOTHING
            """
        ),
        {"rt": room_type_id, "allotment": allotment, "f": start, "t": end},
    )


async def seed_rates(
    db: AsyncSession,
    rate_plan_id: uuid.UUID,
    price: Decimal,
    start: date,
    end: date,
    weekend_uplift: Decimal = Decimal(1),
) -> None:
    await db.execute(
        text(
            f"""
            INSERT INTO rate_days (rate_plan_id, stay_date, price, min_stay, closed)
            SELECT :rp, CAST(d AS date),
                   ROUND(CAST(:price AS numeric) * CASE WHEN EXTRACT(ISODOW FROM d) IN (5, 6)
                         THEN CAST(:uplift AS numeric) ELSE 1 END, 0),
                   1, false
            FROM {_SERIES}
            ON CONFLICT DO NOTHING
            """
        ),
        {"rp": rate_plan_id, "price": price, "uplift": weekend_uplift, "f": start, "t": end},
    )


async def adjust_sold(
    db: AsyncSession, room_type_id: uuid.UUID, check_in: date, check_out: date, delta: int
) -> None:
    await db.execute(
        _ADJUST_SOLD, {"rt": room_type_id, "ci": check_in, "co": check_out, "delta": delta}
    )


async def min_remaining(
    db: AsyncSession, room_type_id: uuid.UUID, check_in: date, check_out: date
) -> int | None:
    return (
        await db.execute(_MIN_REMAINING, {"rt": room_type_id, "ci": check_in, "co": check_out})
    ).scalar()


async def apply_updates(db: AsyncSession, prop: Property, updates: list[ARIUpdate]) -> int:
    room_types = {
        rt.id: rt
        for rt in (
            await db.execute(select(RoomType).where(RoomType.property_id == prop.id))
        ).scalars()
    }
    rate_plans = {
        rp.id: rp
        for rp in (
            await db.execute(select(RatePlan).where(RatePlan.property_id == prop.id))
        ).scalars()
    }

    updated_days = 0
    for u in updates:
        rt = room_types.get(u.room_type_id)
        if rt is None:
            raise ARIValidationError("Room type not found on this property.")
        if u.rate_plan_id is not None:
            rp = rate_plans.get(u.rate_plan_id)
            if rp is None or rp.room_type_id != rt.id:
                raise ARIValidationError("Rate plan not found for this room type.")
            if (
                u.price is not None
                and rt.base_occupancy > 1
                and rp.single_discount
                and u.price <= rp.single_discount
            ):
                raise ARIValidationError(
                    f"{rp.name}: the price must be more than its 1-guest discount "
                    f"({rp.single_discount}). Lower the discount under Hotel setup first."
                )

        params = {"f": u.date_from, "t": u.date_to}
        if u.allotment is not None:
            if u.allotment > rt.total_units:
                raise ARIValidationError(
                    f"{rt.name} only has {rt.total_units} rooms. Enter {rt.total_units} or fewer."
                )
            await db.execute(_UPSERT_ALLOTMENT, {**params, "rt": rt.id, "allotment": u.allotment})

        if u.rate_plan_id is not None:
            rate_params = {
                **params,
                "rp": u.rate_plan_id,
                "min_stay": u.min_stay,
                "closed": u.closed,
            }
            if u.price is not None:
                await db.execute(_UPSERT_RATE, {**rate_params, "price": u.price})
            else:
                await db.execute(_UPDATE_RESTRICTIONS, rate_params)

        await mark_dirty(db, prop.id, rt.id, u.date_from, u.date_to)
        updated_days += (u.date_to - u.date_from).days + 1
    return updated_days
