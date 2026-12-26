"""Real owner dashboard route, synthetic database and actual protected APIs."""
from datetime import datetime, timezone
from os import environ
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from app.core import booking_clock
from app.core.auth_sessions import InMemorySessionStore
from app.main import app
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.services import appointments, availability, owner_appointments
from test_auth_api import execute, http_data
from test_owner_appointments_api import insert_appointment
from test_tenant_context import browser, two_businesses

DAY='2027-01-04'
NOW=datetime(2027,1,4,8,15,tzinfo=timezone.utc)
OWNER='/api/v1/owner/appointments'
ROOT=DEVELOPMENT_ORIGIN+'/b/first'


@pytest.fixture
def dashboard_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return NOW.astimezone(tz) if tz else cls(2027,1,4,10,15)
    for module in (appointments,availability,owner_appointments):
        monkeypatch.setattr(module,'datetime',Clock)
    monkeypatch.setattr(booking_clock,'scheduling_clock_ready',lambda zone:zone=='Asia/Jerusalem')


def seed(path):
    # Real stored rows; different customer names and staff identifiers, no
    # fixture data injected into the application or fabricated HTTP replies.
    execute(path,"UPDATE businesses SET display_name='חלון המספרה' WHERE id=1")
    execute(path,"UPDATE staff SET name='אורי' WHERE id=1")
    execute(path,"UPDATE staff SET name='דני' WHERE id=2")
    execute(path,"INSERT INTO staff(id,business_id,name,is_active) VALUES (3,1,'רועי',1),(4,1,'ספר עבר',0),(5,1,'ספר פנוי',1)")
    execute(path,'INSERT INTO staff_services(business_id,staff_id,service_id) VALUES (1,3,1),(1,5,1)')
    names=['נועה','דוד','טל','אייל','רון','מאיה','אבי','שי']
    for i,name in enumerate(names,10):
        execute(path,"INSERT INTO customers(id,business_id,name,customer_type) VALUES (?,1,?,'GUEST')",(i,name))
    rows={}
    for label,customer,staff,start,end,status in [
      ('old',10,1,DAY+'T10:10:00',DAY+'T10:55:00','BOOKED'),
      ('tie_a',11,2,DAY+'T10:30:00',DAY+'T11:15:00','BOOKED'),
      ('tie_b',12,3,DAY+'T10:30:00',DAY+'T11:15:00','BOOKED'),
      ('owner',13,1,DAY+'T11:00:00',DAY+'T11:45:00','BOOKED'),
      ('done',14,2,DAY+'T09:00:00',DAY+'T09:45:00','COMPLETED'),
      ('cancel',15,3,DAY+'T12:00:00',DAY+'T12:45:00','CANCELLED'),
      ('noshow',16,4,DAY+'T09:30:00',DAY+'T10:15:00','NO_SHOW'),
      ('cross',17,4,'2027-01-03T23:30:00',DAY+'T00:15:00','BOOKED'),
    ]:
        rows[label]=insert_appointment(path,start,end,customer=customer,staff=staff,status=status)
    execute(path,"UPDATE appointment_items SET service_name='תספורת' WHERE business_id=1")
    execute(path,"UPDATE customers SET phone='0501234567',national_id='PRIVATE' WHERE id=11")
    return rows


