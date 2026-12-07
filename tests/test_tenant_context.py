from types import MappingProxyType

import pytest
from starlette.testclient import TestClient

from app.core.local_security import DEVELOPMENT_ORIGIN
from app.core.tenant_slugs import local_slug_mapping
from app.main import app
from app.services.authentication import IdentityReference, hash_access_secret
from test_auth_api import execute, http_data, login


@pytest.fixture
def two_businesses(http_data, monkeypatch):
    path, _, codes = http_data
    execute(path, "INSERT INTO businesses (id,business_name,phone) VALUES (2,'Other','1234567')")
    monkeypatch.setenv("BARBERSHOP_DEV_SLUGS", '{"first":1,"other":2}')
    return path, codes


def browser():
    return TestClient(app, base_url=DEVELOPMENT_ORIGIN, client=("127.0.0.1", 50000))


def test_public_projection_and_tenant_boundaries(two_businesses):
    path, codes = two_businesses
    with browser() as client:
        response = client.get("/api/v1/public/businesses/other")
        assert response.json() == {"slug": "other", "display_name": "Other"}
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/v1/public/businesses/Other").status_code == 404
        assert client.get("/api/v1/auth/tenant-context/first").status_code == 401
        for role, endpoint in [
            ("CUSTOMER", "/api/v1/customer/services"),
            ("OWNER", "/api/v1/owner/booking-options"),
        ]:
            assert login(client, codes[role]).status_code == 200
            assert client.get("/api/v1/auth/tenant-context/first").json() == {"slug": "first"}
            assert client.get("/api/v1/auth/tenant-context/other").status_code == 404
            assert client.get(endpoint).status_code == 200
            assert client.get(endpoint, headers={"X-Barbershop-Slug": "first"}).status_code == 200
            assert client.get(endpoint, headers={"X-Barbershop-Slug": "other"}).status_code == 404
            malformed = ["", "FIRST", "first,other", "first--other"]
            for value in malformed:
                assert client.get(endpoint, headers={"X-Barbershop-Slug": value}).status_code == 422
            assert client.get(endpoint, headers=[("X-Barbershop-Slug", "first")] * 2).status_code == 422
        execute(path, "UPDATE businesses SET is_active = 0 WHERE id = 2")
        assert client.get("/api/v1/public/businesses/other").status_code == 404


def test_second_business_customer_and_mismatched_write(two_businesses, monkeypatch):
    from app.services.customer_booking import CustomerBooking

    path, _ = two_businesses
    selector, secret = "b" * 16, "s" * 43
    with browser() as client:
        execute(path, "INSERT INTO customers (id,business_id,name,customer_type) VALUES (20,2,'Other','REGISTERED')")
        execute(path, "INSERT INTO customer_accounts (id,business_id,customer_id,username,password_hash) VALUES (2,2,20,?,?)",
                (selector, hash_access_secret(secret)))
        app.state.auth_identities = MappingProxyType({
            **app.state.auth_identities, selector: IdentityReference("customer_account", 2, 2),
        })
        session = login(client, selector + "." + secret).json()
        assert client.get("/api/v1/auth/tenant-context/other").status_code == 200
        assert client.get("/api/v1/auth/tenant-context/first").status_code == 404
        assert client.get("/api/v1/customer/staff?service_id=1", headers={"X-Barbershop-Slug": "other"}).status_code == 404
        monkeypatch.setattr(CustomerBooking, "book", lambda *args: pytest.fail("tenant mismatch reached booking"))
        response = client.post("/api/v1/customer/appointments", json={
            "service_ids": [1], "start_datetime": "2027-01-04T10:00:00",
            "staff_selection": {"type": "SPECIFIC", "staff_id": 1},
            "confirmation": {"items": [{"service_id": 1, "duration_minutes": 30, "price": "10.00"}],
                             "total_duration_minutes": 30, "total_price": "10.00", "currency": "ILS"},
        }, headers={"Origin": DEVELOPMENT_ORIGIN, "X-CSRF-Token": session["csrf_token"], "X-Barbershop-Slug": "first"})
        assert response.status_code == 404


@pytest.mark.parametrize("mapping", ['{"x":1,"x":2}', '{"x":1,"y":1}', '{"X":1}', '{"x":999}'])
def test_invalid_slug_mapping(http_data, monkeypatch, mapping):
    from contextlib import closing
    from app.db.database import open_development_database

    monkeypatch.setenv("BARBERSHOP_DEV_SLUGS", mapping)
    with closing(open_development_database(http_data[0])) as connection:
        with pytest.raises(ValueError, match="INVALID_DEVELOPMENT_SLUG_CONFIGURATION"):
            local_slug_mapping(connection)


