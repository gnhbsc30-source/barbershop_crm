"""D2 and last-barber closure through real synthetic owner/staff/guest HTTP routes."""
from contextlib import closing
from datetime import datetime, timedelta

from app.services import guest_view
from test_customer_booking_api import confirmation
from test_guest_booking import guest_clock
from test_guest_management import call, preview, snapshot
from test_guest_view import API, MOBILE, authorize, read
from test_guest_view_d1 import another
from test_last_barber_closure import SETUP, add_card, stop
from test_pilot_integrated import integrated, booking
from test_staff_email import EMAIL


def test_actual_pause_then_last_barber_departure_preserves_guest_authority(integrated, monkeypatch):
    owner, headers, slug, credentials, card, service, inbox = integrated
    public = f'/api/v1/public/businesses/{slug}'
    root = public + f'/barbers/{card}/guest'
    path = owner.app.state.auth_database_path
    day = '?from_date=2027-01-04&to_date_exclusive=2027-01-07'
    with closing(another(owner)) as staff, closing(another(owner)) as guest:
        invitation = owner.post(f'/api/v1/owner/staff-invites/{card}',headers=credentials,json={'email':EMAIL})
        assert invitation.status_code == 200
        token = invitation.json()['token']
        challenge = staff.post(public+'/staff-invite/code',json={'token':token}).json()['challenge']
        accepted = staff.post(public+'/staff-invite/accept',json={
            'token': token, 'challenge': challenge, 'code': owner.app.state.staff_email.receive(EMAIL,challenge),
            'first_name':'Demo','last_name':'Staff','phone':MOBILE})
        assert accepted.status_code == 200
        data,receipt = booking(guest,root,service,slot_index=12)
        civil = datetime.fromisoformat(data['start_datetime']) - timedelta(hours=4)
        monkeypatch.setattr(guest_view,'business_now',lambda:civil)
        link = receipt['synthetic_view_link'].split('#')[1]
        proof = authorize(guest,inbox,link)
        before,items,notices = snapshot(path)
        assert notices == [0,0] and before[6] == 'BOOKED'
        initial = owner.get(SETUP).json()
        assert initial['open']
        stale_slots = guest.get(root+f'/slots?date=2027-01-06&service_id={service}').json()
        stale = {**data,'attempt_key':'b'*64,'start_datetime':stale_slots['slots'][0]['start_datetime'],
                 'confirmation':confirmation(stale_slots)}

        # General pause closes new bookings, not legal moves by existing guests.
        paused = owner.post(SETUP+'/publish',headers=credentials,
            json={'action':'pause','revision':initial['revision'],'confirm':True})
        assert paused.status_code == 200 and not paused.json()['open']
        assert paused.json()['configuration']['staff'][0]['active']
        assert guest.post(root+'/booking',json=stale).status_code in (404,409)
        assert staff.get('/api/v1/staff/appointments'+day).status_code == 200
        state = preview(guest,proof)
        assert state['move']['state'] == 'available'
        moved = call(guest,proof,'move',{'confirm':True,'start_datetime':'2027-01-05T12:00:00'},state['move']['version'])
        assert moved.status_code == 200, moved.text
        moved_row,moved_items,notices = snapshot(path)
        assert moved_row[:4] == before[:4] and moved_items == items and notices == [0,1]
        assert moved_row[4] == '2027-01-05T12:00:00'
        assert read(guest,proof).json()['start_datetime'] == moved_row[4]
        entries = staff.get('/api/v1/staff/appointments'+day).json()['appointments']
        assert len(entries) == 1 and entries[0]['start_datetime'] == moved_row[4]

        opened = owner.post(SETUP+'/publish',headers=credentials,
            json={'action':'open','revision':paused.json()['revision'],'confirm':True})
        assert opened.status_code == 200 and opened.json()['open']
        stale_slots = guest.get(root+f'/slots?date=2027-01-06&service_id={service}').json()
        stale = {**stale,'attempt_key':'c'*64,'confirmation':confirmation(stale_slots),
                 'start_datetime':stale_slots['slots'][0]['start_datetime']}
        before_departure = preview(guest,proof)

        # Actual last-card departure revokes staff login and closes public
        # bookings; it must not revoke the separate guest receipt authority.
        ended = stop(owner,credentials,card,opened.json()['revision'],end_work=True)
        assert ended.status_code == 200 and not ended.json()['open']
        assert not ended.json()['configuration']['staff'][0]['active']
        assert snapshot(path) == (moved_row,moved_items,notices)
        assert staff.get('/api/v1/staff/appointments'+day).status_code == 401
        assert guest.get(root+f'/slots?date=2027-01-06&service_id={service}').status_code in (404,409)
        assert guest.post(root+'/booking',json=stale).status_code in (404,409)
        owner_calendar = owner.get('/api/v1/owner/appointments'+day)
        assert owner_calendar.status_code == 200 and len(owner_calendar.json()['appointments']) == 1
        assert owner_calendar.json()['appointments'][0]['start_datetime'] == moved_row[4]
        assert read(guest,proof).json()['start_datetime'] == moved_row[4]
        current = preview(guest,proof)
        assert current['cancel']['state'] == 'available' and current['move'] == {'state':'contact','version':None}
        stale_version = before_departure['move']['version']
        assert call(guest,proof,'slots',{'date':'2027-01-06'},stale_version).status_code == 409
        assert call(guest,proof,'move',{'confirm':True,'start_datetime':'2027-01-06T12:00:00'},stale_version).status_code == 409
        assert snapshot(path) == (moved_row,moved_items,notices)

        # Reopen requires a new eligible active card and explicit owner action.
        denied = owner.post(SETUP+'/publish',headers=credentials,
            json={'action':'open','revision':ended.json()['revision'],'confirm':True})
        assert denied.status_code == 409 and denied.json()['error']['code'] == 'SETUP_NO_BOOKABLE_TIME'
        added = add_card(owner,credentials)
        assert not added['open'] and added['configuration']['staff'][1]['active']
        reopened = owner.post(SETUP+'/publish',headers=credentials,
            json={'action':'open','revision':added['revision'],'confirm':True})
        assert reopened.status_code == 200 and reopened.json()['open']
        assert snapshot(path) == (moved_row,moved_items,notices)
        assert preview(guest,proof)['move']['state'] == 'contact'

        # Cancellation independently remains legal under the cutoff.
        result = call(guest,proof,'cancel',{'confirm':True},current['cancel']['version'])
        assert result.status_code == 200, result.text
        cancelled,cancelled_items,notices = snapshot(path)
        assert cancelled[:6] == moved_row[:6] and cancelled[6] == 'CANCELLED'
        assert cancelled_items == moved_items and notices == [1,1]
        assert read(guest,proof).status_code == 403
        fresh = authorize(guest,inbox,link)
        assert read(guest,fresh).json() == {'status':'CANCELLED','start_datetime':moved_row[4]}
        assert call(guest,fresh,'preview').status_code == 403
        assert owner.get(f'/api/v1/owner/appointments/{cancelled[0]}').json()['status'] == 'CANCELLED'
