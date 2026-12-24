"""FIRST OWNER starts with an empty generated database, never seeded identities."""
from app.first_owner_demo import create_demo
from fastapi.testclient import TestClient


def test_signup_resume_and_manager_only():
    app, directory, origin = create_demo(test_port=18767)
    try:
        with TestClient(app, base_url=origin, client=('127.0.0.1', 12345)) as client:
            headers = {'Origin': origin, 'X-CSRF-Protection': '1'}
            def enter():
                challenge = client.post('/api/v1/first-owner/code', headers=headers, json={'email':'owner@example.test'}).json()
                return client.post('/api/v1/first-owner/verify', headers=headers, json={'challenge':challenge['challenge'],'code':challenge['synthetic_code']})
            first = enter()
            assert first.status_code == 200, first.text
            saved = first.json()
            client.delete('/api/v1/auth/session', headers={**headers,'X-CSRF-Token':saved['csrf_token']})
            again = enter().json()
            assert again['principal'] == saved['principal']
            setup = client.get('/api/v1/owner/setup').json()
            assert setup['open'] is False
            assert setup['configuration']['staff'] == []
            h = {**headers,'X-CSRF-Token':again['csrf_token']}
            card = {'provides_services': True, 'public_name':'ספר דמו'}
            one = client.post('/api/v1/first-owner/card',headers=h,json=card)
            two = client.post('/api/v1/first-owner/card',headers=h,json=card)
            assert one.status_code == two.status_code == 200
            assert one.json() == two.json()
            assert type(one.json()['staff_id']) is int
            assert client.get('/api/v1/first-owner/card').json()['staff_id'] == one.json()['staff_id']
            assert len(client.get('/api/v1/owner/setup').json()['configuration']['staff']) == 1
    finally:
        directory.cleanup()


def test_explicit_open_guest_booking_and_foreign_owner(guest_clock):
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
            card=client.post('/api/v1/first-owner/card',headers=headers,json={'provides_services':True,'public_name':'ספר ראשון'}).json()['staff_id']
            root=f'/api/v1/public/businesses/{slug}/barbers/{card}/guest'
            # The owner's card is inactive until publication, so its public link is unavailable.
            assert client.get(root+'/services').status_code == 404
            draft=client.get('/api/v1/owner/setup').json()
            config=draft['configuration']
            hours=[{'day':i,'start':'09:00','end':'18:00'} for i in range(7)]
            config.update(name='עסק סינתטי',phone='0505550100',hours=hours)
            config['staff'][0]['hours']=hours
            config['services']=[{'key':'new-cut','name':'תספורת','duration':30,'cents':8000,'active':True,'staff':[str(card)]}]
            saved=client.patch('/api/v1/owner/setup',headers=headers,json={'revision':draft['revision'],'configuration':config}).json()
            assert not saved['open']
            assert client.post('/api/v1/owner/setup/publish',headers=headers,json={'revision':saved['revision'],'confirm':False}).status_code == 409
            opened=client.post('/api/v1/owner/setup/publish',headers=headers,json={'revision':saved['revision'],'confirm':True})
            assert opened.status_code == 200,opened.text
            assert opened.json()['open'] is False
            endpoint = '/api/v1/owner/setup/publish'
            applied = client.get('/api/v1/owner/setup').json()
            assert applied == opened.json()
            assert client.get(root+'/services').status_code == 409
            assert client.post(endpoint, headers=headers, json={
                'action':'open', 'revision':applied['revision'], 'confirm':False}).status_code == 409
            opened = client.post('/api/v1/owner/setup/publish', headers=headers,
                                 json={'revision': opened.json()['revision'], 'action': 'open', 'confirm': True})
            assert opened.status_code == 200, opened.text
            assert opened.json()['open']
            service=int(opened.json()['configuration']['services'][0]['key'])
            slots=client.get(root+f'/slots?date=2027-01-04&service_id={service}').json()
            payload={'attempt_key':'f'*64,'name':'אורח דמו','phone':'0505550101','start_datetime':slots['slots'][0]['start_datetime'],'service_ids':[service],'confirmation':confirmation(slots)}
            booked=client.post(root+'/booking',headers=h,json=payload)
            assert booked.status_code == 201,booked.text
            assert client.post(root+'/booking',headers=h,json=payload).status_code == 201
            pause = {'revision':opened.json()['revision'], 'action':'pause', 'confirm':True}
            paused = client.post(endpoint, headers=headers, json=pause).json()
            assert not paused['open']
            assert client.post(endpoint, headers=headers, json=pause).status_code == 409
            stale = {**payload, 'attempt_key':'a'*64, 'start_datetime':slots['slots'][-1]['start_datetime']}
            denied = client.post(root+'/booking',headers=h,json=stale)
            assert denied.status_code == 409 and denied.json()['error']['code'] == 'CUSTOMER_BOOKING_NOT_OPEN'
            assert client.post(root+'/resolve',headers=h,json={'attempt_key':payload['attempt_key']}).json() == booked.json()
            assert client.post(root+'/booking',headers=h,json=payload).status_code == 201
            saved = client.patch('/api/v1/owner/setup', headers=headers, json={
                'revision':paused['revision'], 'configuration':paused['configuration']}).json()
            assert not saved['open']
            applied = client.post(endpoint, headers=headers, json={'revision':saved['revision'], 'confirm':True}).json()
            assert not applied['open']
            reopened = client.post(endpoint, headers=headers, json={
                'revision':applied['revision'], 'action':'open', 'confirm':True})
            assert reopened.json()['open']
            assert client.get(root+'/services').status_code == 200
            with closing(database.open_development_database(app.state.auth_database_path)) as db:
                rows=db.execute('SELECT id,business_id,staff_id FROM appointments').fetchall()
                assert len(rows)==1
                appointment=rows[0]['id']
                assert rows[0]['staff_id']==int(card)
                staff=db.execute('SELECT user_id FROM staff WHERE id=?',(card,)).fetchone()
                assert staff['user_id']==owner['principal']['owner_user_id']
            assert client.get(f'/api/v1/owner/appointments/{appointment}').status_code == 200
            other=enter('other@example.test')
            assert client.get(f'/api/v1/owner/appointments/{appointment}').status_code == 404
            assert client.post('/api/v1/first-owner/card',headers={**h,'X-CSRF-Token':other['csrf_token']},json={'provides_services':False}).json()=={'staff_id':None}
            assert client.get('/api/v1/owner/setup').json()['configuration']['staff']==[]
    finally:
        directory.cleanup()


