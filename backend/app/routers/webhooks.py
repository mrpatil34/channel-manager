"""Inbound OTA webhooks: verify, strip card data, store, acknowledge.

Processing happens asynchronously so the OTA gets a fast 202 and a slow database or
mapping problem never makes it retry or give up.
"""

import json

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from app.connectors import registry
from app.connectors.base import WebhookAuthError
from app.deps import DB
from app.models import ChannelConnection, InboundMessage
from app.services.sanitize import strip_card_data
from app.services.sync import context_for

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

MAX_BODY_BYTES = 1_000_000


@router.post("/{connector_id}", status_code=status.HTTP_202_ACCEPTED)
async def receive_webhook(connector_id: str, request: Request, db: DB) -> dict[str, str]:
    connector = registry.find(connector_id)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown connector.")

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Payload too large.")

    try:
        hotel_id = connector.identify_webhook(request.headers, body)
    except WebhookAuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None

    conn = (
        await db.execute(
            select(ChannelConnection).where(
                ChannelConnection.connector_id == connector_id,
                ChannelConnection.external_hotel_id == hotel_id,
            )
        )
    ).scalar_one_or_none()
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown hotel.")

    try:
        connector.verify_webhook(context_for(conn), request.headers, body)
    except WebhookAuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Body is not valid JSON.") from None

    db.add(
        InboundMessage(
            connector_id=connector_id,
            external_hotel_id=hotel_id,
            connection_id=conn.id,
            payload=strip_card_data(payload),
        )
    )
    await db.commit()
    return {"status": "accepted"}
