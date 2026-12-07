"""Local HTTP integration with server-provisioned synthetic staff identities."""

from types import MappingProxyType

import pytest

from app.main import app
from app.services.authentication import IdentityReference, generate_access_code, hash_access_secret, parse_access_code
from test_auth_api import client, execute, http_data, login
from test_owner_appointments_api import insert_appointment


CALENDAR = "/api/v1/staff/appointments?from_date=2027-01-04&to_date_exclusive=2027-01-05"


def provision_staff(path, *, account, staff, business=1):
    code = generate_access_code()
    selector, secret = parse_access_code(code)
    execute(path, """INSERT INTO users(id,business_id,username,password_hash,role)
                     VALUES (?,?,?,?,'STAFF')""",
            (account, business, selector, hash_access_secret(secret)))
    execute(path, "UPDATE staff SET user_id=? WHERE id=? AND business_id=?", (account, staff, business))
    return code, selector, IdentityReference("staff_user", business, account)


@pytest.fixture
def staff_credentials(client, http_data):
    path = http_data[0]
    team = [provision_staff(path, account=20, staff=1), provision_staff(path, account=21, staff=2)]
    execute(path, "INSERT INTO businesses(id,business_name) VALUES (2,'Foreign Salon')")
    execute(path, "INSERT INTO staff(id,business_id,name) VALUES (9,2,'Foreign Barber')")
    execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (2,2,'Foreign','GUEST')")
    execute(path, "INSERT INTO services(id,business_id,name,default_duration_minutes,default_price) VALUES (9,2,'Foreign',45,80)")
    team.append(provision_staff(path, account=22, staff=9, business=2))
    # Inject only trusted provisioning for this isolated fixture. No session,
    # role checks, database reads, or HTTP dependencies are mocked.
    original = app.state.auth_identities
    app.state.auth_identities = MappingProxyType({
        **original, **{selector: ref for _, selector, ref in team},
    })
    try:
        yield [code for code, _, _ in team]
    finally:
        app.state.auth_identities = original


def test_calendar_requires_staff_and_rejects_owner_and_customer(client, staff_credentials, http_data):
    assert client.get(CALENDAR).status_code == 401
    for role in ("OWNER", "CUSTOMER"):
        assert login(client, http_data[2][role]).status_code == 200
        assert client.get(CALENDAR).status_code == 403
    staff = login(client, staff_credentials[0])
    assert staff.status_code == 200
    assert staff.json()["principal"]["role"] == "STAFF"
    assert client.get("/api/v1/auth/me").json()["principal"]["role"] == "STAFF"
    assert client.get(CALENDAR.replace("/staff/", "/owner/")).status_code == 403
    assert client.get(CALENDAR + "&staff_id=2").status_code == 422
    assert client.get(CALENDAR + "&limit=101").status_code == 422


def test_calendar_scopes_rows_projection_and_pagination(client, staff_credentials, http_data):
    path = http_data[0]
    execute(path, "UPDATE customers SET phone='0501112233' WHERE id=1")
    first = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00")
    second = insert_appointment(path, "2027-01-04T12:00:00", "2027-01-04T12:45:00")
    colleague = insert_appointment(path, "2027-01-04T11:00:00", "2027-01-04T11:45:00", staff=2)
    foreign = insert_appointment(path, "2027-01-04T11:00:00", "2027-01-04T11:45:00",
                                 business=2, customer=2, staff=9, service=9)

    assert login(client, staff_credentials[0]).status_code == 200
    response = client.get(CALENDAR + "&limit=1")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    entry, = body["appointments"]
    assert entry == {"appointment_id": first, "customer_name": "Synthetic Customer",
                     "start_datetime": "2027-01-04T10:00:00", "end_datetime": "2027-01-04T10:45:00",
                     "status": "BOOKED", "service_names": ["Booked haircut"]}
    next_page = CALENDAR + "&limit=1&cursor=" + body["next_cursor"]
    assert [item["appointment_id"] for item in client.get(next_page).json()["appointments"]] == [second]

    for code, permitted in zip(staff_credentials[1:], [colleague, foreign], strict=True):
        assert login(client, code).status_code == 200
        assert client.get(next_page).status_code == 422
        assert [item["appointment_id"] for item in client.get(CALENDAR).json()["appointments"]] == [permitted]
    assert client.get(CALENDAR, headers={"X-Barbershop-Slug": "demo"}).status_code == 404


@pytest.mark.parametrize("update", [
    "UPDATE staff SET is_active=0 WHERE id=1",
    "UPDATE staff SET user_id=NULL WHERE id=1",
    "UPDATE users SET role='OWNER' WHERE id=20",
])
def test_staff_access_revoked_on_next_request_without_owner_escalation(client, staff_credentials, http_data, update):
    assert login(client, staff_credentials[0]).status_code == 200
    assert client.get(CALENDAR).status_code == 200
    execute(http_data[0], update)
    assert client.get(CALENDAR).status_code == 401
    assert login(client, staff_credentials[0]).status_code == 401
    assert client.get(CALENDAR.replace("/staff/", "/owner/")).status_code == 401


def test_reassignment_revokes_existing_staff_session(client, staff_credentials, http_data):
    assert login(client, staff_credentials[0]).status_code == 200
    path = http_data[0]
    execute(path, "INSERT INTO staff (id,business_id,name) VALUES (40,1,'New Link')")
    execute(path, "UPDATE staff SET user_id=NULL WHERE id=1")
    execute(path, "UPDATE staff SET user_id=20 WHERE id=40")
    assert client.get(CALENDAR).status_code == 401
    assert login(client, staff_credentials[0]).status_code == 200
    assert client.get(CALENDAR).status_code == 200
