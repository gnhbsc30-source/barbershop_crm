"""Anonymous booking must not use or reveal account identity."""

from contextlib import closing
from datetime import datetime
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.api import guest_booking
from app.core import booking_clock
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.db.database import open_development_database
from app.services import appointments, availability
from test_customer_booking_api import confirmation
from test_tenant_context import browser, execute, http_data, two_businesses


ROOT = "/api/v1/public/businesses/first/barbers/1/guest"
QUERY = "/slots?date=2027-01-04&service_id=1"
HEADERS = {"Origin": DEVELOPMENT_ORIGIN, "X-CSRF-Protection": "1"}


@pytest.fixture
def guest_clock(monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 4, 9, tzinfo=tz)
    for module in (appointments, availability):
        monkeypatch.setattr(module, "datetime", Frozen)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    monkeypatch.setattr(guest_booking, "_budget", {})
    # Synthetic viewer civil-time tests use a fixed instant before the booked
    # day slots; OTP/session monotonic clocks are controlled independently.
    monkeypatch.setattr("app.services.guest_view.business_now", lambda: datetime(2027, 1, 4, 8))


def quote_payload(client, key="a"*64):
    reply = client.get(ROOT + QUERY)
    assert reply.status_code == 200, reply.text
    quote = reply.json()
    return {
        "attempt_key": key, "name": "Guest Contact", "phone": "050-1234567",
        "start_datetime": quote["slots"][0]["start_datetime"], "service_ids": [1],
        "confirmation": confirmation(quote),
    }


def get_customers(path):
    with closing(open_development_database(path)) as connection:
        return [tuple(row) for row in connection.execute(
            "SELECT business_id,id,customer_type,name,phone FROM customers ORDER BY id")]


def get_appointments(path):
    with closing(open_development_database(path)) as connection:
        return [tuple(row) for row in connection.execute(
            "SELECT business_id,staff_id,customer_id,start_datetime FROM appointments ORDER BY id")]


def test_anonymous_booking_keeps_contact_separate_and_replays(two_businesses, guest_clock):
    path, _ = two_businesses
    execute(path, "UPDATE customers SET phone='0501234567' WHERE id=1")
    before = get_customers(path)
    with browser() as client:
        execute(path, "UPDATE staff_services SET price=92,duration_minutes=40 WHERE staff_id=1 AND service_id=1")
        assert {"service_id": 1, "name": "Haircut"} in client.get(ROOT + "/services").json()["services"]
        payload = quote_payload(client)
        assert payload["confirmation"]["total_price"] == "92.00"
        assert payload["confirmation"]["total_duration_minutes"] == 40
        response = client.post(ROOT + "/booking", json=payload, headers=HEADERS)
        assert response.status_code == 201, response.text
        receipt = {"start_datetime": payload["start_datetime"]}
        assert response.json() == receipt
        assert response.headers["Cache-Control"] == "no-store"
        assert "Set-Cookie" not in response.headers
        assert client.get("/api/v1/customer/appointments").status_code == 401
        assert client.post(ROOT + "/booking", json=payload, headers=HEADERS).json() == receipt
        assert client.post(ROOT + "/booking", json={**payload, "name": "Changed"}, headers=HEADERS).status_code == 409
        assert client.post(ROOT + "/resolve", json={"attempt_key": payload["attempt_key"]}, headers=HEADERS).json() == receipt
    after = get_customers(path)
    assert after[:-1] == before
    created = after[-1]
    assert created == (1, created[1], "GUEST", "Guest Contact", "0501234567")
    assert get_appointments(path) == [(1, 1, created[1], payload["start_datetime"])]


def test_foreign_barber_never_creates_or_resolves_guest(two_businesses, guest_clock):
    path, _ = two_businesses
    before = get_customers(path)
    with browser() as client:
        payload = quote_payload(client)
        foreign = ROOT.replace("/first/", "/other/")
        assert client.get(foreign + "/services").status_code == 404
        assert client.get(foreign + QUERY).status_code == 404
        assert client.post(foreign + "/booking", json=payload, headers=HEADERS).status_code == 404
        assert client.post(foreign + "/resolve", json={"attempt_key": payload["attempt_key"]}, headers=HEADERS).status_code == 404
    assert get_customers(path) == before
    assert not get_appointments(path)


def test_price_change_and_conflict_rollback_guest(two_businesses, guest_clock):
    path, _ = two_businesses
    before = get_customers(path)
    with browser() as client:
        payload = quote_payload(client)
        execute(path, "UPDATE staff_services SET price=101 WHERE staff_id=1 AND service_id=1")
        rejected = client.post(ROOT + "/booking", json=payload, headers=HEADERS)
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "BOOKING_QUOTE_CHANGED"
        assert get_customers(path) == before
        fresh = quote_payload(client)
        assert client.post(ROOT + "/booking", json=fresh, headers=HEADERS).status_code == 201
        blocked = client.post(ROOT + "/booking", json={**fresh, "attempt_key": "b"*64}, headers=HEADERS)
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "APPOINTMENT_UNAVAILABLE"
    assert len(get_customers(path)) == len(before) + 1


