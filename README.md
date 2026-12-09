# Booking API

[![CI](https://github.com/Nephylym/booking/actions/workflows/ci.yml/badge.svg)](https://github.com/Nephylym/booking/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)

A REST API for a hotel booking service. Hotel owners add hotels and rooms, and guests search hotels, check prices and book rooms with an internal points balance. Bookings are protected against double booking, and guests get a confirmation email sent from a background worker.

The project follows **Clean Architecture**: business rules do not depend on FastAPI, the database, Redis or Celery. Because of that, the whole test suite runs on in-memory fakes, without a database or Docker.

## Features

- **Auth**: registration, JWT access and refresh tokens (OAuth2 password flow), refresh token rotation, logout, and Argon2 password hashing. Brute force is stopped by login rate limiting: 5 failed attempts per email or 20 per IP within 15 minutes, after which login answers `429`.
- **Hotels**: create, update and soft-delete hotels; filter them by country, city, grade, restaurant and gym. Only the owner can change a hotel.
- **Rooms**: manage the rooms of your own hotels.
- **Availability search**: find rooms that are free for every night of a stay and fit the guests. Filter by city, country, hotel and price range; results come cheapest first, with the total price for the stay.
- **Bookings**: price quotes, booking with row-level locking, a date overlap check, payment from the user's points, and cancellation with a refund. A booking can be cancelled only before check-in.
- **Pagination**: every list endpoint takes `limit` (1–100, default 20) and `offset`, and returns `{items, total, limit, offset}`.
- **Caching**: hotel lists, hotel details and room lists are cached in Redis and cleared on every change.
- **Background jobs**: a Celery worker sends confirmation emails over SMTP and retries on failure.
- **Migrations**: Alembic manages the database schema.
- **Observability**: one log line per request, with method, path, status, duration and an `X-Request-ID` that is echoed back. `/health` is the liveness probe; `/health/ready` checks PostgreSQL and Redis and answers `503` if either is down.

## Tech stack

| Area | Tools |
| --- | --- |
| API | FastAPI, Pydantic v2 |
| Database | PostgreSQL, SQLModel / SQLAlchemy 2 (async), asyncpg, Alembic |
| Cache and queue | Redis, Celery |
| Security | PyJWT, pwdlib (Argon2) |
| Quality | pytest, ruff, mypy (strict), GitHub Actions |
| Runtime | Docker, Docker Compose |

## Architecture

```
app/
├── domain/            # Entities and business rules (pure Python)
│   ├── entities.py    #   User, Hotel, Room, Booking, StayPeriod
│   └── exceptions.py  #   NotFoundError, RoomUnavailableError, ...
├── application/       # Use cases; depend only on the domain and on ports
│   ├── ports.py       #   Interfaces: repositories, UnitOfWork, Cache, TokenService, ...
│   ├── dto.py         #   Input/output data of use cases
│   └── services/      #   AuthService, HotelService, RoomService, BookingService, UserService
├── infrastructure/    # Implementations of the ports
│   ├── db/            #   SQLModel tables, repositories, SqlUnitOfWork
│   ├── cache/         #   RedisCache
│   ├── security/      #   JWT and Argon2
│   └── notifications/ #   Celery app, email task, notifier
├── presentation/api/  # FastAPI routers, request/response schemas, error mapping
└── main.py            # create_app(): wires ports to implementations
```

Dependencies point inward, from `presentation` and `infrastructure` to `application` and then `domain`. The application layer works with interfaces such as `UnitOfWork`, `Cache` and `BookingNotifier`. `create_app()` passes in either the real implementations (Postgres, Redis, Celery) or, in tests, in-memory fakes.

## Getting started

### With Docker (recommended)

```bash
git clone https://github.com/Nephylym/booking.git
cd booking
cp .env.example .env        # then set SECRET_KEY and the SMTP credentials
docker compose up --build
```

Compose starts PostgreSQL, two Redis instances (one for the cache, one for the Celery broker), runs the migrations, and then starts the API and the Celery worker.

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

# in a second terminal: the email worker
celery -A app.infrastructure.notifications.celery_app worker --loglevel=info
```

## Configuration

All settings come from environment variables or from `.env`. See [`.env.example`](.env.example) for the full list.

| Variable | Description |
| --- | --- |
| `SECRET_KEY` | JWT signing key, at least 32 characters (`openssl rand -hex 32`) |
| `DATABASE_URL` | `postgresql+asyncpg://user:password@host:5432/db` |
| `REDIS_CACHE_URL` / `REDIS_CELERY_URL` | Redis for the cache and login rate limits, and Redis for the Celery broker |
| `ACCESS_TOKEN_MINUTES` / `REFRESH_TOKEN_DAYS` | Token lifetimes (15 minutes and 7 days by default) |
| `LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING` or `ERROR` |
| `SMTP_HOST`, `SMTP_PORT`, `EMAIL_SENDER`, `SMTP_PASSWORD` | SMTP settings for confirmation emails |

## API overview

| Method | Path | Auth | Description |
| --- | --- | :-: | --- |
| `POST` | `/auth/register` | | Create an account (new users start with 10,000 points) |
| `POST` | `/auth/login` | | Get access and refresh tokens (email goes in `username`) |
| `POST` | `/auth/refresh` | | Swap a refresh token for a new token pair |
| `POST` | `/auth/logout` | ✓ | Revoke the refresh token |
| `GET` | `/users/me` | ✓ | Current user profile and balance |
| `PATCH` | `/users/me` | ✓ | Update the profile |
| `PUT` | `/users/me/password` | ✓ | Change the password |
| `GET` | `/health`, `/health/ready` | | Liveness and readiness (database and Redis) |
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

## Tests and code quality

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
- `tests/integration` covers the SQL repositories, the availability query, Redis, and a race where five users book the same room at once (exactly one wins), all on real PostgreSQL and Redis. These tests are skipped unless `TEST_DATABASE_URL` and `TEST_REDIS_URL` are set, and they empty the given database and Redis DB, so point them at a throwaway database.

GitHub Actions runs two jobs on every push and pull request: lint, types and unit tests; and integration tests with PostgreSQL and Redis service containers, which also check that the Alembic migrations match the models.

## Author

**Nikita** — [Nephylym](https://github.com/Nephylym)
