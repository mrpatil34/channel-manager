import uuid

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import schemas
from app.config import get_settings
from app.deps import DB, Auth, load_property
from app.models import RateRule, RoomType
from app.services import ari
from app.services.audit import audit

router = APIRouter(prefix="/api/properties/{property_id}/rate-rules", tags=["pricing"])


async def _load_rule(db, prop, rule_id: uuid.UUID) -> RateRule:
    rule = await db.get(RateRule, rule_id)
    if rule is None or rule.property_id != prop.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rate rule not found on this property.")
    return rule


async def _check_room_type(db, prop, room_type_id: uuid.UUID | None) -> None:
    if room_type_id is None:
        return
    room_type = await db.get(RoomType, room_type_id)
    if room_type is None or room_type.property_id != prop.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown room type.")


@router.get("", response_model=list[schemas.RateRuleOut])
async def list_rules(property_id: uuid.UUID, auth: Auth, db: DB) -> list[RateRule]:
    prop = await load_property(db, property_id, auth.user.id)
    rows = await db.execute(
        select(RateRule)
        .where(RateRule.property_id == prop.id)
        .order_by(RateRule.kind, RateRule.name)
    )
    return list(rows.scalars())


@router.post("", response_model=schemas.RateRuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    property_id: uuid.UUID, body: schemas.RateRuleIn, auth: Auth, db: DB
) -> RateRule:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    await _check_room_type(db, prop, body.room_type_id)
    rule = RateRule(property_id=prop.id, **body.model_dump())
    db.add(rule)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Could not save this rule.") from None
    await ari.mark_property_dirty(db, prop.id, get_settings().sync_horizon_days)
    audit(db, prop.organization_id, auth.user.id, "rate_rule.create", body.model_dump(mode="json"))
    await db.commit()
    return rule


@router.patch("/{rule_id}", response_model=schemas.RateRuleOut)
async def update_rule(
    property_id: uuid.UUID, rule_id: uuid.UUID, body: schemas.RateRulePatch, auth: Auth, db: DB
) -> RateRule:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    rule = await _load_rule(db, prop, rule_id)
    changes = body.model_dump(exclude_none=True)
    if "room_type_id" in changes:
        await _check_room_type(db, prop, changes["room_type_id"])
    if "weekdays" in changes and changes["weekdays"] is not None:
        days = changes["weekdays"]
        if not days or any(d < 1 or d > 7 for d in days):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Weekdays must be from 1 (Monday) to 7 (Sunday).",
            )
        changes["weekdays"] = sorted(set(days))
    for key, value in changes.items():
        setattr(rule, key, value)
    await ari.mark_property_dirty(db, prop.id, get_settings().sync_horizon_days)
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "rate_rule.update",
        {"rule_id": str(rule.id), **body.model_dump(mode="json", exclude_none=True)},
    )
    await db.commit()
    return rule


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(property_id: uuid.UUID, rule_id: uuid.UUID, auth: Auth, db: DB) -> Response:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    rule = await _load_rule(db, prop, rule_id)
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "rate_rule.delete",
        {"name": rule.name, "kind": rule.kind},
    )
    await db.delete(rule)
    await ari.mark_property_dirty(db, prop.id, get_settings().sync_horizon_days)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
