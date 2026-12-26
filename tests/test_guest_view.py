"""T-12 and T-14 through the disposable launcher's HTTP boundary."""
from contextlib import closing
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.db.database import open_development_database
from app.first_owner_demo import create_demo
from test_customer_booking_api import confirmation
from test_guest_booking import guest_clock, get_appointments
from test_tenant_context import execute

API = '/api/v1/guest-view'
MOBILE = '0500000000'


@pytest.fixture
def pilot(guest_clock):
    inbox = []
    app, directory, origin = create_demo(test_port=18772, guest_mobile=lambda phone, code: inbox.append((phone, code)))
    try:
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
            client.headers.update({'Origin': origin, 'X-CSRF-Protection': '1'})
            yield client, app.state.auth_database_path, inbox
    finally:
        directory.cleanup()


def salon(client, label='first'):
    base = '/api/v1/first-owner'
    challenge = client.post(base+'/code', json={'email': label+'@example.test'}).json()
    owner = client.post(base+'/verify', json={'challenge': challenge['challenge'],
                                             'code': challenge['synthetic_code']}).json()
    headers = {'X-CSRF-Token': owner['csrf_token']}
    card = client.post(base+'/card', headers=headers, json={
        'provides_services': True, 'public_name': 'Demo barber'}).json()['staff_id']
    setup = '/api/v1/owner/setup'
    draft = client.get(setup).json()
    config = draft['configuration']
    hours = [{'day': i, 'start': '09:00', 'end': '18:00'} for i in range(7)]
    config.update(name=label, phone='0505550100', hours=hours)
    config['staff'][0]['hours'] = hours
    config['services'] = [{'key': 'new-cut', 'name': 'Demo cut', 'duration': 30, 'cents': 8000,
                           'active': True, 'staff': [str(card)]}]
    saved = client.patch(setup, headers=headers, json={'revision': draft['revision'], 'configuration': config}).json()
    for action in ({}, {'action': 'open'}):
        saved = client.post(setup+'/publish', headers=headers, json={
            'revision': saved['revision'], 'confirm': True, **action}).json()
    client.cookies.clear()
    slug = owner['target'].split('/')[2]
    return f'/api/v1/public/businesses/{slug}/barbers/{card}/guest', saved['configuration']['services'][0]['key']


def book(client, shop, key='a', slot_index=0):
    root, service = shop
    slots = client.get(root+f'/slots?date=2027-01-04&service_id={service}').json()
    payload = {'attempt_key': key*64, 'name': 'Demo Guest', 'phone': MOBILE,
               'start_datetime': slots['slots'][slot_index]['start_datetime'], 'service_ids': [int(service)],
               'confirmation': confirmation(slots)}
    response = client.post(root+'/booking', json=payload)
    assert response.status_code == 201
    receipt = response.json()
    assert set(receipt) == {'start_datetime', 'synthetic_view_link'}
    return payload, receipt['synthetic_view_link'].split('/guest-view#')[1]


def test_no_recovery_authority(pilot):
    client, path, inbox = pilot
    shop = salon(client)
    payload, link = book(client, shop)
    for endpoint, body in [('booking', payload), ('resolve', {'attempt_key': payload['attempt_key']})]:
        assert client.post(shop[0]+'/'+endpoint, json=body).json() == {'start_datetime': payload['start_datetime']}
    assert len(get_appointments(path)) == 1
    assert client.post(API+'/start', json={'link': payload['attempt_key']}).status_code == 403
    assert client.post(API+'/start', json={'link': link, 'phone': '0500000001'}).status_code == 422
    assert not inbox


def start(client, inbox, link):
    result = client.post(API+'/start', json={'link': link})
    assert result.status_code == 200
    assert set(result.json()) == {'synthetic', 'csrf_token'}
    assert result.json()['synthetic'] is True
    assert 'HttpOnly' in result.headers['set-cookie'] and 'SameSite=strict' in result.headers['set-cookie']
    assert inbox[-1][0] == MOBILE
    return {'X-CSRF-Token': result.json()['csrf_token']}, {'code': inbox[-1][1]}


def authorize(client, inbox, link):
    challenge, body = start(client, inbox, link)
    result = client.post(API+'/verify', headers=challenge, json=body)
    assert result.status_code == 200
    return {'X-CSRF-Token': result.json()['csrf_token']}


