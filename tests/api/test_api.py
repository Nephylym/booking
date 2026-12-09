"""HTTP tests: the real FastAPI app with in-memory fakes instead of Postgres/Redis."""

import logging
from collections.abc import Callable
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.presentation.api.container import Container
from tests.fakes import FakeDatabase, FixedClock

Headers = Callable[[str], dict[str, str]]

HOTEL = {
    "name": "Grand",
    "country": "Ukraine",
    "city": "Kyiv",
    "address": "Khreshchatyk 1",
    "grade": 5,
    "restaurant": True,
}


def create_hotel_and_room(client: TestClient, headers: dict[str, str]) -> tuple[int, int]:
    hotel = client.post("/hotels", json=HOTEL, headers=headers)
    assert hotel.status_code == 201, hotel.text
    room = client.post(
        "/rooms",
        json={
            "hotel_id": hotel.json()["id"],
            "room_number": "101",
            "adults": 2,
            "bed": "double",
            "price": 100,
        },
        headers=headers,
    )
    assert room.status_code == 201, room.text
    return hotel.json()["id"], room.json()["id"]


class TestHealthAndLogging:
    def test_liveness(self, client: TestClient) -> None:
        assert client.get("/health").json() == {"status": "ok", "checks": {}}

    def test_readiness_ok(self, client: TestClient, container: Container) -> None:
        async def ok() -> None:
            return None

        container.readiness_checks = {"database": ok, "redis": ok}
        response = client.get("/health/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}

    def test_readiness_reports_failing_dependency(
        self, client: TestClient, container: Container
    ) -> None:
        async def ok() -> None:
            return None

        async def down() -> None:
            raise ConnectionError("redis is down")

        container.readiness_checks = {"database": ok, "redis": down}
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["checks"] == {"database": "ok", "redis": "error"}

    def test_request_id_is_generated_or_echoed(self, client: TestClient) -> None:
        generated = client.get("/health").headers["X-Request-ID"]
        echoed = client.get("/health", headers={"X-Request-ID": "abc-123"})
        assert len(generated) == 32
        assert echoed.headers["X-Request-ID"] == "abc-123"

    def test_requests_are_logged(
        self, client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.INFO, logger="app.requests"):
            client.get("/hotels")
        assert "method=GET path=/hotels status=200" in caplog.text


class TestAuth:
    def test_register_hides_password(self, client: TestClient) -> None:
        response = client.post(
            "/auth/register",
            json={"name": "A", "surname": "B", "email": "a@x.com", "password": "password1"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["email"] == "a@x.com"
        assert "password" not in body and "hashed_password" not in body

    def test_register_duplicate(self, client: TestClient, auth_headers: Headers) -> None:
        auth_headers("a@x.com")
        response = client.post(
            "/auth/register",
            json={"name": "A", "surname": "B", "email": "a@x.com", "password": "password1"},
        )
        assert response.status_code == 409

    def test_register_validates_input(self, client: TestClient) -> None:
        response = client.post(
            "/auth/register",
            json={"name": "A", "surname": "B", "email": "not-an-email", "password": "1"},
        )
        assert response.status_code == 422

    def test_login_wrong_password(self, client: TestClient, auth_headers: Headers) -> None:
        auth_headers("a@x.com")
        response = client.post("/auth/login", data={"username": "a@x.com", "password": "nope"})
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"

    def test_refresh_and_logout(self, client: TestClient, auth_headers: Headers) -> None:
        auth_headers("a@x.com")
        tokens = client.post(
            "/auth/login", data={"username": "a@x.com", "password": "password1"}
        ).json()

        refreshed = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        assert refreshed.status_code == 200
        headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}

        assert client.post("/auth/logout", headers=headers).status_code == 204
        again = client.post(
            "/auth/refresh", json={"refresh_token": refreshed.json()["refresh_token"]}
        )
        assert again.status_code == 401

    @pytest.mark.parametrize("header", [None, "Bearer garbage"])
    def test_protected_route_requires_valid_token(
        self, client: TestClient, header: str | None
    ) -> None:
        headers = {"Authorization": header} if header else {}
        assert client.get("/users/me", headers=headers).status_code == 401


class TestUsers:
    def test_me_update_and_password(self, client: TestClient, auth_headers: Headers) -> None:
        headers = auth_headers("a@x.com")

        me = client.get("/users/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["points"] == 10_000

        updated = client.patch("/users/me", json={"name": "Mykyta"}, headers=headers)
        assert updated.json()["name"] == "Mykyta"

        response = client.put(
            "/users/me/password",
            json={"current_password": "password1", "new_password": "newpassword"},
            headers=headers,
        )
        assert response.status_code == 204
        login = client.post("/auth/login", data={"username": "a@x.com", "password": "newpassword"})
        assert login.status_code == 200


class TestHotelsAndRooms:
    def test_hotel_crud(self, client: TestClient, auth_headers: Headers) -> None:
        headers = auth_headers("owner@x.com")
        hotel_id, room_id = create_hotel_and_room(client, headers)

        kyiv = client.get("/hotels", params={"city": "Kyiv"}).json()
        assert kyiv["items"][0]["id"] == hotel_id
        assert kyiv["total"] == 1
        assert client.get("/hotels", params={"city": "Lviv"}).json()["items"] == []
        assert client.get(f"/hotels/{hotel_id}").json()["name"] == "Grand"
        rooms = client.get(f"/hotels/{hotel_id}/rooms").json()
        assert [r["id"] for r in rooms["items"]] == [room_id]
        assert client.get("/hotels/my", headers=headers).json()["total"] == 1

        patched = client.patch(f"/hotels/{hotel_id}", json={"gym": True}, headers=headers)
        assert patched.status_code == 200
        assert patched.json()["gym"] is True

        assert client.delete(f"/hotels/{hotel_id}", headers=headers).status_code == 204
        assert client.get(f"/hotels/{hotel_id}").status_code == 404
        assert client.get(f"/rooms/{room_id}").status_code == 404

    def test_hotel_filters_validation(self, client: TestClient) -> None:
        assert client.get("/hotels", params={"grade": 9}).status_code == 422

    def test_creating_hotel_requires_auth(self, client: TestClient) -> None:
        assert client.post("/hotels", json=HOTEL).status_code == 401

    def test_other_user_cannot_modify(self, client: TestClient, auth_headers: Headers) -> None:
        hotel_id, room_id = create_hotel_and_room(client, auth_headers("owner@x.com"))
        stranger = auth_headers("stranger@x.com")

        assert (
            client.patch(f"/hotels/{hotel_id}", json={"gym": True}, headers=stranger).status_code
            == 403
        )
        assert client.delete(f"/hotels/{hotel_id}", headers=stranger).status_code == 403
        assert (
            client.patch(f"/rooms/{room_id}", json={"price": 1}, headers=stranger).status_code
            == 403
        )
        assert client.delete(f"/rooms/{room_id}", headers=stranger).status_code == 403

    def test_room_update_and_delete(self, client: TestClient, auth_headers: Headers) -> None:
        headers = auth_headers("owner@x.com")
        _, room_id = create_hotel_and_room(client, headers)

        patched = client.patch(f"/rooms/{room_id}", json={"price": 250}, headers=headers)
        assert patched.json()["price"] == 250
        assert client.delete(f"/rooms/{room_id}", headers=headers).status_code == 204
        assert client.get(f"/rooms/{room_id}").status_code == 404


class TestBookings:
    def test_full_booking_flow(
        self, client: TestClient, auth_headers: Headers, db: FakeDatabase
    ) -> None:
        _, room_id = create_hotel_and_room(client, auth_headers("owner@x.com"))
        guest = auth_headers("guest@x.com")
        stay = {"room_id": room_id, "date_from": "2030-01-10", "date_to": "2030-01-13"}

        quote = client.post("/bookings/quote", json=stay)
        assert quote.json()["total_price"] == 300

        created = client.post("/bookings", json=stay, headers=guest)
        assert created.status_code == 201
        booking_id = created.json()["id"]
        [email] = db.outbox.rows.values()
        assert email.payload["email"] == "guest@x.com"
        assert client.get("/users/me", headers=guest).json()["points"] == 9_700

        conflict = client.post("/bookings", json=stay, headers=guest)
        assert conflict.status_code == 409

        mine = client.get("/bookings/my", headers=guest).json()
        assert [b["id"] for b in mine["items"]] == [booking_id]

        cancelled = client.delete(f"/bookings/{booking_id}", headers=guest)
        assert cancelled.json() == {"booking_id": booking_id, "refunded_points": 300}
        assert client.get("/users/me", headers=guest).json()["points"] == 10_000

    def test_invalid_dates(self, client: TestClient, auth_headers: Headers) -> None:
        _, room_id = create_hotel_and_room(client, auth_headers("owner@x.com"))
        reversed_dates = {"room_id": room_id, "date_from": "2030-01-13", "date_to": "2030-01-10"}
        past = {"room_id": room_id, "date_from": "2029-01-01", "date_to": "2029-01-03"}

        assert client.post("/bookings/quote", json=reversed_dates).status_code == 422
        assert client.post("/bookings/quote", json=past).status_code == 422

    def test_not_enough_points(self, client: TestClient, auth_headers: Headers) -> None:
        headers = auth_headers("owner@x.com")
        _, room_id = create_hotel_and_room(client, headers)
        client.patch(f"/rooms/{room_id}", json={"price": 100_000}, headers=headers)
        stay = {"room_id": room_id, "date_from": "2030-01-10", "date_to": "2030-01-11"}

        assert client.post("/bookings", json=stay, headers=headers).status_code == 402

    def test_missing_room(self, client: TestClient, auth_headers: Headers) -> None:
        stay = {"room_id": 999, "date_from": "2030-01-10", "date_to": "2030-01-11"}
        response = client.post("/bookings", json=stay, headers=auth_headers("a@x.com"))
        assert response.status_code == 404


class TestPagination:
    def test_hotels_are_paginated(self, client: TestClient, auth_headers: Headers) -> None:
        headers = auth_headers("owner@x.com")
        for i in range(3):
            client.post("/hotels", json={**HOTEL, "name": f"Hotel {i}"}, headers=headers)

        page = client.get("/hotels", params={"limit": 2, "offset": 2}).json()

        assert page["total"] == 3
        assert page["limit"] == 2
        assert page["offset"] == 2
        assert [h["name"] for h in page["items"]] == ["Hotel 2"]

    @pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
    def test_invalid_pagination(self, client: TestClient, params: dict[str, int]) -> None:
        assert client.get("/hotels", params=params).status_code == 422


class TestAvailability:
    def test_search_available_rooms(self, client: TestClient, auth_headers: Headers) -> None:
        _, room_id = create_hotel_and_room(client, auth_headers("owner@x.com"))
        guest = auth_headers("guest@x.com")
        query = {"date_from": "2030-01-10", "date_to": "2030-01-13", "city": "Kyiv"}

        free = client.get("/rooms/available", params=query).json()
        assert free["total"] == 1
        assert free["items"][0]["id"] == room_id
        assert free["items"][0]["total_price"] == 300

        client.post(
            "/bookings",
            json={"room_id": room_id, "date_from": "2030-01-11", "date_to": "2030-01-12"},
            headers=guest,
        )
        assert client.get("/rooms/available", params=query).json()["total"] == 0

    @pytest.mark.parametrize(
        "params",
        [
            {"date_from": "2030-01-13", "date_to": "2030-01-10"},
            {"date_from": "2029-01-01", "date_to": "2029-01-03"},
            {"date_from": "2030-01-10", "date_to": "2030-01-13", "adults": 0},
            {"date_from": "2030-01-10", "date_to": "2030-01-13", "min_price": 9, "max_price": 1},
            {"date_from": "2030-01-10"},
        ],
    )
    def test_invalid_search(self, client: TestClient, params: dict[str, object]) -> None:
        assert client.get("/rooms/available", params=params).status_code == 422


class TestLoginRateLimit:
    def test_too_many_failed_logins(self, client: TestClient, auth_headers: Headers) -> None:
        auth_headers("a@x.com")
        for _ in range(5):
            response = client.post("/auth/login", data={"username": "a@x.com", "password": "bad"})
            assert response.status_code == 401

        blocked = client.post("/auth/login", data={"username": "a@x.com", "password": "password1"})

        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == "900"


def test_cannot_cancel_started_booking(
    client: TestClient, auth_headers: Headers, clock: FixedClock
) -> None:
    _, room_id = create_hotel_and_room(client, auth_headers("owner@x.com"))
    guest = auth_headers("guest@x.com")
    stay = {"room_id": room_id, "date_from": "2030-01-10", "date_to": "2030-01-13"}
    booking_id = client.post("/bookings", json=stay, headers=guest).json()["id"]

    clock.current = date(2030, 1, 11)
    response = client.delete(f"/bookings/{booking_id}", headers=guest)

    assert response.status_code == 422
    assert client.get("/users/me", headers=guest).json()["points"] == 9_700


class TestMetrics:
    def test_requests_are_counted_by_route_template(
        self, client: TestClient, auth_headers: Headers
    ) -> None:
        headers = auth_headers("owner@x.com")
        hotel_id, _ = create_hotel_and_room(client, headers)
        client.get(f"/hotels/{hotel_id}")
        client.get(f"/hotels/{hotel_id}")
        client.get("/hotels/999")

        body = client.get("/metrics").text

        assert (
            'http_requests_total{method="GET",route="/hotels/{hotel_id}",status="200"} 2.0' in body
        )
        assert (
            'http_requests_total{method="GET",route="/hotels/{hotel_id}",status="404"} 1.0' in body
        )
        assert 'http_requests_total{method="POST",route="/hotels",status="201"} 1.0' in body
        assert "http_request_duration_seconds_bucket" in body
        assert "/hotels/999" not in body  # raw ids never become labels

    def test_unknown_paths_share_one_label(self, client: TestClient) -> None:
        client.get("/nope/1")
        client.get("/nope/2")
        body = client.get("/metrics").text
        assert 'route="unmatched",status="404"} 2.0' in body

    def test_metrics_endpoint_is_not_in_openapi(self, client: TestClient) -> None:
        assert "/metrics" not in client.get("/openapi.json").json()["paths"]


class TestSessions:
    def login(self, client: TestClient, email: str = "a@x.com") -> dict[str, str]:
        response = client.post("/auth/login", data={"username": email, "password": "password1"})
        assert response.status_code == 200
        return dict(response.json())

    def test_reused_refresh_token_kills_the_session(
        self, client: TestClient, auth_headers: Headers
    ) -> None:
        auth_headers("a@x.com")
        first = self.login(client)
        second = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]}).json()

        replay = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})

        assert replay.status_code == 401
        assert "reuse" in replay.json()["detail"]
        me = client.get("/users/me", headers={"Authorization": f"Bearer {second['access_token']}"})
        assert me.status_code == 401

    def test_logout_all_ends_every_session(self, client: TestClient, auth_headers: Headers) -> None:
        auth_headers("a@x.com")
        phone, laptop = self.login(client), self.login(client)
        bearer = {"Authorization": f"Bearer {phone['access_token']}"}

        assert client.post("/auth/logout-all", headers=bearer).status_code == 204

        for session in (phone, laptop):
            headers = {"Authorization": f"Bearer {session['access_token']}"}
            assert client.get("/users/me", headers=headers).status_code == 401
