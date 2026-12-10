"""A fake OTA for local development.

It behaves like a real OTA from the channel manager's point of view: it accepts
availability and rate pushes, keeps its own copy of what it was told, sells rooms
from that copy, and sends signed booking webhooks (with fake card data, which the
channel manager must strip). Everything is in memory and resets on restart.
"""

import asyncio
import copy
import hashlib
import hmac
import json
import os
import random
import re
from collections import deque
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

OTA_NAME = os.environ.get("OTA_NAME", "Mock OTA")
BOOKING_PREFIX = os.environ.get("BOOKING_PREFIX", "MO")
HOTEL_ID = os.environ["HOTEL_ID"]
API_KEY = os.environ["API_KEY"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]
CALLBACK_URL = os.environ["CALLBACK_URL"]
CURRENCY = os.environ.get("CURRENCY", "INR")

MEAL_RATES = [
    {"code": "BB", "name": "Bed and breakfast", "meal_plan": "breakfast"},
    {"code": "HB", "name": "Half board (breakfast + dinner)", "meal_plan": "half_board"},
    {"code": "FB", "name": "Full board (all meals)", "meal_plan": "full_board"},
]
CATALOG = [
    {
        "code": "DLX",
        "name": "Deluxe King",
        "rates": [
            {"code": "BAR", "name": "Best available rate", "meal_plan": "room_only"},
            {"code": "NRF", "name": "Non-refundable", "meal_plan": "room_only"},
            *MEAL_RATES,
        ],
    },
    {
        "code": "STE",
        "name": "Sea View Suite",
        "rates": [{"code": "BAR", "name": "Best available rate", "meal_plan": "room_only"}, *MEAL_RATES],
    },
]
ROOM_RATES = {room["code"]: [r["code"] for r in room["rates"]] for room in CATALOG}


class State:
    down = False
    # HOTEL_ID is shown by default; any other hotel ID is accepted and remembered once the
    # channel manager connects to it, so several test hotels can share one fake OTA.
    hotels: list[str] = [HOTEL_ID]
    ari: dict[tuple[str, str, str, str], dict] = {}
    bookings: dict[str, dict] = {}
    outbox: list[dict] = []
    log: deque = deque(maxlen=60)


state = State()


def log_event(message: str) -> None:
    state.log.appendleft({"at": datetime.now().strftime("%H:%M:%S"), "message": message})


async def deliver_webhooks() -> None:
    async with httpx.AsyncClient(timeout=10) as client:
        while True:
            now = asyncio.get_running_loop().time()
            for item in list(state.outbox):
                if item["next_at"] > now:
                    continue
                body = json.dumps({"event": item["event"], "reservation": item["reservation"]}).encode()
                signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
                try:
                    response = await client.post(
                        CALLBACK_URL,
                        content=body,
                        headers={
                            "Content-Type": "application/json",
                            "X-Hotel-Id": item["reservation"]["hotel_id"],
                            "X-Signature": signature,
                        },
                    )
                    ok, detail = response.status_code < 300, f"HTTP {response.status_code}"
                except httpx.HTTPError as exc:
                    ok, detail = False, exc.__class__.__name__
                booking_id = item["reservation"]["id"]
                if ok:
                    state.outbox.remove(item)
                    log_event(f"Sent {item['event']} for {booking_id} to the channel manager")
                else:
                    item["attempts"] += 1
                    delay = min(60, 2 ** item["attempts"])
                    item["next_at"] = now + delay
                    log_event(f"Webhook for {booking_id} failed ({detail}); retrying in {delay}s")
            await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(deliver_webhooks())
    yield
    task.cancel()


app = FastAPI(title=f"{OTA_NAME} (mock OTA)", lifespan=lifespan)


HOTEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def check_request(hotel_id: str, authorization: str | None) -> None:
    if not HOTEL_ID_PATTERN.match(hotel_id):
        raise HTTPException(404, "Unknown hotel")
    if authorization != f"Bearer {API_KEY}":
        raise HTTPException(401, "Invalid API key")
    if state.down:
        raise HTTPException(503, "Service unavailable (simulated outage)")
    if hotel_id not in state.hotels:
        state.hotels.append(hotel_id)
        log_event(f"Channel manager connected hotel {hotel_id}")


def known_hotel(hotel_id: str) -> str:
    if hotel_id not in state.hotels:
        raise HTTPException(404, f"Hotel {hotel_id} hasn't been connected by the channel manager")
    return hotel_id


