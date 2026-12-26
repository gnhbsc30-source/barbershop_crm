"""Opt-in synthetic staff identity and appointment view coexist without sharing authority."""
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.db.database import open_development_database
from app.first_owner_demo import create_demo
from test_customer_booking_api import confirmation
from test_guest_booking import guest_clock
from test_guest_view import API, MOBILE, authorize, read
from test_staff_email import EMAIL
from test_synthetic_recovery import open_salon

DAY = '2027-01-04'
CALENDAR = '?from_date=' + DAY + '&to_date_exclusive=2027-01-05'


@pytest.fixture(params=[(False, False), (True, False), (False, True), (True, True)],
                ids=['disabled', 'staff-only', 'guest-only', 'both'])
def flags(request, guest_clock):
    staff, guest = request.param
    inbox = []
    options = {}
    if staff:
        options['staff_email'] = True
    if guest:
        options['guest_mobile'] = lambda phone, code: inbox.append((phone, code))
    app, directory, origin = create_demo(test_port=18780, **options)
    with directory, TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
        headers = {'Origin': origin, 'X-CSRF-Protection': '1'}
        client.headers.update(headers)
        yield client, headers, staff, guest, inbox


def booking(client, root, service, key='a', slot_index=0):
    reply = client.get(root + f'/slots?date={DAY}&service_id={service}')
    assert reply.status_code == 200
    slots = reply.json()
    data = {'attempt_key': key*64, 'name': 'Integrated guest', 'phone': MOBILE,
            'start_datetime': slots['slots'][slot_index]['start_datetime'], 'service_ids': [int(service)],
            'confirmation': confirmation(slots)}
    result = client.post(root + '/booking', json=data)
    assert result.status_code == 201, result.text
    return data, result.json()


def test_independent_opt_ins(flags):
    client, headers, staff, guest, inbox = flags
    slug, owner, card, service = open_salon(client, headers, 'integrated@example.test')
    public = f'/api/v1/public/businesses/{slug}'
    root = public + f'/barbers/{card}/guest'
    issue = f'/api/v1/owner/staff-invites/{card}'
    assert client.get(public).json().get('staff_email', False) is staff
    reply = client.post(issue, headers=owner, json={})
    assert reply.status_code == (422 if staff else 200)
    if staff:
        reply = client.post(issue, headers=owner, json={'email': EMAIL})
        assert reply.status_code == 200
    token = reply.json()['token']
    client.cookies.clear()
    challenge = client.post(public + '/staff-invite/code', json={'token': token})
    assert challenge.status_code == (200 if staff else 404)
    if staff:
        assert set(challenge.json()) == {'challenge'}
        assert client.app.state.staff_email.receive(EMAIL, challenge.json()['challenge'])
    assert client.get(root + '/services').json().get('synthetic_mobile') == (MOBILE if guest else None)
    # Routes that are not opted in cannot be invoked, even with syntactically valid inputs.
    assert client.post(API + '/start', json={'link': 'f'*64}).status_code == (403 if guest else 404)
    data, receipt = booking(client, root, service)
    assert set(receipt) == ({'start_datetime', 'synthetic_view_link'} if guest else {'start_datetime'})
    assert client.post(root + '/resolve', json={'attempt_key': data['attempt_key']}).json() == {
        'start_datetime': data['start_datetime']}
    assert client.get('/api/v1/auth/me').status_code == 401
    assert not inbox
    with closing(open_development_database(client.app.state.auth_database_path)) as db:
        # Neither opt-in creates a staff identity; nor is a guest implicitly registered.
        assert db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
        assert db.execute('SELECT customer_type FROM customers').fetchone()[0] == 'GUEST'
        assert db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0] == 1


@pytest.fixture
def integrated(guest_clock):
    inbox = []
    app, directory, origin = create_demo(test_port=18781, staff_email=True,
                                        guest_mobile=lambda phone, code: inbox.append((phone, code)))
    with directory, TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as owner:
        headers = {'Origin': origin, 'X-CSRF-Protection': '1'}
        owner.headers.update(headers)
        slug, credentials, card, service = open_salon(owner, headers, 'owner@example.test')
        yield owner, headers, slug, credentials, card, service, inbox


