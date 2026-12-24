"""JOIN-01–04 defensive normal-flow checks, synthetic temporary DB only."""
from contextlib import closing
import pytest
from app.db import database
from app.services import staff_invites
from test_auth_api import client, http_data, execute, login, LOGIN_HEADERS

ROOT='/api/v1/owner/staff-invites'
PUBLIC='/api/v1/public/businesses/demo/staff-invite'

@pytest.fixture
def enabled(http_data,monkeypatch):
    monkeypatch.setenv('BARBERSHOP_DEV_SLUGS','{"demo":1}')
    monkeypatch.setenv('BARBERSHOP_SYNTHETIC_STAFF_JOIN_SLUG','demo')


def owner(client,http_data):
    response=login(client,http_data[2]['OWNER'])
    assert response.status_code==200
    return {'Origin':LOGIN_HEADERS['Origin'],'X-CSRF-Token':response.json()['csrf_token']}


def payload(token,**extra):
    return dict(token=token,first_name='Demo',last_name='Barber',phone='0500000000',email='',mock_verified=True,**extra)


def test_new_membership_then_regular_sign_in(enabled,client,http_data):
    headers=owner(client,http_data)
    before=client.get('/api/v1/owner/appointments?date_from=2027-01-04&date_to=2027-01-04').content
    cards=client.get(ROOT).json()['staff']
    card=cards[0]['staff_id']
    with closing(database.open_development_database(http_data[0])) as db:
        public_before=tuple(db.execute('SELECT name,phone,email FROM staff WHERE id=?',(card,)).fetchone())
    token=client.post(f'{ROOT}/{card}',headers=headers).json()['token']
    with closing(database.open_development_database(http_data[0])) as db:
        assert token not in str([tuple(r) for r in db.execute('SELECT * FROM demo_staff_invites')])
    assert client.post(PUBLIC,json={'token':token},headers=LOGIN_HEADERS).status_code==409
    client.cookies.clear()
    assert client.post(PUBLIC,json={'token':token},headers=LOGIN_HEADERS).status_code==200
    response=client.post(PUBLIC+'/accept',json=payload(token),headers=LOGIN_HEADERS)
    assert response.status_code==200,response.text
    code=response.json()['access_code']
    assert response.json()['session']['principal']['role']=='STAFF'
    assert client.get('/api/v1/auth/me').status_code==200
    calendar=client.get('/api/v1/staff/appointments?from_date=2027-01-04&to_date_exclusive=2027-01-05')
    assert calendar.status_code==200,calendar.text
    assert calendar.json()['appointments']==[]
    assert client.get(ROOT).status_code==403
    csrf=response.json()['session']['csrf_token']
    assert client.delete('/api/v1/auth/session',headers={'Origin':LOGIN_HEADERS['Origin'],'X-CSRF-Token':csrf}).status_code==204
    assert client.post(PUBLIC+'/accept',json=payload(token),headers=LOGIN_HEADERS).status_code==409
    assert login(client,code).status_code==200
    with closing(database.open_development_database(http_data[0])) as db:
        row=db.execute('SELECT user_id,email FROM staff WHERE id=?',(card,)).fetchone()
        assert row['user_id'] is not None and row['email'] is None
        assert tuple(db.execute('SELECT name,phone,email FROM staff WHERE id=?',(card,)).fetchone())==public_before
        private=db.execute('SELECT * FROM demo_staff_accounts').fetchone()
        assert (private['first_name'],private['last_name'],private['phone'],private['email'])==('Demo','Barber','0500000000',None)
    headers=owner(client,http_data)
    assert client.get('/api/v1/owner/appointments?date_from=2027-01-04&date_to=2027-01-04').content==before

