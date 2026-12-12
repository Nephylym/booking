# Booking API

[![CI](https://github.com/Nephylym/booking/actions/workflows/ci.yml/badge.svg)](https://github.com/Nephylym/booking/actions/workflows/ci.yml)
![Coverage](https://img.shields.io/badge/coverage-94%25-brightgreen)
![Tests](https://img.shields.io/badge/tests-228%20passing-brightgreen)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)

A REST API for a hotel booking service. Hotel owners add hotels and rooms, and guests search hotels, check prices and book rooms with an internal points balance. Bookings are protected against double booking, and guests get a confirmation email sent from a background worker.

The project follows **Clean Architecture**: business rules do not depend on FastAPI, the database, Redis or Celery. Because of that, the whole test suite runs on in-memory fakes, without a database or Docker.

![Swagger UI with all endpoints](docs/images/swagger-ui.png)

## Features

- **Auth**: registration, JWT access and refresh tokens (OAuth2 password flow), Argon2 password hashing, and sessions per device. Logout works for one session or for all of them, and it takes effect at once, also for access tokens. Changing the password signs the user out everywhere.
- **Refresh token reuse detection**: refresh tokens rotate on every use, and each session keeps only its newest token valid. If an old token is presented again, it was probably stolen, so the whole session is revoked for both the thief and the owner.
- **Login rate limiting**: 5 failed attempts per email or 20 per IP within 15 minutes, after which login answers `429`.
- **Hotels**: create, update and soft-delete hotels; filter them by country, city, grade, restaurant and gym. Only the owner can change a hotel.
- **Rooms**: manage the rooms of your own hotels.
- **Availability search**: find rooms that are free for every night of a stay and fit the guests. Filter by city, country, hotel and price range; results come cheapest first, with the total price for the stay.
- **Bookings**: price quotes, booking with row-level locking, a date overlap check, payment from the user's points, and cancellation with a refund. A booking can be cancelled only before check-in.
- **Pagination**: every list endpoint takes `limit` (1–100, default 20) and `offset`, and returns `{items, total, limit, offset}`.
- **Caching**: hotel lists, hotel details and room lists are cached in Redis and cleared on every change.
- **Transactional outbox and idempotent delivery**: a booking and its confirmation email are written in the same database transaction, and the `email_deliveries` table makes sure each email is sent only once, even if Celery gets the task twice. A relay process hands the emails to Celery, retries failures with a cap on attempts, and can run as several copies thanks to `SKIP LOCKED`. A booking never goes without its email, and a rolled-back booking never sends one.
- **Background jobs**: a Celery worker sends confirmation emails over SMTP and retries on failure.
- **Migrations**: Alembic manages the database schema.
- **Observability**: one log line per request, with method, path, status, duration and an `X-Request-ID` that is echoed back. Prometheus metrics are served at `/metrics`: request counts by route template and status, a latency histogram, and requests in flight. `/health` is the liveness probe; `/health/ready` checks PostgreSQL and Redis and answers `503` if either is down.

## Tech stack

| Area | Tools |
| --- | --- |
| API | FastAPI, Pydantic v2 |
| Database | PostgreSQL, SQLModel / SQLAlchemy 2 (async), asyncpg, Alembic |
| Cache and queue | Redis, Celery, transactional outbox |
| Monitoring | Prometheus (`prometheus-client`) |
| Security | PyJWT, pwdlib (Argon2) |
| Quality | pytest, ruff, mypy (strict), GitHub Actions |
| Runtime | Docker, Docker Compose |

## Architecture

```
app/
├── domain/            # Entities and business rules (pure Python)
│   ├── entities.py    #   Immutable User, Hotel, Room, Booking, StayPeriod
│   └── exceptions.py  #   NotFoundError, RoomUnavailableError, ...
├── application/       # Use cases; depend only on the domain and on ports
│   ├── ports.py       #   Interfaces: repositories, narrow units of work, SessionStore, Cache, ...
│   ├── dto.py         #   Input/output data of use cases
│   ├── outbox.py      #   OutboxMessage and topics
│   └── services/      #   Login, Session, User, HotelCatalog (+ cache decorator),
│                      #   Hotel, Room, Booking services and the OutboxRelay
├── infrastructure/    # Implementations of the ports
│   ├── db/            #   SQLModel tables and constraints, repositories, SqlUnitOfWork
│   ├── cache/         #   RedisCache, RedisSessionStore, RedisRateLimiter
│   ├── security/      #   JWT and Argon2
│   ├── notifications/ #   Celery app, email task, notifier
│   └── outbox_worker.py # Relay process: outbox table -> Celery
├── presentation/api/  # Routers, schemas, error mapping, middleware, metrics
└── main.py            # create_app(): wires ports to implementations
```

Dependencies point inward, from `presentation` and `infrastructure` to `application` and then `domain`. The application layer works with interfaces such as `UnitOfWork`, `Cache` and `RateLimiter`. `create_app()` passes in either the real implementations (Postgres, Redis, Celery) or, in tests, in-memory fakes.

## Design principles

### SOLID

- **Single responsibility.** Each class has one reason to change.
  - `LoginService` checks credentials, `LoginThrottle` holds the brute-force policy, `SessionService` manages sessions and tokens, and `UserService` manages accounts.
  - Catalog reads (`HotelCatalogQueries`) are separate from writes (`HotelService`, `RoomService`). Caching is a separate decorator (`CachedHotelCatalog`).
- **Open/closed.** New behaviour comes from new classes, not edits to existing ones. Examples: another `Cache` or `BookingNotifier` implementation, a new outbox topic handler, or a new row in the error-to-HTTP table.
- **Liskov substitution.** The same services run against in-memory fakes in unit tests and against PostgreSQL and Redis in integration tests. The fake booking repository even enforces the same no-overlap rule as the database.
- **Interface segregation.** Ports are small: `SessionStore`, `RateLimiter`, `PasswordHasher`, `Clock`, and others. Each service also asks only for the repositories it uses: `UsersUnitOfWork`, `CatalogUnitOfWork`, `BookingUnitOfWork` or `OutboxUnitOfWork`. One `SqlUnitOfWork` satisfies them all.
- **Dependency inversion.** Services depend on `Protocol` ports. Concrete classes are chosen in one place, `create_app()`.

### Object-oriented domain model

Entities are immutable (`frozen` dataclasses), and their behaviour lives with their data.

- `user.charge(amount)` returns a new `User` with the lower balance, or raises `InsufficientPointsError`.
- `Booking.create(room, guest, period)` returns the booking and the charged guest.
- `booking.cancel(guest, today)` refuses to cancel once the stay has started.
- `hotel.with_details(...)` lets the owner edit details, but the location and owner cannot change.

Nothing can write `user.points = -500` from outside. Every object re-checks its invariants when it is built, so an invalid entity cannot exist.

### ACID and integrity

- **Atomicity.** A booking is one transaction: lock the room, check for overlaps, charge the guest, insert the booking, and insert the outbox email. Any failure rolls back all of it.
- **Consistency.** The most important rules are also enforced by PostgreSQL itself, so a bug in the code cannot break them:
  - an exclusion constraint (`btree_gist`) means two active bookings of one room can never overlap;
  - `CHECK` constraints mean balances are never negative, hotel grades stay within 1–5, prices are never negative, and booking dates and nights agree.
  - Violations come back as domain errors, for example `409 Room is already booked`.
- **Isolation.** `SELECT … FOR UPDATE` serialises concurrent bookings of the same room, and the outbox relay uses `SKIP LOCKED`. Two tests cover races: one through the service and one that bypasses it, where the database constraint is what stops the double booking.
- **Durability.** PostgreSQL writes everything to its WAL first, and the outbox makes the confirmation email survive a broker outage.

What is not transactional, on purpose:
- Cache invalidation runs after commit, so a stale cache entry can live until its TTL of 5–10 minutes.
- Emails are delivered at least once.

## Getting started

### With Docker (recommended)

```bash
git clone https://github.com/Nephylym/booking.git
cd booking
cp .env.example .env        # then set SECRET_KEY and the SMTP credentials
docker compose up --build
```

Compose starts PostgreSQL and three Redis instances, then runs the migrations, and then starts the API, the outbox relay and the Celery worker.

| Redis | Holds | Eviction policy |
| --- | --- | --- |
| `redis_cache` (:6379) | Catalog cache | `allkeys-lru`: losing keys is fine |
| `redis_celery` (:6380) | Celery queue | `noeviction` |
| `redis_state` (:6381) | Sessions and login rate limits | `noeviction`, with AOF persistence |

Sessions must never live in an LRU cache. When memory filled up, Redis would delete them and log users out, and it would also reset the brute-force counters. At startup the API warns if the state Redis is set to evict keys.

To also run Prometheus at <http://localhost:9090>, already scraping the API:

```bash
docker compose --profile monitoring up --build
```

The API runs at <http://localhost:8000>, with interactive docs at <http://localhost:8000/docs>.

### Locally

You need Python 3.12+, PostgreSQL and Redis.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # set DATABASE_URL, the Redis URLs and SECRET_KEY

alembic upgrade head
uvicorn app.main:create_app --factory --reload

# in other terminals: the outbox relay and the email worker
python -m app.infrastructure.outbox_worker
celery -A app.infrastructure.notifications.celery_app worker --loglevel=info
```

## Configuration

All settings come from environment variables or from `.env`. See [`.env.example`](.env.example) for the full list.

| Variable | Description |
| --- | --- |
| `SECRET_KEY` | JWT signing key, at least 32 characters (`openssl rand -hex 32`) |
| `DATABASE_URL` | `postgresql+asyncpg://user:password@host:5432/db` |
| `REDIS_CACHE_URL` | Redis for the cache (may evict keys) |
| `REDIS_CELERY_URL` | Redis for the Celery broker |
| `REDIS_STATE_URL` | Separate Redis for sessions and login rate limits; must use `maxmemory-policy noeviction` |
| `ACCESS_TOKEN_MINUTES` / `REFRESH_TOKEN_DAYS` | Token lifetimes (15 minutes and 7 days by default) |
| `LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING` or `ERROR` |
| `SMTP_HOST`, `SMTP_PORT`, `EMAIL_SENDER`, `SMTP_PASSWORD` | SMTP settings for confirmation emails |

## API overview

| Method | Path | Auth | Description |
| --- | --- | :-: | --- |
| `POST` | `/auth/register` | | Create an account (new users start with 10,000 points) |
| `POST` | `/auth/login` | | Get access and refresh tokens (email goes in `username`) |
| `POST` | `/auth/refresh` | | Swap a refresh token for a new token pair |
| `POST` | `/auth/logout` | ✓ | End the current session |
| `POST` | `/auth/logout-all` | ✓ | End every session on all devices |
| `GET` | `/users/me` | ✓ | Current user profile and balance |
| `PATCH` | `/users/me` | ✓ | Update the profile |
| `PUT` | `/users/me/password` | ✓ | Change the password |
| `GET` | `/health`, `/health/ready` | | Liveness and readiness (database and Redis) |
| `GET` | `/metrics` | | Prometheus metrics |
| `GET` | `/hotels` | | List hotels (`country`, `city`, `grade`, `restaurant`, `gym` filters) |
| `GET` | `/hotels/my` | ✓ | Hotels owned by the current user |
| `GET` | `/hotels/{id}` | | Hotel details |
| `GET` | `/hotels/{id}/rooms` | | Rooms of a hotel |
| `POST` / `PATCH` / `DELETE` | `/hotels`, `/hotels/{id}` | ✓ | Manage your hotels |
| `GET` | `/rooms/available` | | Free rooms for `date_from`–`date_to`; filters: `adults`, `children`, `city`, `country`, `hotel_id`, `min_price`, `max_price` |
| `GET` | `/rooms/{id}` | | Room details |
| `POST` / `PATCH` / `DELETE` | `/rooms`, `/rooms/{id}` | ✓ | Manage rooms of your hotels |
| `POST` | `/bookings/quote` | | Price of a stay, without booking |
| `POST` | `/bookings` | ✓ | Book a room |
| `GET` | `/bookings/my` | ✓ | Your active bookings |
| `DELETE` | `/bookings/{id}` | ✓ | Cancel a booking before check-in and get the points back |

List endpoints (`GET /hotels`, `/hotels/my`, `/hotels/{id}/rooms`, `/rooms/available`, `/bookings/my`) are paginated with `?limit=&offset=`.

Example: free rooms in Kyiv for two adults and a child, up to 150 points a night:

```bash
curl "http://localhost:8000/rooms/available?date_from=2030-06-01&date_to=2030-06-05&city=Kyiv&adults=2&children=1&max_price=150"
```

```json
{
  "items": [
    {"id": 7, "hotel_id": 2, "room_number": "204", "adults": 2, "children": 1,
     "bed": "double", "price": 120, "total_days": 4, "total_price": 480}
  ],
  "total": 1, "limit": 20, "offset": 0
}
```

Errors use one format: `{"detail": "..."}`. For example, `404` means not found, `403` means not the owner, `409` means the room is already booked or the name is taken, `402` means not enough points, and `429` means too many failed logins (see the `Retry-After` header).

## Query efficiency (no N+1)

- **No lazy loading.** There are no ORM relationships. Repositories return plain domain objects, so nothing can quietly fire a query per row inside a loop.
- **Lists use a fixed number of queries.** Each list is one page query plus `COUNT`, whatever the data size. Availability search is one `JOIN` with `NOT EXISTS`, so rooms are never checked one by one.
- **Writes skip the read.** An update is a single `UPDATE` by primary key, with no `SELECT` first. The outbox relay writes a whole batch with one bulk `UPDATE`, so a batch of 50 messages costs 2 queries instead of 101.
- **Guarded by tests.** `tests/integration/test_query_counts.py` counts the real SQL statements for every list with 1 and 25 rows, plus the relay and updates. The build fails if the counts start to grow with the data.

## How the email outbox works

```
POST /bookings ── one transaction ──▶ bookings row + outbox_messages row
                                               │
                          outbox relay (polls, SKIP LOCKED)
                                               │
                                    Celery queue ──▶ worker ──▶ claim in email_deliveries ──▶ SMTP
```

If the broker is down, the booking still succeeds. The relay keeps the message and retries it on later runs; after 10 failed attempts it stops and logs an error.

### Each email is sent once

The outbox and Celery deliver tasks at least once, so the same task can arrive twice: the relay may crash after queueing, the broker may redeliver, or two workers may pick up copies. To stop duplicates, the worker records every email in the `email_deliveries` table under an idempotency key, such as `booking_confirmed:42`.

1. **Claim.** One atomic `INSERT … ON CONFLICT DO UPDATE … WHERE` either creates the row with status `sending` and a 2-minute lease, or takes over a row whose last attempt failed or whose lease has run out. Concurrent workers queue on the unique index, and only one of them gets the claim.
2. **Send** over SMTP, then mark the row `sent`. If sending fails, mark it `failed` and let Celery retry.
3. **Everyone else:**
   - a task whose key is already `sent` does nothing;
   - a task that finds a live claim retries after the lease. By then the email is either sent, so the task skips it, or the claim is free again because the first worker died.

Each email also carries a stable `Message-ID` (for example `<booking-42.confirmation@your-domain>`), so mail servers and clients can recognise a duplicate too.

**The one remaining gap.** A worker could crash after the SMTP server accepted the email but before the row was marked `sent`. When the lease runs out, the email is sent again. No system can rule this out with SMTP, because sending and recording cannot share one transaction. The lease makes this window short and rare, and the stable `Message-ID` lets mail clients drop the copy.

## Monitoring

Useful PromQL queries:

```promql
# requests per second by route
sum by (route) (rate(http_requests_total[5m]))

# p95 latency of booking creation
histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{route="/bookings",method="POST"}[5m])))

# bookings made, and failed logins blocked by the rate limiter
sum(increase(http_requests_total{route="/bookings",method="POST",status="201"}[1h]))
sum(increase(http_requests_total{route="/auth/login",status="429"}[1h]))
```

`/metrics` has no authentication. In production, expose it only on the internal network.

## Tests and code quality

**228 tests, 94% coverage.** CI fails the build if coverage drops below 90%.

```bash
pytest                # unit and API tests: no database or Redis needed
pytest --cov          # with a coverage report
ruff check . && ruff format --check .
mypy app tests

# integration tests against real services (CI runs these too)
TEST_DATABASE_URL=postgresql+asyncpg://booking:booking@localhost:5432/booking_test \
TEST_REDIS_URL=redis://localhost:6379/15 \
pytest -m integration
```

- `tests/unit` covers domain rules, every use case (with in-memory fakes from `tests/fakes.py`), and the JWT, Redis, rate limiter and email adapters (with mocks).
- `tests/api` covers the real FastAPI app over HTTP, wired to the same fakes.
- `tests/integration` runs on real PostgreSQL and Redis. It covers the SQL repositories, the availability query, Redis, the outbox, and race tests: five users booking the same room at once (exactly one wins), four outbox relays running in parallel, and five workers delivering the same email (it is sent once). It also runs the real Celery task twice for one booking and checks that SMTP is called once. These tests are skipped unless `TEST_DATABASE_URL` and `TEST_REDIS_URL` are set, and they empty the given database and Redis DB, so point them at a throwaway database.

GitHub Actions runs two jobs on every push and pull request: lint, types and unit tests; and integration tests with PostgreSQL and Redis service containers, which also check that the Alembic migrations match the models.

## Author

**Nikita** — [Nephylym](https://github.com/Nephylym)