def relay_page(page,client,*,fail_next=None,fail_all=None,records=None,hold_verify=None):
    def relay(route):
        req=route.request
        url=urlsplit(req.url)
        assert url.netloc==urlsplit(DEVELOPMENT_ORIGIN).netloc
        target=url.path+('?' + url.query if url.query else '')
        if records is not None: records.append((req.method,target))
        if fail_all is not None and fail_all[0] and url.path==OWNER and req.method=='GET':
            route.fulfill(status=503,content_type='application/json',body='{"error":{"code":"UNAVAILABLE"}}')
            return
        if fail_next is not None and fail_next[0] and url.path==OWNER and 'cursor=' in url.query:
            fail_next[0]=False
            route.fulfill(status=503,content_type='application/json',body='{"error":{"code":"UNAVAILABLE"}}')
            return
        response=client.request(req.method,target,headers=req.all_headers(),content=req.post_data_buffer)
        client.cookies.clear()
        if hold_verify is not None and fail_all is not None and fail_all[0] and url.path=='/api/v1/auth/me' and hold_verify[0]:
            hold_verify[0]=False
            hold_verify.append((route,response))
            page.evaluate("window.dashboardIdentityReadHeld=true")
            return
        if url.path==OWNER and req.method=='GET' and response.status_code==200:
            assert all('customer_phone' not in row and 'notes' not in row for row in response.json()['appointments'])
        route.fulfill(status=response.status_code,headers=dict(response.headers),body=response.content)
    page.route('**/*',relay)


def sign_in(page,code,url):
    page.goto(url)
    page.get_by_label('קוד גישה').fill(code)
    page.get_by_role('button',name='כניסה',exact=True).click()


@pytest.mark.parametrize('width',[320,390,1280])
def test_dashboard_team_first_data_filters_and_real_route(two_businesses,dashboard_clock,width):
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        app.state.auth_sessions=InMemorySessionStore(lambda:NOW)
        rows=seed(path)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':width,'height':900},timezone_id='America/New_York')
            page.clock.install(time=NOW)
            relay_page(page,client)
            sign_in(page,codes['OWNER'],ROOT)
            expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_be_visible()
            assert page.url==ROOT+'/owner/dashboard'
            next_box=page.locator('.dashboard-next')
            summary=page.locator('.dashboard-summary')
            alerts=page.locator('.dashboard-alerts')
            agenda=page.locator('.dashboard-agenda')
            expect(next_box.get_by_text('דוד',exact=True)).to_be_visible()
            expect(next_box.get_by_text('טל',exact=True)).to_be_visible()
            assert next_box.get_by_text('אייל',exact=True).count()==0
            expect(summary.locator('.dashboard-metric b')).to_have_text(['7','4','1','2'])
            expect(alerts.get_by_text('נדרש עדכון סטטוס')).to_have_count(1)
            assert agenda.locator('.dashboard-appointment').count()==8
            expect(agenda.get_by_text('ספר עבר',exact=True)).to_be_visible()
            expect(agenda.get_by_text('ספר פנוי',exact=True)).to_be_visible()
            expect(agenda.get_by_text('2027-01-03 → 2027-01-04',exact=True)).to_be_visible()
            assert page.get_by_text('0501234567').count()==0 and page.get_by_text('PRIVATE').count()==0
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert page.evaluate('localStorage.length + sessionStorage.length')==0
            if width<650:
                agenda_links=agenda.get_by_role('link',name='פרטי תור',exact=False)
                agenda_links.first.focus()
                for index in range(agenda_links.count()):
                    expect(agenda_links.nth(index)).to_be_focused()
                    assert page.evaluate("""() => {
                        const r=document.activeElement.getBoundingClientRect();
                        const bar=document.querySelector('.dashboard-sidebar').getBoundingClientRect();
                        return r.top>=0 && r.bottom<=bar.top;
                    }""")
                    if index+1<agenda_links.count():
                        page.keyboard.press('Tab')
                # Do not tab out of the final document control into browser
                # chrome; window re-focus deliberately revalidates session.
                page.evaluate('scrollTo(0,0)')
            # Screenshots contain actual synthetic DB/API rows only.
            if environ.get('BARBER_DASHBOARD_CAPTURE_DIR'):
                page.screenshot(path=str(Path(environ['BARBER_DASHBOARD_CAPTURE_DIR'])/f'owner-dashboard-{width}.png'))
            page.get_by_label('סינון צוות ביומן').select_option('1')
            expect(next_box.get_by_text('דוד',exact=True)).to_be_visible()
            expect(next_box.get_by_text('טל',exact=True)).to_be_visible()
            expect(summary.locator('.dashboard-metric b')).to_have_text(['7','4','1','2'])
            expect(agenda.locator('.dashboard-appointment')).to_have_count(2)
            expect(alerts.get_by_text('נדרש עדכון סטטוס')).to_have_count(1)
            page.get_by_label('תאריך בלוח הבקרה').fill('2027-01-03')
            expect(next_box.get_by_text('זהו יום שעבר.',exact=False)).to_be_visible()
            expect(summary.locator('.dashboard-metric b')).to_have_text(['1','1','0','0'])
            assert page.url==ROOT+'/owner/dashboard?date=2027-01-03'
            page.get_by_role('link',name='ליומן המלא',exact=True).click()
            expect(page.get_by_label('תאריך ביומן')).to_have_value('2027-01-03')
            page.go_back()
            expect(page.get_by_label('תאריך בלוח הבקרה')).to_have_value('2027-01-03')
            expect(page.get_by_label('סינון צוות ביומן')).to_have_value('1')
            page.reload()
            expect(page.get_by_label('תאריך בלוח הבקרה')).to_have_value('2027-01-03')
            page.get_by_label('תאריך בלוח הבקרה').fill('2027-01-05')
            expect(summary.locator('.dashboard-metric b')).to_have_text(['0','0','0','0'])
            expect(next_box.get_by_text('אין תורים נוספים ביום הזה.')).to_be_visible()
            if width==390 and environ.get('BARBER_DASHBOARD_CAPTURE_DIR'):
                page.evaluate('scrollTo(0,0)')
                page.screenshot(path=str(Path(environ['BARBER_DASHBOARD_CAPTURE_DIR'])/'owner-dashboard-empty-390.png'))
            page.get_by_role('button',name='היום',exact=True).click()
            expect(next_box.get_by_text('דוד',exact=True)).to_be_visible()
            next_box.get_by_role('link',name='פרטי תור דוד').click()
            expect(page.get_by_role('heading',name='פרטי תור')).to_be_visible()
            assert str(rows['tie_a']) in page.url
            page.get_by_role('link',name='לוח בקרה',exact=True).click()
            expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_be_visible()
            page.get_by_role('link',name='ליומן המלא',exact=True).click()
            expect(page.get_by_role('heading',name='יומן תורים')).to_be_visible()
            expect(page.get_by_label('טווח תצוגה')).to_be_visible()
            assert page.url==ROOT+'/owner/calendar?date='+DAY
        finally:chromium.close()


