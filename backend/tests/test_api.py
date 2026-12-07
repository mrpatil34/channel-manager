import hashlib
import hmac
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.main import app
from app.models import InboundMessage
from app.timeutil import today
from tests.factories import PASSWORD, make_setup


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _login(client) -> str:
    response = await client.post(
        "/api/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


async def test_wrong_password_is_rejected(db, client, fake_connector):
    await make_setup(db)
    response = await client.post(
        "/api/auth/login", json={"email": "owner@example.com", "password": "nope"}
    )
    assert response.status_code == 401


async def test_requests_without_session_are_rejected(client):
    assert (await client.get("/api/properties")).status_code == 401


async def test_writes_require_csrf_token(db, client, fake_connector):
    s = await make_setup(db)
    csrf = await _login(client)
    body = {
        "updates": [
            {
                "room_type_id": str(s.room_type.id),
                "date_from": today().isoformat(),
                "date_to": (today() + timedelta(days=1)).isoformat(),
                "allotment": 2,
            }
        ]
    }
    url = f"/api/properties/{s.prop.id}/ari"
    assert (await client.put(url, json=body)).status_code == 403
    response = await client.put(url, json=body, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200, response.text
    assert response.json() == {"updated_days": 2}

    grid = (await client.get(url)).json()
    assert grid["room_types"][0]["inventory"][0]["allotment"] == 2


async def test_other_users_cannot_see_the_property(db, client, fake_connector):
    s = await make_setup(db)
    await _login(client)
    assert (await client.get(f"/api/properties/{s.prop.id}")).status_code == 200
    other = "00000000-0000-0000-0000-000000000000"
    assert (await client.get(f"/api/properties/{other}")).status_code == 404


def _signed(body: bytes, secret: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-Hotel-Id": "H-1",
        "X-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
    }


async def test_webhook_rejects_bad_signature(db, client):
    await make_setup(db, connector_id="mock_ota")
    body = json.dumps({"event": "reservation.created"}).encode()
    response = await client.post("/webhooks/mock_ota", content=body, headers=_signed(body, "x"))
    assert response.status_code == 401


async def test_webhook_stores_payload_without_card_data(db, client):
    await make_setup(db, connector_id="mock_ota")
    payload = {
        "event": "reservation.created",
        "reservation": {"id": "R1", "payment_card": {"number": "4111111111111111"}},
    }
    body = json.dumps(payload).encode()
    response = await client.post(
        "/webhooks/mock_ota", content=body, headers=_signed(body, "s3cret")
    )
    assert response.status_code == 202, response.text
    msg = (await db.execute(select(InboundMessage))).scalar_one()
    assert msg.status == "received"
    assert "payment_card" not in msg.payload["reservation"]
    assert "4111" not in json.dumps(msg.payload)
