"""Customer rescheduling checks the same owned row, policy and schedule at write."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from app import dev_data
from app.db import database, repositories
from app.services import customer_cancellation

from test_auth_api import client, execute, http_data
from test_customer_booking_api import ROOT, booking_customer, counts, preview, search_body
from test_customer_cancellation_api import PANEL, confirm, headers_for, insert, inspect_history


START = "2027-01-04T13:00:00"
END = "2027-01-04T13:45:00"
TARGET = "2027-01-04T14:00:00"


@pytest.fixture
def signed_in(booking_customer, monkeypatch):
    headers, clock = booking_customer
    monkeypatch.setattr(customer_cancellation, "cancellation_now", lambda: clock[0])
    return headers, clock


def url(identifier, endpoint="rescheduling"):
    return f"{ROOT}/appointments/{identifier}/{endpoint}"


def move(client, identifier, headers, version, new_start=TARGET):
    return client.post(url(identifier), headers={**headers, "If-Match": version},
                       json={"confirm": True, "start_datetime": new_start})


def slots(client, identifier, version, day="2027-01-04"):
    return client.get(url(identifier, "reschedule-slots"), params={"date": day}, headers={"If-Match": version})


def test_move_releases_old_time_keeps_booked_terms_and_records_one_notice(client, http_data, signed_in):
    headers, _ = signed_in
    path = http_data[0]
    identifier = insert(path, start=START, end=END)
    original = inspect_history(client, identifier)
    version = original["rescheduling"]["version"]
    assert original["rescheduling"]["state"] == "available"
    execute(path, "UPDATE services SET default_price=150, default_duration_minutes=75 WHERE id=1")
    execute(path, "UPDATE staff_services SET price=150, duration_minutes=75 WHERE staff_id=1 AND service_id=1")
    listing = slots(client, identifier, version)
    assert listing.status_code == 200, listing.text
    assert listing.headers["cache-control"] == "no-store"
    offered = {slot["start_datetime"]: slot["end_datetime"] for slot in listing.json()["slots"]}
    assert START not in offered and offered["2027-01-04T13:30:00"] == "2027-01-04T14:15:00"
    assert offered[TARGET] == "2027-01-04T14:45:00"
    assert move(client, identifier, headers, version, START).status_code == 422
    response = move(client, identifier, headers, version)
    assert response.status_code == 204, response.text
    assert move(client, identifier, headers, version).status_code == 412
    after = inspect_history(client, identifier)
    assert (after["start_datetime"], after["end_datetime"], after["status"]) == (TARGET, "2027-01-04T14:45:00", "BOOKED")
    assert counts(path) == (1, 1)
    for field in ("appointment_id", "staff_id", "items", "total_price", "total_duration_minutes", "notes"):
        assert after[field] == original[field]
    with closing(database.open_development_database(path)) as connection:
        old_intervals = repositories.get_staff_appointments(connection, 1, 1, START, END)
        assert not old_intervals
    headers_for(client, http_data, "OWNER")
    notices = client.get(PANEL).json()["reschedule_notices"]
    assert notices == [{"notice_id": 1, "appointment_id": identifier, "staff_id": 1,
                        "previous_start": START, "previous_end": END,
                        "new_start": TARGET, "new_end": "2027-01-04T14:45:00"}]


def test_after_stale_listing_occupied_destination_leaves_original_unchanged(client, http_data, signed_in):
    headers, _ = signed_in
    path = http_data[0]
    identifier = insert(path, start=START, end=END)
    original = inspect_history(client, identifier)
    version = original["rescheduling"]["version"]
    assert any(slot["start_datetime"] == TARGET for slot in slots(client, identifier, version).json()["slots"])
    insert(path, start=TARGET, end="2027-01-04T14:45:00")
    response = move(client, identifier, headers, version)
    assert response.status_code == 409 and response.json()["error"]["code"] == "APPOINTMENT_UNAVAILABLE"
    assert inspect_history(client, identifier) == original
    headers_for(client, http_data, "OWNER")
    assert client.get(PANEL).json()["reschedule_notices"] == []


@pytest.mark.parametrize(("microsecond", "expected"), [(123455, 204), (123456, 204), (123457, 409)])
def test_cutoff_checked_again_at_write_down_to_microsecond(client, http_data, signed_in, microsecond, expected):
    headers, clock = signed_in
    identifier = insert(http_data[0])
    version = inspect_history(client, identifier)["rescheduling"]["version"]
    clock[0] = clock[0].replace(microsecond=microsecond)
    assert move(client, identifier, headers, version).status_code == expected
    if expected == 409:
        assert inspect_history(client, identifier)["rescheduling"] == {"state": "contact", "version": None}


def test_current_policy_overrides_preview_and_zero_does_not_allow_move_at_start(client, http_data, signed_in):
    headers, clock = signed_in
    path = http_data[0]
    identifier = insert(path, start=START, end=END)
    version = inspect_history(client, identifier)["rescheduling"]["version"]
    execute(path, "UPDATE business_settings SET cancellation_cutoff_hours=5 WHERE business_id=1")
    assert slots(client, identifier, version).status_code == 409
    assert move(client, identifier, headers, version).status_code == 409
    execute(path, "UPDATE business_settings SET cancellation_cutoff_hours=0 WHERE business_id=1")
    clock[0] = clock[0].replace(hour=13)
    headers = headers_for(client, http_data, "CUSTOMER")
    assert move(client, identifier, headers, version).status_code == 409
    assert inspect_history(client, identifier)["rescheduling"]["state"] == "unavailable"


def test_move_and_cancel_from_same_revision_cannot_both_win(client, http_data, signed_in):
    headers, _ = signed_in
    identifier = insert(http_data[0], start=START, end=END)
    original = inspect_history(client, identifier)
    with ThreadPoolExecutor(max_workers=2) as pool:
        moved = pool.submit(move, client, identifier, headers, original["rescheduling"]["version"])
        cancelled = pool.submit(confirm, client, identifier, headers, original["cancellation"]["version"])
        move_result, cancel_result = moved.result(), cancelled.result()
    assert sorted([move_result.status_code, cancel_result.status_code]) == [204, 412]
    after = inspect_history(client, identifier)
    assert (after["start_datetime"], after["status"]) == ((TARGET, "BOOKED") if move_result.status_code == 204 else (START, "CANCELLED"))
    headers_for(client, http_data, "OWNER")
    notices = client.get(PANEL).json()
    assert len(notices["reschedule_notices"]) + len(notices["notices"]) == 1


def test_scope_confirmation_and_rollback_if_notice_fails(client, http_data, signed_in, monkeypatch):
    headers, _ = signed_in
    path = http_data[0]
    execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (2,1,'Someone else','GUEST')")
    own = insert(path, start=START, end=END)
    other = insert(path, customer_id=2, start="2027-01-04T15:00:00", end="2027-01-04T15:45:00")
    version = inspect_history(client, own)["rescheduling"]["version"]
    assert slots(client, other, version).status_code == 404
    assert move(client, other, headers, version).status_code == 404
    assert move(client, own, headers, inspect_history(client, own)["cancellation"]["version"]).status_code == 412
    assert client.post(url(own), headers={**headers, "If-Match": version},
                       json={"confirm": True, "start_datetime": TARGET, "staff_id": 2}).status_code == 422
    assert client.post(url(own), headers={**headers, "If-Match": version},
                       json={"confirm": False, "start_datetime": TARGET}).status_code == 422
    assert client.post(url(own), headers={"Origin": headers["Origin"], "If-Match": version},
                       json={"confirm": True, "start_datetime": TARGET}).status_code == 403

    def fail(*args):
        raise RuntimeError("synthetic outbox failure")

    with monkeypatch.context() as patch:
        patch.setattr(repositories, "record_customer_reschedule", fail)
        assert move(client, own, headers, version).status_code == 500
    assert inspect_history(client, own)["start_datetime"] == START
    assert move(client, own, headers, version).status_code == 204
    assert dev_data.validate_development_data(path, environment="development") == http_data[1]
    owner_headers = headers_for(client, http_data, "OWNER")
    assert slots(client, own, version).status_code == 403
    assert move(client, own, owner_headers, version).status_code == 403


def test_old_time_can_be_booked_and_notices_are_private_across_shops(client, http_data, signed_in):
    from test_customer_booking_api import confirmation

    headers, _ = signed_in
    path = http_data[0]
    own = insert(path, start=START, end=END)
    execute(path, "INSERT INTO businesses(id,business_name) VALUES (2,'Other')")
    execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (2,2,'Other','GUEST')")
    execute(path, "INSERT INTO staff(id,business_id,name) VALUES (3,2,'Other')")
    execute(path, "INSERT INTO services(id,business_id,name,default_duration_minutes,default_price) VALUES (3,2,'Other',45,80)")
    other = insert(path, customer_id=2, business_id=2, staff_id=3, service_id=3)
    with closing(database.open_development_database(path)) as connection, database.transaction(connection):
        database.ensure_customer_reschedules(connection)
        repositories.record_customer_reschedule(connection, 2, other, 3, previous_start=START, previous_end=END,
                                                new_start=TARGET, new_end="2027-01-04T14:45:00")

    owned_version = inspect_history(client, own)["rescheduling"]["version"]
    assert slots(client, other, owned_version).status_code == 404
    assert move(client, other, headers, owned_version).status_code == 404
    original_slot = search_body(start_datetime=START)
    assert not preview(client, headers, original_slot)["requested_availability"]["available"]
    assert move(client, own, headers, owned_version).status_code == 204

    quote = preview(client, headers, original_slot)["requested_availability"]["quote"]
    assert quote is not None
    reply = client.post(ROOT + "/appointments", headers=headers,
                        json={**original_slot, "confirmation": confirmation(quote)})
    assert reply.status_code == 201 and reply.json()["appointment_id"] != own
    assert inspect_history(client, own)["start_datetime"] == TARGET
    headers_for(client, http_data, "OWNER")
    events = client.get(PANEL).json()["reschedule_notices"]
    assert [(event["notice_id"], event["appointment_id"]) for event in events] == [(1, own)]
