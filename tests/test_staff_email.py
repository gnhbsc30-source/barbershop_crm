"""Disposable pilot only. The test process owns the simulated recipient."""
from contextlib import closing
import pytest
from fastapi.testclient import TestClient
from app.api import guest_booking
from app.db import database
from app.first_owner_demo import create_demo
from test_synthetic_recovery import open_salon, sign_in

EMAIL = 'barber-a@example.test'
PROFILE = dict(first_name='ספר', last_name='דמו', phone='0505550101')
CALENDAR = '/api/v1/staff/appointments?from_date=2027-01-04&to_date_exclusive=2027-01-05'


@pytest.fixture
def pilot(monkeypatch):
    # Each disposable demo models a fresh launcher; the anonymous guest
    # limiter remains process-wide inside it, never shared between tests.
    monkeypatch.setattr(guest_booking, '_budget', {})
    app, directory, origin = create_demo(test_port=18779, staff_email=True)
    with directory, TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
        headers = {'Origin': origin, 'X-CSRF-Protection': '1'}
        slug, owner, card, service = open_salon(client, headers, 'owner@example.test')
        with closing(database.open_development_database(app.state.auth_database_path)) as db:
            db.isolation_level = None
            yield client, headers, owner, f'/api/v1/owner/staff-invites/{card}', f'/api/v1/public/businesses/{slug}', db


def test_requires_destination(pilot):
    client, headers, owner, path, root, db = pilot
    for body in ({}, {'email':'bad'}, {'email':'a..b@example.test'}):
        assert client.post(path, headers=owner, json=body).status_code == 422


def issue(pilot, email=EMAIL, path=None):
    client, _, owner, card, _, _ = pilot
    result = client.post(path or card, headers=owner, json={'email': email})
    assert result.status_code == 200
    return result.json()['token']


def post(pilot, suffix, **body):
    client, headers, _, _, root, _ = pilot
    return client.post(root + '/staff-' + suffix, headers=headers, json=body)


def receive(pilot, token=None, email=EMAIL):
    receipt = post(pilot, 'invite/code', token=token) if token else post(pilot, 'login/code', email=email)
    assert receipt.status_code == 200
    assert set(receipt.json()) == {'challenge'}
    mailbox = pilot[0].app.state.staff_email
    challenge = receipt.json()['challenge']
    assert mailbox.receive('other@example.test', challenge) is None
    code = mailbox.receive(email, challenge)
    assert code
    return dict(challenge=challenge, code=code)


def accept(pilot, token, proof, **extra):
    return post(pilot, 'invite/accept', token=token, **PROFILE, **proof, **extra)


def test_join_recovery_and_access(pilot):
    client, headers, owner, path, root, db = pilot
    token = issue(pilot)
    assert post(pilot, 'invite', token=token).status_code == 409
    client.cookies.clear()
    assert post(pilot, 'invite', token=token).json() == dict(staff_name='Demo staff', salon_name='Synthetic recovery')
    proof = receive(pilot, token)
    assert accept(pilot, token, {}, mock_verified=True).status_code == 422
    assert accept(pilot, token, proof, email='other@example.test').status_code == 422
    assert client.get(CALENDAR).status_code == 401
    joined = accept(pilot, token, proof)
    assert joined.status_code == 200
    assert set(joined.json()) == {'principal', 'csrf_token', 'expires_at'}
    assert joined.json()['principal']['role'] == 'STAFF'
    assert client.get(CALENDAR).status_code == 200
    assert client.get('/api/v1/owner/staff-invites').status_code == 403
    client.cookies.clear()  # lost acceptance response including Set-Cookie
    assert accept(pilot, token, proof).status_code == 409
    login = receive(pilot)
    again = post(pilot, 'login/verify', email=EMAIL, **login)
    assert again.json()['principal'] == joined.json()['principal']
    assert client.get(CALENDAR).status_code == 200
    client.cookies.clear()
    assert post(pilot, 'login/verify', email=EMAIL, **login).status_code == 409
    assert db.execute('SELECT count(*) FROM demo_staff_accounts').fetchone()[0] == 1
    assert db.execute('SELECT name FROM staff').fetchone()[0] == 'Demo staff'