def test_staff_guest_owner_boundaries(integrated):
    owner, headers, slug, credentials, card, service, inbox = integrated
    app = owner.app
    def independent():
        client = TestClient(app, base_url=str(owner.base_url), client=('127.0.0.1', 12345))
        client.headers.update(headers)
        return closing(client)
    public = f'/api/v1/public/businesses/{slug}'
    with independent() as other, independent() as staff, independent() as guest:
        foreign, foreign_owner, foreign_card, foreign_service = open_salon(other, headers, 'foreign@example.test')
        foreign_public = f'/api/v1/public/businesses/{foreign}'
        # Owner cannot issue an invitation against a staff card in another salon.
        assert owner.post(f'/api/v1/owner/staff-invites/{foreign_card}', headers=credentials,
                          json={'email': EMAIL}).status_code == 409
        invite = owner.post(f'/api/v1/owner/staff-invites/{card}', headers=credentials, json={'email': EMAIL})
        assert invite.status_code == 200
        token = invite.json()['token']
        assert staff.post(foreign_public + '/staff-invite/code', json={'token': token}).status_code == 409
        challenge = staff.post(public + '/staff-invite/code', json={'token': token})
        assert challenge.status_code == 200
        assert set(challenge.json()) == {'challenge'}
        proof = challenge.json()['challenge']
        code = app.state.staff_email.receive(EMAIL, proof)
        assert code and app.state.staff_email.receive('foreign@example.test', proof) is None
        # Even the same contact number must not turn the guest into the staff account.
        profile = {'token': token, 'challenge': proof, 'code': code, 'first_name': 'Demo',
                   'last_name': 'Staff', 'phone': MOBILE}
        accepted = staff.post(public + '/staff-invite/accept', json=profile)
        assert accepted.status_code == 200, accepted.text
        principal = accepted.json()['principal']
        assert principal['role'] == 'STAFF'
        assert staff.get('/api/v1/staff/appointments' + CALENDAR).json()['appointments'] == []
        assert staff.get('/api/v1/owner/staff-invites').status_code == 403
        assert staff.get('/api/v1/auth/tenant-context/' + foreign).status_code == 404
        assert staff.delete('/api/v1/auth/session', headers={'X-CSRF-Token': accepted.json()['csrf_token']}).status_code == 204
        challenge = staff.post(public + '/staff-login/code', json={'email': EMAIL}).json()['challenge']
        logged = staff.post(public + '/staff-login/verify', json={'email': EMAIL, 'challenge': challenge,
                    'code': app.state.staff_email.receive(EMAIL, challenge)})
        assert logged.status_code == 200 and logged.json()['principal'] == principal

        links = owner.get('/api/v1/owner/booking-links').json()['staff']
        assert any(str(item['staff_id']) == str(card) for item in links)
        root = public + f'/barbers/{card}/guest'
        data, receipt = booking(guest, root, service)
        link = receipt['synthetic_view_link'].split('/guest-view#')[1]
        assert guest.get('/api/v1/auth/me').status_code == 401
        assert guest.post(API+'/start', json={'link': data['attempt_key']}).status_code == 403
        assert guest.post(root+'/booking', json=data).json() == {'start_datetime': data['start_datetime']}
        proof = authorize(guest, inbox, link)
        response = read(guest, proof)
        assert response.status_code == 200
        assert response.json() == {'business': 'Synthetic recovery', 'barber': 'Demo staff',
                                   'services': ['Demo haircut'], 'start_datetime': data['start_datetime'],
                                   'total_price': '80.00', 'total_duration_minutes': 30}
        assert guest.get('/api/v1/staff/appointments' + CALENDAR).status_code == 401
        assert guest.get('/api/v1/owner/staff-invites').status_code == 401
        assert guest.get('/api/v1/customer/appointments').status_code == 401
        assert staff.post(API+'/read', headers=proof, json={}).status_code == 403
        assert owner.post(API+'/read', headers=proof, json={}).status_code == 403
        entry = staff.get('/api/v1/staff/appointments' + CALENDAR).json()['appointments']
        assert len(entry) == 1 and entry[0]['start_datetime'] == data['start_datetime']
        assert set(entry[0]) == {'appointment_id', 'customer_name', 'start_datetime', 'end_datetime', 'service_names', 'status'}
        appointment = entry[0]['appointment_id']
        assert owner.get(f'/api/v1/owner/appointments/{appointment}').status_code == 200
        assert other.get(f'/api/v1/owner/appointments/{appointment}').status_code == 404

        # A foreign guest link replaces the appointment-view authority, not the
        # staff identity or owner session. Both salons can have identical contact details.
        foreign_root = foreign_public + f'/barbers/{foreign_card}/guest'
        foreign_data, foreign_receipt = booking(guest, foreign_root, foreign_service, key='b', slot_index=4)
        assert foreign_data['start_datetime'] != data['start_datetime']
        foreign_proof = authorize(guest, inbox, foreign_receipt['synthetic_view_link'].split('/guest-view#')[1])
        foreign_view = read(guest, foreign_proof)
        assert foreign_view.status_code == 200
        assert foreign_view.json() == {**response.json(), 'start_datetime': foreign_data['start_datetime']}
        assert read(guest, proof).status_code == 403
        assert guest.post(API+'/read', headers=foreign_proof, json={'appointment_id': appointment}).status_code == 422
        assert staff.get('/api/v1/staff/appointments' + CALENDAR).json()['appointments'] == entry
        assert owner.get('/api/v1/auth/me').json()['principal']['role'] == 'OWNER'
        with closing(open_development_database(app.state.auth_database_path)) as db:
            assert db.execute('SELECT COUNT(*) FROM demo_staff_accounts').fetchone()[0] == 1
            assert db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0] == 2
            assert [row[0] for row in db.execute('SELECT customer_type FROM customers')] == ['GUEST', 'GUEST']
