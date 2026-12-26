"""Optional Chromium integration check.

Build the frontend, then run this file explicitly with pytest in an environment
with Playwright and Chromium installed. Deterministic cases use FastAPI's test
transport. The real launcher smoke test runs when port 8000 is available.
"""

from datetime import datetime, timedelta, timezone
from os import environ
from time import monotonic
from urllib.parse import urlsplit

import pytest

from app.core import booking_clock
from app.core.auth_sessions import InMemorySessionStore
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.main import app
from app.services import appointments, availability
from test_tenant_context import browser, http_data, two_businesses


def test_chromium_web_foundation(two_businesses, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    _, codes = two_businesses
    start = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)
    auth_now = [start]

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start.astimezone(tz) if tz else cls(2027, 1, 4, 0)

    monkeypatch.setattr(appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(availability, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")

    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: auth_now[0])
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 360, "height": 800}, timezone_id="America/New_York")
            page.clock.install(time=start)
            requested_slots = []

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                path = url.path + (f"?{url.query}" if url.query else "")
                headers = request.all_headers()
                if path.startswith("/api/v1/customer/available-slots"):
                    requested_slots.append(path)
                    assert headers.get("x-barbershop-slug") == "first"
                response = client.request(request.method, path, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                # Browser cookie handling is exercised by the real Set-Cookie.
                # Prevent the shared ASGI client from authenticating on its own.
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.route("**/*", relay)

            def visit(path):
                return page.goto(DEVELOPMENT_ORIGIN + path)

            def sign_in(role):
                page.get_by_label("קוד גישה").fill(codes[role])
                page.get_by_role("button", name="כניסה", exact=True).click()

            assert visit("/b/Invalid").status == 404
            visit("/b/unknown")
            expect(page.get_by_role("alert")).to_have_text("המספרה לא נמצאה.")
            visit("/b/first")
            expect(page.locator("html")).to_have_attribute("dir", "rtl")
            expect(page.locator("html")).to_have_attribute("lang", "he")
            expect(page.get_by_role("heading", level=1)).to_have_text("Synthetic Development Barbershop")
            sign_in("CUSTOMER")
            expect(page.get_by_role("link", name="קביעת תור")).to_be_visible()
            expect(page).to_have_url(DEVELOPMENT_ORIGIN + "/b/first")
            expect(page.get_by_role("heading",name="התור הבא בכל הצוות",exact=True)).to_have_count(0)
            assert page.evaluate("localStorage.length + sessionStorage.length") == 0
            assert codes["CUSTOMER"] not in page.url
            session = next(cookie for cookie in page.context.cookies() if cookie["name"] == "barbershop_dev_session")
            assert session["httpOnly"] and session["sameSite"] == "Strict"
            # Keep the authenticated fixture session and vary only the public inspection flag.
            nav = page.get_by_role("navigation", name="ניווט ראשי")
            booking = nav.get_by_role("link", name="קביעת תור", exact=True)
            expect(booking).to_have_attribute("href", "/b/first/book")
            public_path = "/api/v1/public/businesses/first"
            business = client.get(public_path).json()
            page.route(DEVELOPMENT_ORIGIN + public_path,
                       lambda route: route.fulfill(json={**business, "inspection": True}), times=1)
            visit("/b/first/appointments")
            expect(page.get_by_text("עותק משוחזר לצפייה בלבד. ההזמנות סגורות.")).to_be_visible()
            expect(nav.get_by_role("link", name="התורים שלי")).to_be_visible()
            expect(nav.get_by_role("link", name="דף המספרה")).to_be_visible()
            expect(booking).to_have_count(0)
            visit("/b/other/book")
            expect(page.get_by_role("alert")).to_contain_text("החיבור אינו מתאים")
            visit("/b/first/owner/calendar")
            expect(page.get_by_role("alert")).to_contain_text("אין הרשאה")
            visit("/b/first/book")
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("button", name="לבחירת צוות ויום").click()
            expect(page.get_by_label("תאריך")).to_have_value("2027-01-04")
            page.get_by_label("איש צוות").select_option("1")
            first_slot = page.get_by_role("radio", name="09:00", exact=True)
            expect(first_slot).to_be_visible()
            first_slot.focus()
            page.keyboard.press("Space")
            expect(first_slot).to_be_checked()
            page.get_by_label("תאריך").fill("2027-01-05")
            expect(first_slot).not_to_be_checked()
            page.get_by_label("איש צוות").select_option("2")
            expect(first_slot).to_be_visible()
            assert any("date=2027-01-05" in path and "staff_id=2" in path for path in requested_slots)
            page.get_by_role("checkbox", name="Beard trim").check()
            expect(first_slot).to_have_count(0)
            page.get_by_label("איש צוות").select_option("1")
            expect(first_slot).to_be_visible()
            assert "service_id=1&service_id=2" in requested_slots[-1]
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.set_viewport_size({"width": 1280, "height": 900})
            expect(first_slot).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.reload()
            expect(page.get_by_role("checkbox", name="Haircut")).to_be_visible()
            expect(first_slot).to_have_count(0)
            page.get_by_role("button", name="יציאה").click()
            expect(page.get_by_label("קוד גישה")).to_be_visible()
            assert not any(cookie["name"] == "barbershop_dev_session" for cookie in page.context.cookies())
            expect(page.get_by_role("checkbox")).to_have_count(0)
            sign_in("OWNER")
            expect(page.get_by_role("alert")).to_contain_text("אין הרשאה")
            visit("/b/first/owner/calendar")
            expect(page.get_by_role("heading", name="יומן תורים")).to_be_visible()
            auth_now[0] += timedelta(hours=1, seconds=1)
            page.clock.fast_forward(3_601_000)
            expect(page.get_by_label("קוד גישה")).to_be_visible()
            expect(page.get_by_role("heading", name="יומן תורים")).to_have_count(0)
            page.reload()
            expect(page.get_by_label("קוד גישה")).to_be_visible()
            assert client.get("/health").json() == {"status": "ok"}
            assert client.get("/api/missing").status_code == 404
        finally:
            chromium.close()


def test_cross_tab_revalidation_and_long_branding(two_businesses):
    from types import MappingProxyType

    from playwright.sync_api import expect, sync_playwright

    from app.services.authentication import IdentityReference, hash_access_secret
    from test_auth_api import execute

    path, codes = two_businesses
    foreign_selector, foreign_secret = "z" * 16, "v" * 43
    long_hebrew = "א" * 120
    mixed_name = "אבג" * 15 + "English" * 9 + "מספרה"
    execute(path, "UPDATE businesses SET display_name = ? WHERE id = 2", (long_hebrew,))
    # Change the first business only after startup so fixture integrity is still checked.
    with browser() as client, sync_playwright() as playwright:
        execute(path, "UPDATE businesses SET display_name = ? WHERE id = 1", (mixed_name,))
        execute(path, "INSERT INTO customers (id,business_id,name,customer_type) VALUES (20,2,'Synthetic B','REGISTERED')")
        execute(path, """INSERT INTO customer_accounts (id,business_id,customer_id,username,password_hash)
                         VALUES (2,2,20,?,?)""", (foreign_selector, hash_access_secret(foreign_secret)))
        app.state.auth_identities = MappingProxyType({
            **app.state.auth_identities, foreign_selector: IdentityReference("customer_account", 2, 2),
        })
        large_id = 9007199254740993
        execute(path, """INSERT INTO services (id,business_id,name,default_duration_minutes,default_price)
                         VALUES (?,1,'Large synthetic service',30,10)""", (large_id,))
        execute(path, "INSERT INTO staff_services (business_id,staff_id,service_id) VALUES (1,1,?)", (large_id,))
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            context = chromium.new_context(viewport={"width": 320, "height": 800})
            paths = []
            failed_logout = False
            hold_catalog = False
            held_catalogs = []

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                endpoint = url.path + (f"?{url.query}" if url.query else "")
                paths.append(endpoint)
                if endpoint == "/api/v1/auth/session" and failed_logout:
                    route.fulfill(status=503, json={"error": {"code": "TEST_UNAVAILABLE"}})
                    return
                response = client.request(request.method, endpoint, headers=request.all_headers(),
                                          content=request.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                if hold_catalog and endpoint == "/api/v1/customer/services":
                    held_catalogs.append((route, response))
                    return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            context.route("**/*", relay)
            first, second = context.new_page(), context.new_page()

            def visit(page, endpoint):
                return page.goto(DEVELOPMENT_ORIGIN + endpoint)

            def sign_in(page, code):
                page.get_by_label("קוד גישה").fill(code)
                page.get_by_role("button", name="כניסה", exact=True).click()

            def logout(page):
                page.get_by_role("button", name="יציאה").click()
                expect(page.get_by_label("קוד גישה")).to_be_visible()

            visit(first, "/b/first/book")
            sign_in(first, codes["CUSTOMER"])
            service = first.get_by_role("checkbox", name="Large synthetic service")
            expect(service).to_be_visible()
            service.check()
            first.get_by_role("button", name="לבחירת צוות ויום").click()
            expect(first.get_by_label("איש צוות")).to_be_visible()
            assert f"/api/v1/customer/staff?service_id={large_id}" in paths
            visit(second, "/b/first")
            expect(second.get_by_role("button", name="יציאה")).to_be_visible()
            logout(second)
            expect(first.get_by_label("קוד גישה")).to_be_visible()
            expect(service).to_have_count(0)

            sign_in(first, codes["CUSTOMER"])
            expect(service).to_be_visible()
            # Replace the shared cookie using the same login route, while the
            # first tab has a catalog response pending under the old identity.
            hold_catalog = True
            with first.expect_request(lambda request: request.url.endswith("/customer/services")):
                first.reload(wait_until="domcontentloaded")
            def replace_in_second(code):
                status = second.evaluate("""async code => {
                  const response = await fetch('/api/v1/auth/dev-session', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', 'X-CSRF-Protection': '1'},
                    body: JSON.stringify({access_code: code})
                  });
                  return response.status;
                }""", code)
                assert status == 200
                first.bring_to_front()
                first.evaluate("window.dispatchEvent(new Event('focus'))")

            replace_in_second(codes["OWNER"])
            expect(first.get_by_role("alert")).to_contain_text("אין הרשאה")
            assert held_catalogs
            from playwright.sync_api import Error
            for route, response in held_catalogs:
                try:
                    route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
                except Error as error:
                    if "interception" not in str(error).lower() and "invalid" not in str(error).lower():
                        raise
            expect(service).to_have_count(0)
            hold_catalog = False

            replace_in_second(foreign_selector + "." + foreign_secret)
            expect(first.get_by_role("alert")).to_contain_text("החיבור אינו מתאים")
            expect(service).to_have_count(0)
            visit(second, "/b/other/book")
            expect(second.get_by_role("heading", level=1)).to_have_text(long_hebrew)
            expect(second.locator("h1 bdi")).to_have_text(long_hebrew)
            for zoom in (1, 2):
                second.evaluate("zoom => { document.documentElement.style.zoom = zoom; }", zoom)
                assert second.evaluate("document.documentElement.scrollWidth <= innerWidth")
                button = second.get_by_role("button", name="יציאה")
                button.focus()
                expect(button).to_be_focused()
            failed_logout = True
            second.keyboard.press("Enter")
            expect(second.get_by_role("alert")).to_contain_text("היציאה נכשלה")
            expect(second.get_by_role("status")).to_contain_text("האזור האישי מוסתר")
            expect(second.get_by_role("button", name="יציאה")).to_be_enabled()
            failed_logout = False
            logout(second)
            expect(first.get_by_label("קוד גישה")).to_be_visible()

            visit(first, "/b/first")
            expect(first.locator("h1 bdi")).to_have_text(mixed_name)
            sign_in(first, codes["OWNER"])
            # Published owner entry redirects asynchronously; assert the
            # actual destination and semantic primary-navigation target.
            expect(first).to_have_url(DEVELOPMENT_ORIGIN + "/b/first/owner/dashboard")
            expect(first.get_by_role("heading", name="התור הבא בכל הצוות", exact=True)).to_be_visible()
            primary=first.get_by_role("navigation",name="ניווט ראשי")
            expect(primary.get_by_role("link",name="יומן",exact=True)).to_be_visible()
            expect(primary).to_have_count(1)
            for zoom in (1, 2):
                first.evaluate("zoom => { document.documentElement.style.zoom = zoom; }", zoom)
                assert first.evaluate("document.documentElement.scrollWidth <= innerWidth")
                button = first.get_by_role("button", name="יציאה")
                button.focus()
                expect(button).to_be_focused()
        finally:
            chromium.close()


def test_chromium_through_supported_launcher(two_businesses):
    import os
    import socket
    import subprocess
    import sys
    from time import sleep
    from urllib.error import URLError
    from urllib.request import urlopen
    from zoneinfo import ZoneInfo

    from playwright.sync_api import expect, sync_playwright

    with socket.socket() as probe:
        # Match the launcher's address reuse so an earlier browser case's
        # closed connections do not look like a live listener.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", 8000))
        except OSError:
            pytest.skip("Port 8000 is occupied or loopback binding is unavailable")
    path, codes = two_businesses
    env = {**os.environ, "DATABASE_PATH": str(path), "ENVIRONMENT": "development",
           "TZ": "Asia/Jerusalem", "WEB_CONCURRENCY": "1", "BARBERSHOP_DEV_SLUGS": '{"first":1,"other":2}'}
    with subprocess.Popen([sys.executable, "-m", "app.dev_server"], env=env) as server:
        try:
            deadline = monotonic() + 10
            while monotonic() < deadline and server.poll() is None:
                try:
                    with urlopen(DEVELOPMENT_ORIGIN + "/health", timeout=0.5) as response:
                        if response.status == 200:
                            break
                except URLError:
                    sleep(0.1)
            else:
                pytest.fail("Supported development launcher did not start")
            with sync_playwright() as playwright:
                chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"),
                                                          ignore_default_args=["--disable-back-forward-cache"])
                try:
                    page = chromium.new_page()
                    page.add_init_script("""window.addEventListener('pageshow', event => {
                        window.lastPageShowPersisted = event.persisted;
                    });""")
                    page.goto(DEVELOPMENT_ORIGIN + "/b/first/book")
                    page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
                    page.get_by_role("button", name="כניסה", exact=True).click()
                    expect(page.get_by_role("checkbox", name="Haircut")).to_be_visible()
                    page.reload()
                    expect(page.get_by_role("checkbox", name="Haircut")).to_be_visible()
                    page.get_by_role("checkbox", name="Haircut").check()
                    page.get_by_role("button", name="לבחירת צוות ויום").click()
                    day = datetime.now(ZoneInfo("Asia/Jerusalem")).date() + timedelta(days=1)
                    while day.weekday() in (4, 5):
                        day += timedelta(days=1)
                    page.get_by_label("תאריך").fill(day.isoformat())
                    page.get_by_label("איש צוות").select_option("1")
                    expect(page.get_by_role("radio", name="09:00", exact=True)).to_be_visible()
                    page.goto(DEVELOPMENT_ORIGIN + "/b/other/book")
                    expect(page.get_by_role("alert")).to_contain_text("החיבור אינו מתאים")
                    page.go_back(wait_until="commit")
                    expect(page.get_by_role("checkbox", name="Haircut")).to_be_visible()
                    page.wait_for_function("typeof window.lastPageShowPersisted === 'boolean'")
                    print(f"Chromium Back pageshow.persisted={page.evaluate('window.lastPageShowPersisted')}")
                    page.go_forward(wait_until="commit")
                    expect(page.get_by_role("alert")).to_contain_text("החיבור אינו מתאים")
                    page.wait_for_function("typeof window.lastPageShowPersisted === 'boolean'")
                    print(f"Chromium Forward pageshow.persisted={page.evaluate('window.lastPageShowPersisted')}")
                    page.get_by_role("button", name="יציאה").click()
                    expect(page.get_by_label("קוד גישה")).to_be_visible()
                finally:
                    chromium.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


@pytest.mark.parametrize("logout_status", [503, 204])
def test_persisted_restore_during_pending_logout(two_businesses, logout_status):
    from playwright.sync_api import expect, sync_playwright

    _, codes = two_businesses
    with browser() as client, sync_playwright() as playwright:
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page()
            held = {}
            hold = set()

            def take_held(path):
                # Playwright emits the request event before running the route handler.
                deadline = monotonic() + 3
                while path not in held and monotonic() < deadline:
                    page.wait_for_timeout(10)
                assert path in held, f"Route was not held: {path}"
                return held.pop(path)

            def respond(route, response):
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                response = client.request(request.method, url.path, headers=request.all_headers(),
                                          content=request.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                if url.path in hold:
                    held[url.path] = route, response
                else:
                    respond(route, response)

            page.route(DEVELOPMENT_ORIGIN + "/**", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book")
            page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            catalog = page.get_by_role("checkbox", name="Haircut")
            expect(catalog).to_be_visible()
            logout = page.get_by_role("button", name="יציאה")
            paths = ["/api/v1/auth/session", "/api/v1/auth/me", "/api/v1/auth/tenant-context/first"]
            logout_path, me_path, tenant_path = paths
            hold.update(paths)

            # For 503, do not commit the underlying DELETE on the test server.
            if logout_status == 503:
                page.route(DEVELOPMENT_ORIGIN + logout_path, lambda route: held.update({logout_path: (route, None)}))
            with page.expect_request(lambda request: request.url.endswith(logout_path)):
                logout.click()
            page.evaluate("""() => {
                for (const type of ['pagehide', 'pageshow'])
                    window.dispatchEvent(new PageTransitionEvent(type, {persisted: true}));
            }""")
            expect(page.locator("html")).to_have_class("restoring")
            expect(catalog).to_have_count(0)
            assert me_path not in held

            route, response = take_held(logout_path)
            with page.expect_request(lambda request: request.url.endswith(me_path)):
                if logout_status == 503:
                    route.fulfill(status=503, json={"error": {"code": "UNAVAILABLE"}})
                else:
                    respond(route, response)
            expect(page.get_by_role("heading", level=1)).to_be_visible()
            expect(catalog).to_have_count(0)
            route, response = take_held(me_path)
            if logout_status == 503:
                expect(page.get_by_role("alert")).to_contain_text("היציאה נכשלה")
                with page.expect_request(lambda request: request.url.endswith(tenant_path)):
                    respond(route, response)
                expect(catalog).to_have_count(0)
                respond(*take_held(tenant_path))
                expect(page.get_by_role("status")).to_contain_text("האזור האישי מוסתר")
                expect(logout).to_be_visible()
                expect(logout).to_be_enabled()
                expect(catalog).to_have_count(0)
                hold.clear()
                page.unroute(DEVELOPMENT_ORIGIN + logout_path)
                page.keyboard.press("Tab")
                expect(logout).to_be_focused()
                page.keyboard.press("Enter")
            else:
                respond(route, response)
                assert tenant_path not in held

            expect(page.get_by_label("קוד גישה")).to_be_visible()
            expect(catalog).to_have_count(0)
        finally:
            chromium.close()


def test_chromium_customer_checkout_requotes_and_persists(two_businesses, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from test_auth_api import execute

    path, codes = two_businesses
    start = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start.astimezone(tz) if tz else cls(2027, 1, 4, 0)

    monkeypatch.setattr(appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(availability, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: start)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 760})
            page.clock.install(time=start)
            mutation_statuses = []
            drop_booking_response = False

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                headers = request.all_headers()
                response = client.request(request.method, target, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                if request.method == "POST" and url.path == "/api/v1/customer/appointments":
                    assert headers.get("x-barbershop-slug") == "first"
                    assert headers.get("x-csrf-token")
                    mutation_statuses.append(response.status_code)
                    if drop_booking_response:
                        route.abort("failed")  # The real write committed, only the browser response was lost.
                        return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book")
            page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("button", name="לבחירת צוות ויום").click()
            page.get_by_label("איש צוות").select_option("1")
            page.get_by_role("radio", name="09:00", exact=True).check()
            review = page.get_by_role("button", name="לבדיקת מחיר ופרטי תור")
            confirm = page.get_by_role("button", name="אישור וקביעת תור")
            review.click()
            expect(page.get_by_role("heading", name="בדיקת פרטי התור")).to_be_focused()
            assert mutation_statuses == []
            execute(path, "UPDATE services SET default_price = '43.10' WHERE id = 1")
            confirm.click()
            expect(page.get_by_role("alert")).to_contain_text("פרטי ההזמנה השתנו")
            expect(page.get_by_role("heading", name="התור נקבע")).to_have_count(0)
            review.click()
            expect(page.get_by_text("43.10 ₪", exact=True).last).to_be_visible()
            confirm.click()
            expect(page.get_by_role("heading", name="התור נקבע")).to_be_focused()
            assert mutation_statuses == [409, 201]
            assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
            page.get_by_role("link", name="לכל התורים שלי").click()
            expect(page.get_by_role("heading", name="תור: נקבע")).to_have_count(1)
            expect(page.get_by_text("43.10 ₪", exact=True).last).to_be_visible()
            page.reload()
            expect(page.get_by_role("heading", name="תור: נקבע")).to_have_count(1)

            page.get_by_role("link", name="קביעת תור").click()
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("button", name="לבחירת צוות ויום").click()
            page.get_by_label("איש צוות").select_option("1")
            page.get_by_role("radio", name="10:00", exact=True).check()
            review.click()
            expect(confirm).to_be_visible()
            execute(path, """INSERT INTO appointments
                (business_id, customer_id, staff_id, start_datetime, end_datetime, status)
                SELECT business_id, customer_id, staff_id, '2027-01-04T10:00:00',
                  '2027-01-04T10:30:00', 'BOOKED' FROM appointments WHERE status = 'BOOKED' LIMIT 1""")
            confirm.click()
            expect(page.get_by_role("alert")).to_contain_text("אי אפשר להזמין את המועד")
            expect(page.get_by_role("heading", name="התור נקבע")).to_have_count(0)
            assert mutation_statuses == [409, 201, 409]
            expect(page.get_by_role("button", name="חיפוש חלופות למועד הזה")).to_be_visible()
            page.get_by_role("button", name="הצגת שעות חלופיות").click()
            expect(page.get_by_role("radio", name="11:00", exact=True)).to_be_visible()
            expect(page.get_by_role("radio", name="10:00", exact=True)).to_have_count(0)

            page.get_by_role("radio", name="11:00", exact=True).check()
            review.click()
            expect(confirm).to_be_visible()
            drop_booking_response = True
            confirm.click()
            expect(page.get_by_role("alert")).to_contain_text("לא התקבל אישור מהשרת")
            assert mutation_statuses == [409, 201, 409, 201]

            # The primary booking link must lead to history while recovery is pending.
            page.get_by_role("link", name="קביעת תור").click()
            expect(page).to_have_url(DEVELOPMENT_ORIGIN + "/b/first/appointments")
            expect(page.get_by_role("heading", name="תור: נקבע")).to_have_count(3)

            # Traversing both booking routes in the same document must not restore the form.
            recovery = page.get_by_role("heading", name="בדיקת הזמנה שנקטעה")
            for endpoint, back in [("book/availability", True), ("book", True), ("book/availability", False)]:
                if back:
                    page.go_back()
                else:
                    page.go_forward()
                expect(page).to_have_url(DEVELOPMENT_ORIGIN + "/b/first/" + endpoint)
                expect(recovery).to_be_visible()
                expect(page.get_by_role("button", name="לבחירת צוות ויום")).to_have_count(0)

            page.evaluate("window.dispatchEvent(new Event('focus'))")
            expect(page.get_by_role("heading", name="בדיקת הזמנה שנקטעה")).to_be_visible()
            expect(confirm).to_have_count(0)
            assert page.evaluate("localStorage.length + sessionStorage.length") == 0
            page.get_by_role("button", name="בדיקה בתורים שלי").click()
            expect(page.get_by_role("heading", name="תור: נקבע")).to_have_count(3)
            page.get_by_role("button", name="בדקתי את התורים, להזמנה חדשה").click()
            expect(page.get_by_role("checkbox", name="Haircut")).to_be_visible()
            assert mutation_statuses == [409, 201, 409, 201]
        finally:
            chromium.close()


@pytest.mark.parametrize("fully_booked", [False, True])
def test_chromium_ranked_alternatives_use_exact_selection_and_recover(two_businesses, monkeypatch, fully_booked):
    from contextlib import closing
    from playwright.sync_api import expect, sync_playwright
    from app.db import database
    from test_auth_api import execute

    path, codes = two_businesses
    start = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start.astimezone(tz) if tz else cls(2027, 1, 4, 0)

    monkeypatch.setattr(appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(availability, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: start)
        execute(path, "UPDATE business_working_hours SET end_time='10:30' WHERE day_of_week IN (1,2)")
        execute(path, "UPDATE working_hours SET end_time='10:30' WHERE day_of_week IN (1,2)")
        execute(path, "UPDATE business_settings SET alternative_search_window_days=1")
        execute(path, "UPDATE staff_services SET duration_minutes=30,price=55.25 WHERE business_id=1 AND staff_id=2 AND service_id=1")
        execute(path, """INSERT INTO appointments(business_id,customer_id,staff_id,start_datetime,end_datetime,status)
                         VALUES(1,1,1,'2027-01-04T09:00:00',?,'BOOKED')""",
                ("2027-01-04T10:30:00" if fully_booked else "2027-01-04T09:30:00",))
        writes = []
        searches = []
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 800}, timezone_id="America/New_York")
            page.clock.set_fixed_time(start)

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                headers = request.all_headers()
                response = client.request(request.method, target, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                if request.method == "POST" and url.path.startswith("/api/v1/customer/"):
                    assert headers["x-barbershop-slug"] == "first" and headers["x-csrf-token"]
                    if url.path == "/api/v1/customer/booking-searches":
                        assert response.status_code == 200, response.text
                        assert request.post_data_json["start_datetime"] == "2027-01-04T09:00:00"
                        assert request.post_data_json["include_alternatives"] is True
                        searches.append(response.json()["alternatives"])
                    else:
                        writes.append((url.path, request.post_data_json, response.status_code))
                        if fully_booked and response.status_code == 201:
                            route.abort("failed")  # The alternative was committed; only delivery failed.
                            return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def button(name):
                return page.get_by_role("button", name=name, exact=True)

            def choose_other_barber(price):
                section = page.get_by_role("region", name="חלופות לשעה שביקשתם")
                expect(section.get_by_role("heading")).to_be_focused()
                more = section.get_by_role("button", name="חלופות נוספות")
                if more.count():
                    old_count = section.get_by_role("listitem").count()
                    more.focus()
                    page.keyboard.press("Enter")
                    new_choice = section.get_by_role("listitem").nth(old_count).get_by_role("button")
                    expect(new_choice).to_be_focused()
                elif not fully_booked:
                    pytest.fail("Fixture must expose a second page of alternatives")
                expected_groups = [2, 3, 4] if fully_booked else [1, 2, 3, 4]
                options = searches[-1]["options"]
                assert list(dict.fromkeys(option["priority_group"] for option in options)) == expected_groups
                cards = section.get_by_role("listitem")
                expect(cards).to_have_count(len(options))
                for card, option in zip(cards.all(), options, strict=True):
                    expect(card).to_contain_text(option["staff_name"])
                    expect(card).to_contain_text(option["total_price"])
                    expect(card).to_contain_text(f'{option["total_duration_minutes"]} דקות')
                index = next(i for i, option in enumerate(options) if option["priority_group"] == 2)
                expect(cards.nth(index)).to_contain_text(price)
                cards.nth(index).get_by_role("button").click()
                expect(page.get_by_role("heading", name="בדיקת פרטי התור")).to_be_focused()
                quote = page.get_by_role("region", name="בדיקת פרטי התור")
                expect(quote).to_contain_text("Synthetic Barber B")
                expect(quote).to_contain_text(price)
                expect(quote).to_contain_text("30 דקות")
                return options[index]

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book")
            page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
            button("כניסה").click()
            page.get_by_role("checkbox", name="Haircut").check()
            button("לבחירת צוות ויום").click()
            page.get_by_label("איש צוות").select_option("1")
            if fully_booked:
                expect(page.get_by_text("אין שעות פנויות לספר הזה ביום שבחרתם.")).to_be_visible()
            else:
                expect(page.get_by_role("radio", name="09:30", exact=True)).to_be_visible()
            page.get_by_label("שעה מועדפת").fill("09:00")
            button("בדיקת שעה וחיפוש חלופות").click()
            choice = choose_other_barber("55.25")
            assert writes == []
            assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")

            if fully_booked:
                app.state.booking_contexts.expire_search_context(searches[-1]["search_id"])
                expected_error = "רשימת החלופות כבר לא עדכנית"
                expected_status = 410
                refreshed_price = "55.25"
            else:
                execute(path, "UPDATE staff_services SET price=61.10 WHERE business_id=1 AND staff_id=2 AND service_id=1")
                expected_error = "פרטי ההזמנה השתנו"
                expected_status = 409
                refreshed_price = "61.10"

            confirm = button("אישור וקביעת תור")
            confirm.click()
            expect(page.get_by_role("alert").filter(has_text=expected_error)).to_be_visible()
            assert writes[-1][0].endswith(f"/{searches[0]['search_id']}/selection")
            assert writes[-1][1]["option_id"] == choice["option_id"]
            assert writes[-1][1]["confirmation"]["total_price"] == "55.25"
            assert writes[-1][2] == expected_status
            expect(confirm).to_have_count(0)
            button("חיפוש חלופות למועד הזה").click()
            choice = choose_other_barber(refreshed_price)
            assert len(writes) == 1
            confirm.click()
            if fully_booked:
                expect(page.get_by_role("alert").filter(has_text="לא התקבל אישור מהשרת")).to_be_visible()
                button("בדיקה בתורים שלי").click()
            else:
                expect(page.get_by_role("heading", name="התור נקבע")).to_be_focused()
                page.get_by_role("link", name="לכל התורים שלי").click()
            expect(page.get_by_role("heading", name="התורים שלי")).to_be_visible()
            expect(page.get_by_text(refreshed_price + " ₪", exact=True).last).to_be_visible()
            assert writes[-1][0].endswith(f"/{searches[-1]['search_id']}/selection") and writes[-1][2] == 201
            with closing(database.open_development_database(path)) as connection:
                saved = connection.execute("SELECT staff_id,start_datetime FROM appointments WHERE staff_id=2").fetchall()
                assert [(row["staff_id"], row["start_datetime"]) for row in saved] == [(2, choice["start_datetime"])]
        finally:
            chromium.close()


@pytest.mark.parametrize("find_alternatives", [False, True])
def test_chromium_back_releases_pending_customer_search(two_businesses, monkeypatch, find_alternatives):
    from playwright.sync_api import expect, sync_playwright

    _, codes = two_businesses
    start = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start.astimezone(tz) if tz else cls(2027, 1, 4, 0)

    monkeypatch.setattr(appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(availability, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    held = []
    held_booking = []
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: start)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 800})
            page.clock.set_fixed_time(start)

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                if request.method == "POST" and url.path == "/api/v1/customer/booking-searches" and not held:
                    assert request.post_data_json["include_alternatives"] is find_alternatives
                    held.append(route)
                    return
                if request.method == "POST" and url.path == "/api/v1/customer/appointments":
                    held_booking.append(route)
                    return
                response = client.request(request.method, target, headers=request.all_headers(),
                                          content=request.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def button(label):
                return page.get_by_role("button", name=label, exact=True)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first/book")
            page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
            button("כניסה").click()
            service = page.get_by_role("checkbox", name="Haircut")
            staff = page.get_by_label("איש צוות")
            service.check()
            button("לבחירת צוות ויום").click()
            staff.select_option("1")
            expect(page.get_by_role("radio", name="09:00", exact=True)).to_be_visible()

            if find_alternatives:
                page.get_by_label("שעה מועדפת").fill("09:00")
                search_button = button("בדיקת שעה וחיפוש חלופות")
            else:
                page.get_by_role("radio", name="09:00", exact=True).check()
                search_button = button("לבדיקת מחיר ופרטי תור")
            with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/booking-searches")):
                search_button.click()
            expect(service).to_be_disabled()
            assert len(held) == 1
            page.go_back()
            expect(page).to_have_url(DEVELOPMENT_ORIGIN + "/b/first/book")
            expect(service).to_be_enabled(timeout=2000)
            page.go_forward()
            expect(staff).to_be_enabled()
            expect(page.get_by_role("heading", name="בדיקת פרטי התור")).to_have_count(0)
            expect(page.get_by_role("heading", name="חלופות לשעה שביקשתם")).to_have_count(0)
            expect(page.get_by_role("heading", name="בדיקת הזמנה שנקטעה")).to_have_count(0)
            staff.select_option("2")
            page.get_by_role("radio", name="09:00", exact=True).check()
            button("לבדיקת מחיר ופרטי תור").click()
            expect(page.get_by_role("heading", name="בדיקת פרטי התור")).to_be_focused()
            expect(page.get_by_role("region", name="בדיקת פרטי התור")).to_contain_text("Synthetic Barber B")

            # Abandoning a write is different: unlocking the removed form
            # must not clear the session's unresolved-booking guard.
            with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/customer/appointments")):
                button("אישור וקביעת תור").click()
            expect(page.get_by_text("שולחים את ההזמנה…")).to_be_visible()
            assert len(held_booking) == 1
            page.go_back()
            expect(page.get_by_role("heading", name="בדיקת הזמנה שנקטעה")).to_be_visible()
            expect(service).to_have_count(0)
            button("בדיקה בתורים שלי").click()
            expect(page.get_by_text("לא נמצאו תורים.")).to_be_visible()
            assert len(held_booking) == 1
        finally:
            chromium.close()


def test_personal_barber_link_filters_services_and_books_only_selected_barber(two_businesses, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from test_auth_api import execute

    path, codes = two_businesses
    start = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start.astimezone(tz) if tz else cls(2027, 1, 4, 0)

    monkeypatch.setattr(appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(availability, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    href = "/b/first/book/barber/2"
    with browser() as client, sync_playwright() as playwright:
        execute(path, "UPDATE staff_services SET is_active=0 WHERE staff_id=2 AND service_id=2")
        execute(path, "UPDATE staff_services SET is_active=0 WHERE staff_id=1")
        execute(path, "UPDATE staff_services SET price=92,duration_minutes=40 WHERE staff_id=2 AND service_id=1")
        app.state.auth_sessions = InMemorySessionStore(lambda: start)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            context = chromium.new_context(viewport={"width": 320, "height": 800}, timezone_id="America/New_York")

            def relay(route):
                req = route.request
                url = urlsplit(req.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                          headers=req.all_headers(), content=req.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            context.route("**/*", relay)
            owner_context = chromium.new_context(viewport={"width": 320, "height": 800})
            owner_context.route("**/*", relay)
            owner_page = owner_context.new_page()
            owner_page.clock.install(time=start)
            owner_page.goto(DEVELOPMENT_ORIGIN + "/b/first/owner/calendar")
            owner_page.get_by_label("קוד גישה").fill(codes["OWNER"])
            owner_page.get_by_role("button", name="כניסה", exact=True).click()
            owner_page.get_by_text("קישורי הזמנה אישיים", exact=True).click()
            expect(owner_page.get_by_role("textbox", name="קישור של Synthetic Barber B", exact=True)).to_have_value(
                DEVELOPMENT_ORIGIN + href)
            expect(owner_page.get_by_role("button", name="העתקת קישור של Synthetic Barber A", exact=True)).to_have_count(0)
            expect(owner_page.get_by_role("textbox", name="קישור של Synthetic Barber A", exact=True)).to_have_count(0)
            page = context.new_page()
            page.clock.install(time=start)
            page.goto(DEVELOPMENT_ORIGIN + href)
            expect(page.get_by_text("קביעת תור אצל Synthetic Barber B")).to_be_visible()
            page.get_by_label("קוד גישה").fill(codes["CUSTOMER"])
            page.get_by_role("button", name="כניסה", exact=True).click()
            expect(page.get_by_role("heading", name="קובעים תור אצל Synthetic Barber B")).to_be_visible()
            expect(page.get_by_role("checkbox", name="Beard trim")).to_have_count(0)
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_role("button", name="לבחירת יום ושעה").click()
            expect(page).to_have_url(DEVELOPMENT_ORIGIN + href + "/availability")
            expect(page.get_by_role("combobox", name="איש צוות")).to_have_count(0)
            page.get_by_role("radio", name="09:00", exact=True).check()
            page.get_by_role("button", name="לבדיקת מחיר ופרטי תור").click()
            expect(page.get_by_text("Synthetic Barber B", exact=True).last).to_be_visible()
            expect(page.get_by_text("40 דקות · סה״כ 92.00 ₪", exact=True)).to_be_visible()
            page.get_by_role("button", name="אישור וקביעת תור").click()
            expect(page.get_by_role("heading", name="התור נקבע")).to_be_visible()
            page.get_by_role("link", name="לכל התורים שלי").click()
            expect(page.get_by_text("Synthetic Barber B", exact=True)).to_be_visible()
            execute(path, "UPDATE staff SET is_active=0 WHERE id=2")
            page.goto(DEVELOPMENT_ORIGIN + href)
            expect(page.get_by_role("alert")).to_have_text("הקישור לספר הזה לא זמין.")
            page.get_by_role("link", name="לכל הספרים").click()
            expect(page.get_by_role("checkbox", name="Beard trim")).to_be_visible()
        finally:
            chromium.close()
