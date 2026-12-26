"""D2 uses the existing appointment engine without issuing a customer account."""
from contextlib import closing
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.db.database import open_development_database
from test_guest_booking import guest_clock
from test_guest_view import API, pilot, salon, book, authorize, start, read
from test_guest_view_d1 import clocks, another, owner_login, change, grant
from test_pilot_integrated import integrated
from test_tenant_context import execute


def call(client, proof, action, body=None, version=None):
    return client.post(API+'/'+action, headers={**proof, **({'If-Match': version} if version else {})},
                       json={} if body is None else body)


def preview(client, proof):
    result = call(client, proof, 'preview')
    assert result.status_code == 200, result.text
    return result.json()


def snapshot(path):
    with closing(open_development_database(path)) as db:
        appointment = tuple(db.execute('SELECT id,business_id,staff_id,customer_id,start_datetime,end_datetime,status,notes FROM appointments WHERE id=1').fetchone())
        items = [tuple(row) for row in db.execute('SELECT * FROM appointment_items WHERE appointment_id=1 ORDER BY id')]
        notices = []
        for table in ('customer_cancellations', 'customer_reschedules'):
            notices.append(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] if db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone() else 0)
        return appointment, items, notices


def setup(pilot, clocks, key='a'):
    client, path, inbox = pilot
    civil, tick = clocks
    shop = salon(client)
    payload, link = book(client, shop, key, slot_index=12)
    civil[0] = datetime.fromisoformat(payload['start_datetime']) - timedelta(hours=4)
    proof = authorize(client, inbox, link)
    return client,path,inbox,civil,tick,shop,payload,link,proof


def test_exact_cutoff_move_preserves_identity_price_notice_and_link(pilot, clocks):
    client,path,inbox,civil,tick,shop,payload,link,proof = setup(pilot,clocks)
    before, items, notices = snapshot(path)
    state = preview(client, proof)
    assert state['cancel']['state'] == state['move']['state'] == 'available'
    version = state['move']['version']
    # Same barber's original day is available through scoped slots query.
    result = call(client, proof, 'slots', {'date': '2027-01-04'}, version)
    assert result.status_code == 200, result.text
    assert payload['start_datetime'] not in [s['start_datetime'] for s in result.json()['slots']]
    target = '2027-01-05T12:00:00'
    slots = call(client, proof, 'slots', {'date':'2027-01-05'}, version).json()['slots']
    assert target in [s['start_datetime'] for s in slots]
    moved = call(client, proof, 'move', {'confirm':True,'start_datetime':target}, version)
    assert moved.json() == {'saved':True}, moved.text
    after, after_items, after_notices = snapshot(path)
    assert after[:4] == before[:4] and after[6:] == before[6:]
    assert after[4:6] == (target, '2027-01-05T12:30:00')
    assert items == after_items and after_notices == [0,1]
    assert grant(path)[2] == target
    assert read(client, proof).json()['start_datetime'] == target
    assert call(client, proof, 'move', {'confirm':True,'start_datetime':target},version).status_code == 412
    assert snapshot(path) == (after,after_items,after_notices)


@pytest.mark.parametrize('action', ['cancel','move'])
def test_cutoff_rechecked_after_preview(pilot, clocks, action):
    client,path,_,civil,_,_,_,_,proof=setup(pilot,clocks)
    version = preview(client,proof)[action]['version']
    civil[0] += timedelta(seconds=1)
    before=snapshot(path)
    data={'confirm':True}
    if action=='move':
        data['start_datetime']='2027-01-05T12:00:00'
    assert call(client,proof,action,data,version).status_code==409
    assert snapshot(path)==before
    assert preview(client,proof)[action]['state']=='contact'


def test_cancellation_terminal_and_one_notice(pilot,clocks):
    client,path,inbox,civil,tick,_,payload,link,proof=setup(pilot,clocks)
    version=preview(client,proof)['cancel']['version']
    before,items,_=snapshot(path)
    result=call(client,proof,'cancel',{'confirm':True},version)
    assert result.json()=={'saved':True},result.text
    after,after_items,notices=snapshot(path)
    assert before[:6]==after[:6] and after[6]=='CANCELLED' and before[7]==after[7]
    assert items==after_items and notices==[1,0]
    assert read(client,proof).status_code==403
    assert call(client,proof,'cancel',{'confirm':True},version).status_code==403
    fresh=authorize(client,inbox,link)
    assert read(client,fresh).json()=={'status':'CANCELLED','start_datetime':payload['start_datetime']}
    assert call(client,fresh,'preview').status_code==403
    assert call(client,fresh,'cancel',{'confirm':True},version).status_code==403
    assert snapshot(path)==(after,after_items,notices)