def test_dashboard_complete_pages_and_partial_state(two_businesses,dashboard_clock):
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        app.state.auth_sessions=InMemorySessionStore(lambda:NOW)
        # Terminal appointment rows can safely share the same historic minute
        # without occupying booking slots; actual cursor boundary of 200.
        for i in range(201):
            insert_appointment(path,DAY+'T09:00:00',DAY+'T09:45:00',status='CANCELLED')
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':1280,'height':900})
            page.clock.install(time=NOW)
            fail=[True];requests=[]
            relay_page(page,client,fail_next=fail,records=requests)
            sign_in(page,codes['OWNER'],ROOT+'/owner/dashboard')
            expect(page.get_by_role('alert').filter(has_text='טעינת היום לא הושלמה')).to_be_visible()
            expect(page.locator('.dashboard-metric b')).to_have_text(['—']*4)
            expect(page.locator('.dashboard-appointment')).to_have_count(200)
            expect(page.locator('.dashboard-next').get_by_text('לא ניתן לקבוע',exact=False)).to_be_visible()
            page.get_by_role('button',name='רענון',exact=True).click()
            expect(page.locator('.dashboard-appointment')).to_have_count(201)
            expect(page.get_by_text('אין סיכום אטומי אחד.',exact=False)).to_be_visible()
            expect(page.locator('.dashboard-metric b')).to_have_text(['—']*4)
            expect(page.locator('.dashboard-next').get_by_text('לא ניתן לקבוע',exact=False)).to_be_visible()
            assert not any('staff_id=' in target for method,target in requests if method=='GET' and target.startswith(OWNER+'?'))
        finally:chromium.close()


