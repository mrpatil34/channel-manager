from datetime import timedelta

from sqlalchemy import func, select

from app.connectors.base import ConnectorError
from app.models import ChannelConnection, InventoryDay, PendingPush, Reservation
from app.security import decrypt_json
from app.timeutil import today
from tests.factories import login, make_setup


async def test_onboarding_a_new_hotel_end_to_end(db, client, fake_connector):
    s = await make_setup(db)
    h = {"X-CSRF-Token": await login(client)}

    r = await client.post(
        "/api/properties",
        json={
            "organization_id": str(s.org.id),
            "name": "Hill Lodge",
            "timezone": "Asia/Kolkata",
            "currency": "INR",
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    r = await client.post(
        f"/api/properties/{pid}/room-types",
        json={"code": "DLX", "name": "Deluxe Room", "total_units": 6},
        headers=h,
    )
    assert r.status_code == 201, r.text
    room_type_id = r.json()["id"]
    r = await client.post(
        f"/api/properties/{pid}/rate-plans",
        json={"room_type_id": room_type_id, "code": "FLEX", "name": "Flexible", "base_price": 4200},
        headers=h,
    )
    assert r.status_code == 201, r.text
    rate_plan_id = r.json()["id"]

    r = await client.post(
        f"/api/properties/{pid}/connections",
        json={
            "connector_id": "fake_ota",
            "display_name": "Fake OTA",
            "external_hotel_id": "H-9",
            "credentials": {"api_key": "k"},
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    conn_id = r.json()["id"]

    catalog = (await client.get(f"/api/connections/{conn_id}/catalog")).json()
    assert catalog["suggestions"][0]["rate_plan_id"] == rate_plan_id
    r = await client.put(
        f"/api/connections/{conn_id}/mappings",
        json={
            "mappings": [
                {"rate_plan_id": rate_plan_id, "ext_room_code": "DLX", "ext_rate_code": "BAR"}
            ]
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["pending_changes"] > 0


async def test_unknown_timezone_is_rejected(db, client, fake_connector):
    s = await make_setup(db)
    r = await client.patch(
        f"/api/properties/{s.prop.id}",
        json={"timezone": "Mars/Olympus"},
        headers={"X-CSRF-Token": await login(client)},
    )
    assert r.status_code == 422


async def _allotments(db, room_type_id) -> dict[int, int]:
    rows = await db.execute(
        select(InventoryDay.stay_date, InventoryDay.allotment).where(
            InventoryDay.room_type_id == room_type_id
        )
    )
    return {(d - today()).days: a for d, a in rows}


async def test_changing_room_count_rescales_untouched_days_and_queues_pushes(
    db, client, fake_connector
):
    s = await make_setup(db)
    room_type_id, connection_id = s.room_type.id, s.connection.id
    h = {"X-CSRF-Token": await login(client)}
    day3 = (today() + timedelta(days=3)).isoformat()
    await client.put(
        f"/api/properties/{s.prop.id}/ari",
        json={
            "updates": [
                {
                    "room_type_id": str(s.room_type.id),
                    "date_from": day3,
                    "date_to": day3,
                    "allotment": 2,
                }
            ]
        },
        headers=h,
    )
    await db.execute(PendingPush.__table__.delete())
    await db.commit()

    url = f"/api/properties/{s.prop.id}/room-types/{s.room_type.id}"
    r = await client.patch(url, json={"total_units": 8}, headers=h)
    assert r.status_code == 200, r.text
    allotments = await _allotments(db, s.room_type.id)
    assert allotments[0] == 8
    assert allotments[3] == 2

    await client.patch(url, json={"total_units": 1}, headers=h)
    db.expire_all()
    allotments = await _allotments(db, room_type_id)
    assert allotments[0] == 1
    assert allotments[3] == 1

    queued = (
        await db.execute(
            select(func.count())
            .select_from(PendingPush)
            .where(PendingPush.connection_id == connection_id)
        )
    ).scalar_one()
    assert queued > 0


async def test_deletes_are_blocked_while_they_would_strand_bookings_or_otas(
    db, client, fake_connector
):
    s = await make_setup(db)
    h = {"X-CSRF-Token": await login(client)}
    base = f"/api/properties/{s.prop.id}"

    assert (
        await client.delete(f"{base}/rate-plans/{s.rate_plan.id}", headers=h)
    ).status_code == 409
    assert (
        await client.delete(f"{base}/room-types/{s.room_type.id}", headers=h)
    ).status_code == 409
    assert (await client.delete(base, headers=h)).status_code == 409

    booking = Reservation(
        property_id=s.prop.id,
        connection_id=s.connection.id,
        external_id="B-1",
        revision=1,
        status="confirmed",
        room_type_id=s.room_type.id,
        rate_plan_id=s.rate_plan.id,
        check_in=today() + timedelta(days=2),
        check_out=today() + timedelta(days=4),
        rooms=1,
        guest_name="Guest",
    )
    db.add(booking)
    await db.commit()
    r = await client.delete(f"/api/connections/{s.connection.id}", headers=h)
    assert r.status_code == 409
    assert "upcoming" in r.json()["detail"]

    r = await client.delete(f"/api/connections/{s.paused_connection.id}", headers=h)
    assert r.status_code == 204
    booking.status = "cancelled"
    await db.commit()
    assert (
        await client.delete(f"/api/connections/{s.connection.id}", headers=h)
    ).status_code == 204

    # The cancelled booking went with its channel, so nothing blocks the rest any more.
    assert (
        await client.delete(f"{base}/rate-plans/{s.rate_plan.id}", headers=h)
    ).status_code == 204
    assert (
        await client.delete(f"{base}/room-types/{s.room_type.id}", headers=h)
    ).status_code == 204
    assert (await client.delete(base, headers=h)).status_code == 204
    assert (await client.get(base)).status_code == 404


async def test_conflicting_mappings_are_rejected(db, client, fake_connector):
    s = await make_setup(db)
    h = {"X-CSRF-Token": await login(client)}
    base = f"/api/properties/{s.prop.id}"
    nrf = (
        await client.post(
            f"{base}/rate-plans",
            json={
                "room_type_id": str(s.room_type.id),
                "code": "NRF",
                "name": "NRF",
                "base_price": 900,
            },
            headers=h,
        )
    ).json()
    suite = (
        await client.post(
            f"{base}/room-types", json={"code": "STE", "name": "Suite", "total_units": 2}, headers=h
        )
    ).json()
    suite_plan = (
        await client.post(
            f"{base}/rate-plans",
            json={
                "room_type_id": suite["id"],
                "code": "STE-FLEX",
                "name": "Suite",
                "base_price": 3000,
            },
            headers=h,
        )
    ).json()
    url = f"/api/connections/{s.connection.id}/mappings"

    def m(plan_id, room, rate):
        return {"rate_plan_id": str(plan_id), "ext_room_code": room, "ext_rate_code": rate}

    same_target = [m(s.rate_plan.id, "DLX", "BAR"), m(nrf["id"], "DLX", "BAR")]
    r = await client.put(url, json={"mappings": same_target}, headers=h)
    assert r.status_code == 422

    two_room_types = [m(s.rate_plan.id, "DLX", "BAR"), m(suite_plan["id"], "DLX", "NRF")]
    r = await client.put(url, json={"mappings": two_room_types}, headers=h)
    assert r.status_code == 422

    ok = [
        m(s.rate_plan.id, "DLX", "BAR"),
        m(nrf["id"], "DLX", "NRF"),
        m(suite_plan["id"], "STE", "BAR"),
    ]
    assert (await client.put(url, json={"mappings": ok}, headers=h)).status_code == 200


async def test_credentials_update_keeps_blank_secrets_and_is_tested_first(
    db, client, fake_connector
):
    s = await make_setup(db)
    connection_id = s.connection.id
    h = {"X-CSRF-Token": await login(client)}
    url = f"/api/connections/{connection_id}"

    async def stored_key() -> str:
        db.expire_all()
        conn = await db.get(ChannelConnection, connection_id)
        return decrypt_json(conn.credentials_encrypted)["api_key"]

    r = await client.patch(
        url, json={"display_name": "Renamed", "credentials": {"api_key": ""}}, headers=h
    )
    assert r.status_code == 200, r.text
    assert r.json()["display_name"] == "Renamed"
    assert await stored_key() == "k"

    fake_connector.fail_with = ConnectorError("bad key", retryable=False)
    r = await client.patch(url, json={"credentials": {"api_key": "wrong"}}, headers=h)
    assert r.status_code == 400
    assert await stored_key() == "k"

    fake_connector.fail_with = None
    r = await client.patch(url, json={"credentials": {"api_key": "new"}}, headers=h)
    assert r.status_code == 200
    assert await stored_key() == "new"
