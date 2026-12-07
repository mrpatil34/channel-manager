"""Starting point for a new OTA connector.

Only translation and HTTP calls belong here. Queues, retries, backoff, rate limiting,
logging and reconciliation are handled by the shared runtime in app/services/sync.py.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.connectors.base import (
    ARIItem,
    CatalogRoom,
    ConnectionContext,
    Connector,
    ReservationEvent,
    load_manifest,
)


class TemplateConnector(Connector):
    manifest = load_manifest(Path(__file__).with_name("manifest.yaml"))

    async def test_connection(self, ctx: ConnectionContext) -> None:
        raise NotImplementedError

    async def fetch_catalog(self, ctx: ConnectionContext) -> list[CatalogRoom]:
        raise NotImplementedError

    async def push_ari(self, ctx: ConnectionContext, items: list[ARIItem]) -> None:
        # Call ensure_allowed_url(base_url) before any request.
        raise NotImplementedError

    def identify_webhook(self, headers: Mapping[str, str], body: bytes) -> str:
        raise NotImplementedError

    def verify_webhook(
        self, ctx: ConnectionContext, headers: Mapping[str, str], body: bytes
    ) -> None:
        raise NotImplementedError

    def parse_reservations(self, payload: dict[str, Any]) -> list[ReservationEvent]:
        raise NotImplementedError


CONNECTOR = TemplateConnector()
