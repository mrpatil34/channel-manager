"""Shared push runtime: builds the current state for one connection and sends it.

Pushes always send the latest values (not deltas), so merging, retrying or reordering
pushes can never leave an OTA with stale data once a push succeeds.
"""

import logging
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select, text

from app.connectors import registry
from app.connectors.base import ARIItem, Capabilities, ConnectionContext, ConnectorError
from app.db import SessionLocal
from app.models import ChannelConnection, PendingPush, RateRule, SyncEvent
from app.security import decrypt_json
from app.services import pricing
from app.services.rules import Rule, apply_rules, inflate_for_discount, occupancy_pct
from app.timeutil import utcnow

log = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 300

_ITEMS_SQL = text(
    """
    WITH dirty AS (
        SELECT DISTINCT room_type_id, stay_date
        FROM pending_pushes
        WHERE connection_id = :cid AND id <= :max_id
          AND stay_date >= CURRENT_DATE
          AND stay_date < CURRENT_DATE + CAST(:max_days AS integer)
    )
    SELECT m.ext_room_code, m.ext_rate_code, d.stay_date,
           i.allotment, i.sold, r.price, r.min_stay, r.closed,
           rt.id AS room_type_id, rt.total_units,
           rt.base_occupancy, rt.max_adults, rt.max_children,
           rp.single_discount, rp.extra_adult, rp.extra_child,
           rp.min_price, rp.max_price
    FROM dirty d
    JOIN channel_mappings m ON m.connection_id = :cid AND m.room_type_id = d.room_type_id
    JOIN room_types rt ON rt.id = m.room_type_id
    JOIN rate_plans rp ON rp.id = m.rate_plan_id
    LEFT JOIN inventory_days i ON i.room_type_id = d.room_type_id AND i.stay_date = d.stay_date
    LEFT JOIN rate_days r ON r.rate_plan_id = m.rate_plan_id AND r.stay_date = d.stay_date
    ORDER BY m.ext_room_code, m.ext_rate_code, d.stay_date
    """
)


def context_for(conn: ChannelConnection) -> ConnectionContext:
    return ConnectionContext(
        external_hotel_id=conn.external_hotel_id,
        credentials=decrypt_json(conn.credentials_encrypted),
        settings=conn.settings or {},
    )


def build_items(
    rows: list[Any],
    markup_pct: Decimal,
    buffer: int,
    caps: Capabilities,
    rules: list[Rule] | None = None,
    discount_pct: Decimal = Decimal(0),
) -> list[ARIItem]:
    multiplier = 1 + Decimal(markup_pct) / 100
    discount = Decimal(discount_pct or 0)
    rules = rules or []

    def send(amount: Decimal) -> Decimal:
        hotel = (Decimal(amount) * multiplier).quantize(Decimal("0.01"))
        return inflate_for_discount(hotel, discount)

    items = []
    for row in rows:
        available = 0
        if row.allotment is not None:
            available = max(0, row.allotment - row.sold - buffer)
        closed = row.closed is None or bool(row.closed)
        if "closed" not in caps.restrictions and closed:
            available, closed = 0, False
        price = occupancy = child_price = None
        if row.price is not None:
            occupancy_value = occupancy_pct(row.sold or 0, row.total_units)
            hotel_price = apply_rules(
                Decimal(row.price),
                rules,
                stay_date=row.stay_date,
                room_type_id=row.room_type_id,
                occupancy=occupancy_value,
                min_price=None if row.min_price is None else Decimal(row.min_price),
                max_price=None if row.max_price is None else Decimal(row.max_price),
            )
            price = send(hotel_price)
            occupancy = {
                adults: send(value)
                for adults, value in pricing.occupancy_prices(
                    hotel_price,
                    base_occupancy=row.base_occupancy,
                    max_adults=row.max_adults,
                    single_discount=Decimal(row.single_discount),
                    extra_adult=Decimal(row.extra_adult),
                ).items()
            }
            if row.max_children:
                child_price = send(Decimal(row.extra_child))
        min_stay = row.min_stay if "min_stay" in caps.restrictions else None
        items.append(
            ARIItem(
                room_code=row.ext_room_code,
                rate_code=row.ext_rate_code,
                stay_date=row.stay_date,
                available=available,
                closed=closed,
                price=price,
                min_stay=min_stay,
                base_occupancy=row.base_occupancy,
                occupancy_prices=occupancy,
                max_children=row.max_children,
                child_price=child_price,
                discount_pct=discount if discount > 0 else None,
            )
        )
    return items