@pytest.mark.parametrize('kind',['revoke','reissue','expired'])
def test_unavailable_invite(enabled,client,http_data,kind):
    headers=owner(client,http_data)
    card=client.get(ROOT).json()['staff'][0]['staff_id']
    token=client.post(f'{ROOT}/{card}',headers=headers).json()['token']
    if kind=='expired':
        execute(http_data[0],'UPDATE demo_staff_invites SET expires=0')
    else:
        assert client.post(f'{ROOT}/{card}'+('/revoke' if kind=='revoke' else ''),headers=headers).status_code==200
    client.cookies.clear()
    assert client.post(PUBLIC+'/accept',json=payload(token),headers=LOGIN_HEADERS).status_code==409
    with closing(database.open_development_database(http_data[0])) as db:
        assert db.execute('SELECT user_id FROM staff WHERE id=?',(card,)).fetchone()[0] is None


def test_default_off_and_role_denied(client,http_data):
    assert client.get(ROOT).status_code==401
    headers=owner(client,http_data)
    assert client.get(ROOT).status_code==404
    response=login(client,http_data[2]['CUSTOMER'])
    assert client.get(ROOT).status_code==403
    assert client.post(ROOT+'/1',headers={'Origin':LOGIN_HEADERS['Origin'],'X-CSRF-Token':response.json()['csrf_token']}).status_code==403


def test_trusted_existing_unlinked_identity_reused(enabled,client,http_data):
    from types import MappingProxyType
    from app.main import app
    from app.services.authentication import generate_access_code,parse_access_code,hash_access_secret,IdentityReference
    code=generate_access_code()
    selector,secret=parse_access_code(code)
    execute(http_data[0],"INSERT INTO users(id,business_id,username,password_hash,role) VALUES(40,1,?,?,'STAFF')",(selector,hash_access_secret(secret)))
    app.state.auth_identities=MappingProxyType({**app.state.auth_identities,selector:IdentityReference('staff_user',1,40)})
    assert login(client,code).status_code==401
    headers=owner(client,http_data)
    token=client.post(ROOT+'/1',headers=headers).json()['token']
    client.cookies.clear()
    result=client.post(PUBLIC+'/accept',json=payload(token,existing_code=code),headers=LOGIN_HEADERS)
    assert result.status_code==200,result.text
    assert result.json()['session']['principal']['subject']=='staff_user:40'
    with closing(database.open_development_database(http_data[0])) as db:
        assert db.execute('SELECT user_id FROM staff WHERE id=1').fetchone()[0]==40
        assert db.execute("SELECT count(*) FROM users WHERE role='STAFF'").fetchone()[0]==1


def test_parallel_acceptance_only_one_membership(enabled,client,http_data):
    from concurrent.futures import ThreadPoolExecutor
    from app.api.staff_invites import Accept
    from app.main import app
    headers=owner(client,http_data)
    token=client.post(ROOT+'/1',headers=headers).json()['token']
    def accept():
        with closing(database.open_development_database(http_data[0])) as db:
            try:
                staff_invites.StaffInvites(db,1).accept(token,Accept(**payload(token)),app.state.auth_identities)
                return True
            except staff_invites.InviteError:
                return False
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _:accept(),range(2)))==[False,True]


def test_no_session_for_unverified_or_customer_identity(enabled,client,http_data):
    headers=owner(client,http_data)
    token=client.post(ROOT+'/1',headers=headers).json()['token']
    client.cookies.clear()
    data=payload(token)
    data['mock_verified']=False
    assert client.post(PUBLIC+'/accept',json=data,headers=LOGIN_HEADERS).status_code==409
    assert client.get('/api/v1/auth/me').status_code==401
    data=payload(token,existing_code=http_data[2]['CUSTOMER'])
    assert client.post(PUBLIC+'/accept',json=data,headers=LOGIN_HEADERS).status_code==409
    assert client.get('/api/v1/auth/me').status_code==401
    with closing(database.open_development_database(http_data[0])) as db:
        assert db.execute('SELECT user_id FROM staff WHERE id=1').fetchone()[0] is None


