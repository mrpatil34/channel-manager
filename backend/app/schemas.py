import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

MAX_RANGE_DAYS = 500


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Auth ---------------------------------------------------------------------------


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class UserOut(ORMModel):
    id: uuid.UUID
    email: str
    full_name: str


class OrganizationOut(BaseModel):
    id: uuid.UUID
    name: str
    role: str


class MeOut(BaseModel):
    user: UserOut
    organizations: list[OrganizationOut]
    csrf_token: str


# --- Properties ---------------------------------------------------------------------


def _check_timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError(f"Unknown timezone {value!r}. Use a name like Asia/Kolkata.")
    return value


Timezone = Annotated[str, Field(max_length=64), AfterValidator(_check_timezone)]


class PropertyIn(BaseModel):
    organization_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    timezone: Timezone = "UTC"
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class PropertyPatch(BaseModel):
    """Currency is fixed after creation: changing it would silently re-denominate every price."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: Timezone | None = None


class PropertyOut(ORMModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    timezone: str
    currency: str


class RoomTypeIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=200)
    total_units: int = Field(ge=1, le=2000)


class RoomTypePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    total_units: int | None = Field(default=None, ge=1, le=2000)


class RoomTypeOut(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    total_units: int


class RatePlanIn(BaseModel):
    room_type_id: uuid.UUID
    code: str = Field(pattern=r"^[A-Z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=200)
    base_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class RatePlanPatch(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class RatePlanOut(ORMModel):
    id: uuid.UUID
    room_type_id: uuid.UUID
    code: str
    name: str


class PropertyDetail(PropertyOut):
    room_types: list[RoomTypeOut]
    rate_plans: list[RatePlanOut]


# --- Availability, rates and inventory ------------------------------------------------


class ARIUpdate(BaseModel):
    room_type_id: uuid.UUID
    rate_plan_id: uuid.UUID | None = None
    date_from: date
    date_to: date
    allotment: int | None = Field(default=None, ge=0)
    price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    min_stay: int | None = Field(default=None, ge=1, le=30)
    closed: bool | None = None

    @model_validator(mode="after")
    def _check(self) -> "ARIUpdate":
        if self.date_to < self.date_from:
            raise ValueError("date_to must be on or after date_from")
        if (self.date_to - self.date_from).days >= MAX_RANGE_DAYS:
            raise ValueError(f"A single update can cover at most {MAX_RANGE_DAYS} days")
        has_rate_fields = any(v is not None for v in (self.price, self.min_stay, self.closed))
        if has_rate_fields and self.rate_plan_id is None:
            raise ValueError("price, min_stay and closed need a rate_plan_id")
        if not has_rate_fields and self.allotment is None:
            raise ValueError("Set at least one of allotment, price, min_stay or closed")
        return self


class ARIUpdateRequest(BaseModel):
    updates: list[ARIUpdate] = Field(min_length=1, max_length=100)


class ARIUpdateResult(BaseModel):
    updated_days: int


class InventoryCell(BaseModel):
    stay_date: date
    allotment: int | None
    sold: int
    available: int | None


class RateCell(BaseModel):
    stay_date: date
    price: float | None
    min_stay: int | None
    closed: bool


class RatePlanRow(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    cells: list[RateCell]


class RoomTypeRow(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    total_units: int
    inventory: list[InventoryCell]
    rate_plans: list[RatePlanRow]


class ARIGrid(BaseModel):
    start: date
    days: int
    dates: list[date]
    currency: str
    room_types: list[RoomTypeRow]


# --- Reservations ---------------------------------------------------------------------


class ReservationOut(BaseModel):
    id: uuid.UUID
    external_id: str
    channel: str
    status: str
    room_type: str
    rate_plan: str | None
    check_in: date
    check_out: date
    rooms: int
    guest_name: str
    total_amount: float | None
    currency: str | None
    created_at: datetime
    updated_at: datetime


class AlertOut(BaseModel):
    room_type_id: uuid.UUID
    room_type: str
    stay_date: date
    total_units: int
    sold: int


# --- Channels -------------------------------------------------------------------------


class FieldOut(BaseModel):
    key: str
    label: str
    secret: bool


class ConnectorOut(BaseModel):
    id: str
    name: str
    status: str
    description: str
    auth_fields: list[FieldOut]
    settings_fields: list[FieldOut]
    restrictions: list[str]
    reservations: str


class ConnectionIn(BaseModel):
    connector_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=200)
    external_hotel_id: str = Field(min_length=1, max_length=128)
    credentials: dict[str, str]
    settings: dict[str, str] = Field(default_factory=dict)
    markup_pct: Decimal = Field(default=Decimal(0), ge=-50, le=200)
    availability_buffer: int = Field(default=0, ge=0, le=100)


class ConnectionPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["active", "paused"] | None = None
    markup_pct: Decimal | None = Field(default=None, ge=-50, le=200)
    availability_buffer: int | None = Field(default=None, ge=0, le=100)
    # Blank values keep the stored value, so secrets never have to be sent back to the browser.
    credentials: dict[str, str] | None = None
    settings: dict[str, str] | None = None


class MappingIn(BaseModel):
    rate_plan_id: uuid.UUID
    ext_room_code: str = Field(min_length=1, max_length=64)
    ext_rate_code: str = Field(min_length=1, max_length=64)


class MappingsIn(BaseModel):
    mappings: list[MappingIn] = Field(max_length=500)


class MappingOut(ORMModel):
    id: uuid.UUID
    room_type_id: uuid.UUID
    rate_plan_id: uuid.UUID
    ext_room_code: str
    ext_rate_code: str


class ConnectionOut(BaseModel):
    id: uuid.UUID
    connector_id: str
    connector_name: str
    display_name: str
    external_hotel_id: str
    status: str
    sync_status: str
    last_success_at: datetime | None
    last_error: str | None
    consecutive_failures: int
    next_attempt_at: datetime | None
    pending_changes: int
    markup_pct: float
    availability_buffer: int
    settings: dict[str, str]
    mappings: list[MappingOut]


class CatalogRateOut(BaseModel):
    code: str
    name: str


class CatalogRoomOut(BaseModel):
    code: str
    name: str
    rates: list[CatalogRateOut]


class MappingSuggestion(BaseModel):
    rate_plan_id: uuid.UUID
    ext_room_code: str
    ext_rate_code: str
    score: float


class CatalogOut(BaseModel):
    rooms: list[CatalogRoomOut]
    suggestions: list[MappingSuggestion]


class SyncEventOut(BaseModel):
    id: int
    connection_id: uuid.UUID
    channel: str
    direction: str
    kind: str
    status: str
    item_count: int
    duration_ms: int | None
    message: str
    created_at: datetime
