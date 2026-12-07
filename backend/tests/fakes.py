from collections.abc import Mapping
from typing import Any

from app.connectors.base import (
    ARIItem,
    Capabilities,
    CatalogRate,
    CatalogRoom,
    ConnectionContext,
    Connector,
    ConnectorError,
    FieldSpec,
    Manifest,
    ReservationEvent,
)


class FakeConnector(Connector):
    manifest = Manifest(
        id="fake_ota",
        name="Fake OTA",
        status="ga",
        description="In-memory connector for tests",
        auth_fields=(FieldSpec("api_key", "API key", True),),
        settings_fields=(),
        capabilities=Capabilities(
            restrictions=frozenset({"closed", "min_stay"}),
            max_items_per_request=2,
            max_future_days=400,
            reservations="webhook",
        ),
    )

    def __init__(self) -> None:
        self.pushes: list[list[ARIItem]] = []
        self.fail_with: ConnectorError | None = None
        self.events: list[ReservationEvent] = []

    async def test_connection(self, ctx: ConnectionContext) -> None:
        if self.fail_with:
            raise self.fail_with

    async def fetch_catalog(self, ctx: ConnectionContext) -> list[CatalogRoom]:
        return [CatalogRoom("DLX", "Deluxe Room", (CatalogRate("BAR", "Best available"),))]

    async def push_ari(self, ctx: ConnectionContext, items: list[ARIItem]) -> None:
        if self.fail_with:
            raise self.fail_with
        self.pushes.append(items)

    def identify_webhook(self, headers: Mapping[str, str], body: bytes) -> str:
        return headers["x-hotel-id"]

    def verify_webhook(self, ctx, headers, body) -> None:
        return None

    def parse_reservations(self, payload: dict[str, Any]) -> list[ReservationEvent]:
        return self.events