def read(client, headers):
    return client.post(API+'/read', headers=headers, json={})


def test_scope_and_rotation(pilot):
    client, path, inbox = pilot
    first = salon(client)
    other = salon(client, 'other')
    one, link = book(client, first)
    two, second = book(client, first, 'b')
    _, foreign = book(client, other)
    execute(path, "UPDATE appointments SET notes='PRIVATE'")
    for payload, secret, name in [(one, link, 'first'), (two, second, 'first'), (one, foreign, 'other')]:
        proof = authorize(client, inbox, secret)
        result = read(client, proof)
        assert result.json() == {'business': name, 'barber': 'Demo barber', 'services': ['Demo cut'],
                                 'start_datetime': payload['start_datetime'], 'total_price': '80.00',
                                 'total_duration_minutes': 30}
        assert result.headers['cache-control'] == 'no-store'
        assert result.headers['referrer-policy'] == 'no-referrer'
        assert read(client, {}).status_code == 403
        assert client.post(API+'/read', headers=proof, json={'appointment_id': 2}).status_code == 422
        assert client.get('/api/v1/customer/appointments').status_code == 401
        if secret == link:
            old = proof
        else:
            assert read(client, old).status_code == 403
    with closing(open_development_database(path)) as db:
        events = [tuple(row) for row in db.execute('SELECT appointment_id,event FROM guest_view_audit ORDER BY appointment_id,rowid')]
        expected = []
        for i in (1, 2, 3):
            expected.extend((i, event) for event in ('link', 'challenge', 'session', 'view'))
            if i != 3:
                expected.append((i, 'session_revoked'))
        assert events == expected


def test_proofs_and_replay(pilot):
    client, path, inbox = pilot
    _, link = book(client, salon(client))
    assert client.get(API+'/start').status_code == 405
    assert client.post(API+'/start', headers={'Origin': 'https://other.invalid'}, json={'link': link}).status_code == 403
    assert client.post(API+'/start', headers={'Host': 'other.invalid'}, json={'link': link}).status_code == 400
    assert client.post(API+'/start', json={'link': 'bad'}).status_code == 422
    assert not inbox
    challenge, body = start(client, inbox, link)
    cookie = client.cookies.get('synthetic_guest_challenge')
    # Starting again is throttled until the cooldown, consumption requires OTP.
    assert client.post(API+'/start', json={'link': link}).status_code == 429
    assert len(inbox) == 1
    assert read(client, challenge).status_code == 403
    assert client.post(API+'/verify', json=body).status_code == 403
    assert client.post(API+'/verify', headers=challenge, json={'code': '999999' if body['code'] != '999999' else '000000'}).status_code == 403
    verified = client.post(API+'/verify', headers=challenge, json=body)
    assert verified.status_code == 200
    assert cookie != client.cookies.get('synthetic_guest_view')
    assert read(client, challenge).status_code == 403
    client.cookies.clear()
    client.cookies.set('synthetic_guest_challenge', cookie)
    assert client.post(API+'/verify', headers=challenge, json=body).status_code == 403
    # Durable link still observes the resend cooldown; the OTP was single-use.
    assert client.post(API+'/start', json={'link': link}).status_code == 429
    assert len(get_appointments(path)) == 1


@pytest.mark.parametrize('stage', ['link', 'challenge', 'session'])
def test_expiry(pilot, monkeypatch, stage):
    from app.services import guest_view
    client, _, inbox = pilot
    monkeypatch.setattr(guest_view, 'monotonic', lambda: 0)
    payload, link = book(client, salon(client))
    if stage == 'link':
        monkeypatch.setattr(guest_view, 'business_now', lambda: datetime.fromisoformat(payload['start_datetime']))
        result = client.post(API+'/start', json={'link': link})
        assert not inbox
    elif stage == 'challenge':
        proof, body = start(client, inbox, link)
        monkeypatch.setattr(guest_view, 'monotonic', lambda: 180)
        result = client.post(API+'/verify', headers=proof, json=body)
    else:
        proof = authorize(client, inbox, link)
        monkeypatch.setattr(guest_view, 'monotonic', lambda: 300)
        result = read(client, proof)
    assert result.json() == {'error': {'code': 'GUEST_VIEW_DENIED'}}


