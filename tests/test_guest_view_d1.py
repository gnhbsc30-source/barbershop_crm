"""D1 acceptance: stable appointment capability, fresh OTP proof, terminal receipt."""
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from app.db.database import open_development_database
from app.services import guest_view, owner_appointments
from test_guest_view import API, pilot, salon, book, start, authorize, read
from test_guest_booking import guest_clock
from test_synthetic_recovery import sign_in
from test_tenant_context import execute

OWNER = '/api/v1/owner/appointments/1'


@pytest.fixture
def clocks(pilot, monkeypatch):
    civil = [datetime(2027, 1, 4, 8)]
    tick = [0.]
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return civil[0].replace(tzinfo=tz)
    monkeypatch.setattr(guest_view, 'business_now', lambda: civil[0])
    monkeypatch.setattr(guest_view, 'monotonic', lambda: tick[0])
    monkeypatch.setattr(owner_appointments, 'datetime', Clock)
    return civil, tick


def another(client):
    sibling = TestClient(client.app, base_url=str(client.base_url), client=('127.0.0.1', 12345),
                         raise_server_exceptions=False)
    sibling.headers.update({'Origin': str(client.base_url), 'X-CSRF-Protection': '1'})
    return sibling


def owner_login(client):
    result = sign_in(client, dict(client.headers), 'first@example.test')
    assert result.status_code == 200, result.text
    return {'X-CSRF-Token': result.json()['csrf_token']}


def change(owner, headers, body, *, cancel=False):
    current = owner.get(OWNER)
    assert current.status_code == 200, current.text
    return owner.patch(OWNER+('/status' if cancel else ''), headers={**headers, 'If-Match': current.headers['etag']},
                       json=body)


def grant(path):
    with closing(open_development_database(path)) as db:
        row = db.execute('SELECT stage,link_hash,link_expires FROM guest_views WHERE appointment_id=1').fetchone()
        return tuple(row)


def test_new_challenge_preserves_authority_until_proof_and_stable_link(pilot, clocks):
    client, path, inbox = pilot
    civil, tick = clocks
    payload, link = book(client, salon(client), slot_index=4)
    proof = authorize(client, inbox, link)
    tick[0] += 60
    session_cookie = client.cookies.get('synthetic_guest_view')
    stale, stale_body = start(client, inbox, link)
    assert client.cookies.get('synthetic_guest_view') == session_cookie
    assert read(client, proof).status_code == 200
    wrong = {'code': '000000' if stale_body['code'] != '000000' else '999999'}
    assert client.post(API+'/verify', headers=stale, json=wrong).status_code == 403
    assert read(client, proof).status_code == 200
    tick[0] += 60
    with closing(another(client)) as device:
        challenge, body = start(device, inbox, link)
        assert read(client, proof).status_code == 200
        assert client.post(API+'/verify', headers=stale, json=stale_body).status_code == 403
        result = device.post(API+'/verify', headers=challenge, json=body)
        assert result.status_code == 200
        new = {'X-CSRF-Token': result.json()['csrf_token']}
        assert read(client, proof).status_code == 403
        assert read(device, new).json()['start_datetime'] == payload['start_datetime']
        assert device.post(API+'/verify', headers=challenge, json=body).status_code == 403
        tick[0] += 300
        assert read(device, new).status_code == 403
        fresh = authorize(device, inbox, link)
        assert read(device, fresh).status_code == 200
    assert grant(path) == ('active', sha256(link.encode()).digest(), payload['start_datetime'])


def test_owner_move_same_link_and_exact_new_start(pilot, clocks):
    client, path, inbox = pilot
    civil, tick = clocks
    _, link = book(client, salon(client), slot_index=4)
    proof = authorize(client, inbox, link)
    with closing(another(client)) as owner:
        headers = owner_login(owner)
        for target in ('2027-01-05T12:00:00', '2027-01-04T10:00:00'):
            moved = change(owner, headers, {'start_datetime': target})
            assert moved.status_code == 200, moved.text
            assert grant(path) == ('active', sha256(link.encode()).digest(), target)
            assert read(client, proof).json()['start_datetime'] == target
        civil[0] = datetime.fromisoformat(target) - timedelta(milliseconds=250)
        assert read(client, proof).headers['x-view-ttl-ms'] == '250'
        tick[0] += 60
        pending, body = start(client, inbox, link)
        civil[0] = datetime.fromisoformat(target)
        assert client.post(API+'/verify', headers=pending, json=body).status_code == 403
        assert read(client, proof).status_code == 403
        assert client.post(API+'/start', json={'link': link}).status_code == 403
        civil[0] -= timedelta(hours=1)
        assert change(owner, headers, {'start_datetime': '2027-01-05T11:00:00'}).status_code == 200
    assert grant(path)[0:2] == ('revoked', None)
    assert client.post(API+'/start', json={'link': link}).status_code == 403


