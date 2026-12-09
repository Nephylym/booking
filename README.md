# Booking API

[![CI](https://github.com/Nephylym/booking/actions/workflows/ci.yml/badge.svg)](https://github.com/Nephylym/booking/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)

A REST API for a hotel booking service. Hotel owners add hotels and rooms, and guests search hotels, check prices and book rooms with an internal points balance. Bookings are protected against double booking, and guests get a confirmation email sent from a background worker.

The project follows **Clean Architecture**: business rules do not depend on FastAPI, the database, Redis or Celery. Because of that, the whole test suite runs on in-memory fakes, without a database or Docker.

## Features

- **Auth**: registration, JWT access and refresh tokens (OAuth2 password flow), refresh token rotation, logout, and Argon2 password hashing.
- **Hotels**: create, update and soft-delete hotels; filter them by country, city, grade, restaurant and gym. Only the owner can change a hotel.
- **Rooms**: manage the rooms of your own hotels.
- **Bookings**: price quotes, booking with row-level locking, a date overlap check, payment from the user's points, and cancellation with a refund.
- **Caching**: hotel lists, hotel details and room lists are cached in Redis and cleared on every change.
- **Background jobs**: a Celery worker sends confirmation emails over SMTP and retries on failure.
- **Migrations**: Alembic manages the database schema.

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
| `REDIS_CACHE_URL` / `REDIS_CELERY_URL` | Redis for the cache and for the Celery broker |
| `ACCESS_TOKEN_MINUTES` / `REFRESH_TOKEN_DAYS` | Token lifetimes (15 minutes and 7 days by default) |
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
| `GET` | `/hotels` | | List hotels (`country`, `city`, `grade`, `restaurant`, `gym` filters) |
| `GET` | `/hotels/my` | ✓ | Hotels owned by the current user |
| `GET` | `/hotels/{id}` | | Hotel details |
| `GET` | `/hotels/{id}/rooms` | | Rooms of a hotel |
| `POST` / `PATCH` / `DELETE` | `/hotels`, `/hotels/{id}` | ✓ | Manage your hotels |
| `GET` | `/rooms/{id}` | | Room details |
| `POST` / `PATCH` / `DELETE` | `/rooms`, `/rooms/{id}` | ✓ | Manage rooms of your hotels |
| `POST` | `/bookings/quote` | | Price of a stay, without booking |
| `POST` | `/bookings` | ✓ | Book a room |
| `GET` | `/bookings/my` | ✓ | Your active bookings |
| `DELETE` | `/bookings/{id}` | ✓ | Cancel a booking and get the points back |

Errors use one format: `{"detail": "..."}`. For example, `404` means not found, `403` means not the owner, `409` means the room is already booked or the name is taken, and `402` means not enough points.

## Tests and code quality

```bash
pytest                # 100+ tests, no database or Redis needed
pytest --cov          # with a coverage report
ruff check . && ruff format --check .
mypy app tests
```

- `tests/unit` covers domain rules, every use case (with in-memory fakes from `tests/fakes.py`), and the JWT, Redis and email adapters (with mocks).
- `tests/api` covers the real FastAPI app over HTTP, wired to the same fakes.

GitHub Actions runs lint, type checks and tests on every push and pull request.

## Author

**Nikita** — [Nephylym](https://github.com/Nephylym)