@pytest.mark.parametrize('action', ['replace', 'revoke', 'expiry'])
def test_pending_code_invalidated(pilot, action):
    client, _, owner, path, _, db = pilot
    now = [100]
    client.app.state.staff_email.clock = lambda: now[0]
    token = issue(pilot)
    saved = dict(client.cookies)
    client.cookies.clear()
    now[0] += 3599
    proof = receive(pilot, token)
    client.cookies.update(saved)
    if action == 'replace':
        issue(pilot, 'other@example.test')
    elif action == 'revoke':
        assert client.post(path + '/revoke', headers=owner).status_code == 200
    else:
        now[0] += 1
    client.cookies.clear()
    assert accept(pilot, token, proof).status_code == 409
    assert post(pilot, 'invite/code', token=token).status_code == 409
    assert not db.execute('SELECT 1 FROM demo_staff_accounts').fetchone()


def test_wrong_resend_expiry(pilot):
    client = pilot[0]
    now = [100]
    client.app.state.staff_email.clock = lambda: now[0]
    token = issue(pilot)
    client.cookies.clear()
    old = receive(pilot, token)
    fresh = receive(pilot, token)
    assert accept(pilot, token, old).status_code == 409
    assert accept(pilot, token, dict(fresh, code=old['code'])).status_code == 409
    now[0] += 300
    assert accept(pilot, token, fresh).status_code == 409
    assert accept(pilot, token, receive(pilot, token)).status_code == 200


@pytest.mark.parametrize('other_card', [True, False])
def test_competing_acceptances(pilot, other_card):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    client, _, _, path, _, db = pilot
    token = issue(pilot)
    if other_card:
        other = db.execute("INSERT INTO staff(business_id,name) SELECT business_id,'Other' FROM staff").lastrowid
        second = issue(pilot, path=path.rsplit('/', 1)[0] + '/' + str(other))
    else:
        second = token
    client.cookies.clear()
    proof = receive(pilot, token)
    other_proof = receive(pilot, second) if other_card else proof
    barrier = Barrier(2)

    def compete(invite, otp):
        # Each request has its own cookie jar, but shares the same ASGI app.
        with closing(TestClient(client.app, base_url=str(client.base_url), client=('127.0.0.1', 12345))) as independent:
            barrier.wait(timeout=5)
            return accept((independent, *pilot[1:]), invite, otp).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, [token, second], [proof, other_proof]))
    assert sorted(results) == [200, 409]
    assert db.execute("SELECT count(*) FROM users WHERE role='STAFF'").fetchone()[0] == 1
    assert db.execute('SELECT count(*) FROM staff WHERE user_id IS NOT NULL').fetchone()[0] == 1


@pytest.mark.parametrize('email', ['owner@example.test', 'customer@example.test'])
def test_conflicting_roles(pilot, email):
    client, _, _, _, _, db = pilot
    db.execute("""INSERT INTO customers(business_id,name,customer_type,email)
        SELECT business_id,'Demo','GUEST','customer@example.test' FROM staff""")
    token = issue(pilot, email)
    client.cookies.clear()
    assert accept(pilot, token, receive(pilot, token, email)).status_code == 409
    receipt = post(pilot, 'login/code', email=email)
    assert set(receipt.json()) == {'challenge'}
    assert not client.app.state.staff_email.receive(email, receipt.json()['challenge'])
    assert not db.execute('SELECT 1 FROM demo_staff_accounts').fetchone()