def test_saved_acceptance_lost_response_uses_independent_code(enabled,client,http_data):
    from app.services.authentication import generate_access_code
    headers=owner(client,http_data)
    token=client.post(ROOT+'/1',headers=headers).json()['token']
    client.cookies.clear()
    code=generate_access_code()  # known before submission, independent of invite
    assert client.post(PUBLIC+'/accept',json=payload(token,new_code=code),headers=LOGIN_HEADERS).status_code==200
    client.cookies.clear()  # discard response/session as on transport loss
    assert client.post(PUBLIC+'/accept',json=payload(token,new_code=generate_access_code()),headers=LOGIN_HEADERS).status_code==409
    assert login(client,code).status_code==200
    with closing(database.open_development_database(http_data[0])) as db:
        assert code not in str([tuple(r) for r in db.execute('SELECT * FROM demo_staff_accounts')])
        assert code not in str([tuple(r) for r in db.execute('SELECT * FROM users')])


def test_disposable_private_columns_migrate(http_data):
    with closing(database.open_development_database(http_data[0])) as db:
        db.execute('CREATE TABLE demo_staff_accounts(business_id INTEGER,user_id INTEGER,PRIMARY KEY(business_id,user_id))')
        staff_invites.repo.ensure(db)
        staff_invites.repo.ensure(db)
        assert {'first_name','last_name','phone','email'} <= {r['name'] for r in db.execute('PRAGMA table_info(demo_staff_accounts)')}

@pytest.mark.parametrize('kind',['foreign','inactive','unprovisioned'])
def test_activation_requires_active_provisioned_owner(http_data,monkeypatch,kind):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.local_security import DEVELOPMENT_ORIGIN
    from app.api import auth_dependencies
    from app.services.authentication import IdentityReference
    monkeypatch.setenv('BARBERSHOP_SYNTHETIC_STAFF_JOIN_SLUG','demo')
    monkeypatch.setenv('BARBERSHOP_DEV_SLUGS','{"demo":1}')
    refs=http_data[1]
    if kind=='foreign':
        monkeypatch.setenv('BARBERSHOP_DEV_SLUGS','{"demo":2}')
        execute(http_data[0],"INSERT INTO businesses(id,business_name) VALUES(2,'Synthetic foreign')")
    elif kind=='inactive':
        execute(http_data[0],'UPDATE users SET is_active=0 WHERE id=1')
    else:
        refs={key:ref for key,ref in refs.items() if ref.account_kind!='user'}
    monkeypatch.setattr(auth_dependencies,'validate_local_startup',lambda *args:refs)
    with pytest.raises(ValueError,match='INVALID_SYNTHETIC_STAFF_JOIN'):
        with TestClient(app,base_url=DEVELOPMENT_ORIGIN):
            pass


def test_regular_app_registration_and_invites_disabled_by_default(http_data, monkeypatch):
    from app.services.authentication import generate_access_code
    from test_tenant_context import browser

    monkeypatch.setenv('BARBERSHOP_DEV_SLUGS', '{"demo":1}')
    monkeypatch.delenv('BARBERSHOP_SYNTHETIC_STAFF_JOIN_SLUG', raising=False)
    monkeypatch.delenv('BARBERSHOP_DEV_REGISTRATION_SLUG', raising=False)
    with browser() as client:
        before = http_data[0].read_bytes()
        headers = owner(client, http_data)
        for endpoint in (ROOT + '/1', ROOT + '/1/revoke'):
            assert client.post(endpoint, headers=headers).status_code == 404
        client.cookies.clear()
        token = 'a' * 43
        for endpoint, body in [
            ('/api/v1/first-owner/code', {'email': 'demo@example.test'}),
            ('/api/v1/first-owner/verify', {'challenge': 'a' * 32, 'code': '123456'}),
            (PUBLIC, {'token': token}),
            (PUBLIC + '/accept', payload(token)),
            ('/api/v1/public/businesses/demo/barbers/1/guest/claim/signup',
             {'invitation': 'b' * 64, 'code': '123456', 'access_code': generate_access_code()}),
        ]:
            refused = client.post(endpoint, headers=LOGIN_HEADERS, json=body)
            assert refused.status_code == 404
            assert 'set-cookie' not in refused.headers
        assert client.get('/api/v1/auth/me').status_code == 401
        assert http_data[0].read_bytes() == before
