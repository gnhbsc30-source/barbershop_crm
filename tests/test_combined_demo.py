from contextlib import nullcontext

import pytest

from app import first_owner_demo
from app.first_owner_demo import create_demo
from fastapi.testclient import TestClient
from test_guest_booking import guest_clock

def test_manager_join_booking_shared_identity(guest_clock):
    from contextlib import closing
    from app.db import database
    from test_customer_booking_api import confirmation
    app, directory, origin = create_demo(test_port=18768)
    try:
        with TestClient(app,base_url=origin,client=('127.0.0.1',12345)) as client:
            h = {'Origin':origin,'X-CSRF-Protection':'1'}
            def enter(email):
                c=client.post('/api/v1/first-owner/code',headers=h,json={'email':email}).json()
                r=client.post('/api/v1/first-owner/verify',headers=h,json={'challenge':c['challenge'],'code':c['synthetic_code']})
                assert r.status_code == 200,r.text
                return r.json()
            with closing(database.open_development_database(app.state.auth_database_path)) as db:
                assert db.execute('SELECT count(*) FROM users').fetchone()[0] == 0
                assert db.execute('SELECT count(*) FROM businesses').fetchone()[0] == 0
            owner=enter('first@example.test')
            slug=owner['target'].split('/')[2]
            headers={**h,'X-CSRF-Token':owner['csrf_token']}
            assert client.post('/api/v1/first-owner/card',headers=headers,json={'provides_services':False}).json()=={'staff_id':None}
            draft=client.get('/api/v1/owner/setup').json()
            config=draft['configuration']
            hours=[{'day':i,'start':'09:00','end':'18:00'} for i in range(7)]
            config.update(name='עסק סינתטי',phone='0505550100',hours=hours)
            config['staff']=[{'key':'new-barber','name':'ספר ראשון','active':True,'hours':hours,'breaks':[]}]
            config['services']=[{'key':'new-cut','name':'תספורת','duration':30,'cents':8000,'active':True,'staff':['new-barber']}]
            saved=client.patch('/api/v1/owner/setup',headers=headers,json={'revision':draft['revision'],'configuration':config}).json()
            assert not saved['open']
            assert client.post('/api/v1/owner/setup/publish',headers=headers,json={'revision':saved['revision'],'confirm':False}).status_code == 409
            opened=client.post('/api/v1/owner/setup/publish',headers=headers,json={'revision':saved['revision'],'confirm':True})
            assert opened.status_code == 200,opened.text
            assert opened.json()['open'] is False
            opened = client.post('/api/v1/owner/setup/publish', headers=headers,
                                 json={'revision': opened.json()['revision'], 'action': 'open', 'confirm': True})
            assert opened.status_code == 200, opened.text
            assert opened.json()['open']
            card=int(opened.json()['configuration']['staff'][0]['key'])
            root=f'/api/v1/public/businesses/{slug}/barbers/{card}/guest'
            invite=client.post(f'/api/v1/owner/staff-invites/{card}',headers=headers)
            assert invite.status_code==200,invite.text
            token=invite.json()['token']
            client.cookies.clear()
            joined=client.post(f'/api/v1/public/businesses/{slug}/staff-invite/accept',headers=h,json={'token':token,'first_name':'Demo','last_name':'Staff','phone':'0500000000','mock_verified':True})
            assert joined.status_code==200,joined.text
            code=joined.json()['access_code']
            assert client.get('/api/v1/auth/me').status_code==200
            client.cookies.clear()
            login=client.post('/api/v1/auth/dev-session',headers=h,json={'access_code':code})
            assert login.status_code==200,login.text
            client.cookies.clear()
            service=int(opened.json()['configuration']['services'][0]['key'])
            slots=client.get(root+f'/slots?date=2027-01-04&service_id={service}').json()
            payload={'attempt_key':'f'*64,'name':'אורח דמו','phone':'0505550101','start_datetime':slots['slots'][0]['start_datetime'],'service_ids':[service],'confirmation':confirmation(slots)}
            booked=client.post(root+'/booking',headers=h,json=payload)
            assert booked.status_code == 201,booked.text
            assert client.post(root+'/booking',headers=h,json=payload).status_code == 201
            with closing(database.open_development_database(app.state.auth_database_path)) as db:
                rows=db.execute('SELECT id,business_id,staff_id FROM appointments').fetchall()
                assert len(rows)==1
                appointment=rows[0]['id']
                assert rows[0]['staff_id']==int(card)
                staff=db.execute('SELECT user_id FROM staff WHERE id=?',(card,)).fetchone()
                assert staff['user_id']!=owner['principal']['owner_user_id']
            enter('first@example.test')
            assert client.get(f'/api/v1/owner/appointments/{appointment}').status_code == 200
            client.cookies.clear()
            assert client.post('/api/v1/auth/dev-session',headers=h,json={'access_code':code}).status_code==200
            calendar=client.get('/api/v1/staff/appointments?from_date=2027-01-04&to_date_exclusive=2027-01-05')
            assert calendar.status_code==200,calendar.text
            entry=calendar.json()['appointments'][0]
            assert str(entry['appointment_id'])==str(appointment)
            assert entry['start_datetime']==payload['start_datetime']
            assert 'move_version' not in entry
            other=enter('other@example.test')
            assert client.get(f'/api/v1/owner/appointments/{appointment}').status_code == 404
            assert client.post('/api/v1/first-owner/card',headers={**h,'X-CSRF-Token':other['csrf_token']},json={'provides_services':False}).json()=={'staff_id':None}
            assert client.get('/api/v1/owner/setup').json()['configuration']['staff']==[]
    finally:
        directory.cleanup()



