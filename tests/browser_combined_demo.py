"""UI acceptance with real shell and isolated HTTP relay; never uses port 8000/8010."""
from contextlib import closing
from os import environ
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from fastapi.testclient import TestClient
from app.first_owner_demo import create_demo
from app.db import database
from test_guest_booking import guest_clock


@pytest.mark.parametrize('width',[320,1280])
def test_combined_owner_join_booking(guest_clock,width):
    app,directory,origin=create_demo(test_port=18773)
    try:
        with closing(database.open_development_database(app.state.first_owner_database)) as db:
            for table in ('businesses','users','staff','appointments'):
                assert db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0
        with TestClient(app,base_url=origin,client=('127.0.0.1',12345)) as client, sync_playwright() as pw:
            chromium=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
            try:
                context=chromium.new_context(viewport={'width':width,'height':900})
                page=context.new_page()
                page.set_default_timeout(7000)
                def relay(route):
                    req=route.request
                    url=urlsplit(req.url)
                    assert url.netloc==urlsplit(origin).netloc
                    client.cookies.clear()
                    result=client.request(req.method,url.path+('?' + url.query if url.query else ''),headers=req.all_headers(),content=req.post_data_buffer,follow_redirects=False)
                    client.cookies.clear()
                    route.fulfill(status=result.status_code,headers=dict(result.headers),body=result.content)
                context.route('**/*',relay)
                def enter():
                    page.goto(origin+'/first-owner')
                    page.get_by_label('דוא״ל סינתטי').fill('browser@example.test')
                    assert page.get_by_label('טלפון',exact=False).count()==0
                    page.get_by_role('button',name='קבלת קוד דמו').click()
                    code=page.get_by_role('status').inner_text().split()[-1]
                    page.get_by_label('קוד חד־פעמי').fill(code)
                    page.get_by_role('button',name='אימות וכניסה').click()
                    expect(page.get_by_role('heading',name='הגדרות המספרה')).to_be_visible()
                enter()
                draft_url=page.url
                nav=page.get_by_role('navigation',name='ניווט ראשי')
                expect(nav.locator('[aria-current="page"]')).to_have_count(1)
                expect(nav.get_by_role('link',name='הגדרות המספרה',exact=True)).to_have_attribute('aria-current','page')
                calendar_url=draft_url.replace('/owner/setup','/owner/calendar')
                booking_day_url=calendar_url+'?date=2027-01-04'
                page.get_by_label('מנהל בלבד',exact=True).check()
                page.get_by_role('button',name='שמירת בחירה').click()
                expect(page.get_by_label('שם הספר',exact=True)).to_have_count(0)
                page.get_by_role('button',name='הוספת ספר',exact=True).click()
                page.get_by_label('שם הספר',exact=True).fill('ספר דמו')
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
                page.get_by_role('link', name='צוות והרשאות', exact=True).click()
                page.get_by_role('button', name='הנפקה או החלפה: ' + 'ספר דמו', exact=True).click()
                staff=chromium.new_context(viewport={'width':width,'height':900}).new_page()
                staff.context.route('**/*',relay)
                staff.goto(page.get_by_label('קישור הזמנת דמו (מוצג פעם אחת)').input_value())
                staff.get_by_label('שם פרטי', exact=True).fill('ספר')
                staff.get_by_label('שם משפחה', exact=True).fill('סינתטי')
                staff.get_by_label('טלפון סינתטי', exact=True).fill('0500000000')
                staff.get_by_label('אני מאשר אימות מדומה ונתונים סינתטיים בלבד').check()
                staff.get_by_role('button', name='קבלת הזמנת הדמו').click()
                expect(staff.get_by_role('heading', name='היומן שלי', exact=True)).to_be_visible()
                code = staff.get_by_label('קוד גישה לדמו — שמרו לכניסה חוזרת').input_value()
                staff.get_by_role('button', name='יציאה', exact=True).click()
                staff.get_by_label('קוד גישה', exact=True).fill(code)
                staff.get_by_role('button', name='כניסה', exact=True).click()
                expect(staff.get_by_role('heading', name='היומן שלי', exact=True)).to_be_visible()
                page.get_by_role('link',name='יומן',exact=True).click()
                page.get_by_text('קישורי הזמנה אישיים',exact=True).click()
                guest_url=page.get_by_role('textbox',name='קישור של ספר דמו',exact=True).input_value()
                assert guest_url.startswith(origin+'/b/') and '/book/barber/' in guest_url
                guest=chromium.new_context(viewport={'width':width,'height':900}).new_page()
                guest.context.route('**/*',relay)
                guest.set_default_timeout(7000)
                guest.goto(guest_url)
                guest.get_by_role('button',name='קביעת תור בלי הרשמה').click()
                guest.get_by_role('checkbox',name='תספורת').check()
                guest.get_by_label('תאריך',exact=True).fill('2027-01-04')
                guest.get_by_role('group',name='שעות פנויות').get_by_role('button').first.click()
                expect(guest.get_by_role('heading',name='פרטי התור לאישור')).to_be_visible()
                guest.get_by_label('שם',exact=True).fill('אורח סינתטי')
                guest.get_by_label('טלפון',exact=True).fill('0505550101')
                guest.get_by_role('button',name='אישור וקביעת תור').click()
                expect(guest.get_by_role('heading',name='התור נקבע')).to_be_visible()
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    row=db.execute('SELECT business_id,id FROM staff').fetchone()
                    assert db.execute('SELECT staff_id FROM synthetic_owners').fetchone()[0] is None
                    rows=db.execute('SELECT business_id,staff_id FROM appointments').fetchall()
                    assert len(rows)==1 and tuple(rows[0])==tuple(row)
                page.goto(booking_day_url)
                page.reload()
                expect(page).to_have_url(booking_day_url)
                expect(page.get_by_label('תאריך ביומן',exact=True)).to_have_value('2027-01-04')
                staff.reload()
                staff.get_by_label('בחירת תאריך',exact=True).fill('2027-01-04')
                with closing(database.open_development_database(app.state.auth_database_path)) as db:
                    booking=dict(db.execute('SELECT * FROM appointments').fetchone())
                for calendar,selector in ((page,f'[data-appointment-id="{booking["id"]}"]'),(staff,f'#staff-entry-{booking["id"]}')):
                    entry=calendar.locator(selector)
                    expect(entry).to_have_count(1)
                    expect(entry).to_be_visible()
                    expect(entry).to_contain_text('אורח סינתטי')
                    expect(entry).to_contain_text('תספורת')
                    expect(entry).to_contain_text(booking['start_datetime'][11:16])
                    assert calendar.evaluate('document.documentElement.scrollWidth <= innerWidth')
                expect(staff.get_by_role('button',name='הזזת תור',exact=False)).to_have_count(0)
                guest.context.close()
                page.get_by_role('button',name='יציאה',exact=True).click()
                expect(page.get_by_role('heading',name='כניסה לסביבת פיתוח')).to_be_visible()
                page.goto(origin+'/first-owner')
                page.get_by_label('דוא״ל סינתטי').fill('browser@example.test')
                page.get_by_role('button',name='קבלת קוד דמו').click()
                page.get_by_label('קוד חד־פעמי').fill(page.get_by_role('status').inner_text().split()[-1])
                page.get_by_role('button',name='אימות וכניסה').click()
                # Verification redirects asynchronously. Observe the actual signed-in
                # destination before navigating to a different URL; otherwise the
                # application's redirect can abort or replace the test's deep link.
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


