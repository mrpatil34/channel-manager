"""The contract every OTA connector implements.

The core only ever deals in the types defined here. Anything OTA-specific (URLs,
payload formats, auth schemes, room codes) stays inside the connector's own folder.
"""

from __future__ import annotations

import abc
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml

from app.config import get_settings


class ConnectorError(Exception):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class WebhookAuthError(Exception):
    pass


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    secret: bool = False


@dataclass(frozen=True)
class Capabilities:
    restrictions: frozenset[str]
    max_items_per_request: int
    max_future_days: int
    reservations: Literal["webhook", "pull"]


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    status: Literal["alpha", "beta", "ga"]
    description: str
    auth_fields: tuple[FieldSpec, ...]
    settings_fields: tuple[FieldSpec, ...]
    capabilities: Capabilities


def _fields(section: Mapping[str, Any] | None) -> tuple[FieldSpec, ...]:
    return tuple(FieldSpec(**f) for f in (section or {}).get("fields", []))


def load_manifest(path: Path) -> Manifest:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    caps = data.get("capabilities", {})
    return Manifest(
        id=data["id"],
        name=data["name"],
        status=data.get("status", "alpha"),
        description=data.get("description", ""),
        auth_fields=_fields(data.get("auth")),
        settings_fields=_fields(data.get("settings")),
        capabilities=Capabilities(
            restrictions=frozenset(caps.get("restrictions", [])),
            max_items_per_request=int(caps.get("max_items_per_request", 100)),
            max_future_days=int(caps.get("max_future_days", 365)),
            reservations=caps.get("reservations", "webhook"),
        ),
    )


@dataclass(frozen=True)
class ConnectionContext:
    external_hotel_id: str
    credentials: Mapping[str, str]
    settings: Mapping[str, Any]


@dataclass(frozen=True)
class ARIItem:
    room_code: str
    rate_code: str
    stay_date: date
    available: int
    closed: bool
    price: Decimal | None
    min_stay: int | None
    # price is for base_occupancy adults. Connectors whose OTA supports occupancy-based
    # pricing send occupancy_prices (adults -> price) and child_price; others send price.
    base_occupancy: int = 2
    occupancy_prices: Mapping[int, Decimal] | None = None
    max_children: int = 0
    child_price: Decimal | None = None
    # Promotion shown on the OTA. price is already inflated so the guest still pays the hotel rate.
    discount_pct: Decimal | None = None


@dataclass(frozen=True)
class CatalogRate:
    code: str
    name: str
    meal_plan: str | None = None


@dataclass(frozen=True)
class CatalogRoom:
    code: str
    name: str
    rates: tuple[CatalogRate, ...]


@dataclass(frozen=True)
class ReservationEvent:
    external_id: str
    kind: Literal["new", "modify", "cancel"]
    revision: int
    room_code: str
    rate_code: str | None
    check_in: date
    check_out: date
    rooms: int
    guest_name: str
    adults: int | None = None
    children: int | None = None
    guest_email: str | None = None
    total_amount: Decimal | None = None
    currency: str | None = None


def ensure_allowed_url(url: str) -> None:
    host = urlparse(url).hostname or ""
    allowed = get_settings().allowed_ota_hosts
    if host not in allowed:
        raise ConnectorError(
            f"Blocked call to '{host}': it is not in ALLOWED_OTA_HOSTS for this environment",
            retryable=False,
        )


class Connector(abc.ABC):
    manifest: Manifest

    @abc.abstractmethod
    async def test_connection(self, ctx: ConnectionContext) -> None:
        """Raise ConnectorError if the credentials or hotel ID don't work."""

    @abc.abstractmethod
    async def fetch_catalog(self, ctx: ConnectionContext) -> list[CatalogRoom]:
        """Return the OTA's room and rate codes for this hotel, used for mapping."""

    @abc.abstractmethod
    async def push_ari(self, ctx: ConnectionContext, items: list[ARIItem]) -> None:
        """Send current availability and rates. Items are already within capability limits."""

    def identify_webhook(self, headers: Mapping[str, str], body: bytes) -> str:
        """Return the OTA's hotel ID for an incoming webhook, before signature checks."""
        raise WebhookAuthError(f"{self.manifest.name} does not send webhooks")

    def verify_webhook(
        self, ctx: ConnectionContext, headers: Mapping[str, str], body: bytes
    ) -> None:
        """Raise WebhookAuthError unless the webhook really came from the OTA."""
        raise WebhookAuthError(f"{self.manifest.name} does not send webhooks")

    def parse_reservations(self, payload: dict[str, Any]) -> list[ReservationEvent]:
        """Translate a stored (card-free) webhook payload into reservation events."""
        raise NotImplementedError