from test_guest_booking import guest_clock


def test_code_guards_and_concurrent_registration():
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from app.db import database
    app,directory,origin=create_demo(test_port=18769)
    h={'Origin':origin,'X-CSRF-Protection':'1'}
    try:
        with TestClient(app,base_url=origin,client=('127.0.0.1',12345)) as c:
            assert c.post('/api/v1/first-owner/code',json={'email':'owner@example.test'}).status_code==403
            assert c.post('/api/v1/first-owner/code',headers=h,json={'email':'someone@real.invalid'}).status_code==422
            challenges=[c.post('/api/v1/first-owner/code',headers=h,json={'email':'same@example.test'}).json() for _ in range(3)]
            wrong=challenges.pop()
            wrong_payload={'challenge':wrong['challenge'],'code':'000000' if wrong['synthetic_code']!='000000' else '111111'}
            assert c.post('/api/v1/first-owner/verify',headers=h,json=wrong_payload).status_code==401
            def verify(challenge):
                return c.post('/api/v1/first-owner/verify',headers=h,json={'challenge':challenge['challenge'],'code':challenge['synthetic_code']})
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(verify,challenges))
            assert [r.status_code for r in responses]==[200,200]
            assert responses[0].json()['principal']==responses[1].json()['principal']
            assert verify(challenges[0]).status_code==401
            with closing(database.open_development_database(app.state.auth_database_path)) as db:
                assert db.execute('SELECT count(*) FROM businesses').fetchone()[0]==1
                assert db.execute('SELECT count(*) FROM users').fetchone()[0]==1
                assert db.execute('SELECT count(*) FROM owner_setup').fetchone()[0]==1
    finally:
        directory.cleanup()


def test_expired_code_and_card_csrf_and_stale_setup(monkeypatch):
    from app.api import first_owner
    app,directory,origin=create_demo(test_port=18772)
    h={'Origin':origin,'X-CSRF-Protection':'1'}
    try:
        with TestClient(app,base_url=origin,client=('127.0.0.1',12345)) as c:
            now=[100.0]
            monkeypatch.setattr(first_owner,'monotonic',lambda:now[0])
            def challenge():
                return c.post('/api/v1/first-owner/code',headers=h,json={'email':'expire@example.test'}).json()
            def verify(code):
                return c.post('/api/v1/first-owner/verify',headers=h,json={'challenge':code['challenge'],'code':code['synthetic_code']})
            expired=challenge()
            now[0]+=301
            assert verify(expired).status_code==401
            owner=verify(challenge()).json()
            before=c.get('/api/v1/owner/setup').json()
            payload={'provides_services':True,'public_name':'שם מכוון'}
            assert c.post('/api/v1/first-owner/card',headers=h,json=payload).status_code==403
            headers={**h,'X-CSRF-Token':owner['csrf_token']}
            assert c.post('/api/v1/first-owner/card',headers=headers,json={**payload,'public_name':''}).status_code==422
            assert c.post('/api/v1/first-owner/card',headers={**headers,'X-Barbershop-Slug':'foreign'},json=payload).status_code==404
            first=c.post('/api/v1/first-owner/card',headers=headers,json=payload)
            assert first.status_code==200
            assert c.post('/api/v1/first-owner/card',headers=headers,json=payload).json()==first.json()
            assert c.patch('/api/v1/owner/setup',headers=headers,json={'revision':before['revision'],'configuration':before['configuration']}).status_code==409
            public=c.get('/api/v1/public/businesses/'+owner['target'].split('/')[2])
            assert 'expire' not in public.text and 'שם מכוון' not in public.text
    finally:
        directory.cleanup()