def test_dynamic_locators_and_identity_revalidation():
    """Committed registration is visible after an earlier lookup; stale identity fails closed."""
    from contextlib import closing
    from app.db import database
    from app.core.tenant_slugs import SLUG
    app, directory, origin = create_demo(test_port=18774)
    try:
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
            headers = {'Origin': origin, 'X-CSRF-Protection': '1'}
            mapping = app.state.tenant_slugs
            assert mapping.get('unknown') is None
            for email in ('one@example.test', 'two@example.test'):
                challenge = client.post('/api/v1/first-owner/code', headers=headers, json={'email': email}).json()
                response = client.post('/api/v1/first-owner/verify', headers=headers,
                    json={'challenge': challenge['challenge'], 'code': challenge['synthetic_code']})
                assert response.status_code == 200
                slug = response.json()['target'].split('/')[2]
                assert SLUG.fullmatch(slug)
                assert mapping.get(slug) == response.json()['principal']['business_id']
                assert client.get('/api/v1/auth/me').status_code == 200
            with closing(database.open_development_database(app.state.auth_database_path)) as db:
                assert db.execute('SELECT count(*) FROM owner_setup').fetchone()[0] == 2
                db.execute('UPDATE users SET is_active=0 WHERE business_id=?', (mapping.get(slug),))
                db.commit()
            assert client.get('/api/v1/auth/me').status_code == 401
    finally:
        directory.cleanup()