@pytest.mark.parametrize('change', ['phone', 'cancel', 'revoke'])
def test_invalidation(pilot, change):
    from app.db.guest_view import revoke
    client, path, inbox = pilot
    _, link = book(client, salon(client))
    proof = authorize(client, inbox, link)
    assert read(client, proof).status_code == 200
    if change == 'phone':
        for mobile in ('0500000001', MOBILE):
            execute(path, 'UPDATE customers SET phone=?', (mobile,))
            assert read(client, proof).status_code == 403
    elif change == 'cancel':
        execute(path, "UPDATE appointments SET status='CANCELLED'")
    else:
        with closing(open_development_database(path)) as db, db:
            revoke(db, 1, 1)
    assert read(client, proof).status_code == 403
    assert client.post(API+'/start', json={'link': link}).status_code == 403


def test_inspection_and_default_off(pilot):
    from app.first_owner_demo import _application
    client, path, inbox = pilot
    _, link = book(client, salon(client))
    proof = authorize(client, inbox, link)
    for inspection in (False, True):
        app, origin = _application(path, test_port=18773, inspection=inspection)
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as copy:
            copy.headers.update({'Origin': origin, 'X-CSRF-Protection': '1'})
            copy.cookies.update(client.cookies)
            assert copy.get('/guest-view').status_code == 404
            assert copy.get(API+'/read').status_code == 404
            assert read(copy, proof).status_code == (403 if inspection else 404)
            assert copy.post(API+'/start', json={'link': link}).status_code == (403 if inspection else 404)


def test_wrong_target_and_attempt_limit(pilot):
    client, path, inbox = pilot
    shop = salon(client)
    payload, link = book(client, shop)
    assert client.post(shop[0]+'/booking', json={**payload, 'phone': '0500000001'}).status_code == 422
    challenge, body = start(client, inbox, link)
    for _ in range(5):
        wrong = '000000' if body['code'] != '000000' else '999999'
        assert client.post(API+'/verify', headers=challenge, json={'code': wrong}).status_code == 403
    assert client.post(API+'/verify', headers=challenge, json=body).status_code == 403
    assert len(get_appointments(path)) == 1


def test_owner_and_guest_proofs_are_separate(pilot):
    client, _, inbox = pilot
    _, link = book(client, salon(client))
    challenge = client.post('/api/v1/first-owner/code', json={'email': 'first@example.test'}).json()
    owner = client.post('/api/v1/first-owner/verify', json={
        'challenge': challenge['challenge'], 'code': challenge['synthetic_code']}).json()
    owner_proof = {'X-CSRF-Token': owner['csrf_token']}
    assert read(client, owner_proof).status_code == 403
    proof = authorize(client, inbox, link)
    assert read(client, owner_proof).status_code == 403
    assert read(client, proof).status_code == 200
    assert client.delete('/api/v1/auth/session', headers=proof).status_code == 403
    assert client.get('/api/v1/auth/me').json()['principal'] == owner['principal']
    assert client.delete('/api/v1/auth/session', headers=owner_proof).status_code == 204
    assert read(client, proof).status_code == 200


def test_failed_grant_rolls_back_booking(pilot, monkeypatch):
    from app.services import guest_view
    client, path, _ = pilot
    shop = salon(client)
    root, service = shop
    slots = client.get(root+f'/slots?date=2027-01-04&service_id={service}').json()
    payload = {'attempt_key': 'a'*64, 'name': 'Demo Guest', 'phone': MOBILE,
               'start_datetime': slots['slots'][0]['start_datetime'], 'service_ids': [int(service)],
               'confirmation': confirmation(slots)}

    def fail(*args):
        raise RuntimeError('synthetic failure')

    with monkeypatch.context() as patch:
        patch.setattr(guest_view, 'issue', fail)
        assert client.post(root+'/booking', json=payload).status_code == 503
    assert not get_appointments(path)
    assert client.post(root+'/resolve', json={'attempt_key': payload['attempt_key']}).json() == {'start_datetime': None}