def test_no_proof_cross_scope_and_session_rechecks(pilot,clocks):
    client,path,inbox,_,tick,_,_,link,proof=setup(pilot,clocks)
    state=preview(client,proof)
    payload={'confirm':True}
    assert call(client,{},'preview').status_code==403
    assert call(client,proof,'cancel',{'confirm':True,'appointment_id':2},state['cancel']['version']).status_code==422
    assert call(client,proof,'cancel',{'confirm':False},state['cancel']['version']).status_code==422
    assert call(client,proof,'cancel',payload).status_code==428
    with closing(another(client)) as other:
        tick[0] = 60
        challenge,body=start(other,inbox,link)
        assert call(other,challenge,'preview').status_code==403
    execute(path,"UPDATE customers SET phone='0500000001'")
    assert call(client,proof,'cancel',payload,state['cancel']['version']).status_code==403
    assert snapshot(path)[0][6]=='BOOKED'


def test_same_revision_cancel_move_race_one_notice(pilot,clocks):
    client,path,_,_,_,_,_,_,proof=setup(pilot,clocks)
    state=preview(client,proof)
    cookie='synthetic_guest_view='+client.cookies['synthetic_guest_view']
    proof={**proof,'Cookie':cookie}
    ready=Barrier(2,timeout=5)
    def submit(action,data):
        with closing(another(client)) as other:
            ready.wait()
            return call(other,proof,action,data,state[action]['version'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        left=pool.submit(submit,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'})
        right=pool.submit(submit,'cancel',{'confirm':True})
        results=[left.result(),right.result()]
    assert sorted(r.status_code for r in results) in ([200,403],[200,412])
    assert sum(snapshot(path)[2])==1


def test_pause_and_separate_cancel_flag_leave_existing_move_available(pilot,clocks):
    client,path,_,_,_,shop,_,_,proof=setup(pilot,clocks)
    execute(path,'UPDATE public_booking_gate SET enabled=0 WHERE business_id=1')
    execute(path,'UPDATE business_settings SET allow_customer_cancel=0 WHERE business_id=1')
    state=preview(client,proof)
    assert state['cancel']['state']=='contact' and state['move']['state']=='available'
    assert client.get(shop[0]+f'/slots?date=2027-01-05&service_id={shop[1]}').status_code in (404,409)
    result=call(client,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},state['move']['version'])
    assert result.status_code==200, result.text
    assert snapshot(path)[2]==[0,1]


def test_departed_staff_view_and_cancel_but_no_move(pilot,clocks):
    client,path,_,_,_,_,_,_,proof=setup(pilot,clocks)
    state=preview(client,proof)
    execute(path,'UPDATE staff SET is_active=0 WHERE id=1')
    assert read(client,proof).status_code==200
    changed=preview(client,proof)
    assert changed['move']['state']=='contact' and changed['cancel']['state']=='available'
    before=snapshot(path)
    assert call(client,proof,'slots',{'date':'2027-01-05'},state['move']['version']).status_code==409
    assert call(client,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},state['move']['version']).status_code==409
    assert snapshot(path)==before
    assert call(client,proof,'cancel',{'confirm':True},changed['cancel']['version']).status_code==200
    assert snapshot(path)[0][6]=='CANCELLED'


def test_occupied_target_preserves_original_slot_and_no_notice(pilot,clocks):
    client,path,_,_,_,shop,_,_,proof=setup(pilot,clocks)
    version=preview(client,proof)['move']['version']
    slots=call(client,proof,'slots',{'date':'2027-01-04'},version).json()['slots']
    competitor,_=book(client,shop,'b',slot_index=-1)
    target=competitor['start_datetime']
    assert target in [s['start_datetime'] for s in slots]
    before=snapshot(path)
    result=call(client,proof,'move',{'confirm':True,'start_datetime':target},version)
    assert result.status_code==409 and result.json()['error']['code']=='APPOINTMENT_UNAVAILABLE'
    assert snapshot(path)==before


def test_expiry_during_availability_prevents_commit(pilot,clocks,monkeypatch):
    from app.services.availability import AvailabilityEngine
    client,path,_,_,tick,_,_,_,proof=setup(pilot,clocks)
    version=preview(client,proof)['move']['version']
    previous=AvailabilityEngine.can_move_appointment
    def delayed(self,**kwargs):
        result=previous(self,**kwargs)
        tick[0]+=300
        return result
    monkeypatch.setattr(AvailabilityEngine,'can_move_appointment',delayed)
    before=snapshot(path)
    assert call(client,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},version).status_code==403
    assert snapshot(path)==before