def test_dashboard_customer_and_foreign_slug_denied(two_businesses,dashboard_clock):
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        seed(path)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':390,'height':840})
            relay_page(page,client)
            sign_in(page,codes['CUSTOMER'],ROOT+'/owner/dashboard')
            expect(page.get_by_role('alert')).to_contain_text('אין הרשאה')
            assert page.locator('.dashboard-next').count()==0
            page.get_by_role('button',name='יציאה').click()
            sign_in(page,codes['OWNER'],DEVELOPMENT_ORIGIN+'/b/other/owner/dashboard')
            expect(page.get_by_role('alert')).to_contain_text('החיבור אינו מתאים')
            assert page.locator('.dashboard-next').count()==0
        finally:chromium.close()


def test_dashboard_manual_booking_commits_through_existing_owner_flow(two_businesses,dashboard_clock):
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        app.state.auth_sessions=InMemorySessionStore(lambda:NOW)
        seed(path)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':390,'height':840})
            page.clock.install(time=NOW)
            requests=[]
            relay_page(page,client,records=requests)
            sign_in(page,codes['OWNER'],ROOT+'/owner/dashboard')
            expect(page.locator('.dashboard-metric b')).to_have_text(['7','4','1','2'])
            page.get_by_role('link',name='תור ידני').click()
            assert page.url==ROOT+'/owner/book?date='+DAY
            page.get_by_role('checkbox',name='Haircut').check()
            page.get_by_label('איש צוות לתור').select_option('1')
            page.get_by_label('שעת התור').fill('14:00')
            page.get_by_label('סוג לקוח').select_option('NEW')
            page.get_by_label('שם האורח').fill('לקוח ידני בדיקה')
            page.get_by_role('button',name='בדיקת זמינות ומחיר').click()
            expect(page.get_by_role('heading',name='בדיקת פרטים ואישור')).to_be_visible()
            assert not any(method=='POST' and target==OWNER for method,target in requests)
            page.get_by_role('button',name='אישור ושמירת תור').click()
            expect(page.get_by_text('התור נשמר.',exact=True)).to_be_visible()
            page.get_by_role('link',name='לוח בקרה',exact=True).click()
            expect(page.locator('.dashboard-metric b')).to_have_text(['8','5','1','2'])
            expect(page.locator('.dashboard-agenda').get_by_text('לקוח ידני בדיקה',exact=True)).to_be_visible()
            assert sum(method=='POST' and target==OWNER for method,target in requests)==1
        finally:chromium.close()


@pytest.mark.parametrize('hours',[-12,12])
def test_dashboard_server_clock_not_skewed_browser_clock(two_businesses,dashboard_clock,hours):
    from datetime import timedelta
    path,codes=two_businesses
    browser_now=NOW+timedelta(hours=hours)
    with browser() as client,sync_playwright() as pw:
        # Match the test browser's auth/session clock only; scheduling and
        # dashboard calendar metadata retain the independent server NOW.
        app.state.auth_sessions=InMemorySessionStore(lambda:browser_now)
        seed(path)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':390,'height':840},timezone_id='America/New_York')
            page.clock.install(time=browser_now)
            relay_page(page,client)
            sign_in(page,codes['OWNER'],ROOT+'/owner/dashboard')
            expect(page.get_by_label('תאריך בלוח הבקרה')).to_have_value(DAY)
            expect(page.locator('.dashboard-next').get_by_text('דוד',exact=True)).to_be_visible()
            expect(page.locator('.dashboard-alerts').get_by_text('נדרש עדכון סטטוס')).to_have_count(1)
            expect(page.get_by_text('שעון המספרה בעת העדכון: 10:15',exact=True)).to_be_visible()
            expect(page.locator('.dashboard-metric b')).to_have_text(['7','4','1','2'])
        finally:chromium.close()


