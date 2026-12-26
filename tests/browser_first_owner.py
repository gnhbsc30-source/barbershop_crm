"""UI acceptance with real shell and isolated HTTP relay; never uses port 8000/8010."""
from contextlib import closing
from os import environ
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from app.first_owner_demo import create_demo
from app.db import database
from test_guest_booking import guest_clock


@pytest.mark.parametrize('width',[320,1280])
def test_first_owner_ui_to_guest_booking(guest_clock,width):
    app,directory,origin=create_demo(test_port=18771)
    try:
        with TestClient(app,base_url=origin,client=('127.0.0.1',12345)) as client, sync_playwright() as pw:
            chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
            try:
                context=chromium.new_context(viewport={'width':width,'height':900})
                page=context.new_page()
                page.set_default_timeout(7000)
                delivery={'drop_signup':True}
                def relay(route):
                    request=route.request
                    url=urlsplit(request.url)
                    assert url.netloc==urlsplit(origin).netloc
                    result=client.request(request.method,url.path+('?' + url.query if url.query else ''),headers=request.all_headers(),content=request.post_data_buffer)
                    client.cookies.clear()
                    if url.path.endswith('/first-owner/verify') and result.status_code==200 and delivery['drop_signup']:
                        delivery['drop_signup']=False
                        route.abort()
                        return
                    route.fulfill(status=result.status_code,headers=dict(result.headers),body=result.content)
                context.route('**/*',relay)
                def enter():
                    page.goto(origin+'/first-owner')
                    page.get_by_label('דוא״ל סינתטי').fill('browser@example.test')
                    assert page.get_by_label('טלפון',exact=False).count()==0
                    page.get_by_role('button',name='קבלת קוד דמו').click()
                    code=page.get_by_role('status').inner_text().split()[-1]
                    page.get_by_label('קוד חד־פעמי').fill(code)
                    dropped=delivery['drop_signup']
                    page.get_by_role('button',name='אימות וכניסה').click()
                    if dropped:
                        expect(page.get_by_role('alert')).to_contain_text('הכניסה לא אומתה')
                        enter()
                    expect(page.get_by_role('heading',name='הגדרות המספרה')).to_be_visible()
                enter()
                draft_url=page.url
                calendar_url=draft_url.replace('/owner/setup','/owner/calendar')
                booking_day_url=calendar_url+'?date=2027-01-04'
                page.get_by_label('כן, ליצור כרטיס ספר לחשבון שלי').check()
                page.get_by_label('שם ציבורי בכרטיס הספר').fill('ספר דמו')
                page.get_by_label('שם המספרה',exact=True).fill('מספרת דמו חדשה')
                expect(page.get_by_role('button',name='שמירת בחירה')).to_be_disabled()
                expect(page.get_by_label('שם המספרה',exact=True)).to_have_value('מספרת דמו חדשה')
                page.get_by_role('button',name='שמירת טיוטה').click()
                expect(page.get_by_role('status')).to_contain_text('הטיוטה נשמרה')
                page.get_by_role('button',name='שמירת בחירה').click()
                expect(page.get_by_label('שם הספר',exact=True)).to_have_value('ספר דמו')
                expect(page.get_by_label('שם המספרה',exact=True)).to_have_value('מספרת דמו חדשה')
                page.get_by_role('button',name='יציאה',exact=True).click()
                expect(page.get_by_role('heading',name='כניסה לסביבת פיתוח')).to_be_visible()
                enter()
                assert page.url==draft_url
                expect(page.get_by_label('שם הספר',exact=True)).to_have_count(1)
                page.get_by_label('שם המספרה',exact=True).fill('מספרת דמו חדשה')
                page.get_by_label('טלפון המספרה',exact=True).fill('0505550100')
                page.get_by_role('button',name='הוספה לשעות העסק',exact=True).click()
                page.get_by_role('group',name='שעות העסק 1',exact=True).get_by_label('יום',exact=True).select_option('1')
                page.get_by_role('button',name='העתקת שעות העסק לספר זה').click()
                page.get_by_role('button',name='הוספת שירות',exact=True).click()
                page.get_by_label('שם השירות').fill('תספורת')
                page.get_by_label('מחיר בשקלים',exact=False).fill('80')
                page.get_by_role('group',name='ספרים שנותנים את השירות',exact=True).get_by_label('ספר דמו').check()
                page.get_by_role('button',name='שמירת טיוטה').click()
                expect(page.get_by_role('status')).to_contain_text('הטיוטה נשמרה')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.reload()
                expect(page.get_by_label('שם המספרה',exact=True)).to_have_value('מספרת דמו חדשה')
                page.get_by_label('אני מאשר להפעיל את ההגדרות להזמנות').check()
                page.get_by_role('button', name='החלת הגדרות ללא פתיחה', exact=True).click()
                expect(page.get_by_role('status')).to_contain_text('הקישור נשאר סגור')
                page.reload()
                page.get_by_label('בדקתי ידנית', exact=False).check()
                page.get_by_role('button',name='פתיחת הזמנות',exact=True).click()
                expect(page.get_by_role('status')).to_contain_text('הזמנת תורים פתוחה')
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    row=db.execute('SELECT slug,staff_id FROM synthetic_owners').fetchone()
                    guest_url=origin+f"/b/{row['slug']}/book/barber/{row['staff_id']}"
                # End owner session before taking the guest's public entry point.
                page.get_by_role('button',name='יציאה',exact=True).click()
                expect(page.get_by_role('heading',name='כניסה לסביבת פיתוח')).to_be_visible()
                page.goto(guest_url)
                page.get_by_role('button',name='קביעת תור בלי הרשמה').click()
                page.get_by_role('checkbox',name='תספורת').check()
                page.get_by_label('תאריך',exact=False).fill('2027-01-04')
                page.get_by_role('group',name='שעות פנויות').get_by_role('button').first.click()
                expect(page.get_by_role('heading',name='פרטי התור לאישור')).to_be_visible()
                expect(page.get_by_text('30 דקות · 80.00 ₪',exact=True)).to_be_visible()
                page.get_by_label('שם',exact=True).fill('אורח סינתטי')
                page.get_by_label('טלפון',exact=True).fill('0505550101')
                page.get_by_role('button',name='אישור וקביעת תור').click()
                expect(page.get_by_role('heading',name='התור נקבע')).to_be_visible()
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    bookings=[dict(row) for row in db.execute('SELECT * FROM appointments')]
                    assert len(bookings)==1
                    booking=bookings[0]
                page.goto(origin+'/first-owner')
                page.get_by_label('דוא״ל סינתטי').fill('browser@example.test')
                page.get_by_role('button',name='קבלת קוד דמו').click()
                page.get_by_label('קוד חד־פעמי').fill(page.get_by_role('status').inner_text().split()[-1])
                page.get_by_role('button',name='אימות וכניסה').click()
                # Wait for the application's asynchronous sign-in redirect before
                # requesting a dated deep link.
                expect(page).to_have_url(calendar_url.replace('/owner/calendar','/owner/dashboard'))
                expect(page.get_by_role('heading',name='התור הבא בכל הצוות',exact=True)).to_be_visible()
                page.get_by_label('תאריך בלוח הבקרה').fill('2027-01-04')
                dashboard_entry=page.locator(f'.dashboard-agenda [data-appointment-id="{booking["id"]}"]')
                expect(dashboard_entry).to_have_count(1)
                expect(dashboard_entry).to_contain_text('אורח סינתטי')
                page.get_by_role('link',name='ליומן המלא',exact=True).click()
                expect(page).to_have_url(booking_day_url)
                expect(page.get_by_role('heading',name='יומן תורים',exact=True)).to_be_visible()
                date_input=page.get_by_label('תאריך ביומן',exact=True)
                date_input.fill('2027-01-04')
                expect(date_input).to_have_value('2027-01-04')
                entry=page.locator(f'[data-appointment-id="{booking["id"]}"]')
                expect(entry).to_have_count(1)
                expect(entry).to_be_visible()
                expect(entry).to_contain_text('אורח סינתטי')
                expect(page.get_by_text('אורח סינתטי',exact=True).first).to_be_visible()
                page.goto(booking_day_url)
                page.reload()
                expect(page).to_have_url(booking_day_url)
                expect(date_input).to_have_value('2027-01-04')
                expect(entry).to_have_count(1)
                expect(entry).to_be_visible()
                expect(entry).to_contain_text('אורח סינתטי')
                expect(entry).to_contain_text('תספורת')
                expect(entry).to_contain_text(booking['start_datetime'][11:16])
                expect(page.get_by_text('אורח סינתטי',exact=True).first).to_be_visible()
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    assert [dict(row) for row in db.execute('SELECT * FROM appointments')]==[booking]
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            finally:
                chromium.close()
    finally:
        directory.cleanup()


