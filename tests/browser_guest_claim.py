"""Complete optional onboarding through the 320px development web UI."""

from datetime import datetime, timezone
from os import environ
from urllib.parse import urlsplit

import pytest

from app.core.local_security import DEVELOPMENT_ORIGIN
from app.core.auth_sessions import InMemorySessionStore
from app.main import app
from test_guest_booking import guest_clock, get_appointments
from test_guest_claim import opted
from test_tenant_context import browser, http_data, two_businesses


@pytest.mark.parametrize("choice", ["new", "existing", "skip"])
def test_guest_can_claim_or_skip_after_booking(opted, choice):
    from playwright.sync_api import expect, sync_playwright

    path, codes = opted
    with browser() as client, sync_playwright() as playwright:
        now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
        app.state.auth_sessions = InMemorySessionStore(lambda: now)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 740}, timezone_id="Asia/Jerusalem")
            page.clock.install(time=now)
            successes = []

            def relay(route):
                req = route.request
                url = urlsplit(req.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (("?" + url.query) if url.query else "")
                response = client.request(req.method, target, headers=req.all_headers(),
                                          content=req.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                if "/claim/" in target and response.status_code == 200:
                    successes.append(url.path.split("/")[-1])
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book/barber/1")
            page.get_by_role("button", name="קביעת תור בלי הרשמה").click()
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("group", name="שעות פנויות").get_by_role("button").first.click()
            page.get_by_label("שם", exact=True).fill("Synthetic One-Time Guest")
            page.get_by_label("טלפון", exact=True).fill("0505551234")
            page.get_by_role("button", name="אישור וקביעת תור").click()
            expect(page.get_by_role("heading", name="התור נקבע")).to_be_focused()
            assert not page.context.cookies()
            before = get_appointments(path)
            assert len(before) == 1
            if choice == "skip":
                page.get_by_role("button", name="דילוג וחזרה לקישור הספר").click()
                expect(page.get_by_role("button", name="קביעת תור בלי הרשמה")).to_be_visible()
                assert not successes and get_appointments(path) == before
                return
            page.get_by_role("button", name="פתיחת חשבון ושמירת התור" if choice == "new" else "כבר יש לי חשבון").click()
            if choice == "existing":
                page.get_by_label("קוד כניסה לדמו").fill(codes["CUSTOMER"])
            page.get_by_label("הטלפון שנמסר בהזמנה").fill("0505551234")
            page.get_by_role("button", name="קבלת קוד אימות לבדיקה").click()
            field = page.get_by_label("קוד אימות", exact=True)
            expect(field).to_be_focused()
            code = page.get_by_text("קוד האימות להדגמה:").locator("bdi").inner_text()
            assert len(code) == 6
            assert page.evaluate("sessionStorage.length + localStorage.length") == 0
            if choice == "new":
                field.fill(("0" if code[0] != "0" else "1") + code[1:])
                page.get_by_role("button", name="אימות ושמירת התור").click()
                expect(page.get_by_role("alert")).to_have_text("הקוד שגוי. אפשר לנסות שוב.")
                assert get_appointments(path) == before
            field.fill(code)
            page.get_by_role("button", name="אימות ושמירת התור").click()
            expect(page.get_by_role("heading", name="התור נשמר בחשבון שלך")).to_be_focused()
            assert page.evaluate("sessionStorage.length + localStorage.length") == 0
            page.get_by_role("link", name="לתורים שלי").click()
            expect(page.get_by_role("link", name="התורים שלי", exact=True)).to_be_visible()
            expect(page.get_by_text("Haircut", exact=False)).to_be_visible()
            after = get_appointments(path)
            assert len(after) == 1 and after[0][:2] == before[0][:2] and after[0][3] == before[0][3]
            assert after[0][2] != before[0][2]
            assert successes == ["challenge", "signup" if choice == "new" else "account"]
            assert page.evaluate("document.documentElement.scrollWidth") <= 320
        finally:
            chromium.close()
