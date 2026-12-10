"""Owner agenda presentation against real local API responses."""

from datetime import datetime, timezone
from os import environ
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from app.core.auth_sessions import InMemorySessionStore
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.main import app
from test_owner_appointments_api import insert_appointment
from test_tenant_context import browser, execute, http_data, two_businesses


@pytest.mark.parametrize("width", [320, 1360], ids=["narrow", "desktop"])
def test_owner_calendar_summary_uses_scoped_agenda_without_claiming_free_slots(two_businesses, width):
    from playwright.sync_api import expect, sync_playwright

    path, codes = two_businesses
    now = datetime(2027, 1, 4, 7, 45, tzinfo=timezone.utc)
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: now)
        execute(path, "UPDATE businesses SET display_name='מספרת הדמו' WHERE id=1")
        execute(path, "INSERT INTO customers(id,business_id,name,customer_type) VALUES (50,1,'יובל כהן','GUEST'),(51,1,'רועי ברק','GUEST'),(52,1,'נועם לוי','GUEST'),(53,1,'עמית בר','GUEST')")
        execute(path, "UPDATE staff SET name=CASE id WHEN 1 THEN 'אורי' ELSE 'דניאל' END")
        insert_appointment(path, "2027-01-04T09:00:00", "2027-01-04T09:45:00", customer=52)
        insert_appointment(path, "2027-01-04T09:50:00", "2027-01-04T10:35:00", customer=53, status="CANCELLED")
        chosen_id = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00", customer=50)
        insert_appointment(path, "2027-01-04T11:00:00", "2027-01-04T11:45:00", customer=51, staff=2)
        insert_appointment(path, "2027-01-04T23:50:00", "2027-01-05T00:35:00", customer=52)
        insert_appointment(path, "2027-01-05T10:00:00", "2027-01-05T10:45:00", customer=53, staff=2)
        execute(path, "UPDATE appointment_items SET service_name='תספורת'")
        chrome = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chrome.new_page(viewport={"width": width, "height": 940}, timezone_id="America/New_York")
            page.clock.install(time=now)
            fail_agenda = False
            def relay(route):
                req = route.request
                url = urlsplit(req.url)
                assert url.netloc == "127.0.0.1:8000"
                if fail_agenda and url.path == "/api/v1/owner/appointments":
                    route.fulfill(status=503, json={"error": {"code": "TEMPORARY_FAILURE"}})
                    return
                response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                          headers=req.all_headers(), content=req.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/owner/calendar")
            expect(page.locator("main:has(> .owner-calendar)")).to_have_count(0)
            page.get_by_label("קוד גישה").fill(codes["OWNER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            next_card = page.get_by_role("region", name="התור הבא היום")
            expect(next_card).to_contain_text("יובל כהן")
            expect(next_card).to_contain_text("10:00")
            expect(next_card).not_to_contain_text("עמית בר")
            expect(page.get_by_role("region", name="סיכום היומן")).to_contain_text("5")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if directory := environ.get("BARBERSHOP_OWNER_DESIGN_SCREENSHOTS"):
                page.screenshot(path=str(Path(directory) / f"owner-design-{width}.png"), full_page=True)
            page.get_by_label("סינון צוות").select_option("2")
            expect(next_card).to_contain_text("רועי ברק")
            expect(page.get_by_role("region", name="סיכום היומן")).to_contain_text("1")
            page.get_by_label("טווח תצוגה").select_option("7")
            expect(page.get_by_role("link", name="רועי ברק")).to_be_visible()
            expect(next_card).to_have_count(0)
            page.get_by_role("button", name="היום", exact=True).click()
            page.get_by_label("סינון צוות").select_option("")
            page.get_by_role("button", name="הבא", exact=True).click()
            tomorrow = page.get_by_role("region", name="התור הבא ביום שנבחר")
            expect(tomorrow).to_contain_text("עמית בר")
            expect(tomorrow).not_to_contain_text("23:50")
            page.get_by_role("button", name="היום", exact=True).click()
            expect(next_card).to_contain_text("יובל כהן")
            fail_agenda = True
            page.get_by_role("button", name="רענון יומן").click()
            expect(page.get_by_role("alert")).to_contain_text("מוצגים התורים מהטעינה האחרונה")
            expect(next_card).to_have_count(0)
            expect(page.get_by_role("link", name="יובל כהן")).to_be_visible()
            fail_agenda = False
            page.get_by_role("button", name="רענון יומן").click()
            link = page.get_by_role("link", name="לפרטי התור הבא")
            expect(link).to_have_attribute("href", f"/b/first/owner/appointments/{chosen_id}?date=2027-01-04")
            link.press("Enter")
            expect(page.get_by_role("link", name="חזרה ליומן")).to_be_visible()
            expect(page.locator("main:has(> .owner-calendar)")).to_have_count(0)
            page.get_by_role("link", name="חזרה ליומן").click()
            avail = page.get_by_role("link", name="בדיקת שעה לקביעת תור")
            expect(avail).to_have_attribute("href", "/b/first/owner/book?date=2027-01-04")
            avail.click()
            expect(page.locator("main:has(> .owner-calendar)")).to_have_count(0)
        finally:
            chrome.close()


@pytest.mark.parametrize("trigger", ["refresh_error", "clock_expiry", "focus_left"])
def test_owner_calendar_focus_when_the_next_appointment_link_disappears(two_businesses, trigger):
    from playwright.sync_api import expect, sync_playwright

    path, codes = two_businesses
    now = datetime(2027, 1, 4, 7, 45, tzinfo=timezone.utc)
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: now)
        start = "09:45:10" if trigger == "clock_expiry" else "10:00:00"
        insert_appointment(path, "2027-01-04T" + start, "2027-01-04T11:00:00")
        chrome = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chrome.new_page(viewport={"width": 320, "height": 850})
            page.clock.install(time=now)
            page.clock.pause_at(now)
            fail_refresh = False

            def relay(route):
                req = route.request
                url = urlsplit(req.url)
                assert url.netloc == "127.0.0.1:8000"
                if fail_refresh and url.path == "/api/v1/owner/appointments":
                    route.fulfill(status=503, json={"error": {"code": "TEMPORARY_FAILURE"}})
                    return
                reply = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                       headers=req.all_headers(), content=req.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=reply.status_code, headers=dict(reply.headers), body=reply.content)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/owner/calendar")
            page.get_by_label("קוד גישה").fill(codes["OWNER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            next_link = page.get_by_role("link", name="לפרטי התור הבא")
            expect(next_link).to_be_visible()
            next_link.focus()
            expect(next_link).to_be_focused()
            team = page.get_by_label("סינון צוות")
            if trigger == "focus_left":
                team.focus()
            fail_refresh = trigger != "clock_expiry"
            page.clock.run_for(30_050 if fail_refresh else 15_050)
            expect(next_link).to_have_count(0)
            if fail_refresh:
                expect(page.get_by_role("alert")).to_contain_text("מוצגים התורים מהטעינה האחרונה")
            else:
                expect(page.get_by_role("region", name="התור הבא היום")).to_contain_text("לא נקבע תור נוסף")
            if trigger == "focus_left":
                expect(team).to_be_focused()
            else:
                expect(page.locator(".owner-calendar__results > h3")).to_be_focused()
        finally:
            chrome.close()
