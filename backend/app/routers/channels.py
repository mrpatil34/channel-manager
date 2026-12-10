import uuid

from fastapi import APIRouter, HTTPException, Query, Response, status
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
    Reservation,
    RoomType,
    SyncEvent,
)
from app.security import decrypt_json, encrypt_json
from app.services import ari, mapping, pricing
from app.services.audit import audit
from app.services.sync import context_for
from app.timeutil import today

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
        discount_pct=float(conn.discount_pct),
        availability_buffer=conn.availability_buffer,
        settings={k: str(v) for k, v in (conn.settings or {}).items()},
        mappings=[schemas.MappingOut.model_validate(m) for m in mappings],
    )


def _check_fields(
    manifest: Manifest, credentials: dict[str, str], settings: dict[str, str]
) -> None:
    for spec, values in ((manifest.auth_fields, credentials), (manifest.settings_fields, settings)):
        expected = {f.key for f in spec}
        missing = [f.label for f in spec if not values.get(f.key)]
        unknown = sorted(set(values) - expected)
        if missing:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"Fill in: {', '.join(missing)}."
            )
        if unknown:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown fields: {', '.join(unknown)}."
            )


async def _test_connection(connector, ctx: ConnectionContext) -> None:
    try:
        await connector.test_connection(ctx)
    except ConnectorError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Could not connect to {connector.manifest.name}: {exc}"
        ) from None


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

    _check_fields(connector.manifest, body.credentials, body.settings)
    await _test_connection(
        connector,
        ConnectionContext(
            external_hotel_id=body.external_hotel_id,
            credentials=body.credentials,
            settings=body.settings,
        ),
    )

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
    changes = body.model_dump(exclude_none=True, exclude={"credentials", "settings"})
    if body.credentials is not None or body.settings is not None:
        connector = registry.get(conn.connector_id)
        manifest = connector.manifest
        auth_keys = {f.key for f in manifest.auth_fields}
        settings_keys = {f.key for f in manifest.settings_fields}
        # Stored keys the manifest no longer declares are dropped rather than blocking the edit.
        stored_credentials = decrypt_json(conn.credentials_encrypted)
        credentials = {
            **{k: v for k, v in stored_credentials.items() if k in auth_keys},
            **{k: v for k, v in (body.credentials or {}).items() if v},
        }
        settings = {
            **{k: v for k, v in (conn.settings or {}).items() if k in settings_keys},
            **{k: v for k, v in (body.settings or {}).items() if v},
        }
        _check_fields(manifest, credentials, settings)
        await _test_connection(
            connector,
            ConnectionContext(
                external_hotel_id=conn.external_hotel_id,
                credentials=credentials,
                settings=settings,
            ),
        )
        conn.credentials_encrypted = encrypt_json(credentials)
        conn.settings = settings
        conn.next_attempt_at = None
    resumed = changes.get("status") == "active" and conn.status != "active"
    rules_changed = any(k in changes for k in ("markup_pct", "discount_pct", "availability_buffer"))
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
        {
            "connection_id": str(conn.id),
            **body.model_dump(mode="json", exclude_none=True, exclude={"credentials"}),
            **({"credentials": "changed"} if body.credentials else {}),
        },
    )
    await db.commit()
    return await _connection_out(db, conn)


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(connection_id: uuid.UUID, auth: Auth, db: DB) -> Response:
    conn = await load_connection(db, connection_id, auth.user.id, write=True)
    upcoming = (
        await db.execute(
            select(func.count())
            .select_from(Reservation)
            .where(
                Reservation.connection_id == conn.id,
                Reservation.status != "cancelled",
                Reservation.check_out > today(),
            )
        )
    ).scalar_one()
    if upcoming:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{upcoming} upcoming booking(s) came from {conn.display_name}. Pause the channel "
            "instead, and disconnect it once those guests have checked out.",
        )
    prop = await load_property(db, conn.property_id, auth.user.id)
    audit(
        db,
        prop.organization_id,
        auth.user.id,
        "connection.delete",
        {"connector_id": conn.connector_id, "external_hotel_id": conn.external_hotel_id},
    )
    await db.execute(delete(ChannelConnection).where(ChannelConnection.id == conn.id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
                rates=[
                    schemas.CatalogRateOut(
                        code=r.code,
                        name=r.name,
                        meal_plan=r.meal_plan if r.meal_plan in pricing.MEAL_PLANS else None,
                    )
                    for r in room.rates
                ],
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
    targets: set[tuple[str, str]] = set()
    room_owner: dict[str, uuid.UUID] = {}
    for m in body.mappings:
        if m.rate_plan_id not in plans:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown rate plan.")
        if m.rate_plan_id in seen:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Each rate plan can be mapped only once."
            )
        seen.add(m.rate_plan_id)
        target = (m.ext_room_code, m.ext_rate_code)
        if target in targets:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"Two rate plans point at {m.ext_room_code} / {m.ext_rate_code}. "
                "Each OTA room and rate can receive prices from only one plan.",
            )
        targets.add(target)
        # The OTA room's availability comes from one room type; two would overwrite each other.
        owner = room_owner.setdefault(m.ext_room_code, plans[m.rate_plan_id].room_type_id)
        if owner != plans[m.rate_plan_id].room_type_id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"OTA room {m.ext_room_code} is mapped from two different room types. "
                "Map each OTA room from a single room type.",
            )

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
