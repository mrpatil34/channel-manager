"""Per-guest prices derived from a rate plan's nightly price.

The nightly price is for the room type's base occupancy. One adult pays single_discount
less (when the base is more than one), each adult above the base pays extra_adult, and
each child pays extra_child.
"""

from decimal import Decimal

MEAL_PLANS = {
    "room_only": "Room only",
    "breakfast": "Breakfast included",
    "half_board": "Breakfast + lunch or dinner",
    "full_board": "All meals",
}


def price_for_adults(
    price: Decimal, adults: int, base_occupancy: int, single_discount: Decimal, extra_adult: Decimal
) -> Decimal:
    if adults > base_occupancy:
        return price + (adults - base_occupancy) * extra_adult
    if adults == 1 and base_occupancy > 1:
        return price - single_discount
    return price


def occupancy_prices(
    price: Decimal,
    *,
    base_occupancy: int,
    max_adults: int,
    single_discount: Decimal,
    extra_adult: Decimal,
) -> dict[int, Decimal]:
    """Price for each number of adults the room takes. Counts that would be free are left out."""
    prices = {}
    for adults in range(1, max_adults + 1):
        value = price_for_adults(price, adults, base_occupancy, single_discount, extra_adult)
        if value > 0:
            prices[adults] = value
    return prices
