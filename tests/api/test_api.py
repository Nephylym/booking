"""HTTP tests: the real FastAPI app with in-memory fakes instead of Postgres/Redis."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from tests.fakes import FakeNotifier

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


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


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

        assert client.get("/hotels", params={"city": "Kyiv"}).json()[0]["id"] == hotel_id
        assert client.get("/hotels", params={"city": "Lviv"}).json() == []
        assert client.get(f"/hotels/{hotel_id}").json()["name"] == "Grand"
        assert [r["id"] for r in client.get(f"/hotels/{hotel_id}/rooms").json()] == [room_id]
        assert len(client.get("/hotels/my", headers=headers).json()) == 1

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
        self, client: TestClient, auth_headers: Headers, notifier: FakeNotifier
    ) -> None:
        _, room_id = create_hotel_and_room(client, auth_headers("owner@x.com"))
        guest = auth_headers("guest@x.com")
        stay = {"room_id": room_id, "date_from": "2030-01-10", "date_to": "2030-01-13"}

        quote = client.post("/bookings/quote", json=stay)
        assert quote.json()["total_price"] == 300

        created = client.post("/bookings", json=stay, headers=guest)
        assert created.status_code == 201
        booking_id = created.json()["id"]
        assert notifier.sent[0].email == "guest@x.com"
        assert client.get("/users/me", headers=guest).json()["points"] == 9_700

        conflict = client.post("/bookings", json=stay, headers=guest)
        assert conflict.status_code == 409

        mine = client.get("/bookings/my", headers=guest).json()
        assert [b["id"] for b in mine] == [booking_id]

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
