"""Read-only staff view exercised over the Web shell and real HTTP routes."""

from contextlib import closing
from datetime import datetime, timezone
from os import environ
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from app.core.auth_sessions import InMemorySessionStore
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.db import database
from app.main import app
from app.api import auth_dependencies
from test_auth_api import execute
from test_dev_data import dev_path, provision
from test_owner_appointments_api import insert_appointment


@pytest.fixture
def staff_demo_client(dev_path, monkeypatch):
    _, codes, _ = provision(dev_path, include_staff=True)
    monkeypatch.setattr(database, "DATABASE_PATH", dev_path)
    monkeypatch.setattr(auth_dependencies.settings, "environment", "development")
    monkeypatch.setenv("BARBERSHOP_DEV_SLUGS", '{"demo":1}')
    monkeypatch.delenv("BARBERSHOP_DEV_SETUP_SLUG", raising=False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    with TestClient(app, base_url=DEVELOPMENT_ORIGIN, client=("127.0.0.1", 50000)) as client:
        yield client, dev_path, codes[2]


@pytest.mark.parametrize("moved_during_paging", [False, True])
def test_staff_calendar_login_read_paging_and_revocation(staff_demo_client, moved_during_paging):
    from playwright.sync_api import expect, sync_playwright

    at = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)
    app.state.auth_sessions = InMemorySessionStore(lambda: at)
    client, path, staff_code = staff_demo_client
    execute(path, """INSERT INTO customers(id,business_id,name,customer_type)
                     VALUES (50,1,'Colleague client','GUEST'),(51,1,'Page Two client','GUEST'),
                            (52,1,'Moved client','GUEST')""")
    moved_id = insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T11:00:00", customer=52)
    for minute in range(1, 25):
        # Dense synthetic calendar tests pagination; availability rules are not under test here.
        insert_appointment(path, f"2027-01-04T10:{minute:02}:00", f"2027-01-04T11:{minute:02}:00")
    insert_appointment(path, "2027-01-04T12:00:00", "2027-01-04T12:45:00", customer=51)
    insert_appointment(path, "2027-01-04T10:00:00", "2027-01-04T10:45:00", customer=50, staff=2)

    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 800}, timezone_id="America/New_York")
            page.clock.install(time=at)

            fail_next_page = moved_during_paging

            def relay(route):
                nonlocal fail_next_page
                req = route.request
                url = urlsplit(req.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                if (fail_next_page and url.path == "/api/v1/staff/appointments"
                        and "cursor" in parse_qs(url.query)):
                    fail_next_page = False
                    route.fulfill(status=503, json={"error": {"code": "TEMPORARY_FAILURE"}})
                    return
                response = client.request(req.method, url.path + ("?" + url.query if url.query else ""),
                                          headers=req.all_headers(), content=req.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/demo/staff/calendar")
            page.get_by_label("קוד גישה").fill(staff_code)
            page.get_by_role("button", name="כניסה", exact=True).click()
            expect(page.get_by_role("heading", name="היומן שלי")).to_be_visible()
            expect(page.get_by_role("link", name="הגדרות המספרה")).to_have_count(0)
            expect(page.get_by_text("Colleague client", exact=True)).to_have_count(0)
            expect(page.get_by_role("listitem")).to_have_count(25)
            if moved_during_paging:
                execute(path, "UPDATE appointments SET start_datetime=?, end_datetime=? WHERE id=?",
                        ("2027-01-04T10:24:30", "2027-01-04T11:24:30", moved_id))
            more = page.get_by_role("button", name="תורים נוספים")
            more.focus()
            page.keyboard.press("Enter")
            if moved_during_paging:
                expect(page.get_by_role("alert")).to_have_text("לא ניתן לטעון את יתר התורים כרגע.")
                expect(page.get_by_role("listitem")).to_have_count(25)
                retry = page.get_by_role("button", name="לנסות לטעון עוד שוב")
                expect(retry).to_be_focused()
                page.keyboard.press("Enter")
                moved = page.get_by_role("listitem").filter(has_text="Moved client")
                expect(moved).to_have_count(1)
                expect(moved).to_contain_text("10:24:30")
                expect(moved).to_be_focused()
                expect(page.get_by_role("listitem").nth(24)).to_contain_text("Moved client")
            else:
                expect(page.get_by_role("listitem").filter(has_text="Page Two client")).to_be_focused()
            expect(page.get_by_role("listitem")).to_have_count(26)

            page.get_by_role("button", name="היום הבא").click()
            expect(page.get_by_text("אין לך תורים בתאריך הזה.")).to_be_visible()
            page.get_by_role("button", name="היום", exact=True).click()
            expect(page.get_by_role("listitem")).to_have_count(25)

            with closing(database.open_development_database(path)) as connection, database.transaction(connection):
                connection.execute("UPDATE staff SET is_active=0 WHERE id=1")
            page.get_by_role("button", name="היום הבא").click()
            expect(page.get_by_role("heading", name="כניסה לסביבת פיתוח")).to_be_visible()
            expect(page.get_by_role("listitem")).to_have_count(0)
        finally:
            chromium.close()
