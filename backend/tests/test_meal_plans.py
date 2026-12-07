import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.connectors import registry
from app.connectors.base import CatalogRate, CatalogRoom
from app.models import PendingPush, RatePlan, RoomType
from app.services import ari, sync
from app.services.mapping import suggest
from app.services.pricing import occupancy_prices
from app.timeutil import today
from tests.factories import login, make_setup


def test_prices_per_number_of_adults():
    prices = occupancy_prices(
        Decimal(4000),
        base_occupancy=2,
        max_adults=4,
        single_discount=Decimal(500),
        extra_adult=Decimal(1200),
    )
    assert prices == {1: 3500, 2: 4000, 3: 5200, 4: 6400}


def test_single_discount_only_applies_when_the_price_is_for_more_guests():
    common = {"max_adults": 2, "single_discount": Decimal(500), "extra_adult": Decimal(900)}
    assert occupancy_prices(Decimal(3000), base_occupancy=1, **common) == {1: 3000, 2: 3900}
    # A discount that would make the room free leaves that guest count unsold.
    assert occupancy_prices(Decimal(500), base_occupancy=2, **common) == {2: 500}


async def test_push_sends_marked_up_prices_per_guest(db, fake_connector):
    s = await make_setup(db)
    s.room_type.max_adults = 3
    s.room_type.max_children = 1
    s.rate_plan.single_discount = Decimal(100)
    s.rate_plan.extra_adult = Decimal(300)
    s.rate_plan.extra_child = Decimal(150)
    day = today() + timedelta(days=1)
    await ari.mark_dirty(db, s.prop.id, s.room_type.id, day, day)
    await db.commit()

    await sync.push_connection(s.connection.id)

    [[item]] = fake_connector.pushes
    assert item.price == Decimal("1100.00")  # 1000 with the connection's 10% markup
    assert item.base_occupancy == 2
    assert item.occupancy_prices == {
        1: Decimal("990.00"),
        2: Decimal("1100.00"),
        3: Decimal("1430.00"),
    }
    assert (item.max_children, item.child_price) == (1, Decimal("165.00"))


def test_mapping_suggestions_prefer_the_same_meal_plan():
    room = RoomType(id=uuid.uuid4(), code="DLX", name="Deluxe Room", total_units=5)
    plan = RatePlan(
        id=uuid.uuid4(),
        room_type_id=room.id,
        code="DLX-BB",
        name="Deluxe Flexible",
        meal_plan="breakfast",
    )
    catalog = [
        CatalogRoom(
            "DLX",
            "Deluxe Room",
            (
                CatalogRate("BAR", "Flexible", "room_only"),
                CatalogRate("BB", "Bed and breakfast", "breakfast"),
            ),
        )
    ]
    [s] = suggest([room], [plan], catalog)
    assert s.ext_rate_code == "BB"


def test_mock_connector_reads_guest_counts():
    payload = {
        "event": "reservation.created",
        "reservation": {
            "id": "FS-1",
            "revision": 1,
            "room_code": "DLX",
            "rate_code": "BB",
            "check_in": "2027-01-10",
            "check_out": "2027-01-12",
            "rooms": 1,
            "adults": 2,
            "children": 1,
            "guest": {"name": "A Guest"},
        },
    }
    [event] = registry.get("mock_ota").parse_reservations(payload)
    assert (event.adults, event.children) == (2, 1)


async def _pending(db, connection_id) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(PendingPush)
            .where(PendingPush.connection_id == connection_id)
        )
    ).scalar_one()


async def test_meal_plan_and_guest_charges_through_the_api(db, client, fake_connector):
    s = await make_setup(db)
    pid, room_type_id, connection_id = s.prop.id, s.room_type.id, s.connection.id
    h = {"X-CSRF-Token": await login(client)}

    r = await client.post(
        f"/api/properties/{pid}/room-types",
        json={"code": "TWN", "name": "Twin", "total_units": 2, "base_occupancy": 3},
        headers=h,
    )
    assert r.status_code == 422  # price for 3 guests in a room for at most 2 adults

    plan = {
        "room_type_id": str(room_type_id),
        "code": "DLX-BB",
        "name": "With breakfast",
        "base_price": 1200,
        "meal_plan": "breakfast",
        "extra_adult": 400,
    }
    r = await client.post(
        f"/api/properties/{pid}/rate-plans", json={**plan, "single_discount": 1200}, headers=h
    )
    assert r.status_code == 422  # the discount would make one guest stay free

    r = await client.post(
        f"/api/properties/{pid}/rate-plans", json={**plan, "single_discount": 200}, headers=h
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert (created["meal_plan"], created["single_discount"]) == ("breakfast", 200)

    r = await client.patch(
        f"/api/properties/{pid}/room-types/{room_type_id}",
        json={"max_adults": 3, "max_children": 2},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert await _pending(db, connection_id) > 0

    day = today().isoformat()
    r = await client.put(
        f"/api/properties/{pid}/ari",
        json={
            "updates": [
                {
                    "room_type_id": str(room_type_id),
                    "rate_plan_id": created["id"],
                    "date_from": day,
                    "date_to": day,
                    "price": 150,
                }
            ]
        },
        headers=h,
    )
    assert r.status_code == 422  # below the 200 single discount

    grid = (await client.get(f"/api/properties/{pid}/ari?days=1")).json()
    [room] = grid["room_types"]
    assert (room["max_adults"], room["max_children"]) == (3, 2)
    meal_plans = {p["name"]: p["meal_plan"] for p in room["rate_plans"]}
    assert meal_plans == {"Deluxe Flexible": "room_only", "With breakfast": "breakfast"}