def test_synthetic_storage_survives_launcher_restart(tmp_path, monkeypatch, guest_clock):
    import uvicorn
    from test_customer_booking_api import confirmation

    storage = tmp_path / 'synthetic-state'
    calendar_query = '?from_date=2027-01-04&to_date_exclusive=2027-01-05'
    saved_state = {}

    def run(app, *, host, port, access_log, server_header, proxy_headers):
        assert host == '127.0.0.1' and port not in (8000, 8010)
        assert not access_log and not server_header and not proxy_headers
        origin = f'http://{host}:{port}'
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
            headers = {'Origin': origin, 'X-CSRF-Protection': '1'}

            def enter(email):
                client.cookies.clear()
                challenge = client.post('/api/v1/first-owner/code', headers=headers, json={'email': email})
                assert challenge.status_code == 200, challenge.text
                data = challenge.json()
                response = client.post('/api/v1/first-owner/verify', headers=headers, json={
                    'challenge': data['challenge'], 'code': data['synthetic_code'],
                })
                assert response.status_code == 200, response.text
                return response.json()

            def setup(name, owner_headers, *, publish=False):
                draft = client.get('/api/v1/owner/setup').json()
                config = draft['configuration']
                hours = [{'day': day, 'start': '09:00', 'end': '18:00'} for day in range(7)]
                config.update(name=name, phone='0505550100', hours=hours)
                if publish:
                    config['staff'] = [{'key': 'new-barber', 'name': 'Demo Barber', 'active': True,
                                        'hours': hours, 'breaks': []}]
                    config['services'] = [{'key': 'new-cut', 'name': 'Demo Cut', 'duration': 30,
                                           'cents': 8000, 'active': True, 'staff': ['new-barber']}]
                response = client.patch('/api/v1/owner/setup', headers=owner_headers, json={
                    'revision': draft['revision'], 'configuration': config,
                })
                assert response.status_code == 200, response.text
                assert response.json()['open'] is False
                return response.json()

            def calendar(role):
                response = client.get(f'/api/v1/{role}/appointments' + calendar_query)
                assert response.status_code == 200, response.text
                return response.json()['appointments']

            if saved_state:
                assert app is not saved_state['app']
                assert client.get('/api/v1/auth/me').status_code == 401
                draft_owner = enter('draft@example.test')
                assert draft_owner['target'] == saved_state['draft_target']
                assert client.get('/api/v1/owner/setup').json() == saved_state['draft']
                assert calendar('owner') == []

                owner = enter('salon@example.test')
                assert owner['target'] == saved_state['salon_target']
                assert client.get('/api/v1/owner/setup').json() == saved_state['published']
                assert calendar('owner') == saved_state['owner_calendar']

                response = client.post('/api/v1/auth/dev-session', headers=headers,
                                       json={'access_code': saved_state['barber_code']})
                assert response.status_code == 200, response.text
                assert calendar('staff') == saved_state['staff_calendar']
                return

            draft_owner = enter('draft@example.test')
            owner_headers = {**headers, 'X-CSRF-Token': draft_owner['csrf_token']}
            draft = setup('Unfinished synthetic draft', owner_headers)

            owner = enter('salon@example.test')
            owner_headers = {**headers, 'X-CSRF-Token': owner['csrf_token']}
            slug = owner['target'].split('/')[2]
            assert slug != draft_owner['target'].split('/')[2]
            salon = setup('Published synthetic salon', owner_headers, publish=True)
            response = client.post('/api/v1/owner/setup/publish', headers=owner_headers,
                                   json={'revision': salon['revision'], 'confirm': True})
            assert response.status_code == 200, response.text
            assert response.json()['open'] is False
            response = client.post('/api/v1/owner/setup/publish', headers=owner_headers,
                                   json={'revision': response.json()['revision'], 'action': 'open', 'confirm': True})
            assert response.status_code == 200, response.text
            published = client.get('/api/v1/owner/setup').json()
            assert published['open'] is True
            barber = int(published['configuration']['staff'][0]['key'])
            assert published['booking_stop_supported_staff_keys'] == [str(barber)]
            service = int(published['configuration']['services'][0]['key'])
            invite = client.post(f'/api/v1/owner/staff-invites/{barber}', headers=owner_headers)
            assert invite.status_code == 200, invite.text
            client.cookies.clear()
            joined = client.post(f'/api/v1/public/businesses/{slug}/staff-invite/accept', headers=headers, json={
                'token': invite.json()['token'], 'first_name': 'Demo', 'last_name': 'Barber',
                'phone': '0500000000', 'mock_verified': True,
            })
            assert joined.status_code == 200, joined.text
            barber_code = joined.json()['access_code']

            client.cookies.clear()
            root = f'/api/v1/public/businesses/{slug}/barbers/{barber}/guest'
            quote = client.get(root + f'/slots?date=2027-01-04&service_id={service}')
            assert quote.status_code == 200, quote.text
            start = quote.json()['slots'][0]['start_datetime']
            booked = client.post(root + '/booking', headers=headers, json={
                'attempt_key': 'a' * 64, 'name': 'Synthetic Guest', 'phone': '0505550101',
                'start_datetime': start, 'service_ids': [service], 'confirmation': confirmation(quote.json()),
            })
            assert booked.status_code == 201, booked.text

            salon_owner = enter('salon@example.test')
            assert salon_owner['target'] == f'/b/{slug}/owner/dashboard'
            # The legacy invite acceptance linked this card to a STAFF
            # identity. Only the runtime booking-only-stop eligibility
            # changes. Everything persisted before the join must be intact.
            post_join = client.get('/api/v1/owner/setup').json()
            assert post_join == {**published, 'booking_stop_supported_staff_keys': []}
            owner_entry, = owner_calendar = calendar('owner')
            assert owner_entry['start_datetime'] == start
            assert int(owner_entry['staff_id']) == barber
            client.cookies.clear()
            login = client.post('/api/v1/auth/dev-session', headers=headers, json={'access_code': barber_code})
            assert login.status_code == 200, login.text
            staff_entry, = staff_calendar = calendar('staff')
            assert staff_entry['appointment_id'] == owner_entry['appointment_id']
            assert staff_entry['start_datetime'] == start
            saved_state.update(app=app, draft_target=draft_owner['target'], draft=draft,
                               salon_target=salon_owner['target'], published=post_join,
                               barber_code=barber_code, owner_calendar=owner_calendar,
                               staff_calendar=staff_calendar)

    monkeypatch.setattr(uvicorn, 'run', run)
    monkeypatch.setattr(first_owner_demo, '_loopback_port', lambda: 18768)
    first_owner_demo.main(['--create-storage', str(storage)])
    assert saved_state
    first_owner_demo.main(['--storage', str(storage)])


