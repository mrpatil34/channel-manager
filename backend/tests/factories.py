from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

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
from app.timeutil import today

PASSWORD = "correct-horse-battery"


async def login(client) -> str:
    """Signs in the make_setup owner and returns the CSRF token."""
    response = await client.post(
        "/api/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


@dataclass
class Setup:
    org: Organization
    user: User
    prop: Property
    room_type: RoomType
    rate_plan: RatePlan
    connection: ChannelConnection
    paused_connection: ChannelConnection


async def make_setup(db: AsyncSession, *, connector_id: str = "fake_ota") -> Setup:
    org = Organization(name="Test Org")
    user = User(email="owner@example.com", full_name="Owner", password_hash=hash_password(PASSWORD))
    db.add_all([org, user])
    await db.flush()
    db.add(Membership(user_id=user.id, organization_id=org.id, role="owner"))
    prop = Property(organization_id=org.id, name="Test Hotel", currency="INR")
    db.add(prop)
    await db.flush()
    room_type = RoomType(property_id=prop.id, code="DLX", name="Deluxe Room", total_units=5)
    db.add(room_type)
    await db.flush()
    rate_plan = RatePlan(
        property_id=prop.id, room_type_id=room_type.id, code="DLX-FLEX", name="Deluxe Flexible"
    )
    db.add(rate_plan)
    await db.flush()

    start = today()
    end = start + timedelta(days=29)
    await ari.seed_inventory(db, room_type.id, room_type.total_units, start, end)
    await ari.seed_rates(db, rate_plan.id, Decimal(1000), start, end)

    def connection(hotel_id: str, status: str) -> ChannelConnection:
        return ChannelConnection(
            property_id=prop.id,
            connector_id=connector_id,
            external_hotel_id=hotel_id,
            display_name=f"OTA {hotel_id}",
            credentials_encrypted=encrypt_json({"api_key": "k", "webhook_secret": "s3cret"}),
            settings={"base_url": "http://fake-ota.test"},
            markup_pct=Decimal(10),
            availability_buffer=1,
            status=status,
        )

    active = connection("H-1", "active")
    paused = connection("H-2", "paused")
    db.add_all([active, paused])
    await db.flush()
    for conn in (active, paused):
        db.add(
            ChannelMapping(
                connection_id=conn.id,
                room_type_id=room_type.id,
                rate_plan_id=rate_plan.id,
                ext_room_code="DLX",
                ext_rate_code="BAR",
            )
        )
    await db.commit()
    return Setup(org, user, prop, room_type, rate_plan, active, paused)