def test_superseded_cookie_cannot_be_restored(pilot):
    client, _, inbox = pilot
    shop = salon(client)
    _, first = book(client, shop)
    _, second = book(client, shop, 'b')
    old = authorize(client, inbox, first)
    cookie = client.cookies.get('synthetic_guest_view')
    new = authorize(client, inbox, second)
    assert read(client, new).status_code == 200
    client.cookies.clear()
    client.cookies.set('synthetic_guest_view', cookie)
    assert read(client, old).status_code == 403


def test_launcher_uses_only_private_simulator(guest_clock, monkeypatch, capsys):
    import io
    import uvicorn
    from app import first_owner_demo

    terminal = io.StringIO()
    monkeypatch.setattr(first_owner_demo, '_loopback_port', lambda: 18774)
    monkeypatch.setattr(first_owner_demo, 'open', lambda *args, **kwargs: terminal, raising=False)

    def serve(app, **settings):
        assert settings['host'] == '127.0.0.1' and settings['access_log'] is False
        origin = 'http://127.0.0.1:18774'
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12000)) as client:
            client.headers.update({'Origin': origin, 'X-CSRF-Protection': '1'})
            _, link = book(client, salon(client))
            response = client.post(API+'/start', json={'link': link})
            assert response.status_code == 200
            assert terminal.getvalue().startswith('SIMULATED MOBILE ' + MOBILE)
            code = terminal.getvalue().split()[-1]
            assert client.post(API+'/verify', headers={'X-CSRF-Token': response.json()['csrf_token']},
                               json={'code': code}).status_code == 200
            out, err = capsys.readouterr()
            assert all(secret not in out + err for secret in (MOBILE, link, code))

    monkeypatch.setattr(uvicorn, 'run', serve)
    first_owner_demo.main(['--synthetic-guest-view'])
    with pytest.raises(SystemExit) as refused:
        first_owner_demo.main(['--synthetic-guest-view', '--storage', 'unused'])
    assert refused.value.code == 2


def test_retry_lost_start_and_throttle(pilot, monkeypatch):
    from app.services import guest_view
    client, _, inbox = pilot
    clock = [0]
    monkeypatch.setattr(guest_view, 'monotonic', lambda: clock[0])
    _, link = book(client, salon(client))
    old, body = start(client, inbox, link)
    client.cookies.clear()
    assert client.post(API+'/start', json={'link': link}).status_code == 429
    assert len(inbox) == 1
    clock[0] += 60
    challenge, fresh = start(client, inbox, link)
    assert client.post(API+'/verify', headers=old, json=body).status_code == 403
    assert client.post(API+'/verify', headers=challenge, json=fresh).status_code == 200
    clock[0] += 60
    # Approved D1 allows a fresh OTP/session on the original link.
    assert read(client, authorize(client, inbox, link)).status_code == 200
    assert client.post(API+'/verify', headers=challenge, json=fresh).status_code == 403


@pytest.mark.parametrize('failure', ['commit', 'delivery'])
def test_challenge_consistency(pilot, monkeypatch, failure, caplog, capsys):
    from app.api import guest_view
    import sqlite3
    client, path, inbox = pilot
    _, link = book(client, salon(client))

    def reject_commit(path):
        db = open_development_database(path)
        db.set_authorizer(lambda op, arg, *_: sqlite3.SQLITE_DENY
                          if op == sqlite3.SQLITE_TRANSACTION and arg == 'COMMIT' else sqlite3.SQLITE_OK)
        return db

    observed = []
    secrets = [MOBILE, link]

    def broken(phone, code):
        with closing(open_development_database(path)) as db:
            observed.append(db.execute('SELECT COUNT(*) FROM guest_view_challenges').fetchone()[0])
        secrets.append(code)
        raise OSError(f'private failure {phone} {code} {link}')

    if failure == 'commit':
        monkeypatch.setattr(guest_view, 'open_development_database', reject_commit)
    else:
        client.app.state.guest_mobile = broken
    result = client.post(API+'/start', json={'link': link})
    assert result.status_code == 503 and not inbox and 'private' not in result.text
    with closing(open_development_database(path)) as db:
        assert db.execute('SELECT stage FROM guest_views').fetchone()[0] == 'active'
        assert db.execute('SELECT COUNT(*) FROM guest_view_challenges').fetchone()[0] == 0
        events = [r[0] for r in db.execute('SELECT event FROM guest_view_audit')]
        assert ('delivery_failed' in events) == (failure == 'delivery')
        assert observed == ([1] if failure == 'delivery' else [])
        out, err = capsys.readouterr()
        recorded = result.text + caplog.text + out + err + str(events)
        assert not any(value in recorded for value in secrets)


