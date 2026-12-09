"""Staff standing grants verified at the HTTP and SQLite write boundaries."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from app.db import database
from app.services import owner_appointments, staff_calendar, staff_moves
from app.core.local_security import DEVELOPMENT_ORIGIN
from test_auth_api import client, execute, http_data, login
from test_owner_appointments_api import insert_appointment, schedule_clock
from test_staff_calendar_api import CALENDAR, staff_credentials

TEAM = "/api/v1/owner/staff-permissions"


@pytest.fixture
def clock(schedule_clock, monkeypatch):
    for module in (staff_calendar, staff_moves):
        monkeypatch.setattr(module, "datetime", owner_appointments.datetime)


def signed(client, access_code):
    response = login(client, access_code)
    assert response.status_code == 200
    return {"Origin": DEVELOPMENT_ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def grant(client, owner, enabled, staff=1):
    view = client.get(TEAM).json()
    member = next(row for row in view["staff"] if row["staff_id"] == staff)
    return client.patch(f"{TEAM}/{staff}", headers={**owner, "If-Match": member["version"]},
                        json={"enabled": enabled})


def move_path(appointment):
    return f"/api/v1/staff/appointments/{appointment}/move"


def move(client, appointment, staff, version, start, **unexpected):
    return client.patch(move_path(appointment), headers={**staff, "If-Match": version},
                        json={"confirm": True, "start_datetime": start, **unexpected})


def appointment(client, id):
    return next(row for row in client.get(CALENDAR).json()["appointments"] if row["appointment_id"] == id)


def db_state(path, id):
    with closing(database.open_development_database(path)) as db:
        return tuple(db.execute("SELECT staff_id,start_datetime,end_datetime,status,notes FROM appointments WHERE id=?",
                                (id,)).fetchone()), tuple(db.execute(
            "SELECT service_id,service_name,price,duration_minutes FROM appointment_items WHERE appointment_id=?",
            (id,)).fetchone())


def test_default_off_then_owner_grants_and_staff_moves_only_time(client, http_data, staff_credentials, clock):
    path = http_data[0]
    id = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00")
    staff = signed(client, staff_credentials[0])
    assert "move_version" not in appointment(client, id)
    assert client.get(TEAM).status_code == 403
    assert move(client, id, staff, '"' + 'a'*64 + '"', "2027-01-04T13:00:00").status_code == 403
    owner = signed(client, http_data[2]["OWNER"])
    assert client.get(TEAM).json()["staff"][0]["enabled"] is False
    assert grant(client, owner, True, staff=1).status_code == 204
    assert client.get(TEAM).json()["staff"][1]["enabled"] is False

    staff = signed(client, staff_credentials[0])
    version = appointment(client, id)["move_version"]
    slots = client.get(move_path(id) + "-slots?date=2027-01-04", headers={"If-Match": version})
    assert slots.status_code == 200, slots.text
    assert "2027-01-04T13:00:00" in [slot["start_datetime"] for slot in slots.json()["slots"]]
    before = db_state(path, id)
    assert move(client, id, staff, version, "2027-01-04T13:00:00", staff_id=2).status_code == 422
    assert move(client, id, staff, version, "2027-01-04T13:00:00").status_code == 204
    after = db_state(path, id)
    assert after[0] == (before[0][0], "2027-01-04T13:00:00", "2027-01-04T13:45:00", *before[0][3:])
    assert after[1] == before[1]
    assert appointment(client, id)["start_datetime"] == "2027-01-04T13:00:00"
    assert move(client, id, staff, version, "2027-01-04T14:00:00").status_code == 412

    signed(client, http_data[2]["OWNER"])
    notices = client.get(TEAM).json()["moves"]
    assert len(notices) == 1
    assert notices[0]["appointment_id"] == id and notices[0]["staff_name"]
    assert notices[0]["previous_start"] == "2027-01-04T10:00:00"
    assert notices[0]["new_start"] == "2027-01-04T13:00:00"
    assert client.get(f"/api/v1/owner/appointments/{id}").json()["start_datetime"] == "2027-01-04T13:00:00"


def test_two_roles_keep_sessions_and_revocation_invalidates_open_move(client, http_data, staff_credentials, clock):
    path = http_data[0]
    id = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00")
    owner = signed(client, http_data[2]["OWNER"])
    owner_cookies = dict(client.cookies)
    assert grant(client, owner, True).status_code == 204
    client.cookies.clear()
    staff = signed(client, staff_credentials[0])
    staff_cookies = dict(client.cookies)
    version = appointment(client, id)["move_version"]
    client.cookies.clear()
    client.cookies.update(owner_cookies)
    assert grant(client, owner, False).status_code == 204
    client.cookies.clear()
    client.cookies.update(staff_cookies)
    assert move(client, id, staff, version, "2027-01-04T13:00:00").status_code == 403
    assert client.get("/api/v1/auth/me").status_code == 200
    assert "move_version" not in appointment(client, id)
    client.cookies.clear()
    client.cookies.update(owner_cookies)
    assert grant(client, owner, True).status_code == 204
    assert client.get(TEAM).json()["moves"] == []
    client.cookies.clear()
    client.cookies.update(staff_cookies)
    assert move(client, id, staff, version, "2027-01-04T13:00:00").status_code == 412
    assert db_state(path, id)[0][1] == "2027-01-04T10:00:00"


def test_scope_conflicts_and_concurrent_same_revision(client, http_data, staff_credentials, clock):
    path = http_data[0]
    own = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00")
    colleague = insert_appointment(path, "2027-01-04T11:00:00", "2027-01-04T11:45:00", staff=2)
    foreign = insert_appointment(path, "2027-01-04T11:00:00", "2027-01-04T11:45:00",
                                 business=2, staff=9, customer=2, service=9)
    insert_appointment(path, "2027-01-04T12:00:00", "2027-01-04T12:45:00")
    owner = signed(client, http_data[2]["OWNER"])
    assert grant(client, owner, True).status_code == 204
    assert client.patch(TEAM + "/9", headers={**owner, "If-Match": '"' + 'a'*64 + '"'},
                        json={"enabled":True}).status_code == 404
    staff = signed(client, staff_credentials[0])
    version = appointment(client, own)["move_version"]
    assert move(client, colleague, staff, version, "2027-01-04T13:00:00").status_code == 404
    assert move(client, foreign, staff, version, "2027-01-04T13:00:00").status_code == 404
    assert move(client, own, staff, version, "2027-01-04T12:00:00").status_code == 409
    assert db_state(path, own)[0][1] == "2027-01-04T10:00:00"
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda start: move(client, own, staff, version, start).status_code,
                                 ["2027-01-04T13:00:00", "2027-01-04T14:00:00"]))
    assert sorted(outcomes) == [204,412]
    signed(client, http_data[2]["OWNER"])
    assert len(client.get(TEAM).json()["moves"]) == 1


def test_audit_failure_rolls_move_back(client, http_data, staff_credentials, clock, monkeypatch):
    id = insert_appointment(http_data[0], "2027-01-04T10:00:00", "2027-01-04T10:45:00")
    assert grant(client, signed(client, http_data[2]["OWNER"]), True).status_code == 204
    headers = signed(client, staff_credentials[0])
    original = appointment(client, id)
    def fail(*args):
        from sqlite3 import OperationalError
        raise OperationalError("synthetic audit failure")
    monkeypatch.setattr(staff_moves.staff_moves, "record_move", fail)
    assert move(client, id, headers, original["move_version"], "2027-01-04T13:00:00").status_code == 500
    assert appointment(client, id) == original


def test_no_move_token_at_start_or_for_final_appointments(client, http_data, staff_credentials, clock):
    path = http_data[0]
    started = insert_appointment(path, "2027-01-04T09:00:00", "2027-01-04T09:45:00")
    final = insert_appointment(path, "2027-01-04T11:00:00", "2027-01-04T11:45:00", status="CANCELLED")
    assert grant(client, signed(client, http_data[2]["OWNER"]), True).status_code == 204
    signed(client, staff_credentials[0])
    assert "move_version" not in appointment(client, started)
    assert "move_version" not in appointment(client, final)


def test_old_owner_form_cannot_grant_to_reassigned_account(client, http_data, staff_credentials, clock):
    from test_staff_calendar_api import provision_staff
    owner = signed(client, http_data[2]["OWNER"])
    path = http_data[0]
    original = client.get(TEAM).json()["staff"][0]
    execute(path, "UPDATE staff SET user_id=NULL WHERE id=1")
    provision_staff(path, account=33, staff=1)
    response = client.patch(TEAM + "/1", headers={**owner, "If-Match":original["version"]},
                            json={"enabled":True})
    assert response.status_code == 412
    assert client.get(TEAM).json()["staff"][0]["enabled"] is False


def test_team_pagination_and_individual_revoke_survive_large_roster(client, http_data, staff_credentials, clock):
    path = http_data[0]
    id = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00")
    owner = signed(client, http_data[2]["OWNER"])
    assert grant(client, owner, True).status_code == 204
    first_version = client.get(TEAM).json()["staff"][0]["version"]
    with closing(database.open_development_database(path)) as db, database.transaction(db):
        # These filler rows exercise roster reads only. Actual tested requests
        # use the two verified staff logins provisioned by the fixture.
        db.executemany("INSERT INTO users(id,business_id,username,password_hash,role) VALUES(?,1,?,'unused','STAFF')",
                       ((n, f"filler-{n}") for n in range(100, 301)))
        db.executemany("INSERT INTO staff(id,business_id,user_id,name) VALUES(?,1,?,?)",
                       ((n, n, f"Filler {n}") for n in range(100, 301)))
    result = client.patch(TEAM + "/1", headers={**owner,"If-Match":first_version}, json={"enabled":False})
    assert result.status_code == 204, result.text
    found = []
    cursor = None
    while True:
        params = {"limit":100, **({"after_id":cursor} if cursor is not None else {})}
        page = client.get(TEAM, params=params)
        assert page.status_code == 200, page.text
        rows = page.json()["staff"]
        found.extend(row["staff_id"] for row in rows)
        cursor = page.json()["next_after_id"]
        if cursor is None:
            break
        assert len(rows) == 100 and cursor == rows[-1]["staff_id"]
        assert len(found) <= 203
    assert found == [1, 2, *range(100,301)]
    member = rows[-1]
    assert client.patch(TEAM + "/300", headers={**owner,"If-Match":member["version"]},
                        json={"enabled":True}).status_code == 204
    assert client.get(TEAM + "?after_id=299").json()["staff"][0]["enabled"] is True
    assert client.get(TEAM + "?limit=101").status_code == 422
    signed(client, staff_credentials[0])
    assert "move_version" not in appointment(client, id)
