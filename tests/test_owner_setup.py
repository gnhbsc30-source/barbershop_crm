"""Acceptance at the owner/customer API boundary with disposable synthetic data."""

from contextlib import closing

import pytest

from app.core import booking_clock
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.db import database
from app.dev_data import DevelopmentDataError, validate_development_data
from app.main import app
from test_auth_api import client, execute, http_data, login
from test_customer_booking_api import occupy, search_body, ROOT


OWNER = "/api/v1/owner/setup"
CUSTOMER = ROOT


def sign_in(client, code, slug=None):
    response = login(client, code)
    assert response.status_code == 200, response.text
    headers = {"Origin": DEVELOPMENT_ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}
    return {**headers, **({"X-Barbershop-Slug": slug} if slug else {})}


def make_ready(client, headers):
    config = client.get(OWNER, headers=headers).json()["configuration"]
    return {**config, "name": "מספרת דמו", "phone": "050-555-0100"}


def test_setup_is_owner_only_csrf_protected_and_rejects_unknown_records(client, http_data):
    assert client.get(OWNER).status_code == 401
    sign_in(client, http_data[2]["CUSTOMER"])
    assert client.get(OWNER).status_code == 403
    headers = sign_in(client, http_data[2]["OWNER"])
    config = make_ready(client, headers)
    assert client.patch(OWNER, json={"revision": 0, "configuration": config}).status_code == 403
    assert client.get(OWNER, headers={**headers, "X-Barbershop-Slug": "different"}).status_code == 404
    assert client.patch(OWNER, headers=headers, json={"revision": 0, "configuration": config, "business_id": 2}).status_code == 422
    config["staff"][0]["key"] = "9999999999999999999"
    for service in config["services"]:
        service["staff"] = ["9999999999999999999" if key == "1" else key for key in service["staff"]]
    response = client.patch(OWNER, headers=headers, json={"revision": 0, "configuration": config})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SETUP_UNKNOWN_OR_MISSING_RECORD"


def test_setup_save_publish_and_legacy_behavior(client, http_data, monkeypatch):
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    headers = sign_in(client, http_data[2]["OWNER"])
    assert client.get(OWNER, headers=headers).json()["open"] is True
    config = make_ready(client, headers)
    config["services"][0].update(cents=9250, duration=25)
    config["staff"][0]["breaks"] = [{"day":1,"start":"12:00","end":"13:00"}]
    config["staff"].append({"key":"new-test","name":"Test Staff","active":True,"hours":config["hours"],"breaks":[]})
    config["services"].append({"key":"new-quick","name":"New Service","duration":15,
                               "cents":2000,"active":True,"staff":["new-test"]})
    changed = client.patch(OWNER, headers=headers, json={"revision": 0, "configuration": config})
    assert changed.status_code == 200, changed.text
    assert changed.json()["revision"] == 1
    assert client.patch(OWNER, headers=headers, json={"revision": 0, "configuration": config}).status_code == 409
    assert client.post(OWNER+"/publish", headers=headers, json={"revision":1,"confirm":False}).status_code == 409
    sign_in(client, http_data[2]["CUSTOMER"])
    assert client.get(CUSTOMER+"/services").json()["services"][0]["default_price"] == "80.00"
    validate_development_data(http_data[0], environment="development")
    headers = sign_in(client, http_data[2]["OWNER"])
    applied = client.post(OWNER+"/publish", headers=headers, json={"revision":1,"confirm":True})
    assert applied.status_code == 200, applied.text
    assert applied.json()["configuration"]["staff"][-1]["key"].isdecimal()
    assert client.post(OWNER+"/publish", headers=headers, json={"revision":1,"confirm":True}).status_code == 409
    sign_in(client, http_data[2]["CUSTOMER"])
    values = client.get(CUSTOMER+"/services").json()["services"]
    haircut = next(row for row in values if row["name"] == "Haircut")
    assert haircut["default_price"] == "92.50"
    assert haircut["default_duration_minutes"] == 25
    validate_development_data(http_data[0], environment="development")
    execute(http_data[0], "UPDATE services SET default_price=1 WHERE id=1")
    with pytest.raises(DevelopmentDataError):
        validate_development_data(http_data[0], environment="development")


def test_no_available_time_does_not_publish_and_draft_is_intact(client, http_data, monkeypatch):
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda _: True)
    headers = sign_in(client, http_data[2]["OWNER"])
    config = {**make_ready(client, headers), "hours": []}
    assert client.patch(OWNER, headers=headers, json={"revision":0,"configuration":config}).status_code == 200
    response = client.post(OWNER+"/publish", headers=headers, json={"revision":1,"confirm":True})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SETUP_NO_BOOKABLE_TIME"
    assert client.get(OWNER, headers=headers).json()["configuration"] == config
    validate_development_data(http_data[0], environment="development")


def test_unpublished_tenant_blocks_new_booking_but_keeps_history(client, http_data):
    # The optional development launcher setting's resolved tenant identity.
    app.state.setup_business_id = 1
    headers = sign_in(client, http_data[2]["CUSTOMER"])
    confirm = {"items":[{"service_id":1,"duration_minutes":45,"price":"80.00"}],
               "total_price":"80.00","total_duration_minutes":45,"currency":"ILS"}
    for response in [
        client.get(CUSTOMER+"/services", headers=headers),
        client.get(CUSTOMER+"/staff?service_id=1", headers=headers),
        client.get(CUSTOMER+"/available-slots?date=2027-01-04&staff_id=1&service_id=1", headers=headers),
        client.post(CUSTOMER+"/booking-searches", headers=headers, json=search_body(include_alternatives=True)),
        client.post(CUSTOMER+"/booking-searches/previous/selection", headers=headers, json={"option_id":"previous","confirmation":confirm}),
        client.post(CUSTOMER+"/appointments", headers=headers, json={**search_body(),"confirmation":confirm}),
    ]:
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "CUSTOMER_BOOKING_NOT_OPEN"
    assert client.get(CUSTOMER+"/appointments", headers=headers).status_code == 200


