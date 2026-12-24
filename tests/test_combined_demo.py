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
