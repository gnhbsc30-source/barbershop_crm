"""Owner-only explicit closure and departure, using disposable pilot tenants."""
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient

from test_staff_email import pilot, issue, accept, receive, post, EMAIL, PROFILE, CALENDAR
from test_synthetic_recovery import open_salon
from test_customer_booking_api import confirmation

SETUP = '/api/v1/owner/setup'


def stop(client, headers, card, revision, *, end_work=False, confirm=True):
    return client.post(f'{SETUP}/staff/{card}/stop-bookings', headers=headers,
                       json=dict(revision=revision, confirm=confirm, end_work=end_work))


def switch(client, cookies):
    client.cookies.clear()
    client.cookies.update(cookies)


def add_card(client, owner):
    current = client.get(SETUP).json()
    config = current['configuration']
    config['staff'].append(dict(config['staff'][0], key='new-other', name='Other', active=True))
    config['services'][0]['staff'].append('new-other')
    changed = client.patch(SETUP, headers=owner, json=dict(revision=current['revision'], configuration=config))
    assert changed.status_code == 200, changed.text
    applied = client.post(SETUP+'/publish', headers=owner, json=dict(revision=changed.json()['revision'],confirm=True))
    assert applied.status_code == 200, applied.text
    return applied.json()


def test_departure_last_card_preserves_appointment_and_blocks_stale_page(pilot):
    client, headers, owner, path, root, db = pilot
    owner_session = dict(client.cookies)
    card = int(path.split('/')[-1])
    current = client.get(SETUP).json()
    service = int(current['configuration']['services'][0]['key'])
    token = issue(pilot)
    client.cookies.clear()
    day = date.today() + timedelta(days=7)
    guest = root + f'/barbers/{card}/guest'
    query = f'/slots?date={day}&service_id={service}'
    slots = client.get(guest+query).json()
    payload = dict(attempt_key='a'*64, name='Guest', phone=PROFILE['phone'],
                   start_datetime=slots['slots'][0]['start_datetime'], service_ids=[service],
                   confirmation=confirmation(slots))
    assert client.post(guest+'/booking', headers=headers, json=payload).status_code == 201
    original = [tuple(row) for row in db.execute('SELECT * FROM appointments')]
    original_items = [tuple(row) for row in db.execute('SELECT * FROM appointment_items')]
    joined = accept(pilot, token, receive(pilot, token))
    assert joined.status_code == 200
    staff_headers = {**headers, 'X-CSRF-Token': joined.json()['csrf_token']}
    staff_session = dict(client.cookies)
    assert stop(client, staff_headers, card, current['revision'], end_work=True).status_code == 403
    switch(client, owner_session)
    assert stop(client, owner, card, current['revision'], end_work=True, confirm=False).status_code == 409
    assert stop(client, owner, card, current['revision'], end_work=True).status_code == 200
    state = client.get(SETUP).json()
    assert not state['open'] and not state['configuration']['staff'][0]['active']
    assert client.get(SETUP).status_code == 200
    calendar = client.get(f'/api/v1/owner/appointments?from_date={day}&to_date_exclusive={day+timedelta(days=1)}')
    assert calendar.status_code == 200 and len(calendar.json()['appointments']) == 1
    assert [tuple(row) for row in db.execute('SELECT * FROM appointments')] == original
    assert [tuple(row) for row in db.execute('SELECT * FROM appointment_items')] == original_items
    switch(client, staff_session)
    assert client.get(CALENDAR).status_code == 401
    client.cookies.clear()
    assert client.post(guest+'/booking', headers=headers, json=dict(payload, attempt_key='b'*64,
        start_datetime=slots['slots'][4]['start_datetime'])).status_code in (404,409)
    switch(client, owner_session)
    assert client.post(SETUP+'/publish', headers=owner,
        json=dict(action='open',revision=state['revision'],confirm=True)).json()['error']['code'] == 'SETUP_NO_BOOKABLE_TIME'
    state = add_card(client, owner)
    assert not state['open'] and state['configuration']['staff'][1]['active']
    assert client.post(SETUP+'/publish',headers=owner,json=dict(action='open',revision=state['revision'],confirm=True)).json()['open']
    assert [tuple(row) for row in db.execute('SELECT * FROM appointments')] == original


def test_stop_nonlast_and_two_competing_departures(pilot):
    client, headers, owner, path, root, db = pilot
    state = add_card(client, owner)
    cards = [int(row['key']) for row in state['configuration']['staff']]
    cookies = dict(client.cookies)
    ready = Barrier(2)
    def depart(card):
        # Independent session clients and API transactions, same saved revision.
        parallel = TestClient(client.app, base_url=str(client.base_url), client=('127.0.0.1',12345))
        try:
            parallel.cookies.update(cookies)
            ready.wait(timeout=10)
            return card, stop(parallel,owner,card,state['revision'],end_work=True)
        finally:
            parallel.close()
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(depart,cards))
    assert sorted(r.status_code for _,r in outcomes) == [200,409]
    success = next(r for _,r in outcomes if r.status_code == 200)
    assert success.json()['open']
    stale = next(card for card,r in outcomes if r.status_code == 409)
    result = stop(client,owner,stale,success.json()['revision'],end_work=True)
    assert result.status_code == 200, result.text
    assert not result.json()['open']
    assert not any(row['active'] for row in result.json()['configuration']['staff'])


