from datetime import timedelta

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.config import get_settings
from app.deps import DB, SESSION_COOKIE, Auth
from app.models import Membership, Organization, User, UserSession
from app.security import new_token, token_digest, verify_password
from app.timeutil import utcnow

router = APIRouter(prefix="/api/auth", tags=["auth"])

MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)


async def _me(db: AsyncSession, user: User, csrf_token: str) -> schemas.MeOut:
    rows = (
        await db.execute(
            select(Organization, Membership.role)
            .join(Membership, Membership.organization_id == Organization.id)
            .where(Membership.user_id == user.id)
            .order_by(Organization.name)
        )
    ).all()
    return schemas.MeOut(
        user=schemas.UserOut.model_validate(user),
        organizations=[
            schemas.OrganizationOut(id=org.id, name=org.name, role=role) for org, role in rows
        ],
        csrf_token=csrf_token,
    )


@router.post("/login", response_model=schemas.MeOut)
async def login(body: schemas.LoginIn, response: Response, db: DB) -> schemas.MeOut:
    settings = get_settings()
    now = utcnow()
    user = (
        await db.execute(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    ).scalar_one_or_none()

    if user is not None and user.locked_until is not None and user.locked_until > now:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again in 15 minutes."
        )
    if not verify_password(body.password, user.password_hash if user else None):
        if user is not None:
            user.failed_logins += 1
            if user.failed_logins >= MAX_FAILED_LOGINS:
                user.locked_until = now + LOCKOUT
                user.failed_logins = 0
            await db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    assert user is not None

    user.failed_logins = 0
    user.locked_until = None
    token, csrf_token = new_token(), new_token()
    ttl = timedelta(hours=settings.session_ttl_hours)
    db.add(
        UserSession(
            id=token_digest(token), user_id=user.id, csrf_token=csrf_token, expires_at=now + ttl
        )
    )
    await db.commit()

    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(ttl.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return await _me(db, user, csrf_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, auth: Auth, db: DB) -> None:
    await db.delete(auth.session)
    await db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me", response_model=schemas.MeOut)
async def me(auth: Auth, db: DB) -> schemas.MeOut:
    return await _me(db, auth.user, auth.session.csrf_token)