@app.get("/api/hotels/{hotel_id}/catalog")
async def catalog(hotel_id: str, authorization: str | None = Header(default=None)):
    check_request(hotel_id, authorization)
    await asyncio.sleep(random.uniform(0.05, 0.3))
    return {"rooms": CATALOG}


class AriItemIn(BaseModel):
    room_code: str
    rate_code: str
    stay_date: date = Field(alias="date")
    available: int = Field(ge=0)
    closed: bool
    price: Decimal | None = None
    min_stay: int | None = None
    occupancy_prices: dict[int, Decimal] = Field(default_factory=dict)
    max_children: int = Field(default=0, ge=0)
    child_price: Decimal | None = None
    discount_pct: Decimal | None = None


class AriIn(BaseModel):
    items: list[AriItemIn] = Field(max_length=1000)


@app.post("/api/hotels/{hotel_id}/ari")
async def receive_ari(hotel_id: str, body: AriIn, authorization: str | None = Header(default=None)):
    check_request(hotel_id, authorization)
    await asyncio.sleep(random.uniform(0.05, 0.3))
    for item in body.items:
        if item.rate_code not in ROOM_RATES.get(item.room_code, []):
            raise HTTPException(400, f"Unknown room/rate {item.room_code}/{item.rate_code}")
    for item in body.items:
        state.ari[(hotel_id, item.room_code, item.rate_code, item.stay_date.isoformat())] = {
            "available": item.available,
            "closed": item.closed,
            "price": None if item.price is None else str(item.price),
            "min_stay": item.min_stay,
            "occupancy_prices": {str(k): str(v) for k, v in sorted(item.occupancy_prices.items())},
            "max_children": item.max_children,
            "child_price": None if item.child_price is None else str(item.child_price),
            "discount_pct": None if item.discount_pct is None else str(item.discount_pct),
        }
    if body.items:
        dates = sorted(i.stay_date for i in body.items)
        fmt = "%d %b %Y" if dates[0].year != dates[-1].year else "%d %b"
        log_event(
            f"Hotel {hotel_id}: received {len(body.items)} updates "
            f"for {dates[0]:{fmt}} to {dates[-1]:{fmt}}"
        )
    return {"accepted": len(body.items)}


class OutageIn(BaseModel):
    down: bool


@app.post("/admin/outage")
def set_outage(body: OutageIn):
    state.down = body.down
    log_event("Outage started: API now returns 503" if body.down else "Outage over: API is back")
    return {"down": state.down}


class BookingIn(BaseModel):
    hotel_id: str = HOTEL_ID
    room_code: str
    rate_code: str
    check_in: date
    nights: int = Field(ge=1, le=14)
    rooms: int = Field(default=1, ge=1, le=5)
    adults: int = Field(default=2, ge=1, le=20)
    children: int = Field(default=0, ge=0, le=10)
    guest_name: str = Field(min_length=1, max_length=100)
    force: bool = False


def _night_price(item: dict, adults: int, children: int) -> Decimal | None:
    """Price of one room for one night, or None if this room/rate can't take these guests."""
    prices = item["occupancy_prices"]
    if prices:
        if str(adults) not in prices:
            return None
        price = Decimal(prices[str(adults)])
    elif item["price"] is not None:
        price = Decimal(item["price"])
    else:
        return None
    if children:
        if children > item["max_children"]:
            return None
        price += children * Decimal(item["child_price"] or 0)
    discount = Decimal(item.get("discount_pct") or 0)
    if discount > 0:
        price = (price * (1 - discount / 100)).quantize(Decimal("0.01"))
    return price


def _guests(adults: int, children: int) -> str:
    text = f"{adults} adult{'s' if adults != 1 else ''}"
    if children:
        text += f" + {children} child{'ren' if children != 1 else ''}"
    return text


def _queue(event: str, booking: dict) -> None:
    state.outbox.append(
        {"event": event, "reservation": copy.deepcopy(booking), "attempts": 0, "next_at": 0.0}
    )


def _shift_availability(hotel_id: str, room_code: str, nights: list[date], delta: int) -> None:
    for d in nights:
        for rate_code in ROOM_RATES[room_code]:
            item = state.ari.get((hotel_id, room_code, rate_code, d.isoformat()))
            if item is not None:
                item["available"] = max(0, item["available"] + delta)