def test_stop_booking_keeps_account_and_unsaved_draft(pilot):
    client, headers, owner, path, root, db = pilot
    card = int(path.split('/')[-1])
    owner_session = dict(client.cookies)
    token = issue(pilot)
    client.cookies.clear()
    assert accept(pilot,token,receive(pilot,token)).status_code == 200
    staff_session = dict(client.cookies)
    switch(client, owner_session)
    state = client.get(SETUP).json()
    config = state['configuration']
    config['name'] = 'Unpublished name'
    config['staff'][0]['active'] = False
    updated = client.patch(SETUP,headers=owner,json=dict(revision=state['revision'],configuration=config)).json()
    rejected = client.post(SETUP+'/publish',headers=owner,json=dict(revision=updated['revision'],confirm=True))
    assert rejected.status_code == 409 and rejected.json()['error']['code'] == 'SETUP_NO_BOOKABLE_TIME'
    assert client.get(SETUP).json()['open']
    result = stop(client,owner,card,updated['revision'])
    assert result.status_code == 200, result.text
    assert not result.json()['open']
    assert result.json()['configuration']['name'] == 'Unpublished name'
    assert db.execute('SELECT display_name FROM businesses').fetchone()[0] != 'Unpublished name'
    switch(client,staff_session)
    assert client.get(CALENDAR).status_code == 200
    # Pause-only must preserve renewed login too, not merely a cached session.
    client.cookies.clear()
    fresh = post(pilot,'login/verify',email=EMAIL,**receive(pilot))
    assert fresh.status_code == 200 and fresh.json()['principal']['role'] == 'STAFF'
    assert client.get(CALENDAR).status_code == 200


def test_foreign_departure_does_not_touch_other_salon(pilot):
    client, headers, owner, path, root, db = pilot
    original_card = int(path.split('/')[-1])
    _, other_owner, other_card, _ = open_salon(client, headers, 'other@example.test')
    state = client.get(SETUP).json()
    assert stop(client,other_owner,original_card,state['revision'],end_work=True).status_code == 409
    assert client.get(SETUP).json()['open']
    assert db.execute('SELECT is_active FROM staff WHERE id=?',(original_card,)).fetchone()[0] == 1
    assert db.execute('SELECT is_active FROM staff WHERE id=?',(other_card,)).fetchone()[0] == 1


def test_owner_card_departure_keeps_owner_account(pilot):
    from test_synthetic_recovery import sign_in
    client, headers, _, _, _, db = pilot
    answer = sign_in(client,headers,'owner-barber@example.test').json()
    owner = {**headers,'X-CSRF-Token':answer['csrf_token']}
    card = client.post('/api/v1/first-owner/card',headers=owner,
                       json={'provides_services':True,'public_name':'Owner barber'}).json()['staff_id']
    state = client.get(SETUP).json()
    config = state['configuration']
    hours = [{'day': i,'start':'09:00','end':'18:00'} for i in range(7)]
    config.update(name='Owner barber',phone='0505550100',hours=hours)
    config['staff'][0]['hours'] = hours
    config['services'] = [dict(key='new-cut',name='Cut',duration=30,cents=8000,active=True,staff=[str(card)])]
    state = client.patch(SETUP,headers=owner,json=dict(revision=state['revision'],configuration=config)).json()
    state = client.post(SETUP+'/publish',headers=owner,json=dict(revision=state['revision'],confirm=True)).json()
    state = client.post(SETUP+'/publish',headers=owner,json=dict(action='open',revision=state['revision'],confirm=True)).json()
    assert state['open']
    result = stop(client,owner,card,state['revision'],end_work=True)
    assert result.status_code == 200, result.text
    assert not result.json()['open']
    assert client.get(SETUP).status_code == 200
    assert db.execute('SELECT u.is_active FROM users u JOIN staff s ON s.user_id=u.id WHERE s.id=?',(card,)).fetchone()[0] == 1


def test_pending_invites_consumed_and_rollback_on_gate_failure(pilot, monkeypatch):
    from app.db import owner_setup
    from app.services.owner_setup import SetupError
    client, headers, owner, path, root, db = pilot
    card = int(path.split('/')[-1])
    state = client.get(SETUP).json()
    token = issue(pilot)
    def fail(*_):
        raise SetupError('SYNTHETIC_FAILURE')
    with monkeypatch.context() as patch:
        patch.setattr(owner_setup,'set_booking_open',fail)
        result = stop(client,owner,card,state['revision'],end_work=True)
        assert result.status_code == 409
    assert client.get(SETUP).json()['open']
    assert db.execute('SELECT is_active FROM staff WHERE id=?',(card,)).fetchone()[0] == 1
    assert db.execute('SELECT consumed FROM demo_staff_invites').fetchone()[0] == 0
    result = stop(client,owner,card,state['revision'],end_work=True)
    assert not result.json()['open']
    assert db.execute('SELECT consumed FROM demo_staff_invites').fetchone()[0] == 1
    client.cookies.clear()
    assert client.post(root+'/staff-invite/code',headers=headers,json={'token':token}).status_code == 409


def test_temporary_block_of_only_barber_keeps_booking_open(pilot):
    client, headers, owner, path, root, db = pilot
    saved = dict(client.cookies)
    token = issue(pilot)
    client.cookies.clear()
    assert accept(pilot,token,receive(pilot,token)).status_code == 200
    switch(client,saved)
    assert client.post(path+'/block',headers=owner).status_code == 200
    state = client.get(SETUP).json()
    assert state['open'] and state['configuration']['staff'][0]['active']
    card = int(path.split('/')[-1])
    assert client.get(root+f'/barbers/{card}/guest/services').status_code == 200
