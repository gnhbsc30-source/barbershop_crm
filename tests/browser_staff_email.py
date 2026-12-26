"""Headless Chromium, disposable ASGI relay. No listening sockets or delivery provider."""
from os import environ
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright
from test_staff_email import EMAIL, pilot


@pytest.mark.parametrize('width,drop', [(320, True), (1280, False)])
def test_owner_invites_staff_email(pilot, width, drop):
    client, headers, _, _, root, _ = pilot
    origin = headers['Origin']
    base = origin + '/b/' + root.split('/')[-1]
    client.cookies.clear()
    delivery = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                assert url.netloc == urlsplit(origin).netloc
                result = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                                        headers=request.all_headers(), content=request.post_data_buffer)
                client.cookies.clear()
                if url.path.endswith('/code') and result.status_code == 200:
                    delivery['code'] = client.app.state.staff_email.receive(EMAIL, result.json()['challenge'])
                if drop and url.path.endswith('/accept') and result.status_code == 200:
                    route.abort()
                    return
                route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)

            def new_page():
                context = browser.new_context(viewport={'width':width, 'height':900})
                context.route('**/*', relay)
                page = context.new_page()
                page.set_default_timeout(5000)
                return page

            owner, staff = new_page(), new_page()
            owner.goto(origin + '/first-owner')
            owner.get_by_label('דוא״ל סינתטי').fill('owner@example.test')
            owner.get_by_role('button', name='קבלת קוד דמו').click()
            owner.get_by_label('קוד חד־פעמי').fill(owner.get_by_role('status').inner_text().split()[-1])
            owner.get_by_role('button', name='אימות וכניסה').click()
            owner.get_by_role('link', name='צוות והרשאות').click()
            owner.get_by_label('מייל להזמנת').fill(EMAIL)
            owner.get_by_role('button', name='הנפקת הזמנה').click()
            link = owner.get_by_label('קישור הזמנת דמו').input_value()
            staff.goto(link.split('#')[0] + '#' + 'x' * 43)
            expect(staff.get_by_role('alert')).to_contain_text('ההזמנה אינה זמינה')
            # Following the corrected link in this tab only changes the fragment.
            staff.goto(link)
            staff.get_by_label('שם פרטי').fill('ספר')
            staff.get_by_label('שם משפחה').fill('דמו')
            staff.get_by_label('טלפון סינתטי').fill('0505550101')

            def verify(label):
                staff.get_by_role('button', name='בקשת קוד במייל').click()
                field = staff.get_by_label('קוד חד־פעמי')
                expect(field).to_be_visible()
                assert not urlsplit(staff.url).fragment
                assert staff.locator('input[type=password]').count() == 0
                assert staff.evaluate('document.documentElement.scrollWidth <= innerWidth')
                code = delivery.pop('code')
                assert EMAIL not in staff.locator('body').inner_text()
                assert code not in staff.locator('body').inner_text()
                if label == 'אימות והצטרפות':
                    field.fill(f'{(int(code)+1)%1000000:06d}')
                    staff.get_by_role('button', name=label).click()
                    expect(staff.get_by_role('alert')).to_contain_text('האימות לא הושלם')
                    expect(calendar).to_have_count(0)
                field.fill(code)
                staff.get_by_role('button', name=label).click()

            calendar = staff.get_by_role('heading', name='היומן שלי', exact=True)
            verify('אימות והצטרפות')
            if drop:
                expect(staff.get_by_role('alert')).to_contain_text('לא התקבל אישור')
                staff.get_by_role('link', name='היומן שלי וכניסה חוזרת במייל').click()
            else:
                expect(calendar).to_be_visible()
                staff.get_by_role('button', name='יציאה', exact=True).click()
            staff.get_by_label('מייל סינתטי').fill(EMAIL)
            verify('אימות וכניסה')
            expect(calendar).to_be_visible()
            owner.get_by_role('button', name='רענון מצב הצוות').click()
            expect(owner.get_by_text('חשבון מחובר', exact=False).first).to_be_visible()
        finally:
            browser.close()


