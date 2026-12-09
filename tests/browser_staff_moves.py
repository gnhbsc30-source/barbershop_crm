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
