import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.config import get_settings
from app.connectors import registry
from app.connectors.base import ConnectionContext, ConnectorError, Manifest
from app.deps import DB, Auth, load_connection, load_property
from app.models import (
    ChannelConnection,
    ChannelMapping,
    PendingPush,
    RatePlan,
    RoomType,
    SyncEvent,
)
from app.security import encrypt_json
from app.services import ari, mapping
from app.services.audit import audit
from app.services.sync import context_for

router = APIRouter(prefix="/api", tags=["channels"])


def _connector_out(manifest: Manifest) -> schemas.ConnectorOut:
    return schemas.ConnectorOut(
        id=manifest.id,
        name=manifest.name,
        status=manifest.status,
        description=manifest.description,
        auth_fields=[schemas.FieldOut(**f.__dict__) for f in manifest.auth_fields],
        settings_fields=[schemas.FieldOut(**f.__dict__) for f in manifest.settings_fields],
        restrictions=sorted(manifest.capabilities.restrictions),
        reservations=manifest.capabilities.reservations,
    )


async def _connection_out(db: AsyncSession, conn: ChannelConnection) -> schemas.ConnectionOut:
    pending = (
        await db.execute(
            select(func.count())
            .select_from(PendingPush)
            .where(PendingPush.connection_id == conn.id)
        )
    ).scalar_one()
    mappings = (
        await db.execute(select(ChannelMapping).where(ChannelMapping.connection_id == conn.id))
    ).scalars()
    connector = registry.find(conn.connector_id)
    return schemas.ConnectionOut(
        id=conn.id,
        connector_id=conn.connector_id,
        connector_name=connector.manifest.name if connector else conn.connector_id,
        display_name=conn.display_name,
        external_hotel_id=conn.external_hotel_id,
        status=conn.status,
        sync_status=conn.sync_status,
        last_success_at=conn.last_success_at,
        last_error=conn.last_error,
        consecutive_failures=conn.consecutive_failures,
        next_attempt_at=conn.next_attempt_at,
        pending_changes=pending,
        markup_pct=float(conn.markup_pct),
        availability_buffer=conn.availability_buffer,
        mappings=[schemas.MappingOut.model_validate(m) for m in mappings],
    )


@router.get("/connectors", response_model=list[schemas.ConnectorOut])
async def list_connectors(auth: Auth) -> list[schemas.ConnectorOut]:
    return [_connector_out(c.manifest) for c in registry.all_connectors()]


@router.get("/properties/{property_id}/connections", response_model=list[schemas.ConnectionOut])
async def list_connections(
    property_id: uuid.UUID, auth: Auth, db: DB
) -> list[schemas.ConnectionOut]:
    prop = await load_property(db, property_id, auth.user.id)
    conns = (
        await db.execute(
            select(ChannelConnection)
            .where(ChannelConnection.property_id == prop.id)
            .order_by(ChannelConnection.display_name)
        )
    ).scalars()
    return [await _connection_out(db, c) for c in conns]


@router.post(
    "/properties/{property_id}/connections",
    response_model=schemas.ConnectionOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_connection(
    property_id: uuid.UUID, body: schemas.ConnectionIn, auth: Auth, db: DB
) -> schemas.ConnectionOut:
    prop = await load_property(db, property_id, auth.user.id, write=True)
    connector = registry.find(body.connector_id)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown connector {body.connector_id}.")

    manifest = connector.manifest
    for spec, values in (
        (manifest.auth_fields, body.credentials),
        (manifest.settings_fields, body.settings),
    ):
        expected = {f.key for f in spec}
        missing = [f.label for f in spec if not values.get(f.key)]
        unknown = sorted(set(values) - expected)
        if missing:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, f"Fill in: {', '.join(missing)}."
            )
        if unknown:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown fields: {', '.join(unknown)}."
            )

    ctx = ConnectionContext(
        external_hotel_id=body.external_hotel_id,
        credentials=body.credentials,
        settings=body.settings,
    )
    try:
        await connector.test_connection(ctx)
    except ConnectorError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Could not connect to {manifest.name}: {exc}"
        ) from None

    conn = ChannelConnection(
        property_id=prop.id,
        connector_id=body.connector_id,
        external_hotel_id=body.external_hotel_id,
        display_name=body.display_name,
        credentials_encrypted=encrypt_json(body.credentials),
        settings=body.settings,
        markup_pct=body.markup_pct,
        availability_buffer=body.availability_buffer,
    )
    db.add(conn)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That OTA hotel ID is already connected."
        ) from None
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "connection.create",
        {"connector_id": body.connector_id, "external_hotel_id": body.external_hotel_id},
    )
    await db.commit()
    return await _connection_out(db, conn)


