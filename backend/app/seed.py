"""Demo data for local development. Runs only when ENVIRONMENT=local and the DB is empty."""

import logging
import os
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.config import get_settings
from app.connectors.base import ReservationEvent
from app.db import SessionLocal
from app.models import (
    ChannelConnection,
    ChannelMapping,
    Membership,
    Organization,
    Property,
    RatePlan,
    RateRule,
    RoomType,
    User,
)
from app.security import encrypt_json, hash_password
from app.services import ari
from app.services.reservations import apply_reservation_event
from app.timeutil import today

log = logging.getLogger("seed")


async def seed() -> None:
    settings = get_settings()
    async with SessionLocal() as db:
        if (await db.execute(select(Organization.id).limit(1))).first():
            log.info("Database already has data; skipping seed")
            return

        org = Organization(name="Demo Hotels")
        user = User(
            email=settings.seed_admin_email,
            full_name="Demo Admin",
            password_hash=hash_password(settings.seed_admin_password),
        )
        db.add_all([org, user])
        await db.flush()
        db.add(Membership(user_id=user.id, organization_id=org.id, role="owner"))

        prop = Property(
            organization_id=org.id,
            name="Seaview Hotel, Goa",
            timezone="Asia/Kolkata",
            currency="INR",
        )
        db.add(prop)
        await db.flush()

        deluxe = RoomType(
            property_id=prop.id,
            code="DLX",
            name="Deluxe Room",
            total_units=10,
            max_adults=3,
            max_children=2,
        )
        suite = RoomType(
            property_id=prop.id,
            code="STE",
            name="Sea View Suite",
            total_units=4,
            max_adults=4,
            max_children=2,
        )
        db.add_all([deluxe, suite])
        await db.flush()

        def make_plan(room_type, code, name, meal_plan, single, adult, child):
            return RatePlan(
                property_id=prop.id,
                room_type_id=room_type.id,
                code=code,
                name=name,
                meal_plan=meal_plan,
                single_discount=Decimal(single),
                extra_adult=Decimal(adult),
                extra_child=Decimal(child),
            )

        plans = {
            "DLX-FLEX": make_plan(
                deluxe, "DLX-FLEX", "Deluxe Flexible", "room_only", 500, 1500, 750
            ),
            "DLX-NRF": make_plan(
                deluxe, "DLX-NRF", "Deluxe Non-refundable", "room_only", 500, 1500, 750
            ),
            "DLX-BB": make_plan(
                deluxe, "DLX-BB", "Deluxe with breakfast", "breakfast", 900, 1900, 950
            ),
            "STE-FLEX": make_plan(suite, "STE-FLEX", "Suite Flexible", "room_only", 0, 2500, 1200),
            "STE-HB": make_plan(
                suite, "STE-HB", "Suite, breakfast and dinner", "half_board", 0, 3700, 1800
            ),
        }
        db.add_all(plans.values())
        await db.flush()

        start = today()
        end = start + timedelta(days=settings.sync_horizon_days - 1)
        for room_type in (deluxe, suite):
            await ari.seed_inventory(db, room_type.id, room_type.total_units, start, end)
        base_prices = {
            "DLX-FLEX": 6500,
            "DLX-NRF": 5900,
            "DLX-BB": 7300,
            "STE-FLEX": 12000,
            "STE-HB": 14500,
        }
        for code, plan in plans.items():
            await ari.seed_rates(
                db, plan.id, Decimal(base_prices[code]), start, end, Decimal("1.15")
            )

        faststay = ChannelConnection(
            property_id=prop.id,
            connector_id="mock_ota",
            external_hotel_id="FS-1001",
            display_name="FastStay",
            credentials_encrypted=encrypt_json(
                {
                    "api_key": os.environ["MOCK_FASTSTAY_API_KEY"],
                    "webhook_secret": os.environ["MOCK_FASTSTAY_WEBHOOK_SECRET"],
                }
            ),
            settings={"base_url": "http://mock-ota-faststay:8000"},
            discount_pct=Decimal(20),
        )
        tripnest = ChannelConnection(
            property_id=prop.id,
            connector_id="mock_ota",
            external_hotel_id="TN-2001",
            display_name="TripNest",
            credentials_encrypted=encrypt_json(
                {
                    "api_key": os.environ["MOCK_TRIPNEST_API_KEY"],
                    "webhook_secret": os.environ["MOCK_TRIPNEST_WEBHOOK_SECRET"],
                }
            ),
            settings={"base_url": "http://mock-ota-tripnest:8000"},
            markup_pct=Decimal(15),
            availability_buffer=1,
        )
        db.add_all([faststay, tripnest])
        await db.flush()

        db.add_all(
            [
                RateRule(
                    property_id=prop.id,
                    name="Weekend",
                    kind="weekend",
                    adjustment_pct=Decimal(15),
                    weekdays=[5, 6],
                ),
                RateRule(
                    property_id=prop.id,
                    name="Busy (70%+ sold)",
                    kind="occupancy",
                    adjustment_pct=Decimal(10),
                    occupancy_threshold=70,
                    occupancy_direction="at_or_above",
                ),
                RateRule(
                    property_id=prop.id,
                    name="Quiet (under 30% sold)",
                    kind="occupancy",
                    adjustment_pct=Decimal(-10),
                    occupancy_threshold=30,
                    occupancy_direction="at_or_below",
                ),
            ]
        )

        for conn in (faststay, tripnest):
            for plan_code, room_code, rate_code in (
                ("DLX-FLEX", "DLX", "BAR"),
                ("DLX-NRF", "DLX", "NRF"),
                ("DLX-BB", "DLX", "BB"),
                ("STE-FLEX", "STE", "BAR"),
                ("STE-HB", "STE", "HB"),
            ):
                plan = plans[plan_code]
                db.add(
                    ChannelMapping(
                        connection_id=conn.id,
                        room_type_id=plan.room_type_id,
                        rate_plan_id=plan.id,
                        ext_room_code=room_code,
                        ext_rate_code=rate_code,
                    )
                )
        await db.flush()

        demo_bookings = [
            (faststay, "FS-100231", "DLX", "BB", 1, 3, 1, 2, 0, "Ananya Rao", 14600),
            (faststay, "FS-100245", "STE", "BAR", 2, 5, 2, 2, 1, "Lukas Meyer", 79200),
            (tripnest, "TN-58812", "STE", "HB", 3, 4, 2, 2, 0, "Priya Nair", 33350),
            (tripnest, "TN-58830", "DLX", "NRF", 4, 7, 2, 1, 0, "Daniel Kim", 39260),
        ]
        for conn, ext_id, room, rate, ci, co, rooms, adults, kids, guest, total in demo_bookings:
            await apply_reservation_event(
                db,
                conn,
                ReservationEvent(
                    external_id=ext_id,
                    kind="new",
                    revision=1,
                    room_code=room,
                    rate_code=rate,
                    check_in=start + timedelta(days=ci),
                    check_out=start + timedelta(days=co),
                    rooms=rooms,
                    adults=adults,
                    children=kids,
                    guest_name=guest,
                    total_amount=Decimal(total),
                    currency="INR",
                ),
            )

        for conn in (faststay, tripnest):
            await ari.mark_connection_full(db, conn.id, settings.sync_horizon_days)

        await db.commit()
    log.info("Seeded demo data. Sign in as %s", settings.seed_admin_email)
