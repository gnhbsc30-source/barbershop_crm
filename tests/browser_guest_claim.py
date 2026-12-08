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
from test_auth_api import login
from test_tenant_context import browser, execute, http_data, two_businesses


@pytest.mark.parametrize("choice", ["new", "existing", "skip", "cancelled", "logout", "replace", "lost-signin-body", "failed-signin", "recovery-other-account", "signup-after-session-change"])
def test_guest_can_claim_or_skip_after_booking(opted, choice):
    from playwright.sync_api import expect, sync_playwright

    path, codes = opted
    with browser() as client, sync_playwright() as playwright:
        now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
        app.state.auth_sessions = InMemorySessionStore(lambda: now)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            context = chromium.new_context(viewport={"width": 320, "height": 740}, timezone_id="Asia/Jerusalem")
            page = context.new_page()
            page.clock.install(time=now)
            successes = []
            interrupted = []
            login_requests = []
            paused_signup = []

            def relay(route):
                req = route.request
                url = urlsplit(req.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (("?" + url.query) if url.query else "")
                if target == "/api/v1/auth/dev-session":
                    login_requests.append("signin")
                if target == "/api/v1/auth/dev-session" and choice == "failed-signin" and not interrupted:
                    interrupted.append(choice)
                    route.fulfill(status=503, content_type="application/json", body='{"error":{"code":"AUTH_SERVICE_UNAVAILABLE"}}')
                    return
                response = client.request(req.method, target, headers=req.all_headers(),
                                          content=req.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                if "/claim/" in target and response.status_code == 200:
                    successes.append(url.path.split("/")[-1])
                if target.endswith("/claim/signup") and choice == "signup-after-session-change":
                    paused_signup.append((route, response))
                    return
                if target == "/api/v1/auth/dev-session" and choice in ("lost-signin-body", "recovery-other-account") and not interrupted:
                    assert response.status_code == 200 and "set-cookie" in response.headers
                    interrupted.append(choice)
                    headers = dict(response.headers)
                    headers.pop("content-length", None)
                    if choice == "recovery-other-account":
                        replacement = login(client, codes["CUSTOMER"])
                        assert replacement.status_code == 200
                        headers["set-cookie"] = replacement.headers["set-cookie"]
                        client.cookies.clear()
                    route.fulfill(status=200, headers=headers, body='{"principal":')
                    return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.context.route("**/*", relay)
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
            page.get_by_role("button", name="כבר יש לי חשבון" if choice == "existing" else "פתיחת חשבון ושמירת התור").click()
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
            if choice == "cancelled":
                execute(path, "UPDATE appointments SET status='CANCELLED'")
                field.fill(code)
                page.get_by_role("button", name="אימות ושמירת התור").click()
                expect(page.get_by_role("alert")).to_have_text("לא ניתן לשייך את התור. אפשר לפנות למספרה לבירור.")
                assert successes == ["challenge"] and get_appointments(path) == before
                return
            field.fill(code)
            page.get_by_role("button", name="אימות ושמירת התור").click()
            if choice == "signup-after-session-change":
                expect(page.get_by_role("button", name="אימות ושמירת התור")).to_be_disabled()
                sibling = context.new_page()
                sibling.clock.install(time=now)
                sibling.goto(DEVELOPMENT_ORIGIN + "/b/first/login")
                sibling.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
                sibling.get_by_role("button", name="כניסה", exact=True).click()
                expect(sibling.get_by_role("button", name="יציאה")).to_be_visible()
                expect(page.get_by_role("button", name="יציאה")).to_be_visible()
                route, response = paused_signup.pop()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
                expect(page.get_by_role("heading", name="החיבור לחשבון הסתיים")).to_be_visible()
                assert login_requests == ["signin"]
                expect(page.get_by_label("קוד הכניסה לדמו")).to_have_count(0)
                assert sibling.evaluate("""async () => (await (await fetch('/api/v1/auth/me')).json()).principal.subject""") == "customer_account:1"
                assert len(get_appointments(path)) == 1 and successes == ["challenge", "signup"]
                return
            if choice == "recovery-other-account":
                expect(page.get_by_role("heading", name="החיבור לחשבון הסתיים")).to_be_visible()
                assert interrupted == [choice] and len(get_appointments(path)) == 1
                expect(page.get_by_label("קוד הכניסה לדמו")).to_have_count(0)
                expect(page.get_by_role("button", name="לנסות להיכנס שוב")).to_have_count(0)
                expect(page.get_by_role("link", name="לתורים שלי")).to_have_count(0)
                return
            expect(page.get_by_role("heading", name="התור נשמר בחשבון שלך")).to_be_focused()
            if choice == "failed-signin":
                expect(page.get_by_label("קוד הכניסה לדמו")).to_have_count(0)
                page.get_by_role("button", name="לנסות להיכנס שוב").click()
                assert interrupted == [choice]
            if choice == "lost-signin-body":
                assert interrupted == [choice] and page.context.cookies()
                page.evaluate("window.dispatchEvent(new Event('focus'))")
                expect(page.get_by_label("קוד הכניסה לדמו")).to_be_visible()
            if choice in ("logout", "replace"):
                revealed = page.get_by_label("קוד הכניסה לדמו")
                expect(revealed).to_be_visible()
                sibling = page.context.new_page()
                sibling.clock.install(time=now)
                sibling.goto(DEVELOPMENT_ORIGIN + "/b/first/appointments")
                expect(sibling.get_by_role("button", name="יציאה")).to_be_visible()
                if choice == "logout":
                    sibling.get_by_role("button", name="יציאה").click()
                    expect(sibling.get_by_label("קוד גישה")).to_be_visible()
                else:
                    # Replace the session through the normal dev sign-in endpoint
                    # with the seeded synthetic customer and notify other tabs.
                    assert sibling.evaluate("""async code => {
                      const r = await fetch('/api/v1/auth/dev-session', {
                        method: 'POST', headers: {'Content-Type':'application/json','X-CSRF-Protection':'1'},
                        body: JSON.stringify({access_code: code}),
                      });
                      const channel = new BroadcastChannel('barbershop-session');
                      channel.postMessage('changed');
                      channel.close();
                      return r.status;
                    }""", codes["CUSTOMER"]) == 200
                expect(revealed).to_have_count(0)
                assert page.evaluate("sessionStorage.length + localStorage.length") == 0
                return
            assert page.evaluate("sessionStorage.length + localStorage.length") == 0
            page.get_by_role("link", name="לתורים שלי").click()
            expect(page.get_by_role("link", name="התורים שלי", exact=True)).to_be_visible()
            expect(page.get_by_text("Haircut", exact=False)).to_be_visible()
            after = get_appointments(path)
            assert len(after) == 1 and after[0][:2] == before[0][:2] and after[0][3] == before[0][3]
            assert after[0][2] != before[0][2]
            assert successes == ["challenge", "account" if choice == "existing" else "signup"]
            assert page.evaluate("document.documentElement.scrollWidth") <= 320
        finally:
            chromium.close()