def _chunks(items: list[ARIItem], size: int) -> list[list[ARIItem]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _describe(items: list[ARIItem]) -> str:
    dates = sorted({i.stay_date for i in items})
    if len(dates) == 1:
        return f"{dates[0]:%d %b}"
    if dates[0].year != dates[-1].year:
        return f"{dates[0]:%d %b %Y} to {dates[-1]:%d %b %Y}"
    return f"{dates[0]:%d %b} to {dates[-1]:%d %b}"


async def push_connection(connection_id: uuid.UUID) -> None:
    async with SessionLocal() as db:
        conn = await db.get(ChannelConnection, connection_id)
        if conn is None or conn.status != "active":
            return
        max_id = (
            await db.execute(
                select(func.max(PendingPush.id)).where(PendingPush.connection_id == connection_id)
            )
        ).scalar()
        if max_id is None:
            return
        connector = registry.get(conn.connector_id)
        caps = connector.manifest.capabilities
        rows = (
            await db.execute(
                _ITEMS_SQL,
                {"cid": connection_id, "max_id": max_id, "max_days": caps.max_future_days},
            )
        ).all()
        rule_rows = (
            await db.execute(
                select(RateRule).where(
                    RateRule.property_id == conn.property_id, RateRule.active.is_(True)
                )
            )
        ).scalars()
        items = build_items(
            rows,
            conn.markup_pct,
            conn.availability_buffer,
            caps,
            [Rule.from_row(r) for r in rule_rows],
            conn.discount_pct,
        )
        ctx = context_for(conn)
        name = conn.display_name

    started = time.monotonic()
    try:
        for chunk in _chunks(items, caps.max_items_per_request):
            await connector.push_ari(ctx, chunk)
    except ConnectorError as exc:
        await _record_failure(connection_id, str(exc), len(items), started)
        log.warning("Push to %s failed: %s", name, exc)
        return

    duration_ms = int((time.monotonic() - started) * 1000)
    async with SessionLocal() as db:
        await db.execute(
            delete(PendingPush).where(
                PendingPush.connection_id == connection_id, PendingPush.id <= max_id
            )
        )
        conn = await db.get(ChannelConnection, connection_id)
        if conn is None:
            return
        conn.sync_status = "ok"
        conn.last_error = None
        conn.consecutive_failures = 0
        conn.next_attempt_at = None
        conn.last_success_at = utcnow()
        if items:
            db.add(
                SyncEvent(
                    connection_id=connection_id,
                    direction="out",
                    kind="ari_push",
                    status="ok",
                    item_count=len(items),
                    duration_ms=duration_ms,
                    message=f"Sent {len(items)} updates for {_describe(items)}",
                )
            )
        await db.commit()


async def _record_failure(
    connection_id: uuid.UUID, error: str, item_count: int, started: float
) -> None:
    async with SessionLocal() as db:
        conn = await db.get(ChannelConnection, connection_id)
        if conn is None:
            return
        conn.consecutive_failures += 1
        delay = min(MAX_BACKOFF_SECONDS, 2 ** min(conn.consecutive_failures, 9))
        conn.next_attempt_at = utcnow() + timedelta(seconds=delay)
        conn.sync_status = "error"
        conn.last_error = error
        db.add(
            SyncEvent(
                connection_id=connection_id,
                direction="out",
                kind="ari_push",
                status="error",
                item_count=item_count,
                duration_ms=int((time.monotonic() - started) * 1000),
                message=f"{error}. Retrying in {delay}s; changes stay queued.",
            )
        )
        await db.commit()
