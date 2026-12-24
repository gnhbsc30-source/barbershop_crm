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
                page.goto(origin+'/first-owner')
                page.get_by_label('דוא״ל סינתטי').fill('browser@example.test')
                page.get_by_role('button',name='קבלת קוד דמו').click()
                page.get_by_label('קוד חד־פעמי').fill(page.get_by_role('status').inner_text().split()[-1])
                page.get_by_role('button',name='אימות וכניסה').click()
                page.goto(draft_url.replace('/owner/setup','/owner/calendar')+'?date=2027-01-04')
                expect(page.get_by_text('אורח סינתטי',exact=True).first).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            finally:
                chromium.close()
    finally:
        directory.cleanup()