def test_dashboard_unready_clock_and_transient_failure_keep_only_authorized_data(two_businesses,dashboard_clock,monkeypatch):
    from app.db.database import open_development_database
    from contextlib import closing
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        app.state.auth_sessions=InMemorySessionStore(lambda:NOW)
        seed(path)
        monkeypatch.setattr(booking_clock,'scheduling_clock_ready',lambda zone:False)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':390,'height':840})
            page.clock.install(time=NOW)
            failed=[False]
            held=[True]
            relay_page(page,client,fail_all=failed,hold_verify=held)
            sign_in(page,codes['OWNER'],ROOT+'/owner/dashboard?date='+DAY)
            expect(page.locator('.dashboard-metric b')).to_have_text(['7','4','1','2'])
            expect(page.locator('.dashboard-next').get_by_text('שעון המספרה אינו זמין',exact=False)).to_be_visible()
            assert page.get_by_text('נדרש עדכון סטטוס').count()==0
            expect(page.locator('.dashboard-appointment')).to_have_count(8)
            # A 503 appointment read under still-valid same owner/tenant may
            # retain stale records, explicitly labelled. It must not invent counts.
            failed[0]=True
            page.get_by_role('button',name='רענון',exact=True).click()
            page.wait_for_function("window.dashboardIdentityReadHeld===true")
            expect(page.locator('.dashboard-appointment')).to_have_count(0)
            expect(page.get_by_role('alert').filter(has_text='בודקים הרשאה')).to_be_visible()
            route,response=held.pop()
            route.fulfill(status=response.status_code,headers=dict(response.headers),body=response.content)
            expect(page.get_by_role('alert').filter(has_text='מוצגים התורים מהטעינה האחרונה')).to_be_visible()
            expect(page.locator('.dashboard-appointment')).to_have_count(8)
            expect(page.locator('.dashboard-metric b')).to_have_text(['—']*4)
            if environ.get('BARBER_DASHBOARD_CAPTURE_DIR'):
                page.screenshot(path=str(Path(environ['BARBER_DASHBOARD_CAPTURE_DIR'])/'owner-dashboard-error-390.png'))
            # Disable the actual owner account; a 503 can no longer be used
            # as permission to display stale records if fresh identity fails.
            execute(path,"UPDATE users SET is_active=0 WHERE role='OWNER' AND business_id=1")
            page.get_by_role('button',name='רענון',exact=True).click()
            expect(page.get_by_label('קוד גישה')).to_be_visible()
            assert page.locator('.dashboard-appointment').count()==0
            assert page.get_by_text('דוד',exact=True).count()==0
        finally:chromium.close()