@pytest.mark.parametrize('join,event', [(True, 'pagehide'), (False, 'visibilitychange')])
def test_staff_email_privacy_lifecycle(pilot, join, event):
    """Lifecycle events synchronously clear typed data and invalidate late responses."""
    from time import monotonic
    from test_staff_email import issue, accept, receive
    from playwright.sync_api import Error
    client, headers, _, _, root, _ = pilot
    origin = headers['Origin']
    base = origin + '/b/' + root.split('/')[-1]
    token = issue(pilot)
    client.cookies.clear()
    if not join:
        assert accept(pilot, token, receive(pilot, token)).status_code == 200
        client.cookies.clear()
    delivery = {}
    delayed = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            context = browser.new_context(viewport={'width': 320 if join else 1280, 'height': 900})
            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                assert url.netloc == urlsplit(origin).netloc
                result = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                                        headers=request.all_headers(), content=request.post_data_buffer)
                client.cookies.clear()
                if url.path.endswith('/code') and result.status_code == 200:
                    delivery['code'] = client.app.state.staff_email.receive(EMAIL, result.json()['challenge'])
                    if delivery.pop('delay', False):
                        delayed.append((route, result))
                        return
                if url.path.endswith(('/accept', '/verify')) and result.status_code == 200 and delivery.pop('delay_verify', False):
                    delayed.append((route, result))
                    return
                route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)
            context.route('**/*', relay)
            page = context.new_page()
            page.set_default_timeout(5000)
            page.goto(base + ('/staff/join#' + token if join else '/staff/calendar'))
            fields = [('שם פרטי', 'ספר'), ('שם משפחה', 'דמו'), ('טלפון סינתטי', '0505550101')] if join else [('מייל סינתטי', EMAIL)]
            def fill():
                for label, value in fields:
                    page.get_by_label(label).fill(value)
            def hide_and_restore():
                if event == 'pagehide':
                    page.evaluate("""() => window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}))""")
                    page.evaluate("""() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))""")
                else:
                    page.evaluate("""() => {
                      Object.defineProperty(document, 'visibilityState', {configurable:true,value:'hidden'});
                      document.dispatchEvent(new Event('visibilitychange'));
                      delete document.visibilityState;
                      document.dispatchEvent(new Event('visibilitychange'));
                    }""")
            def assert_cleared():
                for label, _ in fields:
                    expect(page.get_by_label(label)).to_have_value('')
                expect(page.get_by_label('קוד חד־פעמי')).to_have_count(0)
                expect(page.get_by_role('button', name='בקשת קוד במייל')).to_be_enabled()
            def release_delayed():
                route, result = delayed.pop()
                # Abort is legitimate when the lifecycle invalidated the original request.
                try:
                    route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)
                except Error as failure:
                    assert 'abort' in str(failure).lower() or 'route' in str(failure).lower()
            def wait_for_held_response():
                # A busy label precedes the actual HTTP request. Pump Playwright
                # events until the relay has completed and recorded that response.
                deadline = monotonic() + 5
                while not delayed and monotonic() < deadline:
                    page.wait_for_timeout(10)
                assert len(delayed) == 1

            fill()
            page.get_by_role('button', name='בקשת קוד במייל').click()
            expect(page.get_by_label('קוד חד־פעמי')).to_be_visible()
            page.get_by_label('קוד חד־פעמי').fill(delivery['code'])
            hide_and_restore()
            assert_cleared()

            fill()
            delivery['delay'] = True
            page.get_by_role('button', name='בקשת קוד במייל').click()
            # Route handler has obtained the challenge but holds the HTTP response.
            page.wait_for_function("document.querySelector('[role=status]').textContent.includes('מבקשים קוד')")
            wait_for_held_response()
            hide_and_restore()
            release_delayed()
            assert_cleared()
            # A new request remains possible with the same invited identity.
            fill()
            page.get_by_role('button', name='בקשת קוד במייל').click()
            expect(page.get_by_label('קוד חד־פעמי')).to_be_visible()
            code = delivery['code']
            page.get_by_label('קוד חד־פעמי').fill(code)
            delivery['delay_verify'] = True
            page.get_by_role('button', name='אימות והצטרפות' if join else 'אימות וכניסה').click()
            page.wait_for_function("document.querySelector('[role=status]').textContent.includes('מאמתים')")
            wait_for_held_response()
            # Verification succeeded server-side, but the response is interrupted.
            # The client must not replay it or repopulate the old form.
            hide_and_restore()
            release_delayed()
            expect(page.get_by_role('alert')).to_contain_text('לא התקבל אישור')
            for label, _ in fields:
                expect(page.get_by_label(label)).to_have_count(0)
            expect(page.get_by_label('קוד חד־פעמי')).to_have_count(0)
            calendar = page.get_by_role('heading', name='היומן שלי', exact=True)
            expect(calendar).to_have_count(0)
            page.get_by_role('link', name='היומן שלי וכניסה חוזרת במייל').click()
            email = page.get_by_label('מייל סינתטי')
            expect(calendar.or_(email)).to_be_visible()
            if email.is_visible():
                email.fill(EMAIL)
                page.get_by_role('button', name='בקשת קוד במייל').click()
                expect(page.get_by_label('קוד חד־פעמי')).to_be_visible()
                page.get_by_label('קוד חד־פעמי').fill(delivery['code'])
                page.get_by_role('button', name='אימות וכניסה').click()
            expect(calendar).to_be_visible()
        finally:
            browser.close()