def test_cancel_terminal_new_proof_no_details_and_boundary(pilot, clocks):
    client, path, inbox = pilot
    civil, tick = clocks
    _, link = book(client, salon(client), slot_index=4)
    proof = authorize(client, inbox, link)
    with closing(another(client)) as owner:
        headers = owner_login(owner)
        target = '2027-01-04T12:00:00'
        assert change(owner, headers, {'start_datetime': target}).status_code == 200
        tick[0] += 60
        pending, body = start(client, inbox, link)
        cancelled = change(owner, headers, {'status': 'CANCELLED'}, cancel=True)
        assert cancelled.status_code == 200, cancelled.text
        assert read(client, proof).status_code == 403
        assert client.post(API+'/verify', headers=pending, json=body).status_code == 403
        assert grant(path) == ('cancelled', sha256(link.encode()).digest(), target)
        fresh = authorize(client, inbox, link)
        terminal = read(client, fresh)
        assert terminal.json() == {'status': 'CANCELLED', 'start_datetime': target}
        civil[0] = datetime.fromisoformat(target)
        assert read(client, fresh).status_code == 403
        assert client.post(API+'/start', json={'link': link}).status_code == 403


def test_owner_edit_rolls_back_grant_with_appointment(pilot, clocks, monkeypatch):
    from app.api import owner_appointments as api
    client, path, inbox = pilot
    payload, link = book(client, salon(client), slot_index=4)
    proof = authorize(client, inbox, link)
    before = grant(path)
    with closing(another(client)) as owner:
        headers = owner_login(owner)
        def fail(*args, **kwargs):
            raise RuntimeError('serialization fault')
        # Detail GET also uses detail_response on some configurations; capture
        # the existing ETag before injecting the failure.
        etag = owner.get(OWNER).headers['etag']
        monkeypatch.setattr(api, 'detail_response', fail)
        for url, body in ((OWNER, {'start_datetime': '2027-01-05T11:00:00'}),
                          (OWNER+'/status', {'status': 'CANCELLED'})):
            result = owner.patch(url, headers={**headers, 'If-Match': etag}, json=body)
            assert result.status_code == 500
            assert grant(path) == before
            assert read(client, proof).json()['start_datetime'] == payload['start_datetime']


@pytest.mark.parametrize('invalidator', ['phone', 'business', 'raw_schedule'])
def test_identity_or_schedule_reversal_cannot_revive_link(pilot, clocks, invalidator):
    client, path, inbox = pilot
    payload, link = book(client, salon(client), slot_index=4)
    proof = authorize(client, inbox, link)
    if invalidator == 'phone':
        execute(path, "UPDATE customers SET phone='0500000001'")
        execute(path, "UPDATE customers SET phone='0500000000'")
    elif invalidator == 'business':
        execute(path, 'UPDATE businesses SET is_active=0')
        execute(path, 'UPDATE businesses SET is_active=1')
    else:
        execute(path, "UPDATE appointments SET start_datetime='2027-01-04T14:00:00',end_datetime='2027-01-04T14:30:00'")
        original = datetime.fromisoformat(payload['start_datetime'])
        execute(path, 'UPDATE appointments SET start_datetime=?,end_datetime=?',
                (original.isoformat(), (original+timedelta(minutes=30)).isoformat()))
    # No access between changes; revocation must occur on the mutation itself.
    assert grant(path)[0:2] == ('revoked', None)
    with closing(another(client)) as owner:
        headers = owner_login(owner)
        assert change(owner, headers, {'start_datetime': '2027-01-05T12:00:00'}).status_code == 200
    assert grant(path)[0:2] == ('revoked', None)
    assert read(client, proof).status_code == 403
    assert client.post(API+'/start', json={'link': link}).status_code == 403
