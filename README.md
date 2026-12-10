# StayLink Channel Manager

Keeps hotel availability, rates and restrictions in sync across OTAs (Booking.com, Expedia, ...)
and pulls their reservations back in. Today it runs entirely on your laptop in Docker, with two fake
OTAs ("FastStay" and "TripNest") so you can watch the whole flow end to end.

## Run it

Needs only Docker Desktop. Nothing is installed on your machine; every port is bound to `127.0.0.1`.

```powershell
cd channel-manager
docker compose up -d        # first run builds images, ~2 minutes
```

| What | URL |
| --- | --- |
| Channel manager | http://localhost:5180 (sign in as `admin@example.com`, password is `SEED_ADMIN_PASSWORD` in `.env`) |
| API docs | http://localhost:8100/docs |
| Fake OTA "FastStay" | http://localhost:8201 |
| Fake OTA "TripNest" (15% markup, holds back 1 room) | http://localhost:8202 |
| Postgres | `localhost:55432`, user `cm`, password `cm` |

The first start creates the database, runs migrations and loads demo data (one hotel, two room types,
three rate plans, two OTA connections and a few bookings). Code changes reload automatically.

If `.env` is missing, copy `.env.example` to `.env` and replace each `replace-me` with a random value.

## Try it

1. Open the channel manager and a fake OTA side by side.
2. **Change a rate or availability:** click cells in the calendar and save. Within a second or two
   both OTA pages show the new values (TripNest with its markup and one room held back).
3. **Take a booking:** book a room on FastStay. It appears under Reservations, and TripNest's
   availability drops by one. Pick a breakfast or all-meals rate and change the adults and
   children to see the price follow the guest charges (hover a price cell for each guest count).
4. **OTA outage:** press "Simulate outage" on TripNest, then change something in the calendar.
   TripNest shows errors and retries with growing delays while FastStay keeps working. End the
   outage and TripNest catches up on its own.