@app.post("/admin/bookings")
def create_booking(body: BookingIn):
    hotel_id = known_hotel(body.hotel_id)
    if body.rate_code not in ROOM_RATES.get(body.room_code, []):
        raise HTTPException(400, "Unknown room or rate")
    nights = [body.check_in + timedelta(days=i) for i in range(body.nights)]
    total = Decimal(0)
    for d in nights:
        item = state.ari.get((hotel_id, body.room_code, body.rate_code, d.isoformat()))
        if not body.force:
            if item is None:
                raise HTTPException(409, f"No rates loaded for {d:%d %b} yet. Wait for a sync.")
            if item["closed"]:
                raise HTTPException(409, f"{body.room_code} is closed on {d:%d %b}.")
            if item["available"] < body.rooms:
                raise HTTPException(409, f"Only {item['available']} left on {d:%d %b}.")
        if item is None:
            continue
        price = _night_price(item, body.adults, body.children)
        if price is None:
            raise HTTPException(
                409, f"This room isn't sold for {_guests(body.adults, body.children)}."
            )
        total += price * body.rooms

    _shift_availability(hotel_id, body.room_code, nights, -body.rooms)
    booking_id = f"{BOOKING_PREFIX}-{random.randint(100000, 999999)}"
    slug = body.guest_name.lower().replace(" ", ".")
    booking = {
        "id": booking_id,
        "hotel_id": hotel_id,
        "revision": 1,
        "status": "confirmed",
        "room_code": body.room_code,
        "rate_code": body.rate_code,
        "check_in": body.check_in.isoformat(),
        "check_out": (body.check_in + timedelta(days=body.nights)).isoformat(),
        "rooms": body.rooms,
        "adults": body.adults,
        "children": body.children,
        "guest": {"name": body.guest_name, "email": f"{slug}@example.com", "phone": "+91 98765 43210"},
        "total": str(total),
        "currency": CURRENCY,
        "payment_card": {
            "number": "4111 1111 1111 1111",
            "expiry": "12/29",
            "holder": body.guest_name,
            "cvc": "123",
        },
    }
    state.bookings[booking_id] = booking
    _queue("reservation.created", booking)
    log_event(
        f"Guest booked {booking_id}: {body.rooms} x {body.room_code}/{body.rate_code} for "
        f"{_guests(body.adults, body.children)} from {body.check_in:%d %b}"
    )
    return booking


@app.post("/admin/bookings/{booking_id}/cancel")
def cancel_booking(booking_id: str):
    booking = state.bookings.get(booking_id)
    if booking is None:
        raise HTTPException(404, "Booking not found")
    if booking["status"] == "cancelled":
        raise HTTPException(409, "Booking is already cancelled")
    booking["status"] = "cancelled"
    booking["revision"] += 1
    check_in = date.fromisoformat(booking["check_in"])
    check_out = date.fromisoformat(booking["check_out"])
    nights = [check_in + timedelta(days=i) for i in range((check_out - check_in).days)]
    _shift_availability(booking["hotel_id"], booking["room_code"], nights, booking["rooms"])
    _queue("reservation.cancelled", booking)
    log_event(f"Guest cancelled {booking_id}")
    return booking


@app.get("/admin/state")
def admin_state(hotel: str = HOTEL_ID):
    hotel_id = known_hotel(hotel)
    days = [date.today() + timedelta(days=i) for i in range(14)]
    rows = [
        {
            "room_code": room["code"],
            "rate_code": rate["code"],
            "label": f"{room['name']} · {rate['name']}",
            "cells": [
                state.ari.get((hotel_id, room["code"], rate["code"], d.isoformat())) for d in days
            ],
        }
        for room in CATALOG
        for rate in room["rates"]
    ]
    return {
        "name": OTA_NAME,
        "hotel_id": hotel_id,
        "hotels": state.hotels,
        "currency": CURRENCY,
        "down": state.down,
        "dates": [d.isoformat() for d in days],
        "rows": rows,
        "bookings": [
            {k: v for k, v in b.items() if k != "payment_card"}
            for b in reversed(state.bookings.values())
            if b["hotel_id"] == hotel_id
        ],
        "webhooks_waiting": len(state.outbox),
        "log": list(state.log),
    }


@app.get("/", response_class=HTMLResponse)
def admin_page():
    html = Path(__file__).with_name("admin.html").read_text(encoding="utf-8")
    return html.replace("{{OTA_NAME}}", OTA_NAME)