def test_schedule_conflict_keeps_old_appointment_and_catalog(client, http_data, monkeypatch):
    from datetime import datetime
    from app.services import appointments
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027,1,4,8,tzinfo=tz)
    monkeypatch.setattr(appointments, "datetime", Frozen)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda _: True)
    occupy(http_data)
    h = sign_in(client, http_data[2]["OWNER"])
    cfg = make_ready(client, h)
    cfg["staff"][0]["breaks"] = [{"day":1,"start":"10:00","end":"10:01"}]
    cfg["services"][0]["cents"] = 9999
    assert client.patch(OWNER, headers=h, json={"revision":0,"configuration":cfg}).status_code == 200
    denied = client.post(OWNER+"/publish", headers=h, json={"revision":1,"confirm":True})
    assert denied.status_code == 409, denied.text
    assert denied.json() == {"error":{"code":"SETUP_SCHEDULE_CONFLICT"},"conflicts":["2027-01-04T10:00:00"]}
    with closing(database.open_development_database(http_data[0])) as conn:
        assert tuple(conn.execute("SELECT start_datetime,status FROM appointments").fetchone()) == ("2027-01-04T10:00:00","BOOKED")
        assert conn.execute("SELECT price FROM appointment_items").fetchone()[0] == 80
        assert conn.execute("SELECT default_price FROM services WHERE id=1").fetchone()[0] == 80


def test_setup_policy_and_overrides_match_customer_terms(client, http_data, monkeypatch):
    from datetime import datetime, timedelta
    from app.services import customer_cancellation
    from test_customer_booking_api import preview

    now = datetime(2027, 1, 3, 12)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda _: True)
    monkeypatch.setattr(customer_cancellation, "cancellation_now", lambda: now)
    from app.services import appointments, availability
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.replace(tzinfo=tz)
    monkeypatch.setattr(appointments, "datetime", Fixed)
    monkeypatch.setattr(availability, "datetime", Fixed)

    execute(http_data[0], "UPDATE business_settings SET allow_customer_reschedule=0,allow_customer_cancel=0,cancellation_cutoff_hours=5")
    execute(http_data[0], "UPDATE staff_services SET price=55.5 WHERE staff_id=1 AND service_id=1")
    execute(http_data[0], "UPDATE staff_services SET duration_minutes=60 WHERE staff_id=2 AND service_id=1")
    occupy(http_data)

    h = sign_in(client, http_data[2]["OWNER"])
    config = make_ready(client, h)
    config["services"][0].update(cents=9250, duration=25)
    saved = client.patch(OWNER, headers=h, json={"revision":0,"configuration":config})
    assert saved.status_code == 200, saved.text
    view = saved.json()
    assert view["policy"] == {"booking_window_months":3,"cancellation_cutoff_hours":5,
                              "rescheduling_cutoff_hours":5,"allow_customer_cancel":False}
    assert view["effective_overrides"] == [
        {"service_key":"1","staff_key":"1","duration_minutes":25,"price":"55.50"},
        {"service_key":"1","staff_key":"2","duration_minutes":60,"price":"92.50"},
    ]
    opened = client.post(OWNER+"/publish",headers=h,json={"revision":1,"confirm":True})
    assert opened.status_code == 200, opened.text
    h = sign_in(client, http_data[2]["CUSTOMER"])
    history = client.get(CUSTOMER+"/appointments",headers=h).json()["appointments"]
    assert history[0]["rescheduling"]["state"] == "available"
    assert history[0]["cancellation"]["state"] == "contact"
    assert history[0]["total_price"] == "80.00"
    for staff_id, expected in [(1, ("55.50",25)), (2,("92.50",60))]:
        request = search_body(start_datetime=(now+timedelta(days=1)).isoformat(),
                              staff_selection={"type":"SPECIFIC","staff_id":staff_id})
        quote = preview(client,h,request)["requested_availability"]["quote"]
        assert (quote["total_price"],quote["total_duration_minutes"]) == expected


def test_reopen_checks_current_availability_and_preserves_revision_on_failure(client, http_data, monkeypatch):
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda _: True)
    headers = sign_in(client, http_data[2]["OWNER"])
    config = make_ready(client, headers)
    saved = client.patch(OWNER, headers=headers, json={"revision": 0, "configuration": config}).json()
    endpoint = OWNER + "/publish"
    live = client.post(endpoint, headers=headers, json={"revision": saved["revision"], "confirm": True}).json()
    assert live["open"]
    paused = client.post(endpoint, headers=headers, json={
        "revision": live["revision"], "confirm": True, "action": "pause"}).json()
    assert not paused["open"]
    execute(http_data[0], """INSERT INTO schedule_blocks(business_id,start_datetime,end_datetime)
                              VALUES(1,'2000-01-01T00:00:00','2099-01-01T00:00:00')""")
    denied = client.post(endpoint, headers=headers, json={
        "revision": paused["revision"], "confirm": True, "action": "open"})
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "SETUP_NO_BOOKABLE_TIME"
    assert client.get(OWNER, headers=headers).json() == paused