@pytest.mark.parametrize('width', [320, 1280])
def test_inspection_calendar_setup_and_public_link(tmp_path, width):
    from app.synthetic_storage import copy_storage
    from test_synthetic_recovery import contents, demo, open_salon

    live = tmp_path.resolve() / 'live'
    with demo(live, create=True) as (client, headers):
        slug, _, staff, _ = open_salon(client, headers, 'browser@example.test')
    backup, restored = live.parent / 'snapshot', live.parent / 'inspection'
    copy_storage(live, backup, restore=False)
    copy_storage(backup, restored, restore=True)
    before = contents(restored)
    with demo(restored) as (client, headers), sync_playwright() as pw:
        origin = headers['Origin']

        def relay(route):
            request = route.request
            url = urlsplit(request.url)
            assert url.netloc == urlsplit(origin).netloc
            client.cookies.clear()
            response = client.request(request.method, request.url, headers=request.all_headers(),
                                      content=request.post_data_buffer, follow_redirects=False)
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

        with pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE')) as browser:
            page = browser.new_page(viewport={'width': width, 'height': 900})
            page.route('**/*', relay)
            page.goto(origin + '/first-owner')
            page.get_by_label('דוא״ל סינתטי').fill('browser@example.test')
            page.get_by_role('button', name='קבלת קוד דמו').click()
            page.get_by_label('קוד חד־פעמי').fill(page.get_by_role('status').inner_text().split()[-1])
            page.get_by_role('button', name='אימות וכניסה').click()
            notice = page.get_by_text('עותק משוחזר לצפייה בלבד. ההזמנות סגורות.', exact=True)
            expect(page.get_by_role('heading', name='יומן תורים')).to_be_visible()
            expect(notice).to_be_visible()
            nav=page.get_by_role('navigation',name='ניווט ראשי')
            expect(nav.locator('[aria-current="page"]')).to_have_count(1)
            expect(nav.get_by_role('link',name='יומן',exact=True)).to_have_attribute('aria-current','page')
            expect(nav.get_by_role('link',name='תור חדש',exact=True)).to_have_count(0)
            expect(nav.get_by_role('link',name='צוות והרשאות',exact=True)).to_have_count(0)
            expect(page.get_by_text('קישורי הזמנה אישיים')).to_have_count(0)
            page.get_by_role('link', name='הגדרות המספרה').click()
            expect(page.get_by_label('שם המספרה', exact=True)).to_be_disabled()
            expect(page.get_by_role('button', name='פתיחת הזמנות')).to_have_count(0)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.context.clear_cookies()
            page.goto(f'{origin}/b/{slug}/book/barber/{staff}')
            expect(notice).to_be_visible()
            expect(page.get_by_role('button', name='קביעת תור בלי הרשמה')).to_have_count(0)
    assert contents(restored) == before
