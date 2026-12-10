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


Guests = Annotated[int, Field(ge=1, le=20)]
Children = Annotated[int, Field(ge=0, le=10)]
Charge = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
MealPlan = Literal["room_only", "breakfast", "half_board", "full_board"]


def check_occupancy(base_occupancy: int, max_adults: int) -> None:
    if base_occupancy > max_adults:
        raise ValueError(
            f"The price can't include {base_occupancy} guests when the room takes at most "
            f"{max_adults} adults."
        )


class RoomTypeIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=200)
    total_units: int = Field(ge=1, le=2000)
    base_occupancy: Guests = 2
    max_adults: Guests = 2
    max_children: Children = 0

    @model_validator(mode="after")
    def _check(self) -> "RoomTypeIn":
        check_occupancy(self.base_occupancy, self.max_adults)
        return self


class RoomTypePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    total_units: int | None = Field(default=None, ge=1, le=2000)
    base_occupancy: Guests | None = None
    max_adults: Guests | None = None
    max_children: Children | None = None


class RoomTypeOut(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    total_units: int
    base_occupancy: int
    max_adults: int
    max_children: int


class RatePlanIn(BaseModel):
    room_type_id: uuid.UUID
    code: str = Field(pattern=r"^[A-Z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=200)
    base_price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    meal_plan: MealPlan = "room_only"
    single_discount: Charge = Decimal(0)
    extra_adult: Charge = Decimal(0)
    extra_child: Charge = Decimal(0)
    min_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    max_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)

    @model_validator(mode="after")
    def _limits(self) -> "RatePlanIn":
        if self.min_price and self.max_price and self.min_price > self.max_price:
            raise ValueError("min_price cannot be greater than max_price.")
        return self


class RatePlanPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    meal_plan: MealPlan | None = None
    single_discount: Charge | None = None
    extra_adult: Charge | None = None
    extra_child: Charge | None = None
    min_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    max_price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)


class RatePlanOut(ORMModel):
    id: uuid.UUID
    room_type_id: uuid.UUID
    code: str
    name: str
    meal_plan: MealPlan
    single_discount: float
    extra_adult: float
    extra_child: float
    min_price: float | None
    max_price: float | None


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
    final_price: float | None = None
    min_stay: int | None
    closed: bool


class RatePlanRow(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    meal_plan: MealPlan
    single_discount: float
    extra_adult: float
    extra_child: float
    min_price: float | None = None
    max_price: float | None = None
    cells: list[RateCell]


class RoomTypeRow(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    total_units: int
    base_occupancy: int
    max_adults: int
    max_children: int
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
    meal_plan: MealPlan | None
    check_in: date
    check_out: date
    rooms: int
    adults: int | None
    children: int | None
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
    discount_pct: Decimal = Field(default=Decimal(0), ge=0, lt=100)
    availability_buffer: int = Field(default=0, ge=0, le=100)


class ConnectionPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["active", "paused"] | None = None
    markup_pct: Decimal | None = Field(default=None, ge=-50, le=200)
    discount_pct: Decimal | None = Field(default=None, ge=0, lt=100)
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
    discount_pct: float
    availability_buffer: int
    settings: dict[str, str]
    mappings: list[MappingOut]


class CatalogRateOut(BaseModel):
    code: str
    name: str
    meal_plan: MealPlan | None = None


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


# --- Dynamic pricing ------------------------------------------------------------------

RuleKind = Literal["occupancy", "season", "weekend"]
OccupancyDirection = Literal["at_or_above", "at_or_below"]


class RateRuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: RuleKind
    adjustment_pct: Decimal = Field(ge=-90, le=200, max_digits=6, decimal_places=2)
    active: bool = True
    room_type_id: uuid.UUID | None = None
    occupancy_threshold: int | None = Field(default=None, ge=0, le=100)
    occupancy_direction: OccupancyDirection | None = None
    start_date: date | None = None
    end_date: date | None = None
    weekdays: list[int] | None = None

    @model_validator(mode="after")
    def _check(self) -> "RateRuleIn":
        if self.kind == "occupancy":
            if self.occupancy_threshold is None or self.occupancy_direction is None:
                raise ValueError(
                    "Occupancy rules need a threshold (0–100) and at_or_above or at_or_below."
                )
        elif self.kind == "season":
            if self.start_date is None or self.end_date is None:
                raise ValueError("Season rules need a start date and an end date.")
        elif self.kind == "weekend":
            days = self.weekdays or []
            if not days or any(d < 1 or d > 7 for d in days):
                raise ValueError("Weekend rules need weekdays from 1 (Monday) to 7 (Sunday).")
            self.weekdays = sorted(set(days))
        return self


class RateRulePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    adjustment_pct: Decimal | None = Field(
        default=None, ge=-90, le=200, max_digits=6, decimal_places=2
    )
    active: bool | None = None
    room_type_id: uuid.UUID | None = None
    occupancy_threshold: int | None = Field(default=None, ge=0, le=100)
    occupancy_direction: OccupancyDirection | None = None
    start_date: date | None = None
    end_date: date | None = None
    weekdays: list[int] | None = None


class RateRuleOut(ORMModel):
    id: uuid.UUID
    property_id: uuid.UUID
    room_type_id: uuid.UUID | None
    name: str
    kind: RuleKind
    adjustment_pct: float
    active: bool
    occupancy_threshold: int | None
    occupancy_direction: OccupancyDirection | None
    start_date: date | None
    end_date: date | None
    weekdays: list[int] | None
    created_at: datetime