def test_second_business_owner_cannot_enter_first_business(two_businesses, monkeypatch):
    from app.services.owner_appointments import OwnerAppointments

    path, _ = two_businesses
    selector, secret = "o" * 16, "r" * 43
    with browser() as client:
        execute(path, "INSERT INTO users (id,business_id,username,password_hash,role) VALUES (2,2,?,?,'OWNER')",
                (selector, hash_access_secret(secret)))
        app.state.auth_identities = MappingProxyType({
            **app.state.auth_identities, selector: IdentityReference("user", 2, 2),
        })
        response = login(client, selector + "." + secret)
        assert response.status_code == 200
        assert client.get("/api/v1/auth/tenant-context/other").status_code == 200
        assert client.get("/api/v1/auth/tenant-context/first").status_code == 404
        assert client.get("/api/v1/owner/booking-options", headers={"X-Barbershop-Slug": "other"}).status_code == 200
        assert client.get("/api/v1/customer/services", headers={"X-Barbershop-Slug": "other"}).status_code == 403
        monkeypatch.setattr(OwnerAppointments, "booking_options",
                            lambda *args: pytest.fail("tenant mismatch reached owner service"))
        assert client.get("/api/v1/owner/booking-options", headers={"X-Barbershop-Slug": "first"}).status_code == 404


def test_personal_barber_identity_is_public_narrow_and_business_scoped(two_businesses):
    path, _ = two_businesses
    execute(path, "UPDATE staff SET phone='0501234567', email='internal@example.test' WHERE id=1")
    execute(path, "INSERT INTO staff (id,business_id,name) VALUES (20,2,'Other barber')")
    with browser() as client:
        first = "/api/v1/public/businesses/first/barbers/"
        public = client.get(first + "1")
        assert public.status_code == 200
        assert public.json() == {"staff_id": 1, "staff_name": "Synthetic Barber A"}
        assert public.headers["cache-control"] == "no-store"
        for suffix in ("20", "01", "9223372036854775808", "missing"):
            assert client.get(first + suffix).json() == {"error": {"code": "RESOURCE_NOT_FOUND"}}
        assert client.get("/api/v1/public/businesses/other/barbers/1").status_code == 404
        assert client.get(first + "1?staff_id=2").status_code == 422
        execute(path, "UPDATE staff SET name='Renamed staff' WHERE id=1")
        assert client.get(first + "1").json()["staff_name"] == "Renamed staff"
        execute(path, "UPDATE staff_services SET is_active=0 WHERE staff_id=1")
        assert client.get(first + "1").status_code == 404
        execute(path, "UPDATE staff_services SET is_active=1 WHERE staff_id=1")
        execute(path, "UPDATE staff SET is_active=0 WHERE id=1")
        assert client.get(first + "1").status_code == 404


def test_personal_catalog_filters_services_without_changing_booking_auth(two_businesses):
    path, codes = two_businesses
    with browser() as client:
        execute(path, "UPDATE staff_services SET is_active=0 WHERE staff_id=1 AND service_id=2")
        route = "/api/v1/customer/services"
        cookies_required = client.get(route + "?staff_id=1")
        assert cookies_required.status_code == 401
        assert login(client, codes["CUSTOMER"]).status_code == 200
        hdr = {"X-Barbershop-Slug": "first"}
        response = client.get(route + "?staff_id=1", headers=hdr)
        assert response.status_code == 200, response.text
        assert [service["service_id"] for service in response.json()["services"]] == [1]
        assert len(client.get(route, headers=hdr).json()["services"]) == 2
        assert len(client.get(route + "?staff_id=2", headers=hdr).json()["services"]) == 2
        assert client.get(route + "?staff_id=01", headers=hdr).status_code == 422
        assert client.get(route + "?staff_id=1&staff_id=2", headers=hdr).status_code == 422
        assert client.get(route + "?staff_id=1", headers={"X-Barbershop-Slug": "other"}).status_code == 404
        assert client.get(route + "?staff_id=99", headers=hdr).status_code == 404
        execute(path, "UPDATE services SET is_active=0 WHERE id=1")
        assert client.get(route + "?staff_id=1", headers=hdr).status_code == 404


def test_owner_lists_only_shareable_links_without_changing_regular_staff_choices(two_businesses):
    path, codes = two_businesses
    with browser() as client:
        links = "/api/v1/owner/booking-links"
        public = "/api/v1/public/businesses/first/barbers/"
        assert client.get(links).status_code == 401
        assert login(client, codes["CUSTOMER"]).status_code == 200
        assert client.get(links).status_code == 403
        assert login(client, codes["OWNER"]).status_code == 200
        assert client.get(links, headers={"X-Barbershop-Slug": "other"}).status_code == 404

        execute(path, "UPDATE staff_services SET is_active=0 WHERE staff_id=1")
        result = client.get(links, headers={"X-Barbershop-Slug": "first"})
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        assert result.json() == {"staff": [client.get(public + "2").json()]}
        assert result.json()["staff"] == [{"staff_id": 2, "staff_name": "Synthetic Barber B"}]
        assert client.get(public + "1").status_code == 404
        assert {row["staff_id"] for row in client.get("/api/v1/owner/booking-options").json()["staff"]} == {1, 2}

        execute(path, "UPDATE staff SET is_active=0 WHERE id=2")
        assert client.get(links).json() == {"staff": []}
        assert client.get(public + "2").status_code == 404
        execute(path, "UPDATE staff_services SET is_active=1 WHERE staff_id=1")
        assert client.get(links).json() == {"staff": [client.get(public + "1").json()]}
