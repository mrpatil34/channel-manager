"""Dynamic rate rules: occupancy, season and weekend adjustments stacked on the calendar price."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

MONEY = Decimal("0.01")


@dataclass(frozen=True)
class Rule:
    name: str
    kind: str
    adjustment_pct: Decimal
    room_type_id: UUID | None = None
    occupancy_threshold: int | None = None
    occupancy_direction: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    weekdays: tuple[int, ...] = ()

    @classmethod
    def from_row(cls, row: Any) -> Rule:
        weekdays = row.weekdays or []
        return cls(
            name=row.name,
            kind=row.kind,
            adjustment_pct=Decimal(row.adjustment_pct),
            room_type_id=row.room_type_id,
            occupancy_threshold=row.occupancy_threshold,
            occupancy_direction=row.occupancy_direction,
            start_date=row.start_date,
            end_date=row.end_date,
            weekdays=tuple(int(d) for d in weekdays),
        )


def occupancy_pct(sold: int, total_units: int) -> Decimal:
    if total_units <= 0:
        return Decimal(0)
    return (Decimal(sold) * 100 / Decimal(total_units)).quantize(MONEY)


def _in_season(stay: date, start: date | None, end: date | None) -> bool:
    if start is None or end is None:
        return False
    stay_md, start_md, end_md = (
        (stay.month, stay.day),
        (start.month, start.day),
        (end.month, end.day),
    )
    if start_md <= end_md:
        return start_md <= stay_md <= end_md
    return stay_md >= start_md or stay_md <= end_md


def matches(rule: Rule, *, stay_date: date, room_type_id: UUID, occupancy: Decimal) -> bool:
    if rule.room_type_id is not None and rule.room_type_id != room_type_id:
        return False
    if rule.kind == "occupancy":
        if rule.occupancy_threshold is None:
            return False
        if rule.occupancy_direction == "at_or_above":
            return occupancy >= rule.occupancy_threshold
        return occupancy <= rule.occupancy_threshold
    if rule.kind == "season":
        return _in_season(stay_date, rule.start_date, rule.end_date)
    if rule.kind == "weekend":
        return stay_date.isoweekday() in rule.weekdays
    return False


def clamp(price: Decimal, min_price: Decimal | None, max_price: Decimal | None) -> Decimal:
    if min_price is not None:
        price = max(price, min_price)
    if max_price is not None:
        price = min(price, max_price)
    return price


def apply_rules(
    price: Decimal,
    rules: list[Rule],
    *,
    stay_date: date,
    room_type_id: UUID,
    occupancy: Decimal,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
) -> Decimal:
    factor = Decimal(1)
    for rule in rules:
        if matches(rule, stay_date=stay_date, room_type_id=room_type_id, occupancy=occupancy):
            factor *= 1 + Decimal(rule.adjustment_pct) / 100
    return clamp((price * factor).quantize(MONEY), min_price, max_price)


def inflate_for_discount(price: Decimal, discount_pct: Decimal) -> Decimal:
    """Raise the price so that after `discount_pct` off, the guest still pays `price`."""
    discount = Decimal(discount_pct)
    if discount <= 0:
        return price
    if discount >= 100:
        raise ValueError("Discount must be less than 100%.")
    return (price / (1 - discount / 100)).quantize(MONEY)