def test_existing_identity_and_foreign_tenant(pilot):
    client, headers, owner, path, root, db = pilot
    saved = dict(client.cookies)
    token = issue(pilot)
    client.cookies.clear()
    joined = accept(pilot, token, receive(pilot, token)).json()
    client.cookies.clear()
    assert sign_in(client, headers, EMAIL).status_code == 401
    slug, foreign, other, _ = open_salon(client, headers, 'foreign@example.test')
    assert client.post(path, headers=foreign, json={'email':EMAIL}).status_code == 409
    other_path = path.rsplit('/', 1)[0] + '/' + str(other)
    other_pilot = (client, headers, foreign, other_path, '/api/v1/public/businesses/' + slug, db)
    wrong = issue(other_pilot)
    client.cookies.clear()
    assert post(pilot, 'invite/code', token=wrong).status_code == 409
    assert accept(other_pilot, wrong, receive(other_pilot, wrong)).status_code == 409
    client.cookies.update(saved)
    db.execute('UPDATE staff SET user_id=NULL WHERE id=?', (path.split('/')[-1],))
    new = issue(pilot)
    client.cookies.clear()
    assert accept(pilot, new, receive(pilot, new)).json()['principal'] == joined['principal']
    assert db.execute('SELECT count(*) FROM demo_staff_accounts').fetchone()[0] == 1


def test_stop_booking_revoke_move_and_block_independently(pilot):
    from datetime import date, timedelta
    from test_customer_booking_api import confirmation
    from test_staff_moves_api import grant, move
    client, headers, owner, path, root, db = pilot
    saved = dict(client.cookies)
    card = int(path.split('/')[-1])
    setup = '/api/v1/owner/setup'

    def apply(active):
        draft = client.get(setup).json()
        config = draft['configuration']
        config['staff'][0]['active'] = active
        if len(config['staff']) == 1:
            config['staff'].append(dict(config['staff'][0], key='new-other', name='Other'))
            config['services'][0]['staff'].append('new-other')
        updated = client.patch(setup, headers=owner, json={'revision':draft['revision'], 'configuration':config})
        assert updated.status_code == 200
        result = client.post(setup + '/publish', headers=owner, json={'revision':updated.json()['revision'], 'confirm':True})
        assert result.status_code == 200, result.text
        return result.json()['configuration']

    config = apply(True)
    other = config['staff'][1]['key']
    service = config['services'][0]['key']
    token = issue(pilot)
    client.cookies.clear()
    day = date.today() + timedelta(days=7)
    calendar = f'/api/v1/staff/appointments?from_date={day}&to_date_exclusive={day + timedelta(days=1)}'
    guest = root + f'/barbers/{card}/guest'
    query = f'/slots?date={day}&service_id={service}'
    slots = client.get(guest + query).json()
    payload = dict(attempt_key='a'*64, name='Guest', phone=PROFILE['phone'],
                   start_datetime=slots['slots'][0]['start_datetime'], service_ids=[int(service)],
                   confirmation=confirmation(slots))
    assert client.post(guest + '/booking', headers=headers, json=payload).status_code == 201
    original = tuple(db.execute('SELECT * FROM appointments').fetchone())
    joined = accept(pilot, token, receive(pilot, token))
    staff = {**headers, 'X-CSRF-Token':joined.json()['csrf_token']}
    staff_session = dict(client.cookies)

    def switch(cookies):
        client.cookies.clear()
        client.cookies.update(cookies)

    entry = client.get(calendar).json()['appointments'][0]
    assert set(entry) == {'appointment_id','customer_name','start_datetime','end_datetime','service_names','status'}
    switch(saved)
    assert grant(client, owner, True, card).status_code == 204
    switch(staff_session)
    version = client.get(calendar).json()['appointments'][0]['move_version']
    switch(saved)
    assert grant(client, owner, False, card).status_code == 204
    switch(staff_session)
    assert move(client, entry['appointment_id'], staff, version, slots['slots'][4]['start_datetime']).status_code == 403
    switch(saved)
    apply(False)
    switch(staff_session)
    assert client.get(calendar).json()['appointments'] == [entry]
    client.cookies.clear()
    assert client.get(guest + query).status_code == 404
    assert client.get(root + f'/barbers/{other}/guest' + query).status_code == 200
    assert client.post(guest + '/booking', headers=headers, json=dict(payload, attempt_key='b'*64,
        start_datetime=slots['slots'][4]['start_datetime'])).status_code == 404
    assert post(pilot, 'login/verify', email=EMAIL, **receive(pilot)).status_code == 200
    client.cookies.clear()
    pending = receive(pilot)
    switch(saved)
    apply(True)
    assert client.post(path + '/block', headers=owner).status_code == 200
    switch(staff_session)
    assert client.get(calendar).status_code == 401
    client.cookies.clear()
    assert post(pilot, 'login/verify', email=EMAIL, **pending).status_code == 409
    receipt = post(pilot, 'login/code', email=EMAIL)
    assert not client.app.state.staff_email.receive(EMAIL, receipt.json()['challenge'])
    assert client.get(guest + query).status_code == 200
    assert [tuple(row) for row in db.execute('SELECT * FROM appointments')] == [original]