def test_two_starts_same_predecessor(pilot):
    client, _, inbox = pilot
    shop = salon(client)
    links = [book(client, shop, k)[1] for k in 'abc']
    authorize(client, inbox, links[0])
    previous = client.cookies.get('synthetic_guest_view')
    first, body = start(client, inbox, links[1])
    delayed = client.cookies.get('synthetic_guest_challenge')
    client.cookies.clear()
    client.cookies.set('synthetic_guest_view', previous, domain='127.0.0.1', path=API)
    second, other = start(client, inbox, links[2])
    assert client.post(API+'/verify', headers=second, json=other).status_code == 200
    client.cookies.clear()
    client.cookies.set('synthetic_guest_challenge', delayed)
    assert client.post(API+'/verify', headers=first, json=body).status_code == 403


def test_restore_active_snapshot_for_inspection(pilot, tmp_path):
    import sqlite3
    from app.first_owner_demo import _application
    client, path, inbox = pilot
    shop = salon(client)
    _, link = book(client, shop)
    _, unused = book(client, shop, 'b')
    proof = authorize(client, inbox, link)
    assert read(client, proof).status_code == 200
    snapshot, restored = tmp_path/'snapshot.db', tmp_path/'restored.db'
    # The disposable launcher has no durable storage marker. Exercise real
    # SQLite backup in both directions without enabling a durable viewer.
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(snapshot)) as backup:
        source.backup(backup)
    execute(path, "UPDATE customers SET phone='0500000001'")
    assert read(client, proof).status_code == 403
    with closing(sqlite3.connect(snapshot)) as backup, closing(sqlite3.connect(restored)) as copy:
        backup.backup(copy)
        assert copy.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert copy.execute('SELECT stage FROM guest_views ORDER BY appointment_id').fetchall() == [
            ('active',), ('active',)]
        assert copy.execute('SELECT appointment_id FROM guest_view_sessions').fetchall() == [(1,)]
    assert len(get_appointments(restored)) == 2
    app, origin = _application(restored, test_port=18773, inspection=True)
    with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as inspection:
        inspection.headers.update({'Origin': origin, 'X-CSRF-Protection': '1'})
        inspection.cookies.update(client.cookies)
        assert inspection.get('/guest-view').status_code == 404
        assert read(inspection, proof).status_code == 403
        assert inspection.post(API+'/start', json={'link': unused}).status_code == 403
        assert len(inbox) == 1


def test_revocation_during_challenge(pilot):
    client, path, inbox = pilot
    _, link = book(client, salon(client))
    proof, code = start(client, inbox, link)
    execute(path, "UPDATE customers SET phone='0500000001'")
    execute(path, "UPDATE customers SET phone=?", (MOBILE,))
    assert client.post(API+'/verify', headers=proof, json=code).status_code == 403
    assert client.post(API+'/start', json={'link': link}).status_code == 403


def test_view_budgets_separate(pilot):
    client, _, inbox = pilot
    shop = salon(client)
    _, first = book(client, shop)
    _, second = book(client, shop, 'b')
    proof = authorize(client, inbox, first)
    for _ in range(60):
        assert read(client, proof).status_code == 200
    assert read(client, proof).status_code == 429
    assert read(client, authorize(client, inbox, second)).status_code == 200


def test_failed_codes_lock_challenge_without_consuming_link(pilot, monkeypatch):
    from app.services import guest_view
    client, _, inbox = pilot
    monkeypatch.setattr(guest_view, 'monotonic', lambda: 0)
    _, link = book(client, salon(client))
    proof, body = start(client, inbox, link)
    wrong = '999999' if body['code'] != '999999' else '000000'
    for _ in range(5):
        assert client.post(API+'/verify', headers=proof, json={'code': wrong}).status_code == 403
    assert client.post(API+'/verify', headers=proof, json=body).status_code == 403
    assert client.post(API+'/start', json={'link': link}).status_code == 429
    monkeypatch.setattr(guest_view, 'monotonic', lambda: 181)
    assert read(client, authorize(client, inbox, link)).status_code == 200


