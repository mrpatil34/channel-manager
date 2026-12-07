import hmac
import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import ChannelConnection, Membership, Property, User, UserSession
from app.security import token_digest
from app.timeutil import utcnow

SESSION_COOKIE = "cm_session"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
WRITE_ROLES = {"owner", "manager"}


@dataclass
class AuthContext:
    user: User
    session: UserSession


DB = Annotated[AsyncSession, Depends(get_db)]


async def current_auth(request: Request, db: DB) -> AuthContext:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.")
    session = await db.get(UserSession, token_digest(token))
    if session is None or session.expires_at <= utcnow():
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Your session has expired. Sign in again."
        )
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent, session.csrf_token):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Missing or invalid CSRF token. Reload the page and try again.",
            )
    user = await db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.")
    return AuthContext(user=user, session=session)


Auth = Annotated[AuthContext, Depends(current_auth)]


async def load_property(
    db: AsyncSession, property_id: uuid.UUID, user_id: uuid.UUID, *, write: bool = False
) -> Property:
    row = (
        await db.execute(
            select(Property, Membership.role)
            .join(Membership, Membership.organization_id == Property.organization_id)
            .where(Property.id == property_id, Membership.user_id == user_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Property not found.")
    prop, role = row
    if write and role not in WRITE_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Your role can view this property but not change it."
        )
    return prop


async def load_connection(
    db: AsyncSession, connection_id: uuid.UUID, user_id: uuid.UUID, *, write: bool = False
) -> ChannelConnection:
    conn = await db.get(ChannelConnection, connection_id)
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Channel connection not found.")
    await load_property(db, conn.property_id, user_id, write=write)
    return conn
