import hashlib
import hmac
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from app.connectors.base import (
    ARIItem,
    CatalogRate,
    CatalogRoom,
    ConnectionContext,
    Connector,
    ConnectorError,
    ReservationEvent,
    WebhookAuthError,
    ensure_allowed_url,
    load_manifest,
)

EVENT_KINDS = {
    "reservation.created": "new",
    "reservation.modified": "modify",
    "reservation.cancelled": "cancel",
}


class MockOTAConnector(Connector):
    manifest = load_manifest(Path(__file__).with_name("manifest.yaml"))
    timeout = httpx.Timeout(10.0)

    def _hotel_url(self, ctx: ConnectionContext) -> str:
        base = str(ctx.settings.get("base_url", "")).rstrip("/")
        if not base:
            raise ConnectorError("base_url is not configured", retryable=False)
        ensure_allowed_url(base)
        return f"{base}/api/hotels/{ctx.external_hotel_id}"

    async def _call(
        self, ctx: ConnectionContext, method: str, path: str, payload: Any = None
    ) -> Any:
        url = f"{self._hotel_url(ctx)}{path}"
        headers = {"Authorization": f"Bearer {ctx.credentials['api_key']}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(method, url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise ConnectorError(f"Could not reach the OTA ({exc.__class__.__name__})") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise ConnectorError(f"The OTA returned HTTP {response.status_code}")
        if response.status_code >= 400:
            raise ConnectorError(
                f"The OTA rejected the request (HTTP {response.status_code}): "
                f"{response.text[:200]}",
                retryable=False,
            )
        return response.json()

    async def test_connection(self, ctx: ConnectionContext) -> None:
        await self._call(ctx, "GET", "/catalog")

    async def fetch_catalog(self, ctx: ConnectionContext) -> list[CatalogRoom]:
        data = await self._call(ctx, "GET", "/catalog")
        return [
            CatalogRoom(
                code=room["code"],
                name=room["name"],
                rates=tuple(
                    CatalogRate(code=r["code"], name=r["name"], meal_plan=r.get("meal_plan"))
                    for r in room["rates"]
                ),
            )
            for room in data["rooms"]
        ]

    async def push_ari(self, ctx: ConnectionContext, items: list[ARIItem]) -> None:
        await self._call(
            ctx,
            "POST",
            "/ari",
            {
                "items": [
                    {
                        "room_code": i.room_code,
                        "rate_code": i.rate_code,
                        "date": i.stay_date.isoformat(),
                        "available": i.available,
                        "closed": i.closed,
                        "price": None if i.price is None else str(i.price),
                        "min_stay": i.min_stay,
                        "occupancy_prices": {
                            str(adults): str(price)
                            for adults, price in (i.occupancy_prices or {}).items()
                        },
                        "max_children": i.max_children,
                        "child_price": None if i.child_price is None else str(i.child_price),
                        "discount_pct": None if i.discount_pct is None else str(i.discount_pct),
                    }
                    for i in items
                ]
            },
        )

    def identify_webhook(self, headers: Mapping[str, str], body: bytes) -> str:
        hotel_id = headers.get("x-hotel-id")
        if not hotel_id:
            raise WebhookAuthError("Missing X-Hotel-Id header")
        return hotel_id

    def verify_webhook(
        self, ctx: ConnectionContext, headers: Mapping[str, str], body: bytes
    ) -> None:
        secret = ctx.credentials["webhook_secret"].encode()
        expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get("x-signature", "")):
            raise WebhookAuthError("Invalid webhook signature")

    def parse_reservations(self, payload: dict[str, Any]) -> list[ReservationEvent]:
        kind = EVENT_KINDS.get(payload.get("event", ""))
        if kind is None:
            raise ValueError(f"Unsupported event type: {payload.get('event')!r}")
        r = payload["reservation"]
        guest = r.get("guest") or {}
        total = r.get("total")
        adults, children = r.get("adults"), r.get("children")
        return [
            ReservationEvent(
                external_id=str(r["id"]),
                kind=kind,  # type: ignore[arg-type]
                revision=int(r["revision"]),
                room_code=r["room_code"],
                rate_code=r.get("rate_code"),
                check_in=date.fromisoformat(r["check_in"]),
                check_out=date.fromisoformat(r["check_out"]),
                rooms=int(r.get("rooms", 1)),
                adults=None if adults is None else int(adults),
                children=None if children is None else int(children),
                guest_name=guest.get("name") or "Guest",
                guest_email=guest.get("email"),
                total_amount=None if total is None else Decimal(str(total)),
                currency=r.get("currency"),
            )
        ]


CONNECTOR = MockOTAConnector()