def test_expired_session_and_login_throttling(pilot):
    from datetime import datetime, timedelta, timezone
    from app.core.auth_sessions import InMemorySessionStore
    from app.core.auth_rate_limit import AuthenticationRateLimiter
    client = pilot[0]
    token = issue(pilot)
    client.cookies.clear()
    now = [0]
    state = client.app.state
    state.auth_sessions = InMemorySessionStore(lambda: datetime(2026, 12, 26, tzinfo=timezone.utc) + timedelta(seconds=now[0]))
    state.auth_limiter = AuthenticationRateLimiter(lambda: now[0])
    state.staff_email.clock = lambda: now[0]
    joined = accept(pilot, token, receive(pilot, token))
    assert joined.status_code == 200
    now[0] += 3600
    assert client.get(CALENDAR).status_code == 401
    proof = receive(pilot)
    wrong = dict(proof, code=f"{(int(proof['code'])+1)%1000000:06d}")
    for _ in range(5):
        assert post(pilot, 'login/verify', email=EMAIL, **wrong).status_code == 409
    limited = post(pilot, 'login/verify', email=EMAIL, **proof)
    assert limited.status_code == 429 and limited.headers['Retry-After'] == '300'
    now[0] += 300
    assert post(pilot, 'login/verify', email=EMAIL, **proof).status_code == 409
    fresh = post(pilot, 'login/verify', email=EMAIL, **receive(pilot))
    assert fresh.json()['principal'] == joined.json()['principal']
    assert client.get(CALENDAR).status_code == 200


def test_owner_authority_and_private_delivery(pilot):
    client, headers, owner, path, root, db = pilot
    assert client.post(path, headers=headers, json={'email': EMAIL}).status_code == 403
    assert client.post(path, headers={**owner, 'X-Barbershop-Slug':'other'}, json={'email': EMAIL}).status_code == 404
    token = issue(pilot)
    assert post(pilot, 'invite/code', token=token).status_code == 409
    client.cookies.clear()
    assert client.post(root + '/staff-invite/code', headers={'Origin':headers['Origin']},
                       json={'token':token}).status_code == 403
    assert post(pilot, 'invite/code', token=token, email='other@example.test').status_code == 422
    proof = receive(pilot, token)
    assert accept(pilot, token, {'challenge':proof['challenge']}).status_code == 422
    assert post(pilot, 'login/verify', email=EMAIL, **proof).status_code == 409
    assert not db.execute('SELECT 1 FROM demo_staff_accounts').fetchone()
    joined = accept(pilot, token, proof)
    assert joined.status_code == 200
    assert joined.headers['Cache-Control'] == 'no-store'
    staff = {**headers, 'X-CSRF-Token':joined.json()['csrf_token']}
    assert client.post(path, headers=staff, json={'email':EMAIL}).status_code == 403
    assert client.post(path + '/block', headers=staff).status_code == 403
    assert client.get(CALENDAR).status_code == 200