def test_cross_tenant_versions_do_not_transfer_authority(pilot,clocks):
    client,path,inbox,_,_,_,_,_,proof=setup(pilot,clocks)
    first=preview(client,proof)
    with closing(another(client)) as other:
        foreign=salon(other,'foreign')
        _,foreign_link=book(other,foreign,'b',slot_index=12)
        foreign_proof=authorize(other,inbox,foreign_link)
        second=preview(other,foreign_proof)
        assert first['cancel']['version']!=second['cancel']['version']
        assert call(client,proof,'cancel',{'confirm':True},second['cancel']['version']).status_code==412
        assert call(other,foreign_proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},first['move']['version']).status_code==412
        assert read(client,proof).json()['business']=='first'
        assert read(other,foreign_proof).json()['business']=='foreign'
    assert snapshot(path)[2]==[0,0]


def test_move_cancel_visible_to_owner_and_invited_staff(integrated,monkeypatch):
    from app.services import guest_view
    from test_pilot_integrated import booking
    from test_staff_email import EMAIL
    from test_guest_view import MOBILE
    owner,headers,slug,credentials,card,service,inbox=integrated
    public=f'/api/v1/public/businesses/{slug}'
    with closing(another(owner)) as staff, closing(another(owner)) as guest:
        invitation=owner.post(f'/api/v1/owner/staff-invites/{card}',headers=credentials,json={'email':EMAIL})
        assert invitation.status_code==200
        token=invitation.json()['token']
        nonce=staff.post(public+'/staff-invite/code',json={'token':token}).json()['challenge']
        accepted=staff.post(public+'/staff-invite/accept',json={'token':token,'challenge':nonce,
            'code':owner.app.state.staff_email.receive(EMAIL,nonce),'first_name':'Demo','last_name':'Staff','phone':MOBILE})
        assert accepted.status_code==200
        root=public+f'/barbers/{card}/guest'
        payload,receipt=booking(guest,root,service,slot_index=12)
        midnight=datetime.fromisoformat(payload['start_datetime'])-timedelta(hours=4)
        monkeypatch.setattr(guest_view,'business_now',lambda:midnight)
        link=receipt['synthetic_view_link'].split('#')[1]
        proof=authorize(guest,inbox,link)
        version=preview(guest,proof)['move']['version']
        assert call(guest,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},version).status_code==200
        day='?from_date=2027-01-04&to_date_exclusive=2027-01-06'
        rows=staff.get('/api/v1/staff/appointments'+day).json()['appointments']
        assert len(rows)==1 and rows[0]['start_datetime']=='2027-01-05T12:00:00'
        identifier=rows[0]['appointment_id']
        own=owner.get(f'/api/v1/owner/appointments/{identifier}').json()
        assert own['start_datetime']==rows[0]['start_datetime']
        version=preview(guest,proof)['cancel']['version']
        assert call(guest,proof,'cancel',{'confirm':True},version).status_code==200
        own=owner.get(f'/api/v1/owner/appointments/{identifier}').json()
        assert own['status']=='CANCELLED'
        rows=staff.get('/api/v1/staff/appointments'+day).json()['appointments']
        assert len(rows)==1 and rows[0]['appointment_id']==identifier and rows[0]['status']=='CANCELLED'


def test_link_expiry_observed_during_move_stays_revoked_on_clock_reversal(pilot,clocks,monkeypatch):
    from app.services.availability import AvailabilityEngine
    client,path,_,civil,_,_,payload,link,proof=setup(pilot,clocks)
    version=preview(client,proof)['move']['version']
    previous=AvailabilityEngine.can_move_appointment
    prior=civil[0]
    def delayed(self,**kwargs):
        result=previous(self,**kwargs)
        civil[0]=datetime.fromisoformat(payload['start_datetime'])
        return result
    monkeypatch.setattr(AvailabilityEngine,'can_move_appointment',delayed)
    before=snapshot(path)
    assert call(client,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},version).status_code==403
    assert snapshot(path)==before
    assert grant(path)[:2]==('revoked',None)
    civil[0]=prior
    assert client.post(API+'/start',json={'link':link}).status_code==403


def test_session_expiry_during_final_policy_check_prevents_move(pilot,clocks,monkeypatch):
    from app.services.appointments import AppointmentService
    client,path,_,_,tick,_,_,_,proof=setup(pilot,clocks)
    version=preview(client,proof)['move']['version']
    previous=AppointmentService.validate_booking_policy
    count=[0]
    def delayed(self,**kwargs):
        previous(self,**kwargs)
        count[0]+=1
        if count[0]==2:
            tick[0]+=300
    monkeypatch.setattr(AppointmentService,'validate_booking_policy',delayed)
    before=snapshot(path)
    assert call(client,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},version).status_code==403
    assert count[0]==2
    assert snapshot(path)==before
