"""Cancellation policy and tenant-scoped persistence over the real HTTP boundary."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from app.core.local_security import DEVELOPMENT_ORIGIN
from app.db import database, repositories
from app.services import customer_cancellation
from test_auth_api import client, execute, http_data, login
from test_customer_booking_api import booking_customer, confirmation, counts, preview, ROOT, search_body

PANEL = "/api/v1/owner/customer-cancellations"
SLOT = "2027-01-04T13:00:00.123456"
SLOT_END = "2027-01-04T13:45:00.123456"
CANCEL = ROOT + "/appointments/{}/cancellation"


@pytest.fixture
def customer(booking_customer, monkeypatch):
    headers, clock = booking_customer
    monkeypatch.setattr(customer_cancellation, "cancellation_now", lambda: clock[0])
    return headers, clock


def insert(path, *, start=SLOT, end=SLOT_END, customer_id=1, business_id=1, staff_id=1, service_id=1):
    with closing(database.open_development_database(path)) as connection, database.transaction(connection):
        return repositories.create_appointment(connection, business_id, customer_id, staff_id, start, end,
            items=[{"service_id": service_id, "service_name": "Haircut", "price": 80.0, "duration_minutes": 45}])


def inspect_history(client, identifier):
    response = client.get(ROOT + "/appointments")
    assert response.status_code == 200, response.text
    return next(row for row in response.json()["appointments"] if row["appointment_id"] == identifier)


def headers_for(client, http_data, role):
    response = login(client, http_data[2][role])
    assert response.status_code == 200, response.text
    return {"Origin": DEVELOPMENT_ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def confirm(client, identifier, headers, version):
    return client.post(CANCEL.format(identifier), headers={**headers, "If-Match": version}, json={"confirm": True})


@pytest.mark.parametrize(("microsecond", "status"), [(123455, 204), (123456, 204), (123457, 409)])
def test_four_hour_boundary_is_inclusive_and_checked_at_write(client, customer, http_data, microsecond, status):
    headers, clock = customer
    path = http_data[0]
    identifier = insert(path)
    seen = inspect_history(client, identifier)
    assert seen["cancellation"]["state"] == "available"
    clock[0] = clock[0].replace(microsecond=microsecond)
    response = confirm(client, identifier, headers, seen["cancellation"]["version"])
    assert response.status_code == status, response.text
    after = inspect_history(client, identifier)
    assert counts(path) == (1, 1)
    assert after["items"] == seen["items"] and after["start_datetime"] == seen["start_datetime"]
    if status == 204:
        assert after["status"] == "CANCELLED" and after["cancellation"]["state"] == "unavailable"
        assert confirm(client, identifier, headers, seen["cancellation"]["version"]).status_code == 412
    else:
        assert after["status"] == "BOOKED"
        assert after["cancellation"] == {"state": "contact", "version": None}
    headers_for(client, http_data, "OWNER")
    notices = client.get(PANEL).json()["notices"]
    assert [item["appointment_id"] for item in notices] == ([identifier] if status == 204 else [])


def test_cutoff_is_owner_configured_and_tenant_scoped(client, customer, http_data):
    headers, _ = customer
    path = http_data[0]
    identifier = insert(path)
    before = inspect_history(client, identifier)
    assert client.patch(PANEL, headers=headers, json={"cutoff_hours": 5}).status_code == 403
    assert client.get(PANEL).status_code == 403
    execute(path, "INSERT INTO businesses (id,business_name) VALUES (2,'Other')")
    execute(path, "INSERT INTO business_settings(business_id,cancellation_cutoff_hours) VALUES (2, 9)")
    owner = headers_for(client, http_data, "OWNER")
    assert client.get(PANEL).json() == {"cutoff_hours": 4, "enabled": True, "notices": [], "reschedule_notices": []}
    for bad in (-1, 2161, True, "5", 4.5):
        assert client.patch(PANEL, headers=owner, json={"cutoff_hours": bad}).status_code == 422
    assert client.patch(PANEL, headers={"Origin": DEVELOPMENT_ORIGIN}, json={"cutoff_hours": 5}).status_code == 403
    assert client.patch(PANEL, headers=owner, json={"cutoff_hours": 5}).status_code == 204
    with closing(database.open_development_database(path)) as connection:
        assert repositories.get_business_settings(connection, 2)["cancellation_cutoff_hours"] == 9
    headers = headers_for(client, http_data, "CUSTOMER")
    response = confirm(client, identifier, headers, before["cancellation"]["version"])
    assert response.status_code == 409 and response.json()["error"]["code"] == "CUSTOMER_CANCELLATION_CLOSED"
    assert inspect_history(client, identifier)["cancellation"]["state"] == "contact"


def test_release_slot_and_notify_once_on_competing_cancellations(client, customer, http_data):
    headers, _ = customer
    path = http_data[0]
    slot = search_body(start_datetime="2027-01-04T13:00:00")
    quoted = preview(client, headers, slot)["requested_availability"]["quote"]
    booked = client.post(ROOT + "/appointments", headers=headers, json={**slot, "confirmation": confirmation(quoted)})
    assert booked.status_code == 201, booked.text
    identifier = booked.json()["appointment_id"]
    assert not preview(client, headers, slot)["requested_availability"]["available"]
    version = inspect_history(client, identifier)["cancellation"]["version"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: confirm(client, identifier, headers, version), range(2)))
    assert sorted(r.status_code for r in responses) == [204, 412]
    quote = preview(client, headers, slot)["requested_availability"]["quote"]
    assert quote
    rebooked = client.post(ROOT + "/appointments", headers=headers, json={**slot, "confirmation": confirmation(quote)})
    assert rebooked.status_code == 201, rebooked.text
    assert counts(path) == (2, 2)
    assert inspect_history(client, identifier)["status"] == "CANCELLED"
    headers_for(client, http_data, "OWNER")
    assert [row["appointment_id"] for row in client.get(PANEL).json()["notices"]] == [identifier]


def test_customer_cannot_cancel_another_customer_and_stale_move_is_rejected(client, customer, http_data):
    headers, _ = customer
    path = http_data[0]
    execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (2,1,'Other customer','GUEST')")
    own = insert(path)
    other = insert(path, customer_id=2, start="2027-01-04T14:00:00", end="2027-01-04T14:45:00")
    version = inspect_history(client, own)["cancellation"]["version"]
    assert confirm(client, other, headers, version).status_code == 404
    assert confirm(client, 900, headers, version).status_code == 404
    execute(path, "INSERT INTO businesses(id,business_name) VALUES (2,'Foreign')")
    execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (3,2,'Foreign customer','GUEST')")
    execute(path, "INSERT INTO staff(id,business_id,name) VALUES (3,2,'Foreign staff')")
    execute(path, "INSERT INTO services(id,business_id,name,default_duration_minutes,default_price) VALUES (3,2,'Foreign service',45,80)")
    foreign = insert(path, customer_id=3, business_id=2, staff_id=3, service_id=3)
    assert confirm(client, foreign, headers, version).status_code == 404
    execute(path, "UPDATE appointments SET start_datetime='2027-01-04T15:00:00',end_datetime='2027-01-04T15:45:00' WHERE id=?", (own,))
    assert confirm(client, own, headers, version).status_code == 412
    assert inspect_history(client, own)["status"] == "BOOKED"


def test_explicit_confirmation_csrf_and_rollback(client, customer, http_data, monkeypatch):
    headers, _ = customer
    path = http_data[0]
    identifier = insert(path)
    version = inspect_history(client, identifier)["cancellation"]["version"]
    url = CANCEL.format(identifier)
    assert client.post(url, headers=headers, json={"confirm": True}).status_code == 428
    assert client.post(url, headers={"Origin": DEVELOPMENT_ORIGIN, "If-Match": version}, json={"confirm": True}).status_code == 403
    for wrong in (False, 1, "true", None):
        assert client.post(url, headers={**headers, "If-Match": version}, json={"confirm": wrong}).status_code == 422
    with monkeypatch.context() as patch:
        def fail(*_args):
            raise ValueError("simulated write failure")
        patch.setattr(repositories, "record_customer_cancellation", fail)
        assert confirm(client, identifier, headers, version).status_code == 500
    assert inspect_history(client, identifier)["status"] == "BOOKED"
    with closing(database.open_development_database(path)) as connection:
        assert repositories.list_customer_cancellations(connection, 1, 20) == []
    owner = headers_for(client, http_data, "OWNER")
    assert confirm(client, identifier, owner, version).status_code == 403


def test_contact_visibility_respects_phone_and_business_flag(client, customer, http_data):
    _, clock = customer
    path = http_data[0]
    identifier = insert(path)
    execute(path, "UPDATE businesses SET phone='(03) 555-0100' WHERE id=1")
    execute(path, "UPDATE business_settings SET allow_customer_cancel=0 WHERE business_id=1")
    response = client.get(ROOT + "/appointments").json()
    assert response["business_contact_phone"] == "035550100"
    assert response["appointments"][0]["cancellation"]["state"] == "contact"
    clock[0] += timedelta(hours=4, minutes=1)
    # Re-login after advancing the synthetic auth clock.
    headers_for(client, http_data, "CUSTOMER")
    assert inspect_history(client, identifier)["cancellation"]["state"] == "unavailable"
    execute(path, "UPDATE businesses SET phone='not a telephone' WHERE id=1")
    assert client.get(ROOT + "/appointments").json()["business_contact_phone"] is None


@pytest.mark.parametrize(("start", "can_cancel"), [("09:00:00.000001", True), ("09:00:00", False)])
def test_zero_cutoff_never_allows_cancellation_at_start(client, customer, http_data, start, can_cancel):
    headers, _ = customer
    path = http_data[0]
    execute(path, "UPDATE business_settings SET cancellation_cutoff_hours=0 WHERE business_id=1")
    identifier = insert(path, start="2027-01-04T" + start, end="2027-01-04T09:45:00")
    seen = inspect_history(client, identifier)["cancellation"]
    assert seen["state"] == ("available" if can_cancel else "unavailable")
    if can_cancel:
        assert confirm(client, identifier, headers, seen["version"]).status_code == 204


def test_notices_remain_private_and_existing_fixture_survives_restart(client, customer, http_data):
    from app import dev_data

    headers, _ = customer
    path = http_data[0]
    local = insert(path)
    assert confirm(client, local, headers, inspect_history(client, local)["cancellation"]["version"]).status_code == 204
    # Add a synthetic second tenant's event without altering the provisioned fixture.
    execute(path, "INSERT INTO businesses(id,business_name) VALUES (2,'Other')")
    execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (2,2,'Other','GUEST')")
    execute(path, "INSERT INTO staff(id,business_id,name) VALUES (3,2,'Other')")
    execute(path, "INSERT INTO services(id,business_id,name,default_duration_minutes,default_price) VALUES (3,2,'Other',45,80)")
    other = insert(path, customer_id=2, business_id=2, staff_id=3, service_id=3)
    assert other != local
    execute(path, "UPDATE appointments SET status='CANCELLED' WHERE id=?", (other,))
    execute(path, "INSERT INTO customer_cancellations VALUES(2,?,'2027-01-04 07:00:00')", (other,))
    owner = headers_for(client, http_data, "OWNER")
    assert client.patch(PANEL, headers=owner, json={"cutoff_hours": 6}).status_code == 204
    assert dev_data.validate_development_data(path, environment="development") == http_data[1]
    result = client.get(PANEL).json()
    assert result["cutoff_hours"] == 6 and [notice["appointment_id"] for notice in result["notices"]] == [local]
