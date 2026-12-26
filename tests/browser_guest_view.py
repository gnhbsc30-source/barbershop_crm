"""Synthetic booking to guest view through the built Hebrew browser shell."""
from datetime import datetime, timezone
from os import environ
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from test_guest_booking import guest_clock, get_appointments
from test_guest_view import MOBILE, book, pilot, salon
from test_tenant_context import execute


def hide_page(page):
    page.evaluate('''() => {
      Object.defineProperty(document, 'hidden', {value:true, configurable:true});
      document.dispatchEvent(new Event('visibilitychange'));
    }''')


def show_page(page):
    page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")


@pytest.mark.parametrize('width,drop', [
    (320, 'otp-hidden'), (320, 'background'), (320, 'late'), (320, 'resume'),
    (320, None), (320, 'negative'), (320, 'exit'), (320, 'back'), (1280, 'history'),
    (320, 'stale'), (320, 'visibility'), (320, 'expiry'), (1280, 'read'), (320, 'start'),
    (320, 'verify'), (320, 'expired'), (320, 'booking'), (320, 'stalled'), (320, 'fragment'),
])
def test_guest_view_browser(pilot, width, drop, monkeypatch):
    client, path, inbox = pilot
    origin = client.headers['Origin']
    root, _ = salon(client)
    client.headers.clear()
    counts = {}
    held = []
    # Drive server expiry independently of CI load and real elapsed time.
    now = [0]
    if drop == 'expiry':
        monkeypatch.setattr('app.services.guest_view.monotonic', lambda: now[0])
    if drop == 'negative':
        del client.app.state.guest_mobile

    def relay(route):
        request = route.request
        url = urlsplit(request.url)
        assert url.netloc == urlsplit(origin).netloc
        name = url.path.split('/')[-1]
        counts[name] = counts.get(name, 0) + 1
        if drop == 'negative' and name == 'booking':
            route.abort()
            return
        result = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                                headers=request.all_headers(), content=request.post_data_buffer)
        client.cookies.clear()
        if drop == 'expiry' and name == 'verify':
            now[0] = 298
        if drop == 'expiry' and name == 'read' and counts[name] == 1:
            assert result.headers['X-View-TTL-Ms'] == '2000'
            now[0] = 300
        if name == 'read' and drop in ('late', 'resume') and counts[name] == (1 if drop == 'late' else 2):
            held.append((route, result))
            return
        if name == 'read' and ((drop in ('stale', 'visibility') and counts[name] == 2)
                               or (drop == 'visibility' and counts[name] == 3)):
            held.append((route, result))
            return
        if drop == 'stalled' and name == 'resolve' and counts[name] == 1:
            return  # Keep the HTTP response pending until the browser times out.
        if name == ('booking' if drop == 'stalled' else drop) and counts[name] == 1 and result.is_success:
            route.abort()
            return
        route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page = browser.new_page(viewport={'width': width, 'height': 840}, timezone_id='Asia/Jerusalem')
            page.set_default_timeout(5000)
            page.clock.install(time=datetime(2027, 1, 4, 7, tzinfo=timezone.utc))
            page.route('**/*', relay)
            page.goto(origin + '/b/' + root.split('/')[5] + '/book/barber/' + root.split('/')[7])
            page.get_by_role('button', name='קביעת תור בלי הרשמה').click()
            page.get_by_role('checkbox', name='Demo cut').check()
            page.get_by_role('group', name='שעות פנויות').get_by_role('button').first.click()
            page.get_by_label('שם', exact=True).fill('Demo Guest')
            page.get_by_label('טלפון', exact=True).fill(MOBILE)
            page.get_by_role('button', name='אישור וקביעת תור').click()
            link = page.get_by_role('link', name='צפייה בתור עם קוד לנייד')
            if drop in ('booking', 'stalled'):
                if drop == 'stalled':
                    expect(page.get_by_role('alert')).to_contain_text('לא התקבל אישור')
                    page.reload()
                    page.get_by_role('button', name='לבדוק אם התור נשמר').click()
                    expect(page.get_by_role('alert')).to_be_visible(timeout=13000)
                    assert counts['booking'] == counts['resolve'] == 1
                page.get_by_role('button', name='לבדוק אם התור נשמר').click()
                expect(page.get_by_text('לבירור מצב התור יש לפנות למספרה.')).to_be_visible()
                assert link.count() == 0 and len(get_appointments(path)) == 1
                hide_page(page)
                assert not page.get_by_text('המועד בעת ההזמנה', exact=False).count()
                show_page(page)
                expect(page.get_by_role('button', name='קביעת תור בלי הרשמה')).to_be_visible()
                return
            if drop == 'negative':
                page.get_by_role('button', name='לבדוק אם התור נשמר').click()
                expect(page.get_by_role('alert')).to_contain_text('לא נשמר')
                page.get_by_role('group', name='שעות פנויות').get_by_role('button').first.click()
                expect(page.get_by_label('שם', exact=True)).to_have_value('')
                expect(page.get_by_label('טלפון', exact=True)).to_have_value('')
                assert not get_appointments(path)
                return
            if drop == 'background':
                expect(link).to_be_visible()
                hide_page(page)
                assert not link.count() and not page.get_by_text('המועד בעת ההזמנה', exact=False).count()
                show_page(page)
                expect(page.get_by_role('button', name='קביעת תור בלי הרשמה')).to_be_visible()
                assert not link.count()
                return
            if drop == 'history':
                expect(link).to_be_visible()
                page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
                assert not link.count() and not page.get_by_text('המועד בעת ההזמנה', exact=False).count()
                page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
                expect(page.get_by_role('button', name='קביעת תור בלי הרשמה')).to_be_visible()
                assert not page.locator('a[href*="guest-view"]').count()
                return
            if drop == 'exit':
                page.get_by_role('button', name='סיום וחזרה לקישור הספר').click()
                expect(page.get_by_role('button', name='קביעת תור בלי הרשמה')).to_be_visible()
                assert not page.locator('a[href*="guest-view"]').count()
                return
            link.click()
            request_code = page.get_by_role('button', name='בקשת קוד לנייד המדומה')
            expect(request_code).to_be_visible()
            assert page.url == origin + '/guest-view' and not inbox
            assert page.get_by_text('Demo cut').count() == 0
            request_code.press('Enter')
            if drop == 'start':
                expect(page.get_by_role('alert')).to_contain_text('לא התקבלה תשובה')
                assert len(inbox) == 1 and counts['start'] == 1 and 'verify' not in counts
                request_code.click()
                expect(page.get_by_role('alert')).to_contain_text('בקשות רבות מדי')
                assert len(inbox) == 1
                execute(path, 'UPDATE guest_views SET retry_at=0')
                request_code.click()
                field = page.get_by_label('קוד חד־פעמי')
                expect(field).to_be_focused()
                assert len(inbox) == 2
                field.fill(inbox[-1][1])
                field.press('Enter')
                expect(page.get_by_text('Demo cut')).to_be_visible()
                assert len(get_appointments(path)) == 1
                return
            field = page.get_by_label('קוד חד־פעמי')
            expect(field).to_be_focused()
            if drop == 'otp-hidden':
                field.fill(inbox[0][1])
                hide_page(page)
                show_page(page)
                expect(field).to_have_value('')
                assert 'verify' not in counts and 'read' not in counts
                return
            if drop == 'expired':
                execute(path, 'UPDATE guest_views SET expires=0')
            field.fill(inbox[0][1])
            if drop == 'late':
                with page.expect_request('**/guest-view/read'):
                    field.press('Enter')
                expect(page.get_by_role('status')).to_be_visible()
                execute(path, "UPDATE customers SET phone='0500000001'")
                page.clock.fast_forward(5001)
                route, result = held.pop()
                assert result.status_code == 200
                route.fulfill(status=200, headers=dict(result.headers), body=result.content)
                expect(page.get_by_role('alert')).to_contain_text('לא ניתן לבדוק')
                assert not page.get_by_text('Demo cut').count()
                return
            field.press('Enter')
            if drop == 'expired':
                expect(page.get_by_role('alert')).to_contain_text('אין גישה')
                assert field.count() == 0 and 'read' not in counts
                execute(path, 'UPDATE guest_views SET retry_at=0')
                request_code.click()
                expect(field).to_be_focused()
                assert len(inbox) == 2
                field.fill(inbox[-1][1])
                field.press('Enter')
                expect(page.get_by_text('Demo cut')).to_be_visible()
                return
            if drop == 'verify':
                expect(page.get_by_role('alert')).to_contain_text('לא התקבלה תשובה')
                assert 'read' not in counts and counts['verify'] == 1
                return
            if drop == 'read':
                page.get_by_role('button', name='בדיקה חוזרת').click()
            if drop == 'expiry':
                expect(page.get_by_text('Demo cut')).to_be_visible()
                page.clock.fast_forward(2000)
                assert not page.get_by_text('Demo cut').count()
                expect(page.get_by_role('alert')).to_contain_text('אין גישה')
                assert not page.get_by_text('Demo cut').count()
                return
            expect(page.get_by_text('Demo cut')).to_be_visible()
            expect(page.get_by_text('80.00 ₪')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth') <= width
            assert page.evaluate('sessionStorage.length + localStorage.length') == 0
            assert counts['booking'] == counts['start'] == counts['verify'] == 1
            if drop == 'resume':
                hide_page(page)
                assert not page.get_by_text('Demo cut').count()
                with page.expect_request('**/guest-view/read'):
                    show_page(page)
                expect(page.get_by_role('status')).to_be_visible()
                assert not page.get_by_text('Demo cut').count()
                route, result = held.pop()
                assert result.status_code == 200
                route.fulfill(status=200, headers=dict(result.headers), body=result.content)
                expect(page.get_by_text('Demo cut')).to_be_visible()
                return
            if drop == 'fragment':
                page.evaluate("location.hash = 'b'.repeat(64)")
                expect(request_code).to_be_visible()
                assert page.url == origin + '/guest-view'
                assert not page.get_by_text('Demo cut').count()
                return
            if drop == 'back':
                page.go_back()
                expect(page.get_by_role('button', name='קביעת תור בלי הרשמה')).to_be_visible()
                assert not page.locator('a[href*="guest-view"]').count()
                assert not page.get_by_text('המועד בעת ההזמנה', exact=False).count()
                page.go_forward()
                expect(page.get_by_role('alert')).to_contain_text('אין גישה')
                assert not page.get_by_text('Demo cut').count()
                return
            if drop in ('stale', 'visibility'):
                with page.expect_request('**/guest-view/read'):
                    page.clock.fast_forward(3000)
                page.wait_for_timeout(50)
                assert held
                if drop == 'visibility':
                    hide_page(page)
                    assert not page.get_by_text('Demo cut').count()
            execute(path, "UPDATE customers SET phone='0500000001'")
            if drop == 'visibility':
                with page.expect_request('**/guest-view/read'):
                    show_page(page)
                page.wait_for_timeout(50)
                assert len(held) == 2
            else:
                page.clock.fast_forward(5000)
            if held:
                assert not page.get_by_text('Demo cut').count()
                route, result = held.pop(0)
                assert result.status_code == 200
                route.fulfill(status=200, headers=dict(result.headers), body=result.content)
                page.wait_for_timeout(100)
                assert not page.get_by_text('Demo cut').count()
                if drop == 'stale':
                    return
                route, denied = held.pop()
                assert denied.status_code == 403
                route.fulfill(status=403, headers=dict(denied.headers), body=denied.content)
            expect(page.get_by_role('alert')).to_contain_text('אין גישה')
            assert page.get_by_text('Demo cut').count() == 0
        finally:
            browser.close()


@pytest.mark.parametrize('race', ['read', 'start'])
def test_competing_tabs(pilot, race):
    client, path, inbox = pilot
    origin = client.headers['Origin']
    shop = salon(client)
    _, first = book(client, shop)
    second_booking, second = book(client, shop, 'b')
    client.headers.clear()
    held = []

    def relay(route):
        request = route.request
        url = urlsplit(request.url)
        assert url.netloc == urlsplit(origin).netloc
        result = client.request(request.method, url.path, headers=request.all_headers(),
                                content=request.post_data_buffer)
        client.cookies.clear()
        if url.path.endswith('/'+race) and not held:
            held.append((route, result))
            return
        route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            context = browser.new_context()
            context.route('**/*', relay)
            a, b = context.new_page(), context.new_page()
            if race == 'start':
                a.goto(origin+'/guest-view#'+first)
                b.goto(origin+'/guest-view#'+second)
                with a.expect_request('**/guest-view/start'):
                    a.get_by_role('button', name='בקשת קוד לנייד המדומה').click()
                b.get_by_role('button', name='בקשת קוד לנייד המדומה').click()
                expect(b.get_by_role('button')).to_be_disabled()
                assert len(inbox) == 1
                route, response = held[0]
                route.fulfill(status=200, headers=dict(response.headers), body=response.content)
                for tab in (a, b):
                    expect(tab.get_by_label('קוד חד־פעמי')).to_be_visible()
                assert len(inbox) == 2
                for tab, (_, code) in zip((a, b), inbox):
                    field = tab.get_by_label('קוד חד־פעמי')
                    field.fill(code)
                    field.press('Enter')
                    if tab == a:
                        expect(tab.get_by_role('alert')).to_contain_text('אין גישה')
                        assert not tab.get_by_text('Demo cut').count()
                expect(b.get_by_text(second_booking['start_datetime'][11:16], exact=False)).to_be_visible()
                return
            for tab, link in [(a, first), (b, second)]:
                tab.goto(origin+'/guest-view#'+link)
                tab.get_by_role('button', name='בקשת קוד לנייד המדומה').click()
                field = tab.get_by_label('קוד חד־פעמי')
                expect(field).to_be_focused()
                field.fill(inbox[-1][1])
                with tab.expect_request('**/guest-view/read'):
                    field.press('Enter')
            expect(b.get_by_text('Demo cut')).to_be_visible()
            expect(b.get_by_text(second_booking['start_datetime'][11:16], exact=False)).to_be_visible()
            expect(a.get_by_role('alert')).to_contain_text('אין גישה')
            route, response = held[0]
            assert response.status_code == 200
            route.fulfill(status=200, headers=dict(response.headers), body=response.content)
            a.wait_for_timeout(100)
            assert not a.get_by_text('Demo cut').count()
            expect(b.get_by_text('Demo cut')).to_be_visible()
            assert len(get_appointments(path)) == 2
        finally:
            browser.close()
