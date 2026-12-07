"""Suggests which OTA room/rate code matches each of the hotel's rate plans."""

from difflib import SequenceMatcher

from app.connectors.base import CatalogRoom
from app.models import RatePlan, RoomType
from app.schemas import MappingSuggestion

MIN_SCORE = 0.45


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def suggest(
    room_types: list[RoomType], rate_plans: list[RatePlan], catalog: list[CatalogRoom]
) -> list[MappingSuggestion]:
    by_id = {rt.id: rt for rt in room_types}
    suggestions = []
    for plan in rate_plans:
        room = by_id[plan.room_type_id]
        best: MappingSuggestion | None = None
        for ota_room in catalog:
            room_score = max(
                _similarity(room.name, ota_room.name), 1.0 if room.code == ota_room.code else 0
            )
            for ota_rate in ota_room.rates:
                rate_score = _similarity(plan.name, f"{ota_room.name} {ota_rate.name}")
                if ota_rate.meal_plan is None:
                    score = 0.7 * room_score + 0.3 * rate_score
                else:
                    meal_score = 1.0 if ota_rate.meal_plan == plan.meal_plan else 0.0
                    score = 0.6 * room_score + 0.15 * rate_score + 0.25 * meal_score
                score = round(score, 3)
                if best is None or score > best.score:
                    best = MappingSuggestion(
                        rate_plan_id=plan.id,
                        ext_room_code=ota_room.code,
                        ext_rate_code=ota_rate.code,
                        score=score,
                    )
        if best is not None and best.score >= MIN_SCORE:
            suggestions.append(best)
    return suggestions
