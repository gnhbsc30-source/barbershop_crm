"""Anonymous mobile booking and recovery through the real Web shell."""

from datetime import datetime, timezone
from os import environ
from urllib.parse import urlsplit

import pytest

from test_guest_booking import guest_clock, get_appointments, get_customers
from test_tenant_context import browser, http_data, two_businesses, execute
from app.core.local_security import DEVELOPMENT_ORIGIN


@pytest.mark.parametrize("invalid_phone", [None, "1234-567"], ids=["direct", "correct-invalid-phone"])
def test_guest_booking_mobile_and_recovery_after_reload(two_businesses, guest_clock, invalid_phone):
    from playwright.sync_api import expect, sync_playwright

    path, _ = two_businesses
    with browser() as client, sync_playwright() as playwright:
        execute(path, "UPDATE staff_services SET price=92,duration_minutes=40 WHERE staff_id=1 AND service_id=1")
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 740}, timezone_id="Asia/Jerusalem")
            page.clock.install(time=datetime(2027, 1, 4, 7, tzinfo=timezone.utc))
            writes = []
            logged_in = []
            error_messages = []
            page.on("pageerror", lambda error: error_messages.append(str(error)))

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                if url.path.endswith("/auth/dev-session"):
                    logged_in.append(url.path)
                target = url.path + (("?" + url.query) if url.query else "")
                response = client.request(request.method, target, headers=request.all_headers(),
                                          content=request.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                if url.path.endswith("/guest/booking"):
                    writes.append(response.status_code)
                    if response.status_code == 201:
                        route.abort()
                        return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book/barber/1")
            page.get_by_role("button", name="קביעת תור בלי הרשמה").click()
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("group", name="שעות פנויות").get_by_role("button").first.click()
            expect(page.get_by_role("heading", name="פרטי התור לאישור")).to_be_focused()
            expect(page.get_by_text("92.00 ₪")).to_be_visible()
            expect(page.get_by_text("40 דקות", exact=False)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= 320
            name_field = page.get_by_label("שם", exact=True)
            phone_field = page.get_by_label("טלפון", exact=True)
            name_field.fill("Synthetic Browser Guest")
            submit = page.get_by_role("button", name="אישור וקביעת תור")
            if invalid_phone:
                phone_field.fill(invalid_phone)
                submit.click()
                expect(page.get_by_role("alert")).to_be_visible()
                assert writes == [422] and not get_appointments(path)
                expect(name_field).to_have_value("Synthetic Browser Guest")
                expect(phone_field).to_have_value(invalid_phone)
                expect(phone_field).to_be_focused()
                expect(phone_field).to_have_attribute("aria-invalid", "true")
                assert page.evaluate("sessionStorage.length + localStorage.length") == 0
            phone_field.fill("0505551234")
            submit.click()
            expect(page.get_by_role("alert")).to_contain_text("לא התקבל אישור")
            assert page.get_by_role("heading", name="התור נקבע").count() == 0
            assert page.evaluate("() => Object.values(sessionStorage).every(v => /^[0-9a-f]{64}$/.test(v))")
            assert page.evaluate("sessionStorage.length") == 1
            assert page.evaluate("localStorage.length") == 0
            assert not page.context.cookies()
            page.reload()
            page.get_by_role("button", name="לבדוק אם התור נשמר").click()
            expect(page.get_by_role("heading", name="התור נקבע")).to_be_focused()
            assert page.evaluate("sessionStorage.length") == 0
            assert writes == ([422, 201] if invalid_phone else [201]) and not logged_in
            assert get_customers(path)[-1][2:] == ("GUEST", "Synthetic Browser Guest", "0505551234")
            assert len(get_appointments(path)) == 1
            page.get_by_role("button", name="חזרה לקישור הספר").click()
            expect(page.get_by_role("button", name="קביעת תור בלי הרשמה")).to_be_visible()
            assert not error_messages
        finally:
            chromium.close()
