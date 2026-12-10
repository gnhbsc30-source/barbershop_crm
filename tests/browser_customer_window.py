"""Approved customer design on the guest and signed-in booking entry points."""

from datetime import datetime, timezone
from os import environ
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from app.core.auth_sessions import InMemorySessionStore
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.main import app
from test_guest_booking import get_appointments, guest_clock
from test_tenant_context import browser, execute, http_data, two_businesses


def _relay(client, requests, errors):
    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        if url.netloc != "127.0.0.1:8000":
            errors.append(url.netloc)
            route.abort()
            return
        target = url.path + (("?" + url.query) if url.query else "")
        result = client.request(request.method, target, headers=request.all_headers(),
                                content=request.post_data_buffer, follow_redirects=False)
        requests.append((request.method, url.path, result.status_code, result.headers.get("content-type", "")))
        client.cookies.clear()
        route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)
    return serve


@pytest.mark.parametrize("width", [390, 1360], ids=["mobile", "desktop"])
def test_customer_design_loads_and_books_at_authoritative_terms(two_businesses, guest_clock, width):
    from playwright.sync_api import expect, sync_playwright

    path, _ = two_businesses
    with browser() as client, sync_playwright() as playwright:
        execute(path, "UPDATE businesses SET display_name='The Test Barbershop' WHERE id=1")
        execute(path, "UPDATE staff_services SET price=92,duration_minutes=40 WHERE staff_id=1 AND service_id=1")
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            requests, external, errors = [], [], []
            page = chromium.new_page(viewport={"width":width, "height":760}, timezone_id="Asia/Jerusalem")
            page.clock.install(time=datetime(2027, 1, 4, 7, tzinfo=timezone.utc))
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/*", _relay(client, requests, external))

            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book/barber/1")
            main = page.locator("main.customer-window")
            expect(main).to_be_visible()
            expect(main.get_by_text("The Test Barbershop", exact=True).first).to_be_visible()
            start = page.get_by_role("button", name="קביעת תור בלי הרשמה")
            expect(start).to_be_in_viewport(ratio=1)
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            page.wait_for_function("document.querySelector('.customer-window__photo')?.naturalWidth > 0")
            assert any(path.startswith("/web-assets/") and status == 200 and "image/webp" in mime
                       for _, path, status, mime in requests)
            if folder := environ.get("BARBERSHOP_DESIGN_SCREENSHOTS"):
                page.screenshot(path=str(Path(folder) / f"customer-entry-{width}.png"))
            if width >= 761:
                page.get_by_role("button", name="לטופס ההזמנה").press("Enter")
                expect(main.locator(".customer-window__panel")).to_be_focused()
                page.keyboard.press("Tab")
            else:
                start.focus()
            expect(start).to_be_focused()
            page.keyboard.press("Enter")
            progress = main.locator("[aria-current=step]")
            expect(progress).to_have_text("שירותים")
            page.get_by_role("checkbox", name="Haircut").check()
            expect(progress).to_have_text("יום ושעה")
            page.get_by_role("group", name="שעות פנויות").get_by_role("button").first.click()
            expect(page.get_by_role("heading", name="פרטי התור לאישור")).to_be_focused()
            expect(progress).to_have_text("אישור")
            expect(page.get_by_text("92.00 ₪")).to_be_visible()
            expect(page.get_by_text("40 דקות", exact=False)).to_be_visible()
            page.get_by_label("שם", exact=True).fill("Synthetic Design Guest")
            page.get_by_label("טלפון", exact=True).fill("0505551234")
            assert not get_appointments(path)
            if folder := environ.get("BARBERSHOP_DESIGN_SCREENSHOTS"):
                page.screenshot(path=str(Path(folder) / f"customer-review-{width}.png"), full_page=True)
            page.get_by_role("button", name="אישור וקביעת תור").click()
            expect(page.get_by_role("heading", name="התור נקבע")).to_be_focused()
            assert len(get_appointments(path)) == 1
            assert not page.context.cookies()
            assert not any(url.endswith("/auth/dev-session") for _, url, _, _ in requests)
            assert not external and not errors
        finally:
            chromium.close()



@pytest.mark.parametrize("width", [320, 1360], ids=["mobile", "desktop"])
def test_signed_in_booking_keeps_progress_during_staff_and_time_selection(two_businesses, guest_clock, width):
    from playwright.sync_api import expect, sync_playwright

    _, codes = two_businesses
    with browser() as client, sync_playwright() as playwright:
        now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
        app.state.auth_sessions = InMemorySessionStore(lambda: now)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width":width, "height":760}, timezone_id="Asia/Jerusalem")
            page.clock.install(time=now)
            requests, external = [], []
            page.route("**/*", _relay(client, requests, external))
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book")
            page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            progress = page.get_by_role("list", name="שלבי קביעת תור")
            current = progress.locator("[aria-current=step]")
            expect(current).to_have_text("שירותים")
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("button", name="לבחירת צוות ויום").click()
            staff = page.get_by_label("איש צוות")
            expect(staff).to_have_value("")
            expect(current).to_have_text("ספר ומועד")
            expect(page.get_by_role("checkbox", name="Haircut")).to_be_checked()

            pending_slots = []
            page.route("**/available-slots?**", lambda route: pending_slots.append(route))
            with page.expect_request("**/available-slots?**"):
                staff.select_option("1")
            expect(page.get_by_role("status").get_by_text("טוענים…", exact=True)).to_be_visible()
            expect(current).to_have_text("ספר ומועד")
            assert len(pending_slots) == 1
            pending_slots[0].fallback()

            slot = page.get_by_role("radio", name="09:00", exact=True)
            expect(slot).to_be_visible()
            expect(current).to_have_text("ספר ומועד")
            slot.check()
            page.get_by_role("button", name="לבדיקת מחיר ופרטי תור").click()
            expect(page.get_by_role("heading", name="בדיקת פרטי התור")).to_be_focused()
            expect(current).to_have_text("אישור")
            assert not external
        finally:
            chromium.close()

def test_owner_calendar_keeps_non_customer_presentation(two_businesses):
    from playwright.sync_api import expect, sync_playwright

    _, codes = two_businesses
    with browser() as client, sync_playwright() as playwright:
        now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
        app.state.auth_sessions = InMemorySessionStore(lambda: now)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width":390, "height":760})
            page.clock.install(time=now)
            requests, external = [], []
            page.route("**/*", _relay(client, requests, external))
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/owner/calendar")
            page.get_by_label("קוד גישה").fill(codes["OWNER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            expect(page.get_by_role("heading", name="יומן תורים")).to_be_visible()
            expect(page.locator("main.customer-window")).to_have_count(0)
            assert not any("image/webp" in mime for _, _, _, mime in requests)
            assert not external
        finally:
            chromium.close()
