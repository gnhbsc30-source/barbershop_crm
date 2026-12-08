"""Synthetic-only registration and narrow, explicit appointment association."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from app.db.database import open_development_database
from app.services import guest_claim
from app.services.authentication import generate_access_code
from test_auth_api import login
from test_guest_booking import HEADERS, ROOT, guest_clock, get_appointments, quote_payload
from test_tenant_context import browser, execute, http_data, two_businesses

CLAIM = ROOT + "/claim"


@pytest.fixture
def opted(two_businesses, guest_clock, monkeypatch):
    monkeypatch.setenv("BARBERSHOP_DEV_REGISTRATION_SLUG", "first")
    return two_businesses


def book_guest(client, key="b"*64):
    payload = quote_payload(client, key)
    booked = client.post(ROOT + "/booking", json=payload, headers=HEADERS)
    assert booked.status_code == 201, booked.text
    return booked.json(), payload


def get_challenge(client, invitation, phone="050-1234567"):
    started = client.post(CLAIM + "/challenge", json={"phone": phone, "invitation": invitation},
                          headers=HEADERS)
    assert started.status_code == 200, started.text
    return started.json()["demo_code"]


def signup(client, invitation, code, access_code):
    return client.post(CLAIM + "/signup", json={
        "invitation": invitation, "code": code, "access_code": access_code
    }, headers=HEADERS)


def test_signup_reuses_auth_and_does_not_leak_other_guests_with_same_phone(opted):
    path, _ = opted
    with browser() as client:
        receipt, payload = book_guest(client)
        other, _ = book_guest(client, "c"*64)
        assert receipt["claim_invitation"] != other["claim_invitation"]
        assert receipt["start_datetime"] != other["start_datetime"]
        assert client.post(ROOT + "/resolve", json={"attempt_key": payload["attempt_key"]},
                           headers=HEADERS).json() == {"start_datetime": receipt["start_datetime"]}
        assert client.post(ROOT + "/booking", json=payload, headers=HEADERS).json() == {
            "start_datetime": receipt["start_datetime"]}
        before = get_appointments(path)
        code = get_challenge(client, receipt["claim_invitation"])
        credential = generate_access_code()
        wrong = ("1" if code[0] == "0" else "0") + code[1:]
        assert signup(client, receipt["claim_invitation"], wrong, credential).json() == {
            "error": {"code": "GUEST_CODE_INVALID"}}
        assert get_appointments(path) == before
        claimed = signup(client, receipt["claim_invitation"], code, credential).json()
        assert claimed["claimed"] is True and claimed["business_id"] == 1
        assert set(claimed) == {"claimed", "business_id", "account_subject"}
        assert signup(client, receipt["claim_invitation"], code, credential).json() == claimed
        assert signup(client, receipt["claim_invitation"], code, generate_access_code()).status_code == 409
        assert client.get("/api/v1/customer/appointments").status_code == 401
        issued = login(client, credential)
        assert issued.status_code == 200 and issued.json()["principal"]["subject"] == claimed["account_subject"]
        items = client.get("/api/v1/customer/appointments").json()["appointments"]
        assert [item["start_datetime"] for item in items] == [receipt["start_datetime"]]
        after = get_appointments(path)
        assert len(after) == 2 and after[1] == before[1]
        assert after[0][:2] == before[0][:2] and after[0][3] == before[0][3]
        assert after[0][2] != before[0][2]
        with closing(open_development_database(path)) as db:
            # Demo does not assert real phone verification.
            assert db.execute("SELECT phone_verified FROM customer_accounts WHERE customer_id=?", (after[0][2],)).fetchone()[0] == 0
    with browser() as client:  # reconnect and revalidate against the preserved seed manifest
        assert login(client, credential).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200


def test_existing_customer_requires_same_tenant_and_csrf(opted):
    path, codes = opted
    with browser() as client:
        receipt, _ = book_guest(client)
        token = receipt["claim_invitation"]
        code = get_challenge(client, token)
        body = {"invitation": token, "code": code}
        assert client.post(CLAIM + "/account", json=body, headers=HEADERS).status_code == 401
        owner = login(client, codes["OWNER"]).json()
        assert client.post(CLAIM + "/account", json=body,
                           headers={**HEADERS, "X-CSRF-Token": owner["csrf_token"]}).status_code == 403
        customer = login(client, codes["CUSTOMER"]).json()
        assert client.post(CLAIM + "/account", json=body, headers=HEADERS).status_code == 403
        headers = {**HEADERS, "X-CSRF-Token": customer["csrf_token"]}
        assert client.post(CLAIM.replace("/first/", "/other/") + "/account", json=body, headers=headers).status_code == 404
        assert client.post(CLAIM + "/account", json=body, headers=headers).json() == {"claimed": True}
        assert client.post(CLAIM + "/account", json=body, headers=headers).json() == {"claimed": True}
        assert client.get("/api/v1/customer/appointments").json()["appointments"][0]["start_datetime"] == receipt["start_datetime"]
    assert len(get_appointments(path)) == 1


def test_optout_keeps_guest_booking_and_never_exposes_simulator(two_businesses, guest_clock):
    with browser() as client:
        receipt, _ = book_guest(client)
        assert set(receipt) == {"start_datetime"}
        response = client.post(CLAIM + "/challenge", json={
            "invitation": "a"*64, "phone": "0501234567"}, headers=HEADERS)
        assert response.status_code == 404 and "demo_code" not in response.json()


def test_code_expiry_attempt_budget_and_no_automatic_link(opted, monkeypatch):
    path, _ = opted
    clock = [123456]
    monkeypatch.setattr(guest_claim.time, "time", lambda: clock[0])
    with browser() as client:
        receipt, _ = book_guest(client)
        token = receipt["claim_invitation"]
        before = get_appointments(path)
        assert client.post(CLAIM + "/challenge", json={"invitation": "e"*64, "phone": "0501234567"},
                           headers=HEADERS).status_code == 409
        code = get_challenge(client, token)
        wrong = ("1" if code[0] == "0" else "0") + code[1:]
        credential = generate_access_code()
        for _ in range(5):
            assert signup(client, token, wrong, credential).json() == {"error": {"code": "GUEST_CODE_INVALID"}}
        assert signup(client, token, code, credential).json() == {"error": {"code": "GUEST_CODE_EXPIRED"}}
        code = get_challenge(client, token)
        clock[0] += guest_claim.CODE_SECONDS
        assert signup(client, token, code, credential).json() == {"error": {"code": "GUEST_CODE_EXPIRED"}}
        clock[0] += guest_claim.INVITE_SECONDS
        assert signup(client, token, code, credential).json() == {"error": {"code": "GUEST_INVITATION_UNAVAILABLE"}}
        assert get_appointments(path) == before


def test_two_concurrent_signups_cannot_claim_the_same_appointment(opted):
    path, _ = opted
    with browser() as client:
        receipt, _ = book_guest(client)
        token = receipt["claim_invitation"]
        code = get_challenge(client, token)
        with ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(lambda credential: signup(client, token, code, credential).status_code,
                                     [generate_access_code(), generate_access_code()]))
        assert sorted(statuses) == [200, 409]
    with closing(open_development_database(path)) as db:
        assert db.execute("SELECT count(*) FROM customer_accounts").fetchone()[0] == 2
    assert len(get_appointments(path)) == 1


def test_cancelled_appointment_cannot_be_claimed(opted):
    path, _ = opted
    with browser() as client:
        receipt, _ = book_guest(client)
        token = receipt["claim_invitation"]
        code = get_challenge(client, token)
        execute(path, "UPDATE appointments SET status='CANCELLED'")
        assert signup(client, token, code, generate_access_code()).json() == {"error": {"code": "GUEST_INVITATION_UNAVAILABLE"}}


def test_transfer_failure_rolls_back_new_account_and_can_retry(opted, monkeypatch):
    path, _ = opted
    with browser() as client:
        receipt, _ = book_guest(client)
        token = receipt["claim_invitation"]
        code = get_challenge(client, token)
        credential = generate_access_code()
        before = get_appointments(path)
        with monkeypatch.context() as patch:
            patch.setattr(guest_claim.guest_claims, "attach_appointment", lambda *args: False)
            assert signup(client, token, code, credential).status_code == 409
        with closing(open_development_database(path)) as db:
            assert db.execute("SELECT count(*) FROM customer_accounts").fetchone()[0] == 1
        assert get_appointments(path) == before
        assert signup(client, token, code, credential).json()["claimed"] is True


def test_signup_signin_cannot_rotate_a_presented_session(opted):
    path, codes = opted
    with browser() as client:
        receipt, _ = book_guest(client)
        token = receipt["claim_invitation"]
        code = get_challenge(client, token)
        credential = generate_access_code()
        assert signup(client, token, code, credential).status_code == 200
        assigned = get_appointments(path)
        original = login(client, codes["CUSTOMER"]).json()
        body = {"access_code": credential, "preserve_session": True}
        denied = client.post("/api/v1/auth/dev-session", json=body, headers=HEADERS)
        assert denied.status_code == 409
        assert denied.json() == {"error": {"code": "SESSION_ALREADY_PRESENT"}}
        assert "Set-Cookie" not in denied.headers
        assert client.get("/api/v1/auth/me").json() == original
        assert get_appointments(path) == assigned
        # With no session cookie, the guarded sign-in succeeds normally.
        client.cookies.clear()
        signed = client.post("/api/v1/auth/dev-session", json=body, headers=HEADERS)
        assert signed.status_code == 200
        assert signed.json()["principal"]["subject"] != original["principal"]["subject"]
