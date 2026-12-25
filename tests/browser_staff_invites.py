"""Real UI-created card -> fresh account -> own calendar -> ordinary sign-in.
No fixture binds the new card. Guest booking regression: browser_guest_booking.py.
"""
from os import environ
from urllib.parse import urlsplit
from contextlib import closing
from app.db import database
from app.core.local_security import DEVELOPMENT_ORIGIN
from test_staff_invites import enabled
from test_auth_api import client,http_data


def test_ui_card_invitation_and_later_sign_in(enabled,client,http_data):
    from playwright.sync_api import sync_playwright,expect
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            owner=browser.new_page(viewport={'width':1280,'height':900})
            staff=browser.new_page(viewport={'width':320,'height':800})
            def relay(route):
                req=route.request
                url=urlsplit(req.url)
                if url.netloc!='127.0.0.1:8000':
                    route.abort(); return
                response=client.request(req.method,url.path+('?' + url.query if url.query else ''),
                    headers=req.all_headers(),content=req.post_data_buffer,follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code,headers=dict(response.headers),body=response.content)
            owner.route('**/*',relay)
            staff.route('**/*',relay)
            owner.goto(DEVELOPMENT_ORIGIN+'/b/demo/owner/setup')
            owner.get_by_label('קוד גישה',exact=True).fill(http_data[2]['OWNER'])
            owner.get_by_role('button',name='כניסה',exact=True).click()
            owner.get_by_label('טלפון המספרה',exact=True).fill('030000000')
            owner.get_by_role('button',name='הוספת ספר',exact=True).click()
            owner.get_by_label('שם הספר',exact=True).last.fill('ספר סינתטי חדש')
            owner.get_by_role('button',name='העתקת שעות העסק לספר זה',exact=True).last.click()
            owner.get_by_role('group',name='שירות 1',exact=True).get_by_label('ספר סינתטי חדש',exact=True).check()
            owner.get_by_role('button',name='שמירת טיוטה').click()
            expect(owner.get_by_text('הטיוטה נשמרה. הזמינות ללקוחות לא השתנתה.',exact=True)).to_be_visible()
            owner.get_by_label('אני מאשר להפעיל את ההגדרות להזמנות').check()
            owner.get_by_role('button',name='הפעלת שינויים',exact=True).click()
            expect(owner.get_by_text('ההגדרות הופעלו והזמנת תורים פתוחה.',exact=True)).to_be_visible()
            owner.get_by_role('link',name='צוות והרשאות',exact=True).click()
            owner.get_by_role('button',name='הנפקה או החלפה: ספר סינתטי חדש',exact=True).click()
            link=owner.get_by_label('קישור הזמנת דמו (מוצג פעם אחת)').input_value()
            staff.goto(link)
            expect(staff.get_by_text('כרטיס:',exact=False)).to_contain_text('ספר סינתטי חדש')
            staff.get_by_label('שם פרטי',exact=True).fill('ספר')
            staff.get_by_label('שם משפחה',exact=True).fill('סינתטי')
            staff.get_by_label('טלפון סינתטי',exact=True).fill('0500000000')
            staff.get_by_label('אני מאשר אימות מדומה ונתונים סינתטיים בלבד').check()
            staff.get_by_role('button',name='קבלת הזמנת הדמו').click()
            expect(staff.get_by_role('heading',name='היומן שלי',exact=True)).to_be_visible()
            code=staff.get_by_label('קוד גישה לדמו — שמרו לכניסה חוזרת').input_value()
            with closing(database.open_development_database(http_data[0])) as db:
                row=db.execute("SELECT user_id,email,phone,name FROM staff WHERE name='ספר סינתטי חדש'").fetchone()
                assert row and row['user_id'] and row['email'] is None
                assert row['name']=='ספר סינתטי חדש'
                private=db.execute('SELECT * FROM demo_staff_accounts WHERE user_id=?',(row['user_id'],)).fetchone()
                assert (private['first_name'],private['last_name'],private['phone'],private['email'])==('ספר','סינתטי','0500000000',None)
            staff.get_by_role('button',name='יציאה',exact=True).click()
            staff.get_by_label('קוד גישה',exact=True).fill(code)
            staff.get_by_role('button',name='כניסה',exact=True).click()
            expect(staff.get_by_role('heading',name='היומן שלי',exact=True)).to_be_visible()
        finally:
            browser.close()
