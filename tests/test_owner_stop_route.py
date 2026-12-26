"""Normal setup route inventory and authority, separate from opted-in departure."""
from contextlib import closing
from types import MappingProxyType

from app.core.local_security import DEVELOPMENT_ORIGIN
from app.db.database import open_development_database
from app.main import app
from test_auth_api import http_data, login, execute
from test_staff_calendar_api import provision_staff
from test_tenant_context import two_businesses, browser

BASE = '/api/v1/owner/setup'
STOP = BASE+'/staff/1/stop-bookings'
BODY = {'revision':0,'confirm':True,'end_work':False}


def token(client, code):
    result=login(client,code)
    assert result.status_code==200, result.text
    return {'Origin':DEVELOPMENT_ORIGIN,'X-CSRF-Token':result.json()['csrf_token']}


def records(path):
    with closing(open_development_database(path)) as db:
        return [tuple(row) for row in db.execute('SELECT id,business_id,is_active,user_id FROM staff ORDER BY id')]


def test_normal_stop_route_is_owner_post_only_and_departure_opt_in(two_businesses):
    path,codes=two_businesses
    # Configure the actual two-tenant slug map before lifespan startup.
    with browser() as client:
        execute(path,"INSERT INTO staff(id,business_id,name) VALUES (9,2,'Foreign Barber')")
        staff_code,selector,ref=provision_staff(path,account=20,staff=1)
        foreign_code,foreign_selector,foreign_ref=provision_staff(path,account=21,staff=9,business=2)
        original=app.state.auth_identities
        app.state.auth_identities=MappingProxyType({
            **original,selector:ref,foreign_selector:foreign_ref,
        })
        try:
            _exercise(client,path,codes,staff_code,foreign_code)
        finally:
            app.state.auth_identities=original


def _exercise(client,path,codes,staff_code,foreign_code):
    initial=records(path)
    assert client.post(STOP,headers={'Origin':DEVELOPMENT_ORIGIN},json=BODY).status_code==401
    for code in (codes['CUSTOMER'],staff_code,foreign_code):
        auth=token(client,code)
        assert client.post(STOP,headers=auth,json=BODY).status_code==403
    auth=token(client,codes['OWNER'])
    current=client.get(BASE).json()
    assert current['revision']==0 and current['open'] and current['departure_supported'] is False
    assert '1' in current['live_bookable_staff_keys']
    assert '1' not in current['booking_stop_supported_staff_keys']
    assert '2' in current['booking_stop_supported_staff_keys']
    for method in ('GET','PATCH','DELETE','PUT'):
        assert client.request(method,STOP,headers=auth).status_code==405
    preflight=client.options(STOP,headers={'Origin':'https://attacker.invalid','Access-Control-Request-Method':'POST'})
    assert preflight.status_code==403 and 'access-control-allow-origin' not in preflight.headers
    assert client.post(STOP,headers={'Origin':DEVELOPMENT_ORIGIN},json=BODY).status_code==403
    assert client.post(STOP,headers={**auth,'Origin':'https://attacker.invalid'},json=BODY).status_code==403
    assert client.post(STOP,headers={**auth,'X-Barbershop-Slug':'foreign'},json=BODY).status_code==404
    assert client.post(BASE+'/staff/9/stop-bookings',headers=auth,json=BODY).status_code==409
    assert client.post(STOP,headers=auth,json={**BODY,'business_id':2}).status_code==422
    # Normal API cannot convert a booking pause into account termination.
    denied=client.post(STOP,headers=auth,json={**BODY,'end_work':True})
    assert denied.status_code==409 and denied.json()['error']['code']=='SETUP_STAFF_NOT_ACTIVE'
    legacy=client.post(STOP,headers=auth,json=BODY)
    assert legacy.status_code==409 and legacy.json()['error']['code']=='SETUP_STAFF_BOOKING_STOP_REQUIRES_SEPARATE_MEMBERSHIP'
    assert records(path)==initial and client.get(BASE).json()['revision']==0
    # Normal unlinked cards remain eligible for a booking-only stop. Unlike
    # legacy STAFF memberships, this action cannot revoke an account.
    stopped=client.post(BASE+'/staff/2/stop-bookings',headers={**auth,'X-Barbershop-Slug':'first'},json=BODY)
    assert stopped.status_code==200, stopped.text
    assert stopped.json()['revision']==1 and stopped.json()['open']
    after=records(path)
    assert after==[(row[0],row[1],0 if row[0]==2 else row[2],row[3]) for row in initial]
    # Pausing the record is not employment departure; account still works.
    staff_auth=token(client,staff_code)
    assert client.get('/api/v1/staff/appointments?from_date=2027-01-04&to_date_exclusive=2027-01-05').status_code==200
    assert client.post(STOP,headers=staff_auth,json={**BODY,'revision':1}).status_code==403