def test_display_window_never_outlives_session(pilot, monkeypatch):
    from app.services import guest_view
    client, _, inbox = pilot
    clock = [0]
    monkeypatch.setattr(guest_view, 'monotonic', lambda: clock[0])
    _, link = book(client, salon(client))
    proof = authorize(client, inbox, link)
    for now, remaining in [(0, 5000), (299.75, 250)]:
        clock[0] = now
        result = read(client, proof)
        assert result.status_code == 200
        assert int(result.headers['X-View-TTL-Ms']) == remaining
    clock[0] = 299.9995
    assert read(client, proof).json() == {'error': {'code': 'GUEST_VIEW_DENIED'}}


def test_rejected_reader_does_not_spend_other_readers_budget(pilot, monkeypatch):
    from app.api import guest_booking
    monkeypatch.setitem(guest_booking._limits, 'view-reader', 1)
    monkeypatch.setitem(guest_booking._limits, 'view-session', 2)
    client, _, inbox = pilot
    shop = salon(client)
    _, first = book(client, shop)
    _, second = book(client, shop, 'b')
    proof = authorize(client, inbox, first)
    assert read(client, proof).status_code == 200
    assert read(client, proof).status_code == 429
    client.cookies.clear()
    assert read(client, authorize(client, inbox, second)).status_code == 200


def test_parallel_verification_consumes_proof_once(pilot):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    client, _, inbox = pilot
    _, link = book(client, salon(client))
    challenge, body = start(client, inbox, link)
    headers = {**challenge, 'Cookie': 'synthetic_guest_challenge=' + client.cookies.get('synthetic_guest_challenge')}
    ready = Barrier(2, timeout=5)

    def verify():
        ready.wait()
        return client.post(API+'/verify', headers=headers, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(verify) for _ in range(2)]
        winner, replay = sorted((job.result() for job in results), key=lambda r: r.status_code)
    assert winner.status_code == 200 and replay.status_code == 403
    assert 'set-cookie' not in replay.headers
    assert read(client, {'X-CSRF-Token': winner.json()['csrf_token']}).status_code == 200
    assert client.post(API+'/start', json={'link': link}).status_code == 429


def test_delayed_start_cannot_replace_newer_authorization(pilot):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    client, _, inbox = pilot
    shop = salon(client)
    initial, first, second = [book(client, shop, k)[1] for k in 'abc']
    authorize(client, inbox, initial)
    predecessor = 'synthetic_guest_view=' + client.cookies.get('synthetic_guest_view')
    waiting, release = Event(), Event()

    def deliver(phone, code):
        inbox.append((phone, code))
        if len(inbox) == 2:
            waiting.set()
            assert release.wait(5)

    client.app.state.guest_mobile = deliver
    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(client.post, API+'/start', headers={'Cookie': predecessor}, json={'link': first})
        try:
            assert waiting.wait(5)
            proof = authorize(client, inbox, second)
            active = client.cookies.get('synthetic_guest_view')
        finally:
            release.set()
        late = delayed.result()
    assert late.status_code == 200
    stale = {'X-CSRF-Token': late.json()['csrf_token'],
             'Cookie': 'synthetic_guest_challenge=' + late.cookies.get('synthetic_guest_challenge')}
    assert client.post(API+'/verify', headers=stale, json={'code': inbox[1][1]}).status_code == 403
    assert read(client, {**proof, 'Cookie': 'synthetic_guest_view=' + active}).status_code == 200


@pytest.mark.parametrize('stage', ['link', 'challenge'])
def test_single_context_cannot_spend_entire_stage_budget(pilot, monkeypatch, stage):
    from app.api import guest_booking
    client, _, inbox = pilot
    shop = salon(client)
    _, first = book(client, shop)
    _, second = book(client, shop, 'b')
    monkeypatch.setitem(guest_booking._limits, 'view-' + stage, 12)
    _, body = start(client, inbox, first)
    for _ in range(12):
        if stage == 'link':
            assert client.post(API+'/start', json={'link': first}).status_code == 429
        else:
            assert client.post(API+'/verify', headers={'X-CSRF-Token': 'a'*64},
                               json=body).status_code in (403, 429)
    client.cookies.clear()
    other = authorize(client, inbox, second)
    assert read(client, other).status_code == 200