def test_first_owner_switch_broadcast_and_observed_tenant_denial_clear_old_dashboard(dashboard_clock):
    """Real disposable OTP identities, same browser cookies, delayed owner read."""
    from contextlib import closing
    from fastapi.testclient import TestClient
    from app.first_owner_demo import create_demo
    from test_customer_booking_api import confirmation
    from test_synthetic_recovery import open_salon

    demo, directory, origin=create_demo(test_port=18851)
    with directory,TestClient(demo,base_url=origin,client=('127.0.0.1',12345)) as client,sync_playwright() as pw:
        headers={'Origin':origin,'X-CSRF-Protection':'1'}
        first,_,first_card,first_service=open_salon(client,headers,'first@example.test')
        client.cookies.clear()
        second,_,second_card,second_service=open_salon(client,headers,'second@example.test')
        client.cookies.clear()
        for slug,card,service,customer,attempt in [
            (first,first_card,first_service,'לקוח סינתטי ראשון','a'),
            (second,second_card,second_service,'לקוח סינתטי שני','b'),
        ]:
            public=f'/api/v1/public/businesses/{slug}/barbers/{card}/guest'
            quote=client.get(public+f'/slots?date={DAY}&service_id={service}').json()
            slot=quote['slots'][0]
            result=client.post(public+'/booking',headers=headers,json={'attempt_key':attempt*64,'name':customer,
                'phone':'0505550101','start_datetime':slot['start_datetime'],'service_ids':[int(service)],
                'confirmation':confirmation(quote)})
            assert result.status_code==201,result.text
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            context=chromium.new_context(viewport={'width':390,'height':840})
            a=context.new_page();b=context.new_page()
            held=[];hold=[False];denials=[]
            def relay(route):
                req=route.request
                url=urlsplit(req.url)
                assert url.netloc==urlsplit(origin).netloc
                result=client.request(req.method,url.path+('?' + url.query if url.query else ''),
                                      headers=req.all_headers(),content=req.post_data_buffer)
                client.cookies.clear()
                if url.path in (OWNER,'/api/v1/owner/booking-options','/api/v1/owner/customer-cancellations') and req.method=='GET':
                    if result.status_code in (401,403,404):denials.append(result.status_code)
                    elif url.path==OWNER and hold[0] and result.status_code==200 and req.all_headers().get('x-barbershop-slug')==first:
                        hold[0]=False;held.append((route,result))
                        a.evaluate('window.__heldOldDashboard = true')
                        return
                route.fulfill(status=result.status_code,headers=dict(result.headers),body=result.content)
            context.route('**/*',relay)
            def otp(page,email,slug):
                page.goto(origin+'/first-owner')
                page.get_by_label('דוא״ל סינתטי').fill(email)
                page.get_by_role('button',name='קבלת קוד דמו').click()
                page.get_by_label('קוד חד־פעמי').fill(page.get_by_role('status').inner_text().split()[-1])
                page.get_by_role('button',name='אימות וכניסה').click()
                expect(page).to_have_url(origin+'/b/'+slug+'/owner/dashboard')
                expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_be_visible()
            otp(a,'first@example.test',first)
            expect(a.locator('.dashboard-agenda').get_by_text('לקוח סינתטי ראשון',exact=True)).to_be_visible()
            hold[0]=True
            a.get_by_role('button',name='רענון',exact=True).click()
            a.wait_for_function('window.__heldOldDashboard === true')
            otp(b,'second@example.test',second)
            expect(b.locator('.dashboard-agenda').get_by_text('לקוח סינתטי שני',exact=True)).to_be_visible()
            expect(a.locator('.dashboard-agenda')).to_have_count(0)
            assert not a.get_by_text('לקוח סינתטי ראשון',exact=True).count()
            route,result=held.pop()
            route.fulfill(status=200,headers=dict(result.headers),body=result.content)
            expect(a.get_by_role('alert')).to_contain_text('החיבור אינו מתאים')
            assert not a.get_by_text('לקוח סינתטי ראשון',exact=True).count()
            assert not a.get_by_text('לקוח סינתטי שני',exact=True).count()
            # Independently change the cookie with a genuine verified session
            # but no broadcast. The live B dashboard observes an actual tenant
            # denial on its next refresh, and must remove its old records.
            challenge=client.post('/api/v1/first-owner/code',headers=headers,json={'email':'first@example.test'}).json()
            verified=client.post('/api/v1/first-owner/verify',headers=headers,json={
                'challenge':challenge['challenge'],'code':challenge['synthetic_code']})
            assert verified.status_code==200
            from app.api.auth_dependencies import SESSION_COOKIE
            context.add_cookies([{'name':SESSION_COOKIE,'value':client.cookies[SESSION_COOKIE],
                                  'url':origin,'httpOnly':True,'sameSite':'Strict'}])
            client.cookies.clear()
            b.get_by_role('button',name='רענון',exact=True).click()
            expect(b.get_by_label('קוד גישה')).to_be_visible()
            assert denials and denials[-1] in (403,404)
            assert not b.get_by_text('לקוח סינתטי שני',exact=True).count()
            assert not b.get_by_text('לקוח סינתטי ראשון',exact=True).count()
        finally:chromium.close()

