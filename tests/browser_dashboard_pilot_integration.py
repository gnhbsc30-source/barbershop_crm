"""One real loopback browser flow joining the accepted dashboard and pilot stacks."""
from contextlib import closing
from datetime import datetime
from os import environ
from socket import AF_INET, SOCK_STREAM, socket
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urljoin

import httpx2 as httpx
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app.db.database import open_development_database
from app.first_owner_demo import create_demo
from app.services import owner_appointments
from test_guest_booking import guest_clock
from test_guest_view import MOBILE
from test_staff_email import EMAIL
from test_synthetic_recovery import open_salon

DAY = '2027-01-04'
NEW_DAY = '2027-01-05'


@pytest.mark.parametrize('width', [320, 1280])
def test_owner_dashboard_staff_email_guest_move_cancel_real_http(guest_clock, monkeypatch, width):
    # Freeze the server calendar clock as well as the booking clocks. All
    # application data is from real, isolated HTTP endpoints and SQLite rows.
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 4, 8, tzinfo=tz)

    monkeypatch.setattr(owner_appointments, 'datetime', Frozen)
    inbox = []
    with socket(AF_INET, SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        assert port not in (8000, 8010)
        app, directory, origin = create_demo(test_port=port, staff_email=True,
                                             guest_mobile=lambda phone, code: inbox.append((phone, code)))
        with directory:
            server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port,
                                                    log_level='warning', access_log=False))
            thread = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
            thread.start()
            try:
                deadline = monotonic() + 10
                with httpx.Client(base_url=origin, trust_env=False, timeout=1) as readiness:
                    while monotonic() < deadline and thread.is_alive():
                        try:
                            if readiness.get('/health').status_code == 200:
                                break
                        except httpx.TransportError:
                            pass
                        sleep(0.05)
                    else:
                        pytest.fail('isolated pilot HTTP server did not start')
                headers = {'Origin': origin, 'X-CSRF-Protection': '1'}
                with httpx.Client(base_url=origin, headers=headers, trust_env=False) as seed:
                    slug, _, card, _ = open_salon(seed, headers, 'dashboard@example.test')
                base = origin + '/b/' + slug
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
                    try:
                        def page():
                            p = browser.new_page(viewport={'width': width, 'height': 900},
                                                 timezone_id='Asia/Jerusalem')
                            p.set_default_timeout(9000)
                            return p

                        owner, staff, guest, view = (page() for _ in range(4))
                        owner.goto(origin + '/first-owner')
                        owner.get_by_label('דוא״ל סינתטי').fill('dashboard@example.test')
                        owner.get_by_role('button', name='קבלת קוד דמו').click()
                        owner.get_by_label('קוד חד־פעמי').fill(owner.get_by_role('status').inner_text().split()[-1])
                        owner.get_by_role('button', name='אימות וכניסה').click()
                        expect(owner).to_have_url(base + '/owner/dashboard')
                        expect(owner.get_by_role('heading', name='התור הבא בכל הצוות')).to_be_visible()
                        owner.get_by_role('link', name='צוות והרשאות').click()
                        owner.get_by_label('מייל להזמנת').fill(EMAIL)
                        owner.get_by_role('button', name='הנפקת הזמנה').click()

                        staff.goto(owner.get_by_label('קישור הזמנת דמו').input_value())
                        staff.get_by_label('שם פרטי').fill('ספר')
                        staff.get_by_label('שם משפחה').fill('סינתטי')
                        staff.get_by_label('טלפון סינתטי').fill(MOBILE)
                        with staff.expect_response(lambda r: r.url.endswith('/staff-invite/code')) as otp_reply:
                            staff.get_by_role('button', name='בקשת קוד במייל').click()
                        assert otp_reply.value.status == 200
                        reply = otp_reply.value.json()
                        assert set(reply) == {'challenge'}
                        # Test-only synthetic outbox; no OTP route, email or SMS.
                        mail = app.state.staff_email.receive(EMAIL, reply['challenge'])
                        assert mail
                        staff.get_by_label('קוד חד־פעמי').fill(mail)
                        staff.get_by_role('button', name='אימות והצטרפות').click()
                        expect(staff.get_by_role('heading', name='היומן שלי', exact=True)).to_be_visible()
                        assert staff.url == base + '/staff/calendar'
                        expect(staff.get_by_role('link', name='צוות והרשאות')).to_have_count(0)

                        owner.get_by_role('link', name='יומן', exact=True).click()
                        owner.get_by_text('קישורי הזמנה אישיים', exact=True).click()
                        guest_url = owner.get_by_role('textbox', name='קישור של Demo staff', exact=True).input_value()
                        assert guest_url == base + f'/book/barber/{card}'
                        guest.goto(guest_url)
                        guest.get_by_role('button', name='קביעת תור בלי הרשמה').click()
                        guest.get_by_role('checkbox', name='Demo haircut').check()
                        guest.get_by_label('תאריך', exact=True).fill(DAY)
                        guest.get_by_role('group', name='שעות פנויות').get_by_role(
                            'button', name='13:00', exact=True).click()
                        guest.get_by_label('שם', exact=True).fill('Synthetic visitor')
                        guest.get_by_label('טלפון', exact=True).fill(MOBILE)
                        guest.get_by_role('button', name='אישור וקביעת תור').click()
                        link = guest.get_by_role('link', name='צפייה בתור עם קוד לנייד')
                        expect(link).to_be_visible()
                        personal = urljoin(guest.url, link.get_attribute('href'))
                        assert '/guest-view#' in personal

                        with closing(open_development_database(app.state.auth_database_path)) as db:
                            appointment = dict(db.execute('SELECT id,staff_id,customer_id,start_datetime,status FROM appointments').fetchone())
                            assert appointment['staff_id'] == int(card)
                            assert appointment['status'] == 'BOOKED'
                            assert appointment['start_datetime'] == DAY + 'T13:00:00'
                            assert db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0] == 1
                            assert db.execute('SELECT customer_type FROM customers').fetchone()[0] == 'GUEST'
                        appointment_id = appointment['id']

                        def check_dashboard(day, start, flag):
                            owner.goto(base + '/owner/dashboard?date=' + day)
                            row = owner.locator(f'.dashboard-agenda [data-appointment-id="{appointment_id}"]')
                            expect(row).to_have_count(1)
                            expect(row).to_be_visible()
                            expect(row).to_contain_text('Synthetic visitor')
                            expect(row).to_contain_text(start)
                            expect(row.locator('.dashboard-flag')).to_have_text(flag)
                            assert owner.evaluate('document.documentElement.scrollWidth <= innerWidth')
                            return row

                        check_dashboard(DAY, '13:00', 'נקבע')
                        expect(owner.locator('.dashboard-summary .dashboard-metric b')).to_have_text(['1','1','0','0'])
                        staff.reload()
                        staff.get_by_label('בחירת תאריך', exact=True).fill(DAY)
                        staff_row = staff.locator(f'#staff-entry-{appointment_id}')
                        expect(staff_row).to_contain_text('13:00')
                        expect(staff_row).to_contain_text('Synthetic visitor')
                        expect(staff.get_by_role('button', name='הזזת תור', exact=False)).to_have_count(0)

                        view.goto(personal)
                        expect(view.get_by_text('Demo haircut')).to_have_count(0)
                        view.get_by_role('button', name='בקשת קוד לנייד המדומה').click()
                        expect(view.get_by_label('קוד חד־פעמי')).to_be_visible()
                        assert len(inbox) == 1 and inbox[0][0] == MOBILE
                        view.get_by_label('קוד חד־פעמי').fill(inbox[0][1])
                        view.get_by_role('button', name='אימות וצפייה').click()
                        expect(view.get_by_text('Demo haircut')).to_be_visible()
                        expect(view.get_by_text('Synthetic visitor')).to_have_count(0)
                        view.get_by_role('button', name='ניהול התור').click()
                        view.get_by_role('button', name='שינוי מועד התור').click()
                        view.get_by_label('תאריך חדש').fill(NEW_DAY)
                        view.get_by_label('שעה חדשה').select_option(NEW_DAY+'T12:00:00')
                        view.get_by_role('button', name='לבדיקת המועד החדש').click()
                        expect(view.get_by_role('heading', name='לאשר שינוי תור?')).to_be_visible()
                        view.get_by_role('button', name='אישור שינוי תור').click()
                        expect(view.get_by_text(NEW_DAY+' · 12:00', exact=False)).to_be_visible()
                        expect(view.get_by_role('heading', name='לאשר שינוי תור?')).to_have_count(0)

                        owner.reload()
                        expect(owner.locator('.dashboard-summary .dashboard-metric b')).to_have_text(['0','0','0','0'])
                        expect(owner.locator(f'.dashboard-agenda [data-appointment-id="{appointment_id}"]')).to_have_count(0)
                        expect(owner.locator('.dashboard-alerts').get_by_text('לקוח שינה תור', exact=True)).to_be_visible()
                        check_dashboard(NEW_DAY, '12:00', 'נקבע')
                        expect(owner.locator('.dashboard-summary .dashboard-metric b')).to_have_text(['1','1','0','0'])
                        expect(owner.locator('.dashboard-alerts').get_by_text('לקוח שינה תור', exact=True)).to_be_visible()
                        staff.reload()
                        staff.get_by_label('בחירת תאריך', exact=True).fill(NEW_DAY)
                        expect(staff_row).to_contain_text('12:00')

                        # Departure closes booking and revokes staff access, but
                        # the appointment must remain visible in the owner dashboard.
                        owner.get_by_role('link', name='הגדרות המספרה').click()
                        owner.get_by_role('button', name='סיום עבודה במספרה').click()
                        owner.get_by_role('button', name='אישור סיום עבודה').click()
                        expect(owner.get_by_role('status')).to_contain_text('התורים הקיימים נשמרו.')
                        check_dashboard(NEW_DAY, '12:00', 'נקבע')
                        staff.reload()
                        expect(staff.get_by_label('מייל סינתטי')).to_be_visible()
                        expect(staff.get_by_role('heading', name='היומן שלי', exact=True)).to_have_count(0)
                        expect(staff_row).to_have_count(0)
                        guest.reload()
                        expect(guest.get_by_text('הקישור לספר הזה לא זמין.', exact=True)).to_be_visible()
                        expect(guest.get_by_role('button', name='קביעת תור בלי הרשמה')).to_have_count(0)
                        view.get_by_role('button', name='ניהול התור').click()
                        expect(view.get_by_role('button', name='ביטול תור', exact=True)).to_be_visible()
                        expect(view.get_by_role('button', name='שינוי מועד התור')).to_have_count(0)
                        view.get_by_role('button', name='ביטול תור', exact=True).click()
                        view.get_by_role('button', name='אישור ביטול תור').click()
                        expect(view.get_by_role('alert')).to_contain_text('הביטול נשמר')
                        check_dashboard(NEW_DAY, '12:00', 'בוטל')
                        expect(owner.locator('.dashboard-summary .dashboard-metric b')).to_have_text(['1','0','0','1'])
                        expect(owner.locator('.dashboard-alerts').get_by_text('לקוח ביטל תור', exact=False)).to_have_count(1)

                        with closing(open_development_database(app.state.auth_database_path)) as db:
                            final = [dict(row) for row in db.execute('SELECT id,staff_id,customer_id,start_datetime,status FROM appointments')]
                            assert final == [{**appointment, 'start_datetime': NEW_DAY+'T12:00:00', 'status':'CANCELLED'}]
                    finally:
                        browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=10)
                assert not thread.is_alive(), 'isolated test server failed to stop'
