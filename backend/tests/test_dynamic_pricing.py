from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from app.models import RateRule
from app.services import ari, sync
from app.services.rules import Rule, apply_rules, inflate_for_discount, occupancy_pct
from app.timeutil import today
from tests.factories import login, make_setup

ROOM = uuid4()
FRIDAY = date(2026, 12, 11)  # a Friday
SATURDAY = date(2026, 12, 12)


def _rule(**kwargs) -> Rule:
    defaults = dict(name="r", kind="weekend", adjustment_pct=Decimal(15), weekdays=(5, 6))
    defaults.update(kwargs)
    return Rule(**defaults)


def test_occupancy_season_and_weekend_stack_then_clamp():
    rules = [
        _rule(kind="weekend", adjustment_pct=Decimal(15), weekdays=(5, 6)),
        _rule(
            kind="occupancy",
            adjustment_pct=Decimal(10),
            occupancy_threshold=70,
            occupancy_direction="at_or_above",
        ),
        _rule(
            kind="season",
            adjustment_pct=Decimal(20),
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 31),
        ),
    ]
    # 1000 * 1.15 * 1.10 * 1.20 = 1518
    stacked = apply_rules(
        Decimal(1000), rules, stay_date=FRIDAY, room_type_id=ROOM, occupancy=Decimal(80)
    )
    assert stacked == Decimal("1518.00")
    capped = apply_rules(
        Decimal(1000),
        rules,
        stay_date=FRIDAY,
        room_type_id=ROOM,
        occupancy=Decimal(80),
        max_price=Decimal(1400),
    )
    assert capped == Decimal("1400.00")
    weekday = apply_rules(
        Decimal(1000), rules, stay_date=date(2026, 12, 9), room_type_id=ROOM, occupancy=Decimal(10)
    )
    assert weekday == Decimal("1200.00")  # season only


def test_season_wraps_new_year_and_occupancy_is_sold_over_rooms():
    rule = _rule(
        kind="season",
        adjustment_pct=Decimal(30),
        start_date=date(2026, 12, 20),
        end_date=date(2027, 1, 5),
    )
    assert apply_rules(
        Decimal(1000), [rule], stay_date=date(2026, 12, 25), room_type_id=ROOM, occupancy=0
    ) == Decimal("1300.00")
    assert apply_rules(
        Decimal(1000), [rule], stay_date=date(2026, 1, 3), room_type_id=ROOM, occupancy=0
    ) == Decimal("1300.00")
    assert apply_rules(
        Decimal(1000), [rule], stay_date=date(2026, 6, 1), room_type_id=ROOM, occupancy=0
    ) == Decimal("1000.00")
    assert occupancy_pct(7, 10) == Decimal("70.00")


def test_discount_inflates_so_the_guest_still_pays_the_hotel_price():
    assert inflate_for_discount(Decimal(5000), Decimal(20)) == Decimal("6250.00")
    assert inflate_for_discount(Decimal(5000), Decimal(0)) == Decimal(5000)


async def test_push_applies_rules_markup_and_discount(db, fake_connector):
    s = await make_setup(db)
    s.connection.discount_pct = Decimal(20)
    db.add(
        RateRule(
            property_id=s.prop.id,
            name="Always on",
            kind="occupancy",
            adjustment_pct=Decimal(10),
            occupancy_threshold=100,
            occupancy_direction="at_or_below",
        )
    )
    day = today() + timedelta(days=1)
    await ari.mark_dirty(db, s.prop.id, s.room_type.id, day, day)
    await db.commit()

    await sync.push_connection(s.connection.id)
    [[item]] = fake_connector.pushes
    # calendar 1000 * 1.10 occupancy * 1.10 markup / 0.80 discount = 1512.50
    assert item.price == Decimal("1512.50")
    assert item.discount_pct == Decimal(20)


async def test_rate_rules_api_and_grid_final_price(db, client, fake_connector):
    s = await make_setup(db)
    h = {"X-CSRF-Token": await login(client)}
    pid = s.prop.id
    r = await client.post(
        f"/api/properties/{pid}/rate-rules",
        json={
            "name": "Fri-Sat",
            "kind": "weekend",
            "adjustment_pct": 15,
            "weekdays": [5, 6],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    rule_id = r.json()["id"]

    r = await client.post(
        f"/api/properties/{pid}/rate-rules",
        json={"name": "Broken occupancy", "kind": "occupancy", "adjustment_pct": 10},
        headers=h,
    )
    assert r.status_code == 422

    days_ahead = (4 - today().weekday()) % 7
    friday = today() + timedelta(days=days_ahead)
    grid = (await client.get(f"/api/properties/{pid}/ari?start={friday.isoformat()}&days=1")).json()
    cell = grid["room_types"][0]["rate_plans"][0]["cells"][0]
    assert cell["price"] == 1000
    assert cell["final_price"] == 1150

    r = await client.patch(
        f"/api/connections/{s.connection.id}", json={"discount_pct": 20}, headers=h
    )
    assert r.status_code == 200, r.text
    assert r.json()["discount_pct"] == 20

    r = await client.delete(f"/api/properties/{pid}/rate-rules/{rule_id}", headers=h)
    assert r.status_code == 204
