"""Runs once before the other services start: migrations, job queue schema, demo data."""

import asyncio
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal
from app.worker.procrastinate_app import app as procrastinate_app

BACKEND_DIR = Path(__file__).resolve().parent.parent
log = logging.getLogger("bootstrap")


def run_migrations() -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(cfg, "head")


async def ensure_job_queue_schema() -> None:
    async with SessionLocal() as db:
        exists = (
            await db.execute(text("SELECT to_regclass('public.procrastinate_jobs')"))
        ).scalar()
    if exists:
        return
    log.info("Creating job queue schema")
    async with procrastinate_app.open_async():
        await procrastinate_app.schema_manager.apply_schema_async()


async def _async_steps() -> None:
    await ensure_job_queue_schema()
    if get_settings().environment == "local":
        from app.seed import seed

        await seed()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    run_migrations()
    # alembic.ini's logging config lowers the root level to WARN.
    logging.getLogger().setLevel(logging.INFO)
    asyncio.run(_async_steps())
    log.info("Bootstrap complete")


if __name__ == "__main__":
    main()
