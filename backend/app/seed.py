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

        deluxe = RoomType(property_id=prop.id, code="DLX", name="Deluxe Room", total_units=10)
        suite = RoomType(property_id=prop.id, code="STE", name="Sea View Suite", total_units=4)
        db.add_all([deluxe, suite])
        await db.flush()

        plans = {
            "DLX-FLEX": RatePlan(
                property_id=prop.id, room_type_id=deluxe.id, code="DLX-FLEX", name="Deluxe Flexible"
            ),
            "DLX-NRF": RatePlan(
                property_id=prop.id,
                room_type_id=deluxe.id,
                code="DLX-NRF",
                name="Deluxe Non-refundable",
            ),
            "STE-FLEX": RatePlan(
                property_id=prop.id, room_type_id=suite.id, code="STE-FLEX", name="Suite Flexible"
            ),
        }
        db.add_all(plans.values())
        await db.flush()

        start = today()
        end = start + timedelta(days=settings.sync_horizon_days - 1)
        for room_type in (deluxe, suite):
            await ari.seed_inventory(db, room_type.id, room_type.total_units, start, end)
        base_prices = {"DLX-FLEX": 6500, "DLX-NRF": 5900, "STE-FLEX": 12000}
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

        for conn in (faststay, tripnest):
            for plan_code, room_code, rate_code in (
                ("DLX-FLEX", "DLX", "BAR"),
                ("DLX-NRF", "DLX", "NRF"),
                ("STE-FLEX", "STE", "BAR"),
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
            (faststay, "FS-100231", "DLX", "BAR", 1, 3, 1, "Ananya Rao", 13000),
            (faststay, "FS-100245", "STE", "BAR", 2, 5, 2, "Lukas Meyer", 72000),
            (tripnest, "TN-58812", "STE", "BAR", 3, 4, 2, "Priya Nair", 27600),
            (tripnest, "TN-58830", "DLX", "NRF", 4, 7, 2, "Daniel Kim", 40710),
        ]
        for conn, ext_id, room, rate, ci, co, rooms, guest, total in demo_bookings:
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
                    guest_name=guest,
                    total_amount=Decimal(total),
                    currency="INR",
                ),
            )

        for conn in (faststay, tripnest):
            await ari.mark_connection_full(db, conn.id, settings.sync_horizon_days)

        await db.commit()
    log.info("Seeded demo data. Sign in as %s", settings.seed_admin_email)