def test_launcher_default_storage_is_temporary(monkeypatch):
    import uvicorn

    paths = []

    def run(app, **options):
        path = app.state.first_owner_database
        assert path.is_file()
        paths.append(path)

    monkeypatch.setattr(uvicorn, 'run', run)
    monkeypatch.setattr(first_owner_demo, '_loopback_port', lambda: 18768)
    first_owner_demo.main([])
    path, = paths
    assert not path.parent.exists()


@pytest.mark.parametrize('problem', [
    'existing', 'missing', 'unmarked', 'extra-file', 'unsafe-journal', 'linked-directory',
    'linked-parent', 'linked-database', 'linked-marker', 'replaced-database', 'wrong-marker', 'in-use',
])
def test_launcher_refuses_ambiguous_storage(tmp_path, monkeypatch, capsys, problem):
    import uvicorn

    storage = tmp_path / 'state'
    db = storage / first_owner_demo.DATABASE_NAME
    marker = storage / first_owner_demo.MARKER_NAME
    monkeypatch.setattr(first_owner_demo, '_loopback_port', lambda: 18768)

    if problem not in {'missing', 'unmarked'}:
        monkeypatch.setattr(uvicorn, 'run', lambda *args, **kwargs: None)
        first_owner_demo.main(['--create-storage', str(storage)])

    def fail_if_served(*args, **kwargs):
        pytest.fail('An invalid storage directory reached the server')

    monkeypatch.setattr(uvicorn, 'run', fail_if_served)
    args = ['--storage', str(storage)]
    if problem == 'existing':
        args[0] = '--create-storage'
    elif problem == 'unmarked':
        storage.mkdir(mode=0o700)
        db.write_bytes(b'unrelated data')
    elif problem == 'extra-file':
        # An unrelated file is invalid even when privately owned. Do not use
        # a rollback journal here: a private, nonhot journal can be genuine
        # SQLite crash residue, including one with a zero-length header.
        extra = storage / 'unrelated.tmp'
        extra.write_bytes(b'unrelated synthetic file')
        extra.chmod(0o600)
    elif problem == 'unsafe-journal':
        journal = storage / (db.name + '-journal')
        journal.write_bytes(b'')
        journal.chmod(0o644)
    elif problem in {'linked-directory', 'linked-parent'}:
        link = tmp_path / 'link'
        link.symlink_to(storage if problem == 'linked-directory' else tmp_path, target_is_directory=True)
        args[1] = str(link if problem == 'linked-directory' else link / storage.name)
    elif problem in {'linked-database', 'linked-marker'}:
        target = db if problem == 'linked-database' else marker
        moved = tmp_path / target.name
        target.rename(moved)
        target.symlink_to(moved)
    elif problem == 'replaced-database':
        original = tmp_path / db.name
        db.rename(original)
        db.write_bytes(original.read_bytes())
        db.chmod(0o600)
    elif problem == 'wrong-marker':
        identity, _, kind = marker.read_text().split()
        marker.write_text(f'{identity} {"0" * 64} {kind}\n')

    def contents():
        return {item.name: item.read_bytes() for item in storage.iterdir()} if storage.exists() else None

    def modes():
        return {item.name: item.lstat().st_mode for item in storage.iterdir()} if storage.exists() else None

    before = contents()
    before_modes = modes()
    active = first_owner_demo._durable_database(storage, create=False) if problem == 'in-use' else nullcontext()
    with active, pytest.raises(SystemExit, match='2'):
        first_owner_demo.main(args)
    error = capsys.readouterr().err
    assert 'Synthetic storage refused' in error
    if problem == 'extra-file':
        assert 'Storage has missing or unexpected files' in error
    elif problem == 'unsafe-journal':
        assert 'Expected a private, locally owned file: ' + journal.name in error
    assert contents() == before
    assert modes() == before_modes