@pytest.mark.parametrize('width,entry_suffix',[(320,''),(1280,'/login')])
def test_draft_owner_root_resumes_setup_and_handles_unknown_state(guest_clock,width,entry_suffix):
    """A signed-in unpublished salon never lands on an empty/published shell."""
    app,directory,origin=create_demo(test_port=18783)
    try:
        with TestClient(app,base_url=origin,client=('127.0.0.1',12345)) as client, sync_playwright() as pw:
            chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
            try:
                page=chromium.new_page(viewport={'width':width,'height':900})
                page.set_default_timeout(7000)
                mode={'value':'normal'}
                held_setup=[]
                def relay(route):
                    req=route.request
                    url=urlsplit(req.url)
                    assert url.netloc==urlsplit(origin).netloc
                    if url.path=='/api/v1/owner/setup' and req.method=='GET':
                        if mode['value']=='offline':
                            route.fulfill(status=503,json={'error':{'code':'TEST_UNAVAILABLE'}})
                            return
                        if mode['value']=='invalid':
                            route.fulfill(status=200,json={'requires_apply':'false'})
                            return
                        if mode['value']=='denied':
                            route.fulfill(status=401,json={'error':{'code':'TEST_UNAUTHENTICATED'}})
                            return
                    result=client.request(req.method,url.path+('?' + url.query if url.query else ''),
                                          headers=req.all_headers(),content=req.post_data_buffer)
                    client.cookies.clear()
                    if url.path=='/api/v1/owner/setup' and req.method=='GET' and mode['value']=='hold':
                        held_setup.append((route,result))
                        mode['value']='normal'
                        page.evaluate('window.__draftSetupHeld=true')
                        return
                    route.fulfill(status=result.status_code,headers=dict(result.headers),body=result.content)
                page.route('**/*',relay)
                page.goto(origin+'/first-owner')
                page.get_by_label('דוא״ל סינתטי').fill('draft-root@example.test')
                page.get_by_role('button',name='קבלת קוד דמו').click()
                page.get_by_label('קוד חד־פעמי').fill(page.get_by_role('status').inner_text().split()[-1])
                page.get_by_role('button',name='אימות וכניסה').click()
                draft_name=page.get_by_label('שם המספרה',exact=True)
                expect(draft_name).to_be_visible()
                draft_url=page.url
                assert draft_url.endswith('/owner/setup')
                root_url=draft_url.removesuffix('/owner/setup')+entry_suffix
                draft_name.fill('Unpublished synthetic salon')
                page.get_by_role('button',name='שמירת טיוטה').click()
                expect(page.get_by_role('status')).to_contain_text('הטיוטה נשמרה')
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    before=tuple(db.execute('SELECT revision,draft,published_snapshot,first_opening FROM owner_setup').fetchone())
                    assert before[2] is None
                    assert db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0]==0

                page.goto(root_url)
                expect(page).to_have_url(draft_url)
                expect(draft_name).to_have_value('Unpublished synthetic salon')
                expect(page.get_by_role('link',name='הגדרות המספרה',exact=True)).to_have_attribute('aria-current','page')
                expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_have_count(0)

                mode['value']='hold'
                page.goto(root_url)
                page.wait_for_function('window.__draftSetupHeld===true')
                expect(page.get_by_role('status')).to_contain_text('בודקים את מצב ההקמה של המספרה')
                assert len(held_setup)==1
                expect(page.get_by_role('navigation',name='ניווט ראשי')).to_have_count(0)
                expect(draft_name).to_have_count(0)
                expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_have_count(0)
                route,response=held_setup.pop()
                assert response.status_code==200 and response.json()['requires_apply'] is True
                route.fulfill(status=response.status_code,headers=dict(response.headers),body=response.content)
                expect(page).to_have_url(draft_url)
                expect(draft_name).to_have_value('Unpublished synthetic salon')

                for failure in ('offline','invalid'):
                    mode['value']=failure
                    page.goto(root_url)
                    expect(page.get_by_role('alert')).to_contain_text('לא ניתן לבדוק את מצב ההקמה')
                    expect(page).to_have_url(root_url)
                    expect(draft_name).to_have_count(0)
                    expect(page.get_by_role('heading',name='התור הבא בכל הצוות')).to_have_count(0)
                    expect(page.get_by_role('navigation',name='ניווט ראשי')).to_have_count(0)
                    mode['value']='normal'
                    page.get_by_role('button',name='ניסיון חוזר',exact=True).click()
                    expect(page).to_have_url(draft_url)
                    expect(draft_name).to_have_value('Unpublished synthetic salon')

                mode['value']='denied'
                page.goto(root_url)
                expect(page.get_by_role('heading',name='כניסה לסביבת פיתוח')).to_be_visible()
                expect(page).to_have_url(root_url)
                expect(draft_name).to_have_count(0)
                expect(page.get_by_role('navigation',name='ניווט ראשי')).to_have_count(0)
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    assert tuple(db.execute('SELECT revision,draft,published_snapshot,first_opening FROM owner_setup').fetchone())==before
                    assert db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0]==0
            finally:
                chromium.close()
    finally:
        directory.cleanup()