def test_recovery_before_delayed_write_closes_the_attempt(two_businesses, guest_clock):
    path, _ = two_businesses
    before = get_customers(path)
    with browser() as client:
        payload = quote_payload(client)
        resolved = client.post(ROOT + "/resolve", json={"attempt_key": payload["attempt_key"]}, headers=HEADERS)
        assert resolved.json() == {"start_datetime": None}
        delayed = client.post(ROOT + "/booking", json=payload, headers=HEADERS)
        assert delayed.status_code == 409
        assert delayed.json()["error"]["code"] == "GUEST_ATTEMPT_NOT_REUSABLE"
        assert client.post(ROOT + "/booking", json={**payload, "attempt_key": "b"*64}, headers=HEADERS).status_code == 201
    assert len(get_customers(path)) == len(before) + 1
    assert len(get_appointments(path)) == 1


@pytest.mark.parametrize("extra,headers,status", [
    ({"business_id": 2}, HEADERS, 422),
    ({"customer_id": 1}, HEADERS, 422),
    ({"phone": "unverified string"}, HEADERS, 422),
    ({"name": "   "}, HEADERS, 422),
    ({}, {"Origin": DEVELOPMENT_ORIGIN}, 403),
    ({}, {"X-CSRF-Protection": "1"}, 403),
])
def test_guest_write_validation_has_no_side_effects(two_businesses, guest_clock, extra, headers, status):
    path, _ = two_businesses
    before = get_customers(path)
    with browser() as client:
        payload = quote_payload(client)
        rejection = client.post(ROOT + "/booking", json={**payload, **extra}, headers=headers)
        assert rejection.status_code == status
        if "phone" in extra or "name" in extra:
            field = next(iter(extra)).upper()
            assert rejection.json() == {"error": {"code": "INVALID_GUEST_" + field}}
            assert extra[field.lower()] not in rejection.text
    assert get_customers(path) == before
    assert not get_appointments(path)


def test_competing_guest_writes_use_the_same_booking_authority(two_businesses, guest_clock):
    path, _ = two_businesses
    before = get_customers(path)
    with browser() as client:
        payload = quote_payload(client)
        barrier = Barrier(2)

        def book(key):
            barrier.wait(timeout=5)
            return client.post(ROOT + "/booking", json={**payload, "attempt_key": key}, headers=HEADERS).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(book, ["a"*64, "b"*64])) == [201, 409]
    assert len(get_customers(path)) == len(before) + 1
    assert len(get_appointments(path)) == 1


def test_anonymous_reads_are_bounded(two_businesses, guest_clock, monkeypatch):
    monkeypatch.setitem(guest_booking._limits, "read", 1)
    with browser() as client:
        assert client.get(ROOT + "/services").status_code == 200
        limited = client.get(ROOT + QUERY)
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) > 0


def test_disabled_barber_rejects_new_booking_but_keeps_prior_confirmation(two_businesses, guest_clock):
    path, _ = two_businesses
    with browser() as client:
        payload = quote_payload(client)
        assert client.post(ROOT + "/booking", json=payload, headers=HEADERS).status_code == 201
        execute(path, "UPDATE staff SET is_active=0 WHERE id=1")
        assert client.get(ROOT + "/services").status_code == 404
        assert client.post(ROOT + "/booking", json={**payload, "attempt_key": "b"*64}, headers=HEADERS).status_code == 404
        receipt = client.post(ROOT + "/resolve", json={"attempt_key": payload["attempt_key"]}, headers=HEADERS)
        assert receipt.json() == {"start_datetime": payload["start_datetime"]}
    assert len(get_appointments(path)) == 1


def test_guest_booking_does_not_bypass_first_opening(two_businesses, guest_clock):
    from app.main import app

    path, _ = two_businesses
    before = get_customers(path)
    with browser() as client:
        payload = quote_payload(client)
        app.state.setup_business_id = 1
        assert client.get(ROOT + "/services").status_code == 409
        rejected = client.post(ROOT + "/booking", json=payload, headers=HEADERS)
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "CUSTOMER_BOOKING_NOT_OPEN"
    assert get_customers(path) == before
    assert not get_appointments(path)


def test_legacy_salon_accepts_booking_with_gate_only_for_another_salon(two_businesses, guest_clock):
    from app.db import owner_setup
    path, _ = two_businesses
    with closing(open_development_database(path)) as db, db:
        owner_setup.save(db, 2, 1, {}, None, first_opening=True)
        owner_setup.set_booking_open(db, 2, False)
    with browser() as client:
        response = client.post(ROOT + '/booking', headers=HEADERS, json=quote_payload(client))
        assert response.status_code == 201
    assert get_appointments(path)[0][0] == 1
