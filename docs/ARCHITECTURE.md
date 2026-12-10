# StayLink Channel Manager: system design

This document explains how the channel manager is built: what each part does, how data moves
between the hotel, the channel manager and the OTAs, and why it was designed this way. For
running it, see the [README](../README.md).

**Contents**

1. [What it does](#1-what-it-does)
2. [Big picture](#2-big-picture)
3. [Services](#3-services)
4. [Data model](#4-data-model)
5. [Sending availability and rates to OTAs](#5-sending-availability-and-rates-to-otas)
6. [Receiving bookings from OTAs](#6-receiving-bookings-from-otas)
7. [Pricing: markup, buffer, meal plans and guests](#7-pricing-markup-buffer-meal-plans-and-guests)
8. [OTA connectors](#8-ota-connectors)
9. [Mapping rooms and rates to an OTA](#9-mapping-rooms-and-rates-to-an-ota)
10. [Security](#10-security)
11. [Frontend](#11-frontend)
12. [Hosting and deployment](#12-hosting-and-deployment)
13. [Testing and CI](#13-testing-and-ci)
14. [Design decisions](#14-design-decisions)
15. [Known limits and next steps](#15-known-limits-and-next-steps)

---

## 1. What it does

A hotel sells the same rooms on several online travel agencies (OTAs) such as Booking.com or
Expedia. Without a channel manager, staff update each OTA by hand, and a room booked on one OTA
stays for sale on the others, which leads to overbooking.

The channel manager is the single place where the hotel keeps:

- **Availability:** how many rooms of each type are for sale each night.
- **Rates:** the price of each rate plan each night, plus restrictions (minimum stay, closed).
- **Inventory:** how many rooms are already sold.

These three together are called **ARI** (availability, rates and inventory). Whenever ARI changes,
the channel manager sends the new values to every connected OTA. When an OTA takes a booking, it
tells the channel manager, which updates the sold count and sends the lower availability to all
the other OTAs.

It supports several hotels per account, several OTAs per hotel, and new OTAs can be added as
plug-in "connectors" without touching the core.

---

## 2. Big picture

```mermaid
flowchart LR
    subgraph Internet
        B["Browser"]
        V["Vercel<br/>React app + Edge relay"]
        CF["Cloudflare quick tunnel"]
    end

    subgraph Laptop["Laptop (Docker Compose, ports on 127.0.0.1)"]
        API["API<br/>FastAPI"]
        D["Dispatcher"]
        W["Worker<br/>Procrastinate"]
        PG[("PostgreSQL 16<br/>data + job queue")]
        M1["Mock OTA: FastStay"]
        M2["Mock OTA: TripNest"]
    end

    B -- "pages and /api/*" --> V
    V -- "/api/* relayed" --> CF
    CF --> API
    API <--> PG
    D <--> PG
    W <--> PG
    W -- "push ARI (HTTPS)" --> M1
    W -- "push ARI (HTTPS)" --> M2
    M1 -- "booking webhooks" --> API
    M2 -- "booking webhooks" --> API
```

The backend is a **modular monolith**: one Python codebase run as three processes (API,
dispatcher, worker) that share one PostgreSQL database. PostgreSQL holds both the business data
and the background job queue, so there is no Redis, Kafka or other broker to run.

The main idea is the **outbox pattern**:

1. Anything that changes ARI (a calendar edit, a booking, a new mapping) also writes rows to a
   `pending_pushes` table **in the same database transaction**.
2. The dispatcher sees those rows and queues a push job per OTA connection.
3. The worker builds the *current* state for the affected nights and sends it to the OTA. Only after
   the OTA confirms does it delete the pending rows.

So a change can never be lost between "saved" and "sent", even if a process crashes or an OTA is
down for hours.

---

## 3. Services

All services are defined in `docker-compose.yml`. Every port is bound to `127.0.0.1`, so nothing
is reachable from other machines on the network.

| Service | Command | Role | Local port |
|---|---|---|---|
| `db` | PostgreSQL 16 | All data and the job queue | 55432 |
| `migrate` | `python -m app.bootstrap` | Runs once at startup: Alembic migrations, job queue schema, demo data (local only) | none |
| `api` | `uvicorn app.main:app` | REST API for the UI, and webhook receiver for OTAs | 8100 |
| `dispatcher` | `python -m app.dispatcher` | Every second, turns pending work into jobs | none |
| `worker` | `procrastinate worker --concurrency=10` | Runs the jobs: pushes to OTAs, processes bookings, nightly resync | none |
| `frontend` | Vite dev server | Serves the React app and proxies `/api` to `api` | 5180 |
| `mock-ota-faststay` | small FastAPI app | Fake OTA "FastStay" with a booking page | 8201 |
| `mock-ota-tripnest` | same image | Fake OTA "TripNest" | 8202 |
| `tunnel` (profile `tunnel`) | `cloudflared` | Public HTTPS address for the API, used by Vercel | none |
| `tests` (profile `test`) | `pytest` | Backend tests against a separate `channel_manager_test` database | none |

`api`, `dispatcher` and `worker` wait for `migrate` to finish, so they never run against an old
schema.

### Backend code layout

```
backend/app/
  main.py             FastAPI app; mounts the routers
  config.py           settings from environment variables (pydantic-settings)
  db.py               async SQLAlchemy engine and sessions
  deps.py             auth dependency, CSRF check, role checks
  security.py         password hashing, tokens, credential encryption
  models.py           database tables (SQLAlchemy 2)
  schemas.py          request/response models and validation (Pydantic v2)
  routers/            HTTP endpoints: auth, properties, ari, reservations, channels, webhooks
  services/
    ari.py            writes availability/rates and marks nights "dirty" for pushing
    sync.py           builds and sends pushes, handles retries and backoff
    reservations.py   applies bookings, modifications and cancellations
    pricing.py        meal plans and per-guest prices
    mapping.py        suggests OTA room/rate matches
    sanitize.py       strips card data from OTA payloads
    audit.py          audit log entries
  connectors/
    base.py           the contract every OTA connector implements
    registry.py       finds connectors automatically
    mock_ota/         connector for the fake OTAs
    _template/        starting point for a new OTA
  dispatcher.py       pending work -> jobs
  worker/             Procrastinate app and job definitions
  bootstrap.py        migrations + queue schema + seed
  seed.py             demo hotels, rooms, channels and bookings (local only)
backend/alembic/      database migrations
backend/tests/        pytest suite
```

---

## 4. Data model

```mermaid
erDiagram
    organizations ||--o{ memberships : has
    users ||--o{ memberships : has
    users ||--o{ user_sessions : has
    organizations ||--o{ properties : owns
    properties ||--o{ room_types : has
    room_types ||--o{ rate_plans : has
    room_types ||--o{ inventory_days : "per night"
    rate_plans ||--o{ rate_days : "per night"
    properties ||--o{ channel_connections : "connected to OTAs"
    channel_connections ||--o{ channel_mappings : has
    rate_plans ||--o{ channel_mappings : "mapped as"
    channel_connections ||--o{ pending_pushes : "outbox"
    channel_connections ||--o{ inbound_messages : "webhooks"
    channel_connections ||--o{ reservations : "bookings from"
    channel_connections ||--o{ sync_events : "activity"
    organizations ||--o{ audit_log : has
```

### Accounts and access

| Table | What it holds |
|---|---|
| `organizations` | A hotel group or company. Everything belongs to one. |
| `users` | Login email, Argon2 password hash, failed-login counter and lockout time. |
| `memberships` | Which users belong to which organization, with a role. `owner` and `manager` can change things; other roles can only view. |
| `user_sessions` | One row per signed-in browser. The primary key is the SHA-256 of the session token, never the token itself. Also stores the CSRF token and expiry. |
| `audit_log` | Who did what (create a hotel, change a rate plan, edit the calendar, connect an OTA...). |

### Hotels, rooms and rates

| Table | What it holds |
|---|---|
| `properties` | A hotel: name, timezone, currency (fixed after creation). |
| `room_types` | A kind of room (e.g. Deluxe Room): code, number of rooms (`total_units`), standard number of guests (`base_occupancy`), `max_adults`, `max_children`. |
| `rate_plans` | A way of selling a room type (Flexible, Non-refundable, Breakfast included...): code, `meal_plan`, and guest charges `single_discount`, `extra_adult`, `extra_child`. |
| `inventory_days` | One row per room type per night: `allotment` (rooms for sale) and `sold`. |
| `rate_days` | One row per rate plan per night: `price`, `min_stay`, `closed`. |

Per-night tables use a composite primary key (`room_type_id` or `rate_plan_id`, `stay_date`), and
writes are `INSERT ... ON CONFLICT DO UPDATE`, so a range of dates is written in one SQL statement
using `generate_series`.

### Channels and sync

| Table | What it holds |
|---|---|
| `channel_connections` | One hotel's connection to one OTA: connector id, the hotel's ID on the OTA, **encrypted** credentials, settings (e.g. API URL), price `markup_pct`, `availability_buffer`, status (active/paused) and sync health (`sync_status`, `last_error`, `consecutive_failures`, `next_attempt_at`). |
| `channel_mappings` | Which OTA room code + rate code each rate plan is sold as. |
| `pending_pushes` | The outbox: (connection, room type, night) combinations whose current state still has to reach that OTA. |
| `inbound_messages` | Raw webhook payloads (card data removed), with status `received` / `processed` / `failed`. |
| `reservations` | Bookings: OTA booking ID and revision, status, room type, rate plan, dates, rooms, adults and children per room, guest, total. Unique per (connection, OTA booking ID). |
| `sync_events` | The activity feed shown in the UI: every push and every booking received, with result and duration. Kept for 30 days. |

Migrations live in `backend/alembic/versions/`. CI runs `alembic check` to fail the build if
`models.py` and the migrations disagree.

---

## 5. Sending availability and rates to OTAs

### 5.1 From a calendar edit to the OTA

```mermaid
sequenceDiagram
    participant UI as Browser
    participant API
    participant DB as PostgreSQL
    participant D as Dispatcher
    participant W as Worker
    participant OTA

    UI->>API: PUT /api/properties/{id}/ari (dates, rooms, price)
    API->>DB: upsert inventory_days / rate_days
    API->>DB: insert pending_pushes for every active connection
    Note over API,DB: same transaction: both saved or neither
    API-->>UI: 200 OK
    loop every second
        D->>DB: which connections have pending pushes and aren't backing off?
        D->>DB: queue push_ari job (one per connection)
    end
    W->>DB: take job, read current values for the dirty nights
    W->>OTA: POST availability + prices (in chunks)
    OTA-->>W: 200 OK
    W->>DB: delete those pending_pushes, record "Sent N updates"
```

Step by step:

1. **Save and mark dirty** (`services/ari.py`). `apply_updates` validates the change (rooms can't
   exceed the room type's total, price must be above the 1-guest discount...), upserts the per-night
   rows, then `mark_dirty` inserts one `pending_pushes` row per active connection per night. Past
   dates are skipped.
2. **Dispatch** (`dispatcher.py`). Once a second it selects connections that have pending pushes,
   are active, and are not waiting out a backoff. For each it queues a `push_ari` job with a
   Procrastinate **queueing lock** of `push:<connection_id>`. If a job for that connection is already
   waiting, the new one is rejected, so a burst of 50 edits becomes one push. The **lock** with the
   same key means only one push per connection runs at a time.
3. **Build the push** (`services/sync.py`, `push_connection`).
   - Records the highest `pending_pushes.id` at the start. Anything added later stays for the next push.
   - One SQL query joins the dirty nights with the mappings, inventory, rates, room types and rate
     plans, limited to the OTA's `max_future_days`.
   - `build_items` turns each row into an `ARIItem`: available rooms, closed flag, price, minimum
     stay, and per-guest prices (see [section 7](#7-pricing-markup-buffer-meal-plans-and-guests)).
     Restrictions the OTA doesn't support are left out; if it doesn't support "closed", a closed
     night is sent as 0 rooms instead.
4. **Send.** Items are split into chunks of the OTA's `max_items_per_request` and sent by the
   connector.
5. **Confirm.** On success the worker deletes the pending rows up to the recorded id, marks the
   connection healthy and writes a `sync_events` row ("Sent 730 updates for 07 Dec 2026 to
   06 Dec 2027").

### 5.2 Why the full current state, not changes

A push always sends the *latest* values for each dirty night, never "minus one room". That means:

- Merging many changes into one push is safe.
- Retrying a failed push is safe; sending the same thing twice does no harm.
- If pushes arrive out of order, the next one corrects it.
- Once any push succeeds, the OTA is guaranteed to be up to date for those nights.

### 5.3 Failures and retries

If the OTA is unreachable or returns 429/5xx, the connector raises a retryable `ConnectorError`.
`_record_failure` then:

- increments `consecutive_failures`,
- sets `next_attempt_at` to now + 2, 4, 8, ... seconds, capped at **5 minutes**,
- marks the connection `error` and logs "The OTA returned HTTP 503. Retrying in 4s; changes stay queued."

The pending rows are **not** deleted, so nothing is lost. The dispatcher skips the connection
until `next_attempt_at`, and the first successful push resets everything. Other OTAs are not
affected because each connection has its own jobs and lock.

### 5.4 Full resyncs

`mark_connection_full` marks every room type for every night in the sync horizon (365 days) dirty
for one connection. It runs when:

- a mapping is saved (the OTA may have never received these rooms),
- a paused connection is resumed (changes made while paused),
- the markup or availability buffer changes (every price/availability changes),
- the user presses **Resync all dates**,
- every night at **02:00** (`nightly_reconciliation`), as a safety net against any drift. The same
  job deletes `sync_events` older than 30 days.

Changing a room type's guest limits or a rate plan's guest charges marks that room type dirty for
the horizon too, because the per-guest prices change.

---

## 6. Receiving bookings from OTAs

```mermaid
sequenceDiagram
    participant OTA
    participant API
    participant DB as PostgreSQL
    participant D as Dispatcher
    participant W as Worker

    OTA->>API: POST /webhooks/mock_ota (signed)
    API->>API: find connection by hotel ID, verify signature
    API->>API: strip card data
    API->>DB: insert inbound_messages (status received)
    API-->>OTA: 202 Accepted
    D->>DB: find received messages
    D->>DB: queue process_inbound (one at a time per connection)
    W->>DB: parse, apply booking, update sold, mark nights dirty
    W->>DB: message processed, record "New booking ..."
    Note over W,DB: the dirty nights then flow out to every OTA (section 5)
```

### 6.1 The webhook endpoint

`POST /webhooks/{connector_id}` (`routers/webhooks.py`) does only fast, safe work:

1. Rejects bodies over 1 MB.
2. Asks the connector which OTA hotel the message is for (`identify_webhook`) and finds the
   connection. Unknown hotel: 404.
3. Verifies the message really came from the OTA (`verify_webhook`; for the mock OTA, an
   HMAC-SHA256 signature of the body with the connection's webhook secret). Bad signature: 401.
4. Removes card data (`strip_card_data`) and stores the payload in `inbound_messages`.
5. Returns **202 Accepted**.

Processing happens later, so a slow database or a mapping problem never makes the OTA time out
and resend.

### 6.2 Processing

The dispatcher queues a `process_inbound` job per stored message with a lock of
`inbound:<connection_id>`, so one connection's messages are processed **one at a time, in arrival
order**. A new booking, its modification and its cancellation are never applied out of order.

`process_inbound_message` (`services/reservations.py`):

1. Locks the message row and skips it if already processed.
2. Asks the connector to translate the payload into `ReservationEvent`s (new / modify / cancel).
3. For each event, `apply_reservation_event`:
   - **Duplicate check:** finds the existing reservation (locked). If the event's revision is not
     newer, it is ignored, so a resent webhook can't double-count.
   - **Undo the old version:** if the booking existed and was confirmed, its rooms are subtracted
     from `sold` first.
   - **Cancel:** marks it cancelled. The rooms stay released.
   - **New or modify:** finds the room type and rate plan through the mapping, adds the rooms to
     `sold` for each night, and saves the reservation (dates, rooms, adults, children, guest, total).
   - **Mark dirty:** the affected nights go into `pending_pushes`, so every OTA gets the new
     availability.
   - **Overbooking check:** if any night now has more sold than the room type's total, the event is
     recorded as an overbooking.
4. All events in one message are applied in a nested transaction. If anything fails (unknown room
   code, bad dates), none of it is applied, the message is marked `failed` with the reason, and an
   error appears in the activity feed.

### 6.3 Overbooking

The channel manager pushes availability within about a second, but an OTA can still confirm a
booking in the gap before it receives the update, or ignore the update. When that happens the
channel manager accepts the booking (it already happened on the OTA) and:

- the activity feed shows "OVERBOOKED by 1",
- `GET /api/properties/{id}/alerts` returns every future night where `sold > total_units`, which
  the UI shows as a red banner,
- the calendar cell turns red with negative availability.

Staff then relocate or upgrade the guest, or ask the OTA to cancel. An **availability buffer** on a
connection (see below) reduces the risk by holding rooms back from that OTA.

---

## 7. Pricing: markup, buffer, meal plans and guests

### 7.1 Dynamic rate rules

The calendar stores a **base** price. Active `rate_rules` on the hotel stack on that price before
anything is sent:

- **occupancy:** % of that room type sold (`sold / total_units`), at or above / at or below a
  threshold.
- **season:** start and end dates, matched by month and day so they repeat every year.
- **weekend:** ISO weekdays (Monday = 1).

Matching percentages are multiplied, then the rate plan's `min_price` / `max_price` clamp the
result. Occupancy changes from bookings already mark those nights dirty, so prices follow fill.

### 7.2 Per connection

- **Markup:** `markup_pct` raises the hotel price (after rules) for that OTA.
- **Shown discount:** `discount_pct` inflates the listed rate so that after the discount the guest
  still pays the hotel price plus markup. In-hand = listed × (1 − discount). Change either the
  discount or the in-hand amount; the listed rate follows.
- **Availability buffer:** that many rooms are held back from the OTA.
  Sent availability = max(0, rooms for sale − sold − buffer).

### 7.3 Meal plans

Each rate plan has a `meal_plan`: `room_only`, `breakfast`, `half_board` (breakfast + lunch or
dinner) or `full_board` (all meals). Each meal option is its own rate plan with its own nightly
price, so guests choose when booking. The OTA's catalog can tell the channel manager which meals
each OTA rate includes; mapping suggestions use that (section 9).

### 7.4 Prices by number of guests

The nightly price in the calendar is for the room type's **standard number of guests**
(`base_occupancy`). Each rate plan has three hand-set charges:

| Guests | Price per night |
|---|---|
| 1 adult (when the standard is more than 1) | price − `single_discount` |
| up to the standard number | price |
| each adult above the standard | + `extra_adult` |
| each child | + `extra_child` |

`services/pricing.py` computes the price for every adult count from 1 to `max_adults`, leaving out
any that would be 0 or less. Each pushed `ARIItem` carries:

- `price`: the standard-occupancy price (for OTAs that only take one price),
- `occupancy_prices`: adults → price,
- `max_children` and `child_price`.

All of them have the connection's markup applied. Validation keeps this consistent: the 1-guest
discount must be lower than every future price of the plan, and `base_occupancy` can't exceed
`max_adults`.

**Example.** Breakfast included is ₹7,300 for 2 guests, 1 guest −₹900, extra adult +₹1,900,
child +₹950, with max 3 adults and 2 children. The OTA receives 1 adult ₹6,400, 2 adults ₹7,300,
3 adults ₹9,200, child +₹950. Three adults and one child for 2 nights cost
(9,200 + 950) × 2 = ₹20,300.

---

## 8. OTA connectors

Every OTA is a **connector**: a folder in `backend/app/connectors/` with a `manifest.yaml` and a
`connector.py`. The core only uses the types in `connectors/base.py`; anything OTA-specific (URLs,
payload formats, auth, codes) stays inside the connector folder.

### 8.1 The manifest

```yaml
id: mock_ota
name: Mock OTA
status: ga                       # alpha / beta / ga
auth:
  fields:                        # shown in the Connect form; stored encrypted
    - { key: api_key, label: API key, secret: true }
    - { key: webhook_secret, label: Webhook signing secret, secret: true }
settings:
  fields:
    - { key: base_url, label: API base URL }
capabilities:
  restrictions: [closed, min_stay]   # what the OTA understands
  max_items_per_request: 200         # chunk size for pushes
  max_future_days: 500               # how far ahead it accepts
  reservations: webhook              # or pull
```

The UI builds the **Connect a channel** form from `auth` and `settings`, so a new OTA needs no
frontend work.

### 8.2 The contract

```python
class Connector(abc.ABC):
    async def test_connection(ctx) -> None             # raise if credentials/hotel ID are wrong
    async def fetch_catalog(ctx) -> list[CatalogRoom]  # OTA room and rate codes, for mapping
    async def push_ari(ctx, items: list[ARIItem])      # send availability and rates
    def identify_webhook(headers, body) -> str         # which OTA hotel is this for?
    def verify_webhook(ctx, headers, body) -> None     # raise unless it really came from the OTA
    def parse_reservations(payload) -> list[ReservationEvent]
```

`ctx` (`ConnectionContext`) holds the OTA hotel ID, the decrypted credentials and the settings.
Errors are raised as `ConnectorError(message, retryable=...)`: retryable errors (timeouts, 429,
5xx) back off and retry; non-retryable ones (400, bad credentials) are shown to the user.

### 8.3 Discovery and safety

- `connectors/registry.py` imports every package in `connectors/` that doesn't start with `_` and
  registers its `CONNECTOR`. Adding a folder is all it takes for the OTA to appear in the UI.
- `ensure_allowed_url` must be called before any outbound request. It refuses hosts that aren't in
  the `ALLOWED_OTA_HOSTS` setting, so a local or staging copy can never push to a real OTA by
  accident. Locally only the two mock OTAs are allowed; tests allow only `fake-ota.test`.
- Connections are tested (`test_connection`) before they are saved, and again when credentials
  change.

### 8.4 The mock OTAs

`mock-ota/app.py` is a small FastAPI app that behaves like a real OTA, run twice (FastStay,
TripNest). It:

- serves a catalog per hotel (rooms `DLX`, `STE`; rates `BAR`, `NRF`, `BB`, `HB`, `FB` with meal
  plans), and creates unknown hotel IDs on first use,
- accepts ARI pushes with a bearer API key and stores what it receives,
- has a booking page (`/`) where you book as a guest. It prices the stay from the pushed per-guest
  prices and refuses guest counts the room doesn't allow,
- sends signed webhooks for new and cancelled bookings, retrying with backoff if the channel
  manager is down,
- can simulate an outage (returns 503) and a stale OTA ("Ignore availability") to test retries and
  overbooking.

Its state is kept in memory, so restarting the container clears it; a **Resync all dates** fills
it again.

---

## 9. Mapping rooms and rates to an OTA

Each OTA has its own codes for rooms and rates. A mapping links each of the hotel's rate plans to
one OTA room + rate (`channel_mappings`). Rules enforced when saving
(`PUT /api/connections/{id}/mappings`):

- a rate plan can be mapped only once per connection,
- two rate plans can't send prices to the same OTA room + rate,
- one OTA room takes availability from a single room type.

Saving replaces the connection's mappings and triggers a full resync.

**Suggestions** (`services/mapping.py`). When the mapping editor opens, the API fetches the OTA's
catalog and scores every OTA room + rate for every rate plan:

- room similarity: text similarity of names, or 1.0 if the codes are equal,
- rate similarity: the plan name against the OTA's room + rate name,
- meal match: 1 if the OTA rate has the same meal plan.

Score = 0.6 × room + 0.15 × rate + 0.25 × meals when the OTA reports meals, otherwise
0.7 × room + 0.3 × rate. The best match scoring at least 0.45 is pre-filled for every plan that
isn't mapped yet, and the UI warns if a chosen OTA rate's meals differ from the plan's.

---

## 10. Security

| Area | How it's handled |
|---|---|
| Passwords | Argon2 hashes (`pwdlib`). Unknown emails are hashed anyway so response time doesn't reveal which emails exist. |
| Brute force | 5 wrong passwords lock the account for 15 minutes. |
| Sessions | Random 32-byte token in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production), valid 12 hours. Only its SHA-256 is stored, so a database leak doesn't leak sessions. Logout deletes the row. |
| CSRF | Every non-GET request must send the session's CSRF token in `X-CSRF-Token`, compared in constant time. |
| Authorization | Every property, connection and reservation lookup joins through the user's memberships; other organizations' data returns 404. Changes need the `owner` or `manager` role. |
| OTA credentials | Encrypted with Fernet (AES + HMAC) using `ENCRYPTION_KEY`; never returned to the browser. |
| Webhooks | Signature verified per connection before anything is stored; 1 MB size limit. |
| Card data | `strip_card_data` drops keys like `card`, `cvc`, `cvv` and redacts any 13–19 digit number that passes the Luhn check, before storing or logging. This keeps the system out of PCI DSS scope. |
| Outbound calls | Only to hosts in `ALLOWED_OTA_HOSTS`. |
| Audit | Hotel, room type, rate plan, calendar and connection changes are written to `audit_log` with the user (mapping changes aren't audited yet). |
| Network | All Docker ports bound to `127.0.0.1`. Only the API is exposed publicly (through the tunnel); the database and mock OTAs are not. |

---

## 11. Frontend

React 18 + TypeScript, built with Vite. No UI library; plain CSS in `src/styles.css`.

```
frontend/src/
  App.tsx              sign-in check, hotel selector, tabs
  api.ts               fetch wrapper: adds the CSRF header, turns API errors into readable messages
  hooks.ts             usePolling: load now and every N seconds
  format.ts            money, dates, plurals, meal plan labels, guest summaries
  types.ts             API response types
  pages/
    Login.tsx
    Calendar.tsx       14-day grid: rooms to sell, sold, available, price per rate plan; edit ranges
    Reservations.tsx   bookings from all channels, with guests and meal plan
    Channels.tsx       connections, health, mapping editor, settings, activity feed
    Setup.tsx          hotel details, room types, rate plans, meal plans, delete hotel
    AddHotel.tsx       3-step wizard: details, rooms and rates, channels
  components/
    RoomsEditor.tsx    room type and rate plan editing, "Add meal plans"
    ChannelForms.tsx   connect form (built from the manifest), mapping editor
    SyncPanel.tsx      live activity feed
    AlertsBanner.tsx   red overbooking banner
    PropertyForm.tsx
```

- **Live updates by polling:** the activity feed and channels refresh every 2 seconds,
  reservations and alerts every 4, the calendar every 5. That's simple and enough at this scale;
  see [section 14](#14-design-decisions).
- **Same-origin API:** the app always calls `/api/...` on its own domain. Locally the Vite dev
  server proxies it to the `api` container; on Vercel the Edge relay forwards it (next section).
  Because the browser only ever talks to one domain, the session cookie is first-party and CORS
  isn't needed.
- **Error messages** from the API (`detail`) are written for hotel staff and shown as-is.

---

## 12. Hosting and deployment

### 12.1 Local

`docker compose up -d --build` starts everything. Source folders are mounted into the containers,
so the API reloads on save (`uvicorn --reload`), the worker and dispatcher restart on Python
changes (`watchfiles`), and the frontend hot-reloads. Nothing is installed on the host apart from
Docker.

### 12.2 Online: Vercel frontend, backend on the laptop

```mermaid
flowchart LR
    B["Browser"] -->|"https://...vercel.app"| V["Vercel static React app"]
    B -->|"/api/*"| E["Vercel Edge function<br/>frontend/api/proxy.ts"]
    E -->|"BACKEND_URL/api/*"| T["trycloudflare.com tunnel"]
    T --> C["cloudflared container"]
    C --> A["api container"]
```

- `frontend/vercel.json` rewrites `/api/:path*` to the Edge function `api/proxy.ts`.
- The function forwards the request (method, headers, cookies, body) to
  `BACKEND_URL` and streams the response back. It drops hop-by-hop headers and the encoding
  headers `fetch` has already handled. If the laptop is off, it returns a clear 502 message.
- `BACKEND_URL` is set in the Vercel project to the Cloudflare quick tunnel address. Quick tunnels
  get a new address each time the `tunnel` container restarts, so the variable has to be updated
  and the site redeployed after a restart.
- Every push to `main` on GitHub redeploys the frontend automatically.

### 12.3 Moving to a server

The containers already run Linux, so the same images run on a Linux VPS (e.g. Ubuntu 24.04, 2 vCPU
/ 4 GB). For production: a compose file without reload, source mounts, mocks or tests; the
frontend built to static files; HTTPS in front (e.g. Caddy) with `COOKIE_SECURE=true`;
`ENVIRONMENT=production` with fresh secrets and no demo seed; real OTA hosts in
`ALLOWED_OTA_HOSTS`; nightly `pg_dump` backups, uptime monitoring and error tracking.

---

## 13. Testing and CI

Backend tests (`backend/tests/`, 34 tests) run against a real PostgreSQL database
(`channel_manager_test`), not mocks of the database, because much of the logic is in SQL.

| File | Covers |
|---|---|
| `test_api.py` | wrong password, missing session, CSRF, access between organizations, webhook signature and card removal |
| `test_setup_api.py` | onboarding a hotel end to end, timezone validation, room count changes, delete protections, conflicting mappings, credential updates |
| `test_ari_and_sync.py` | outbox rows only for active connections, room limits, pushes with markup and buffer, backoff on failure |
| `test_reservations.py` | new, modified, cancelled and duplicate bookings; overbooking; unmapped rooms |
| `test_connectors.py` | connector discovery (template skipped), manifest capabilities, mapping suggestions |
| `test_meal_plans.py` | per-guest prices, discount rules, meal-aware mapping, guest counts on bookings |
| `test_sanitize.py` | card data removal |

`tests/fakes.py` provides a fake connector that records pushes, returns preset booking events and
can be told to fail. Its batch size is 2, so pushes are always split into chunks in tests.

**GitHub Actions** (`.github/workflows/ci.yml`) runs on every pull request and push to `main`:

- backend: `ruff format --check`, `ruff check`, `pytest`, and `alembic check` (models match
  migrations), against a PostgreSQL 16 service container,
- frontend: `npm ci` and `npm run build` (TypeScript type-check + production build).

---

## 14. Design decisions

| Decision | Why | Trade-off |
|---|---|---|
| **Modular monolith** (one codebase, three processes) | Simple to run, test and change for a small team; clear module boundaries (connectors, services, routers) allow splitting later. | All processes scale together. |
| **PostgreSQL as the job queue** (Procrastinate) | One less system to run and back up; jobs can be queued in the same transaction as data. | Fine for thousands of jobs per minute; a dedicated broker would be needed far beyond that. |
| **Outbox table** written in the same transaction | A saved change is guaranteed to reach every OTA eventually, even across crashes and outages. | An extra table and a dispatcher loop. |
| **Push full state, not deltas** | Merging, retrying and reordering are all safe; one success means the OTA is correct. | Slightly bigger payloads. |
| **Per-connection locks** | Bookings apply in order; one slow OTA never blocks another. | Throughput per OTA is one request at a time (OTAs rate-limit anyway). |
| **Webhooks stored first, processed later** | OTAs get a fast 202; processing errors can be inspected and retried. | Bookings appear a second or two later. |
| **Plug-in connectors with manifests** | New OTAs without changing the core or the UI. | The contract must cover every OTA's needs; extended as needed (e.g. guest pricing). |
| **Session cookies + CSRF** rather than JWTs | Instant logout and revocation, nothing sensitive in browser storage. | Needs the same-origin setup (hence the Vercel relay). |
| **Polling** instead of WebSockets | Works through Vercel and the tunnel with no extra infrastructure. | A little extra traffic; updates arrive within 2–5 seconds. |
| **Per-guest prices derived from charges** | The hotel sets one price per night plus three charges per plan, instead of a price per guest count per night. | Can't set a different guest charge for specific dates. |

---

## 15. Known limits and next steps

- **Laptop hosting:** the site only works while the laptop, Docker and the tunnel are running, and
  the tunnel address changes on restart. A named Cloudflare tunnel or a VPS fixes this.
- **Mock OTA state** is in memory and resets when its container restarts.
- **Pull-based OTAs:** manifests can declare `reservations: pull`, but there is no poller yet; all
  current connectors use webhooks.
- **Real OTA connectors** (Booking.com, Expedia, Agoda...) need partner API access and a connector
  each, started from `connectors/_template`.
- **Automatic stop-sell** on overbooking (closing a room type on all OTAs when it oversells) isn't
  built yet; overbookings are flagged for staff to handle.
- **User management** (inviting staff, roles) is done in the database for now; only the password
  can be changed from the command line (`app.set_password`).