@router.patch("/connections/{connection_id}", response_model=schemas.ConnectionOut)
async def update_connection(
    connection_id: uuid.UUID, body: schemas.ConnectionPatch, auth: Auth, db: DB
) -> schemas.ConnectionOut:
    conn = await load_connection(db, connection_id, auth.user.id, write=True)
    changes = body.model_dump(exclude_none=True)
    resumed = changes.get("status") == "active" and conn.status != "active"
    rules_changed = "markup_pct" in changes or "availability_buffer" in changes
    for key, value in changes.items():
        setattr(conn, key, value)
    if resumed:
        conn.next_attempt_at = None
    if resumed or rules_changed:
        # Changes made while paused (or new pricing rules) apply to every date.
        await ari.mark_connection_full(db, conn.id, get_settings().sync_horizon_days)
    prop = await load_property(db, conn.property_id, auth.user.id)
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "connection.update",
        {"connection_id": str(conn.id), **body.model_dump(mode="json", exclude_none=True)},
    )
    await db.commit()
    return await _connection_out(db, conn)


@router.post("/connections/{connection_id}/resync", response_model=schemas.ConnectionOut)
async def resync_connection(connection_id: uuid.UUID, auth: Auth, db: DB) -> schemas.ConnectionOut:
    conn = await load_connection(db, connection_id, auth.user.id, write=True)
    await ari.mark_connection_full(db, conn.id, get_settings().sync_horizon_days)
    conn.next_attempt_at = None
    await db.commit()
    return await _connection_out(db, conn)


@router.get("/connections/{connection_id}/catalog", response_model=schemas.CatalogOut)
async def get_catalog(connection_id: uuid.UUID, auth: Auth, db: DB) -> schemas.CatalogOut:
    conn = await load_connection(db, connection_id, auth.user.id)
    connector = registry.get(conn.connector_id)
    try:
        catalog = await connector.fetch_catalog(context_for(conn))
    except ConnectorError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"Could not load rooms from the OTA: {exc}"
        ) from None
    room_types = list(
        (
            await db.execute(select(RoomType).where(RoomType.property_id == conn.property_id))
        ).scalars()
    )
    rate_plans = list(
        (
            await db.execute(select(RatePlan).where(RatePlan.property_id == conn.property_id))
        ).scalars()
    )
    return schemas.CatalogOut(
        rooms=[
            schemas.CatalogRoomOut(
                code=room.code,
                name=room.name,
                rates=[schemas.CatalogRateOut(code=r.code, name=r.name) for r in room.rates],
            )
            for room in catalog
        ],
        suggestions=mapping.suggest(room_types, rate_plans, catalog),
    )


@router.put("/connections/{connection_id}/mappings", response_model=schemas.ConnectionOut)
async def replace_mappings(
    connection_id: uuid.UUID, body: schemas.MappingsIn, auth: Auth, db: DB
) -> schemas.ConnectionOut:
    conn = await load_connection(db, connection_id, auth.user.id, write=True)
    plans = {
        rp.id: rp
        for rp in (
            await db.execute(select(RatePlan).where(RatePlan.property_id == conn.property_id))
        ).scalars()
    }
    seen: set[uuid.UUID] = set()
    for m in body.mappings:
        if m.rate_plan_id not in plans:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown rate plan.")
        if m.rate_plan_id in seen:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Each rate plan can be mapped only once."
            )
        seen.add(m.rate_plan_id)

    await db.execute(delete(ChannelMapping).where(ChannelMapping.connection_id == conn.id))
    for m in body.mappings:
        db.add(
            ChannelMapping(
                connection_id=conn.id,
                room_type_id=plans[m.rate_plan_id].room_type_id,
                rate_plan_id=m.rate_plan_id,
                ext_room_code=m.ext_room_code,
                ext_rate_code=m.ext_rate_code,
            )
        )
    await db.flush()
    await ari.mark_connection_full(db, conn.id, get_settings().sync_horizon_days)
    await db.commit()
    return await _connection_out(db, conn)


@router.get("/properties/{property_id}/sync-events", response_model=list[schemas.SyncEventOut])
async def list_sync_events(
    property_id: uuid.UUID, auth: Auth, db: DB, limit: int = Query(default=30, ge=1, le=200)
) -> list[schemas.SyncEventOut]:
    prop = await load_property(db, property_id, auth.user.id)
    rows = (
        await db.execute(
            select(SyncEvent, ChannelConnection.display_name)
            .join(ChannelConnection, ChannelConnection.id == SyncEvent.connection_id)
            .where(ChannelConnection.property_id == prop.id)
            .order_by(SyncEvent.id.desc())
            .limit(limit)
        )
    ).all()
    return [
        schemas.SyncEventOut(
            id=e.id,
            connection_id=e.connection_id,
            channel=name,
            direction=e.direction,
            kind=e.kind,
            status=e.status,
            item_count=e.item_count,
            duration_ms=e.duration_ms,
            message=e.message,
            created_at=e.created_at,
        )
        for e, name in rows
    ]
