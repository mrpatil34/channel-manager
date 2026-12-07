"""Set a user's password and sign them out everywhere.

Usage: docker compose exec api python -m app.set_password admin@example.com
"""

import asyncio
import getpass
import sys

from sqlalchemy import delete, select

from app.db import SessionLocal
from app.models import User, UserSession
from app.security import hash_password

MIN_LENGTH = 12


def read_password() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Repeat it: "):
        sys.exit("Passwords don't match.")
    return first


async def set_password(email: str, password: str) -> None:
    async with SessionLocal() as db:
        user = (
            await db.execute(select(User).where(User.email == email.strip().lower()))
        ).scalar_one_or_none()
        if user is None:
            sys.exit(f"No user with email {email}")
        user.password_hash = hash_password(password)
        user.failed_logins = 0
        user.locked_until = None
        await db.execute(delete(UserSession).where(UserSession.user_id == user.id))
        await db.commit()
    print(f"Password updated for {email}; existing sessions signed out.")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m app.set_password <email>")
    password = read_password()
    if len(password) < MIN_LENGTH:
        sys.exit(f"Use at least {MIN_LENGTH} characters.")
    asyncio.run(set_password(sys.argv[1], password))


if __name__ == "__main__":
    main()
