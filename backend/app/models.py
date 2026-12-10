import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _uuid_pk():
    return mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _created_at():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _fk(target: str, *, ondelete: str = "CASCADE", **kwargs: Any):
    return mapped_column(UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), **kwargs)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _created_at()


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(Text)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Membership(Base):
    __tablename__ = "memberships"

    user_id: Mapped[uuid.UUID] = _fk("users.id", primary_key=True)
    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", primary_key=True)
    role: Mapped[str] = mapped_column(String(20))


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = _fk("users.id", index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Property(Base):
    __tablename__ = "properties"

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", index=True)
    name: Mapped[str] = mapped_column(String(200))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", server_default="UTC")
    currency: Mapped[str] = mapped_column(String(3))
    created_at: Mapped[datetime] = _created_at()


class RoomType(Base):
    __tablename__ = "room_types"
    __table_args__ = (UniqueConstraint("property_id", "code"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    property_id: Mapped[uuid.UUID] = _fk("properties.id", index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    total_units: Mapped[int] = mapped_column(Integer)
    # Rate plan prices are for base_occupancy adults; other guest counts are derived from
    # each rate plan's single_discount, extra_adult and extra_child.
    base_occupancy: Mapped[int] = mapped_column(Integer, default=2, server_default="2")
    max_adults: Mapped[int] = mapped_column(Integer, default=2, server_default="2")
    max_children: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = _created_at()


def _money_default():
    return mapped_column(Numeric(12, 2), default=Decimal(0), server_default="0")


class RatePlan(Base):
    __tablename__ = "rate_plans"
    __table_args__ = (UniqueConstraint("property_id", "code"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    property_id: Mapped[uuid.UUID] = _fk("properties.id", index=True)
    room_type_id: Mapped[uuid.UUID] = _fk("room_types.id", index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    meal_plan: Mapped[str] = mapped_column(
        String(20), default="room_only", server_default="room_only"
    )
    single_discount: Mapped[Decimal] = _money_default()
    extra_adult: Mapped[Decimal] = _money_default()
    extra_child: Mapped[Decimal] = _money_default()
    # Bounds for the price after rate rules; the calendar price itself is never clamped.
    min_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    max_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = _created_at()


class RateRule(Base):
    """Adjusts calendar prices by a percentage on matching nights before they are pushed.

    kind decides which fields apply: occupancy uses occupancy_threshold/direction, season uses
    start_date/end_date, weekend uses weekdays (ISO numbers, Monday = 1).
    """

    __tablename__ = "rate_rules"

    id: Mapped[uuid.UUID] = _uuid_pk()
    property_id: Mapped[uuid.UUID] = _fk("properties.id", index=True)
    room_type_id: Mapped[uuid.UUID | None] = _fk("room_types.id", nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20))
    adjustment_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    occupancy_threshold: Mapped[int | None] = mapped_column(Integer)
    occupancy_direction: Mapped[str | None] = mapped_column(String(20))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    weekdays: Mapped[list[int] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()


class InventoryDay(Base):
    """Rooms the hotel wants to sell (allotment) and rooms already booked (sold) per night."""

    __tablename__ = "inventory_days"

    room_type_id: Mapped[uuid.UUID] = _fk("room_types.id", primary_key=True)
    stay_date: Mapped[date] = mapped_column(Date, primary_key=True)
    allotment: Mapped[int] = mapped_column(Integer)
    sold: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RateDay(Base):
    __tablename__ = "rate_days"

    rate_plan_id: Mapped[uuid.UUID] = _fk("rate_plans.id", primary_key=True)
    stay_date: Mapped[date] = mapped_column(Date, primary_key=True)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    min_stay: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    closed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChannelConnection(Base):
    """One hotel's connection to one OTA."""

    __tablename__ = "channel_connections"
    __table_args__ = (UniqueConstraint("connector_id", "external_hotel_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    property_id: Mapped[uuid.UUID] = _fk("properties.id", index=True)
    connector_id: Mapped[str] = mapped_column(String(64))
    external_hotel_id: Mapped[str] = mapped_column(String(128))
    display_name: Mapped[str] = mapped_column(String(200))
    credentials_encrypted: Mapped[str] = mapped_column(Text)
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    markup_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0, server_default="0")
    # Prices are raised so that after this promotion discount the guest pays the hotel's price.
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0, server_default="0")
    availability_buffer: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    sync_status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending"
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class ChannelMapping(Base):
    __tablename__ = "channel_mappings"
    __table_args__ = (UniqueConstraint("connection_id", "rate_plan_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    connection_id: Mapped[uuid.UUID] = _fk("channel_connections.id", index=True)
    room_type_id: Mapped[uuid.UUID] = _fk("room_types.id")
    rate_plan_id: Mapped[uuid.UUID] = _fk("rate_plans.id")
    ext_room_code: Mapped[str] = mapped_column(String(64))
    ext_rate_code: Mapped[str] = mapped_column(String(64))


class PendingPush(Base):
    """A room type and night whose current state still has to reach one connection.

    Written in the same transaction as the change itself, so no update is lost if a
    process crashes before the OTA is told.
    """

    __tablename__ = "pending_pushes"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    connection_id: Mapped[uuid.UUID] = _fk("channel_connections.id", index=True)
    room_type_id: Mapped[uuid.UUID] = _fk("room_types.id")
    stay_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()


class InboundMessage(Base):
    __tablename__ = "inbound_messages"

    id: Mapped[uuid.UUID] = _uuid_pk()
    connector_id: Mapped[str] = mapped_column(String(64))
    external_hotel_id: Mapped[str] = mapped_column(String(128))
    connection_id: Mapped[uuid.UUID | None] = _fk(
        "channel_connections.id", ondelete="SET NULL", index=True, nullable=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(20), default="received", server_default="received", index=True
    )
    error: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = _created_at()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Reservation(Base):
    __tablename__ = "reservations"
    __table_args__ = (UniqueConstraint("connection_id", "external_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    property_id: Mapped[uuid.UUID] = _fk("properties.id", index=True)
    connection_id: Mapped[uuid.UUID] = _fk("channel_connections.id")
    external_id: Mapped[str] = mapped_column(String(128))
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    room_type_id: Mapped[uuid.UUID] = _fk("room_types.id")
    rate_plan_id: Mapped[uuid.UUID | None] = _fk(
        "rate_plans.id", ondelete="SET NULL", nullable=True
    )
    check_in: Mapped[date] = mapped_column(Date)
    check_out: Mapped[date] = mapped_column(Date)
    rooms: Mapped[int] = mapped_column(Integer)
    # Per room. None when the OTA didn't say.
    adults: Mapped[int | None] = mapped_column(Integer)
    children: Mapped[int | None] = mapped_column(Integer)
    guest_name: Mapped[str] = mapped_column(String(200))
    guest_email: Mapped[str | None] = mapped_column(String(320))
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SyncEvent(Base):
    """Activity feed: every push to and message from an OTA."""

    __tablename__ = "sync_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    connection_id: Mapped[uuid.UUID] = _fk("channel_connections.id", index=True)
    direction: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10))
    item_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", index=True)
    user_id: Mapped[uuid.UUID | None] = _fk("users.id", ondelete="SET NULL", nullable=True)
    action: Mapped[str] = mapped_column(String(80))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _created_at()