def test_internal_bookings_and_moves_before_opening_and_during_pause(guest_clock):
    from test_owner_appointments_api import booking_body, move

    app, directory, origin = create_demo(test_port=18776)
    with directory, TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
        public = {'Origin': origin, 'X-CSRF-Protection': '1'}
        email = 'cutover@example.test'
        challenge = client.post('/api/v1/first-owner/code', headers=public, json={'email': email}).json()
        owner = client.post('/api/v1/first-owner/verify', headers=public, json={
            'challenge': challenge['challenge'], 'code': challenge['synthetic_code']}).json()
        slug = owner['target'].split('/')[2]
        headers = {**public, 'X-CSRF-Token': owner['csrf_token']}
        root = '/api/v1/owner'
        assert client.post('/api/v1/first-owner/card', headers=headers,
                           json={'provides_services': False}).status_code == 200
        draft = client.get(root+'/setup').json()
        assert draft['requires_apply'] and not draft['open']
        hours = [{'day': day, 'start': '09:00', 'end': '18:00'} for day in range(7)]
        config = draft['configuration']
        config.update(name='Synthetic', phone='0505550100', hours=hours,
                      staff=[dict(key='new-barber', name='Demo', active=True, hours=hours, breaks=[])],
                      services=[dict(key='new-cut', name='Cut', duration=30, cents=8000,
                                     active=True, staff=['new-barber'])])
        saved = client.patch(root+'/setup', headers=headers, json={
            'revision': draft['revision'], 'configuration': config}).json()

        def change(state, action):
            response = client.post(root+'/setup/publish', headers=headers, json={
                'action': action, 'revision': state['revision'], 'confirm': True})
            assert response.status_code == 200, response.text
            return response.json()

        applied = change(saved, 'apply')
        assert applied == client.get(root+'/setup').json()
        assert not applied['open'] and not applied['requires_apply']
        staff = int(applied['configuration']['staff'][0]['key'])
        service = int(applied['configuration']['services'][0]['key'])
        invite = client.post(f'{root}/staff-invites/{staff}', headers=headers).json()
        owner_cookies = dict(client.cookies)
        client.cookies.clear()
        joined = client.post(f'/api/v1/public/businesses/{slug}/staff-invite/accept', headers=public,
                             json=dict(token=invite['token'], first_name='Demo', last_name='Staff',
                                       phone='0500000000', mock_verified=True))
        assert joined.status_code == 200
        staff_cookies = dict(client.cookies)
        client.cookies.clear()
        client.cookies.update(owner_cookies)

        def verify(appointment, start):
            for role, cookies in [('staff', staff_cookies), ('owner', owner_cookies)]:
                client.cookies.clear()
                client.cookies.update(cookies)
                entries = client.get(f'/api/v1/{role}/appointments?from_date=2027-01-04&to_date_exclusive=2027-01-05').json()['appointments']
                entry, = [item for item in entries if item['appointment_id'] == appointment]
                assert entry['start_datetime'] == start and entry['status'] == 'BOOKED'
                assert 'Promised' in str(entry) and 'Cut' in str(entry)

        def manual(time):
            slot = dict(staff_id=staff, start_datetime='2027-01-04T'+time, service_ids=[service])
            body = booking_body(client, headers, slot=slot, customer={'type':'NEW', 'name':'Promised'})
            booked = client.post(root+'/appointments', headers=headers, json=body)
            assert booked.status_code == 201, booked.text
            assert booked.json()['total_price'] == '80.00'
            verify(booked.json()['appointment_id'], slot['start_datetime'])
            return booked

        first = manual('11:00:00')
        target = '2027-01-04T12:00:00'
        moved = move(client, first, headers, {'start_datetime': target})
        assert moved.status_code == 200 and moved.json()['total_price'] == '80.00'
        verify(first.json()['appointment_id'], target)
        paused = change(change(applied, 'open'), 'pause')
        manual('14:00:00')
        verify(first.json()['appointment_id'], target)
        assert change(paused, 'open')['open']
