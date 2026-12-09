"""Hebrew mobile workflows with real app HTTP and isolated owner/staff sessions."""

from datetime import datetime, timezone
from os import environ
from urllib.parse import urlsplit

import pytest

from app.core.auth_sessions import InMemorySessionStore
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.main import app
from test_dev_data import dev_path, provision
from test_owner_appointments_api import insert_appointment, schedule_clock
from test_staff_moves_api import clock


@pytest.fixture
def demo(dev_path, monkeypatch, clock):
    from starlette.testclient import TestClient
    from app.api import auth_dependencies
    from app.db import database

    _, codes, _ = provision(dev_path, include_staff=True)
    monkeypatch.setattr(database, "DATABASE_PATH", dev_path)
    monkeypatch.setattr(auth_dependencies.settings, "environment", "development")
    monkeypatch.setenv("BARBERSHOP_DEV_SLUGS", '{"demo":1}')
    monkeypatch.delenv("BARBERSHOP_DEV_SETUP_SLUG", raising=False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    with TestClient(app, base_url=DEVELOPMENT_ORIGIN, client=("127.0.0.1", 50000)) as client:
        yield client, dev_path, codes[0], codes[2]


@pytest.mark.parametrize("revoked", [False, True])
def test_owner_grant_and_staff_confirm_or_revocation(demo, revoked):
    from playwright.sync_api import expect, sync_playwright

    client, path, owner_code, staff_code = demo
    at = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
    app.state.auth_sessions = InMemorySessionStore(lambda: at)
    insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00")

    def relay(route):
        req = route.request
        url = urlsplit(req.url)
        if url.netloc != "127.0.0.1:8000":
            route.abort()
            return
        response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                  headers=req.all_headers(), content=req.post_data_buffer, follow_redirects=False)
        client.cookies.clear()
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    def login(page, screen, code):
        page.clock.install(time=at)
        page.route("**/*", relay)
        page.goto(DEVELOPMENT_ORIGIN + "/b/demo/" + screen)
        page.get_by_label("קוד גישה").fill(code)
        page.get_by_role("button", name="כניסה", exact=True).click()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            owner = browser.new_page(viewport={"width":320,"height":800})
            staff = browser.new_page(viewport={"width":320,"height":800})
            login(staff, "staff/calendar", staff_code)
            expect(staff.get_by_role("heading", name="היומן שלי")).to_be_visible()
            expect(staff.get_by_role("listitem")).to_have_count(1)
            open_move = staff.get_by_role("button", name="הזזת תור", exact=False)
            expect(open_move).to_have_count(0)
            login(owner, "owner/team", owner_code)
            toggle = owner.get_by_role("checkbox", name="אפשר להזיז תורים:", exact=False)
            expect(toggle).not_to_be_checked()
            toggle.focus()
            owner.keyboard.press("Space")
            expect(toggle).to_be_checked()
            expect(owner.get_by_text("ההרשאה עודכנה.")).to_be_visible()
            staff.reload()
            open_move.click()
            expect(staff.get_by_role("heading", name="הזזת תור")).to_be_focused()
            staff.get_by_role("button", name="בדיקת שעות פנויות").click()
            staff.get_by_role("button", name="13:00", exact=True).click()
            if revoked:
                toggle.click()
                expect(toggle).not_to_be_checked()
            staff.get_by_role("button", name="אישור הזזת תור").click()
            if revoked:
                expect(staff.get_by_text("הרשאת ההזזה אינה פעילה.", exact=False)).to_be_visible()
                expect(staff.get_by_role("listitem")).to_contain_text("10:00")
                expect(open_move).to_have_count(0)
                expect(owner.get_by_text("אין הזזות מתועדות.")).to_be_visible()
            else:
                expect(staff.get_by_text("התור הוזז.", exact=True)).to_be_visible()
                expect(staff.get_by_role("listitem")).to_contain_text("13:00")
                owner.reload()
                expect(owner.get_by_role("listitem").filter(has_text="שינה תור")).to_contain_text("13:00")
                owner.get_by_role("link", name="יומן", exact=True).click()
                entry = owner.get_by_role("listitem").filter(has_text="Synthetic Customer")
                expect(entry.get_by_role("link", name="Synthetic Customer", exact=True)).to_be_visible()
                expect(entry).to_contain_text("13:00–13:45")
            for page in (owner, staff):
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        finally:
            browser.close()