5. **Overbooking:** on a sold-out night, book on an OTA with "Ignore availability" ticked (an OTA
   that hadn't received the update yet). A red banner flags the overbooked night.
6. **Cancel:** cancel the booking on the OTA and the rooms are released everywhere.

Card numbers sent by OTAs are stripped before anything is stored.

## Adding a hotel

Press **+ Add hotel** at the top (owners and managers only). The wizard has three steps:

1. **Hotel details:** name, timezone and currency. The currency can't be changed later.
2. **Rooms and rates:** add each room type with its number of rooms and a first rate plan and price,
   then any extra rate plans (non-refundable, breakfast included...). Every room type needs at least
   one rate plan. Every night gets that price and all rooms for sale; fine-tune days in the Calendar.
3. **Channels:** connect each OTA the hotel is listed on, then map your rate plans to the OTA's rooms
   and rates (closest matches are pre-filled). Saving the mapping sends all dates to that OTA.

The hotel is saved after step 1, so you can leave and finish later. Everything can be changed
afterwards under **Hotel setup** (rooms, rate plans, room counts, hotel details) and **Channels**
(mapping, credentials, disconnect).

To try it locally, connect "Mock OTA" with:

| Field | Value |
|---|---|
| Hotel ID on the OTA | any new ID, e.g. `FS-2002` (the fake OTA creates it on first sync) |
| API key / webhook secret | `MOCK_FASTSTAY_API_KEY` / `MOCK_FASTSTAY_WEBHOOK_SECRET` from `.env` (or the `TRIPNEST` pair) |
| API base URL | `http://mock-ota-faststay:8000` (or `http://mock-ota-tripnest:8000`) |

Then pick the hotel in the selector at the top of the fake OTA's page to see its data and book.

Some deletes are blocked so nothing is lost or left selling by mistake:

- A **room type** with reservations, or that is mapped on a channel, can't be deleted. Remove the
  mapping first, or set its rooms to sell to 0 in the Calendar.
- A **rate plan** that is mapped on a channel can't be deleted.
- A **channel** with upcoming bookings can't be disconnected (pause it instead).
- A **hotel** with connected channels can't be deleted.

Lowering a room type's number of rooms lowers "Rooms to sell" on future days; days you set by hand
are kept unless they exceed the new number.

## Dynamic rates, discounts and in-hand amounts

The Calendar price is the **base**. On the **Pricing** tab:

- **Occupancy rules** raise or lower the price when that room type is at or above (or at or below)
  a % sold.
- **Season rules** apply between two dates and repeat every year (including ranges that wrap
  New Year).
- **Weekend / weekday rules** apply on chosen days of the week.
- Matching rules **stack** (they multiply), then the plan's **floor and ceiling** keep the result
  in range.

On each **channel**, set a **shown discount** and, if you want, a markup. The listed OTA rate is
raised so that after the discount the guest still pays the hotel price (plus markup). Changing the
discount or the in-hand amount in the channel calculator updates the listed rate. The mock OTAs
show the struck-through listed price.

## Meal plans and guest pricing

Each meal option is its own rate plan with its own price, so guests choose when they book:

| Meal plan | Meaning | Typical OTA code |
|---|---|---|
| Room only | no meals | `RO` |
| Breakfast included | bed and breakfast | `BB` |
| Breakfast + lunch or dinner | half board | `HB` |
| All meals | full board | `FB` |

Under **Hotel setup**, **+ Add meal plans** on a room type adds the options it doesn't have yet in
one go (leave a price blank to skip one). You can also set the meal plan when adding or editing a
single rate plan. When mapping channels, plans are matched to the OTA rate with the same meals, and
a warning shows if the meals differ.

Prices depend on the number of guests:

- Each room type has a **standard number of guests** (the calendar price is for them), a maximum
  number of adults and a maximum number of children.
- Each rate plan has three charges, set by hand: how much less **1 guest** pays, the charge for
  **each extra adult** above the standard number, and the charge for **each child**. Put the cost
  of meals for extra guests in these charges.
- Example: Breakfast included is ₹7,300 for 2 guests, with 1 guest −₹900, extra adult +₹1,900 and
  child +₹950. 3 adults and 1 child pay 7,300 + 1,900 + 950 = ₹10,150 a night.
- OTAs receive the price for every allowed guest count (with the channel's markup applied) and
  refuse bookings for more guests than the room allows. Reservations show the adults and children
  per room when the OTA sends them.

## Day-to-day commands

```powershell
docker compose ps                         # what's running
docker compose logs -f api worker         # follow logs
docker compose --profile test run --rm tests                   # backend tests (separate test DB)
docker compose run --rm --no-deps api ruff check .             # lint
docker compose run --rm --no-deps api ruff format .            # format
docker compose run --rm --no-deps frontend npm run build       # type-check the frontend
docker compose stop                       # stop, keep data
docker compose down                       # remove containers, keep data
docker compose down -v                    # remove containers AND delete all data
```

Change a password (also signs that user out everywhere):

```powershell
docker compose exec api python -m app.set_password admin@example.com
```

After changing `models.py`, create a migration and review it before committing:

```powershell
docker compose exec api alembic revision --autogenerate -m "describe the change"
docker compose exec api alembic upgrade head
```

## How it works

The full system design (data model, sync and booking flows, connectors, security, hosting and
design decisions) is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). In short:

```
 Calendar edit / booking ──► Postgres ──► dispatcher ──► job queue ──► worker ──► OTA APIs
                               ▲                                         │
 OTA webhook ──► API (verify, strip cards, store, 202) ──────────────────┘ (process booking)
```

- Every change to availability or rates writes a "pending push" row in the same transaction, so a
  change is never lost even if a process crashes.
- The **dispatcher** turns pending work into jobs once a second. Bursts of changes for the same OTA
  are merged into one job, and only one job per OTA runs at a time.
- The **worker** sends the *current* values (not deltas) to each OTA, split into chunks the OTA
  accepts, and only clears the pending rows after the OTA confirms. Failures back off up to 5 minutes.
- **Webhooks** are acknowledged immediately and processed in the background. Re-delivered messages
  are ignored, and modifications and cancellations adjust the sold count.
- A nightly job (02:00) re-sends everything as a safety net and prunes old sync history.
- The job queue lives in Postgres ([Procrastinate](https://procrastinate.readthedocs.io)), so there
  is no Redis or Kafka to run.

```
backend/
  app/
    connectors/       one folder per OTA (mock_ota = the fake OTAs, _template = copy for new ones)
    routers/          HTTP endpoints
    services/         business logic: ari.py, sync.py, reservations.py, sanitize.py
    worker/           background jobs
    dispatcher.py     turns pending work into jobs
    models.py         database tables
  alembic/            database migrations
  tests/
frontend/             React + TypeScript (Vite)
mock-ota/             the fake OTA used locally
```

## Adding a new OTA

1. Copy `backend/app/connectors/_template` to `backend/app/connectors/<ota_id>` (no leading `_`).
2. Fill in `manifest.yaml`: credential fields, settings, supported restrictions, batch size.
3. Implement the methods in `connector.py` (test credentials, fetch room/rate catalog, push ARI,
   verify and parse webhooks). Use `ensure_allowed_url` before every outbound call. Each pushed
   item has `price` (for the room's standard number of guests) and, for OTAs that price by guests,
   `occupancy_prices` (adults → price) and `child_price`. Fill in `meal_plan` on catalog rates and
   `adults`/`children` on reservations when the OTA provides them.
4. Add tests in `backend/tests/` with recorded OTA responses.
5. It's picked up automatically and appears in the Channels page. Ship it as `alpha`, move to `beta`
   with one real hotel, then `ga`.

Outbound calls are only allowed to hosts listed in `ALLOWED_OTA_HOSTS`, so local and staging can
never reach a real OTA by accident.

## Workflow

`main` is protected on GitHub: nobody (admins included) can push to it directly, force-push or
delete it. Every change goes through a pull request:

```powershell
git switch main; git pull                     # start from the latest main
git switch -c feature/short-description       # or fix/..., docs/...
# ...make and test the change locally...
git push -u origin HEAD                       # then open a pull request on GitHub
```

- CI (lint, tests, migration check, frontend build) must pass, and the branch must be up to date
  with `main`, before the pull request can be merged. Comments must be resolved.
- Pull requests are squash-merged, so each one becomes a single commit on `main`, and the branch
  is deleted afterwards.
- Vercel builds a preview site for every pull request; merging to `main` deploys the live site.

## Online access: Vercel frontend, backend on this laptop

The React app is deployed on Vercel. Its `/api/*` requests go to a small relay function
(`frontend/api/proxy.ts`), which forwards them to the backend through a Cloudflare tunnel running in
Docker. The browser only talks to the Vercel domain, so login cookies work as normal. The site only
works while this laptop is on and Docker is running.

Start the tunnel and get its public URL:

```powershell
docker compose --profile tunnel up -d tunnel
docker compose logs tunnel | Select-String trycloudflare.com
```

In the Vercel project, set **Settings → Environment Variables → `BACKEND_URL`** to that URL, then
redeploy (Deployments → ⋯ → Redeploy). The URL changes whenever the tunnel container restarts
(reboot, Docker restart), so repeat this step after a restart. Stop exposing the laptop with
`docker compose stop tunnel`.

Vercel project settings: root directory `frontend`, framework preset Vite (defaults for the rest).
Every push to `main` redeploys automatically.

Anyone who finds the URL can reach the login page, so keep a strong admin password (see
`app.set_password` above). Only the API is exposed; the database and fake OTAs stay local.

## Moving to a server later

Use a Linux VPS: **Ubuntu 24.04 LTS**, 2 vCPU / 4 GB RAM is plenty to start. The containers already
run Linux, so the same images run unchanged. What changes for production:

- A production compose file without `--reload`, source mounts or the test/mock services, with the
  frontend served as static files from `npm run build`.
- HTTPS in front (Caddy handles certificates automatically), `COOKIE_SECURE=true`.
- `ENVIRONMENT=production`, fresh secrets, no demo seed, real OTA hosts in `ALLOWED_OTA_HOSTS`.
- Nightly `pg_dump` backups copied off the server, uptime monitoring and error tracking (Sentry).