def test_dashboard_observed_customer_role_denial_drops_cached_rows(two_businesses,dashboard_clock):
    from app.api.auth_dependencies import SESSION_COOKIE
    from test_auth_api import login
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        app.state.auth_sessions=InMemorySessionStore(lambda:NOW)
        seed(path)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':390,'height':840})
            page.clock.install(time=NOW)
            relay_page(page,client)
            sign_in(page,codes['OWNER'],ROOT+'/owner/dashboard')
            expect(page.locator('.dashboard-agenda').get_by_text('דוד',exact=True)).to_be_visible()
            # A second real sign-in can change the shared cookie even if
            # inter-tab notification is delayed. Owner GETs then fail role 403.
            signed=login(client,codes['CUSTOMER'])
            assert signed.status_code==200
            page.context.add_cookies([{'name':SESSION_COOKIE,'value':client.cookies[SESSION_COOKIE],
                'url':DEVELOPMENT_ORIGIN,'httpOnly':True,'sameSite':'Strict'}])
            client.cookies.clear()
            page.get_by_role('button',name='רענון',exact=True).click()
            expect(page.get_by_label('קוד גישה')).to_be_visible()
            assert not page.get_by_text('דוד',exact=True).count()
            assert page.locator('.dashboard-appointment').count()==0
        finally:chromium.close()


@pytest.mark.parametrize('width', [320, 1280])
def test_owner_primary_navigation_single_dashboard_and_current_route(two_businesses,dashboard_clock,width):
    """A published owner has one explicit dashboard destination, not two."""
    path,codes=two_businesses
    with browser() as client,sync_playwright() as pw:
        app.state.auth_sessions=InMemorySessionStore(lambda:NOW)
        seed(path)
        chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=chromium.new_page(viewport={'width':width,'height':900},timezone_id='Asia/Jerusalem')
            page.clock.install(time=NOW)
            relay_page(page,client)
            calendar=ROOT+'/owner/calendar?date='+DAY
            sign_in(page,codes['OWNER'],calendar)
            expect(page.get_by_role('heading',name='יומן תורים',exact=True)).to_be_visible()
            expect(page).to_have_url(calendar)
            nav=page.get_by_role('navigation',name='ניווט ראשי')
            # Both an explicit dashboard link and a legacy root/home link used
            # to send a published owner to the dashboard; remove ambiguity.
            expect(nav.get_by_role('link',name='דף המספרה',exact=True)).to_have_count(0)
            expect(nav.get_by_role('link',name='לוח בקרה',exact=True)).to_have_count(1)
            expect(nav.get_by_role('link',name='לוח בקרה',exact=True)).to_have_attribute('href', '/b/first/owner/dashboard')

            def current(label):
                expect(nav.locator('[aria-current="page"]')).to_have_count(1)
                expect(nav.get_by_role('link',name=label,exact=True)).to_have_attribute('aria-current','page')
            current('יומן')
            nav.get_by_role('link',name='צוות והרשאות',exact=True).click()
            expect(page).to_have_url(ROOT+'/owner/team')
            current('צוות והרשאות')
            nav.get_by_role('link',name='הגדרות המספרה',exact=True).click()
            expect(page).to_have_url(ROOT+'/owner/setup')
            current('הגדרות המספרה')
            nav.get_by_role('link',name='תור חדש',exact=True).click()
            expect(page).to_have_url(ROOT+'/owner/book')
            current('תור חדש')
            nav.get_by_role('link',name='לוח בקרה',exact=True).click()
            expect(page).to_have_url(ROOT+'/owner/dashboard')
            expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_be_visible()
            current('היום במספרה')
            page.goto(ROOT)
            expect(page).to_have_url(ROOT+'/owner/dashboard')
            current('היום במספרה')
        finally:
            chromium.close()
