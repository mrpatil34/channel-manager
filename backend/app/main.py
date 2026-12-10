import logging

from fastapi import FastAPI

from app.routers import ari, auth, channels, pricing, properties, reservations, webhooks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Channel Manager API", version="0.1.0")

app.include_router(auth.router)
app.include_router(properties.router)
app.include_router(ari.router)
app.include_router(reservations.router)
app.include_router(channels.router)
app.include_router(pricing.router)
app.include_router(webhooks.router)


@app.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