def test_interrupted_grant_reconciles_late_commit_and_later_revoke(demo):
    from playwright.sync_api import expect, sync_playwright

    client, _, owner_code, _ = demo
    at = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
    app.state.auth_sessions = InMemorySessionStore(lambda: at)
    endpoint = "/api/v1/owner/staff-permissions"
    delayed = {}

    def relay(route):
        req = route.request
        url = urlsplit(req.url)
        if url.netloc != "127.0.0.1:8000":
            route.abort()
            return
        if req.method == "PATCH" and url.path.startswith(endpoint):
            delayed.update(path=url.path, headers=req.all_headers(), body=req.post_data_buffer)
            route.abort()
            return
        response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                  headers=req.all_headers(), content=req.post_data_buffer, follow_redirects=False)
        client.cookies.clear()
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = browser.new_page(viewport={"width":320, "height":800})
            page.clock.install(time=at)
            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/demo/owner/team")
            page.get_by_label("קוד גישה").fill(owner_code)
            page.get_by_role("button", name="כניסה", exact=True).click()
            toggle = page.get_by_role("checkbox", name="אפשר להזיז תורים:", exact=False)
            expect(toggle).not_to_be_checked()
            toggle.click()
            status = page.get_by_role("status")
            expect(status).to_contain_text("לא התקבל אישור לשמירה")
            expect(toggle).not_to_be_checked()

            # The first authoritative GET returned before the interrupted write committed.
            assert client.patch(delayed["path"], headers=delayed["headers"], content=delayed["body"]).status_code == 204
            client.cookies.clear()
            page.clock.fast_forward(31_000)
            expect(toggle).to_be_checked()
            expect(status).to_have_text("ההרשאה של Synthetic Barber A פעילה כעת.")
            assert page.get_by_text("השינוי לא בתוקף", exact=False).count() == 0

            view = client.get(endpoint, headers=delayed["headers"]).json()
            member, = view["staff"]
            assert client.patch(delayed["path"], headers={**delayed["headers"],"if-match":member["version"]},
                                content='{"enabled":false}').status_code == 204
            client.cookies.clear()
            page.clock.fast_forward(31_000)
            expect(toggle).not_to_be_checked()
            expect(status).to_have_text("ההרשאה של Synthetic Barber A כבויה כעת.")
        finally:
            browser.close()


@pytest.mark.parametrize("fail_first_next_page", [False, True])
def test_owner_can_reach_and_revoke_permission_on_later_team_page(demo, fail_first_next_page):
    from contextlib import closing
    from playwright.sync_api import expect, sync_playwright
    from app.db import database

    client, path, owner_code, _ = demo
    at = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
    app.state.auth_sessions = InMemorySessionStore(lambda: at)
    with closing(database.open_development_database(path)) as db, database.transaction(db):
        db.executemany("INSERT INTO users(id,business_id,username,password_hash,role) VALUES(?,1,?,'unused','STAFF')",
                       ((n, f"page-{n}") for n in range(100,151)))
        db.executemany("INSERT INTO staff(id,business_id,user_id,name) VALUES(?,1,?,?)",
                       ((n,n,f"Page Barber {n}") for n in range(100,151)))

    def relay(route):
        nonlocal fail_first_next_page
        req = route.request
        url = urlsplit(req.url)
        if url.netloc != "127.0.0.1:8000":
            route.abort()
            return
        if (fail_first_next_page and req.method == "GET" and url.query.startswith("after_id=")
                and url.path == "/api/v1/owner/staff-permissions"):
            fail_first_next_page = False
            route.fulfill(status=503, json={"error":{"code":"SYNTHETIC_UNAVAILABLE"}})
            return
        response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                  headers=req.all_headers(), content=req.post_data_buffer, follow_redirects=False)
        client.cookies.clear()
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = browser.new_page(viewport={"width":320, "height":800})
            page.clock.install(time=at)
            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/demo/owner/team")
            page.get_by_label("קוד גישה").fill(owner_code)
            page.get_by_role("button", name="כניסה", exact=True).click()
            toggle = page.get_by_role("checkbox", name="אפשר להזיז תורים: Page Barber 150", exact=True)
            expect(toggle).to_have_count(0)
            expect_failure = fail_first_next_page
            page.get_by_role("button", name="עמוד הבא").press("Enter")
            if expect_failure:
                expect(page.get_by_role("alert")).to_be_visible()
                expect(page.get_by_role("heading", name="רשימת הצוות, עמוד 2")).to_be_focused()
                page.keyboard.press("Tab")
                retry = page.get_by_role("button", name="רענון ההרשאות")
                expect(retry).to_be_focused()
                page.keyboard.press("Enter")
                expect(toggle).to_be_enabled()
                expect(page.get_by_role("heading", name="רשימת הצוות, עמוד 2")).to_be_focused()
            else:
                expect(toggle).to_be_enabled()
                expect(page.get_by_role("heading", name="רשימת הצוות, עמוד 2")).to_be_focused()
                page.keyboard.press("Tab")
                expect(page.get_by_role("checkbox", name="אפשר להזיז תורים: Page Barber 149", exact=True)).to_be_focused()
            expect(toggle).to_be_enabled()
            toggle.press("Space")
            expect(toggle).to_be_checked()
            expect(toggle).to_be_enabled()
            page.get_by_role("button", name="עמוד קודם").press("Enter")
            first = page.get_by_role("checkbox", name="אפשר להזיז תורים: Synthetic Barber A", exact=True)
            expect(first).to_be_enabled()
            expect(toggle).to_have_count(0)
            expect(page.get_by_role("heading", name="רשימת הצוות, עמוד 1")).to_be_focused()
            page.keyboard.press("Tab")
            expect(first).to_be_focused()
            page.get_by_role("button", name="עמוד הבא").click()
            expect(toggle).to_be_checked()
            toggle.press("Space")
            expect(toggle).not_to_be_checked()
            expect(page.get_by_text("ההרשאה עודכנה.", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        finally:
            browser.close()
