"""Normal UI paths with both temporary pilot options enabled; isolated Chromium ASGI relay."""
from contextlib import closing
from os import environ
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from app.db.database import open_development_database
from test_guest_booking import guest_clock
from test_guest_view import MOBILE
from test_pilot_integrated import DAY, integrated
from test_staff_email import EMAIL


@pytest.mark.parametrize('width', [320, 1280])
def test_integrated_invited_staff_and_guest_browser(integrated, width):
    client, headers, slug, _, card, _, inbox = integrated
    origin = headers['Origin']
    base = origin + '/b/' + slug
    client.cookies.clear()
    mail = {}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                assert url.netloc == urlsplit(origin).netloc
                reply = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                                       headers=request.all_headers(), content=request.post_data_buffer)
                client.cookies.clear()
                if url.path.endswith(('/staff-invite/code', '/staff-login/code')) and reply.status_code == 200:
                    assert set(reply.json()) == {'challenge'}
                    mail['code'] = client.app.state.staff_email.receive(EMAIL, reply.json()['challenge'])
                route.fulfill(status=reply.status_code, headers=dict(reply.headers), body=reply.content)

            def new_page():
                context = browser.new_context(viewport={'width': width, 'height': 900})
                context.route('**/*', relay)
                page = context.new_page()
                page.set_default_timeout(7000)
                return page

            owner, staff, guest = new_page(), new_page(), new_page()
            owner.goto(origin + '/first-owner')
            owner.get_by_label('דוא״ל סינתטי').fill('owner@example.test')
            owner.get_by_role('button', name='קבלת קוד דמו').click()
            owner.get_by_label('קוד חד־פעמי').fill(owner.get_by_role('status').inner_text().split()[-1])
            owner.get_by_role('button', name='אימות וכניסה').click()
            owner.get_by_role('link', name='צוות והרשאות').click()
            owner.get_by_label('מייל להזמנת').fill(EMAIL)
            owner.get_by_role('button', name='הנפקת הזמנה').click()
            staff.goto(owner.get_by_label('קישור הזמנת דמו').input_value())
            staff.get_by_label('שם פרטי').fill('ספר')
            staff.get_by_label('שם משפחה').fill('סינתטי')
            staff.get_by_label('טלפון סינתטי').fill(MOBILE)
            staff.get_by_role('button', name='בקשת קוד במייל').click()
            field = staff.get_by_label('קוד חד־פעמי')
            expect(field).to_be_visible()
            field.fill(mail.pop('code'))
            staff.get_by_role('button', name='אימות והצטרפות').click()
            expect(staff.get_by_role('heading', name='היומן שלי', exact=True)).to_be_visible()
            assert staff.url == base + '/staff/calendar'
            assert not inbox
            expect(staff.get_by_role('link', name='צוות והרשאות')).to_have_count(0)
            staff.get_by_role('button', name='יציאה', exact=True).click()
            staff.get_by_label('מייל סינתטי').fill(EMAIL)
            staff.get_by_role('button', name='בקשת קוד במייל').click()
            expect(field).to_be_visible()
            field.fill(mail.pop('code'))
            staff.get_by_role('button', name='אימות וכניסה').click()
            expect(staff.get_by_role('heading', name='היומן שלי', exact=True)).to_be_visible()

            owner.get_by_role('link', name='יומן', exact=True).click()
            owner.get_by_text('קישורי הזמנה אישיים', exact=True).click()
            guest_url = owner.get_by_role('textbox', name='קישור של Demo staff', exact=True).input_value()
            assert guest_url == base + f'/book/barber/{card}'
            guest.goto(guest_url)
            guest.get_by_role('button', name='קביעת תור בלי הרשמה').click()
            guest.get_by_role('checkbox', name='Demo haircut').check()
            guest.get_by_label('תאריך', exact=True).fill(DAY)
            guest.get_by_role('group', name='שעות פנויות').get_by_role('button').first.click()
            guest.get_by_label('שם', exact=True).fill('Integrated guest')
            guest.get_by_label('טלפון', exact=True).fill(MOBILE)
            guest.get_by_role('button', name='אישור וקביעת תור').click()
            view_link = guest.get_by_role('link', name='צפייה בתור עם קוד לנייד')
            expect(view_link).to_be_visible()
            href = view_link.get_attribute('href')
            assert href and '/guest-view#' in href
            from urllib.parse import urljoin
            personal = urljoin(guest.url, href)
            guest.context.close()

            view = new_page()
            view.goto(personal)
            expect(view.get_by_role('heading', name='צפייה בתור')).to_be_visible()
            expect(view.get_by_text('Demo haircut')).to_have_count(0)
            view.get_by_role('button', name='בקשת קוד לנייד המדומה').click()
            otp = view.get_by_label('קוד חד־פעמי')
            expect(otp).to_be_visible()
            assert len(inbox) == 1 and inbox[0][0] == MOBILE
            assert not mail
            otp.fill(inbox[0][1])
            view.get_by_role('button', name='אימות וצפייה').click()
            expect(view.get_by_text('Demo haircut')).to_be_visible()
            expect(view.get_by_text('80.00 ₪', exact=False)).to_be_visible()
            assert view.url == origin + '/guest-view'
            expect(view.get_by_role('heading', name='היומן שלי')).to_have_count(0)
            expect(view.get_by_text('Integrated guest')).to_have_count(0)

            with closing(open_development_database(client.app.state.auth_database_path)) as db:
                row = db.execute('SELECT id,staff_id,start_datetime FROM appointments').fetchone()
                assert row['staff_id'] == int(card)
                assert db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0] == 1
                assert db.execute('SELECT COUNT(*) FROM demo_staff_accounts').fetchone()[0] == 1
                assert db.execute('SELECT customer_type FROM customers').fetchone()[0] == 'GUEST'
            owner.reload()
            owner.get_by_label('תאריך ביומן', exact=True).fill(DAY)
            staff.reload()
            staff.get_by_label('בחירת תאריך', exact=True).fill(DAY)
            for page, locator in ((owner, f'[data-appointment-id="{row["id"]}"]'),
                                  (staff, f'#staff-entry-{row["id"]}')):
                entry = page.locator(locator)
                expect(entry).to_have_count(1)
                expect(entry).to_be_visible()
                expect(entry).to_contain_text('Integrated guest')
                expect(entry).to_contain_text(row['start_datetime'][11:16])
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            expect(staff.get_by_role('button', name='הזזת תור', exact=False)).to_have_count(0)
        finally:
            browser.close()
