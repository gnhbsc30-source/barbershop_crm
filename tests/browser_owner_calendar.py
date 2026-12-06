"""OWNER calendar integration over the local Web routes and real API contracts."""
from datetime import datetime, timezone
from os import environ
from urllib.parse import urlsplit

import pytest

from app.core import booking_clock
from app.core.auth_sessions import InMemorySessionStore
from app.core.local_security import DEVELOPMENT_ORIGIN
from app.main import app
from app.services import appointments, availability, owner_appointments
from test_tenant_context import browser, http_data, two_businesses


def test_owner_calendar_booking_move_and_uncertain_response(two_businesses, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    _, codes = two_businesses
    start = datetime(2027, 1, 3, 22, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start.astimezone(tz) if tz else cls(2027, 1, 4, 0)

    for service in (appointments, availability, owner_appointments):
        monkeypatch.setattr(service, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    requests = []
    attempts = []
    drop_next = [False]
    drop_before_write = [False]
    stale_next = [False]
    owner_path = "/api/v1/owner/appointments"

    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: start)
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 800}, timezone_id="America/New_York")
            page.clock.install(time=start)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                path = url.path + (f"?{url.query}" if url.query else "")
                headers = request.all_headers()
                if path.startswith("/api/v1/owner/"):
                    assert headers["x-barbershop-slug"] == "first"
                    if request.method in ("POST", "PATCH"):
                        assert headers["x-csrf-token"]
                if request.method == "POST" and url.path == owner_path:
                    attempts.append(headers["idempotency-key"])
                    if drop_before_write[0]:
                        drop_before_write[0] = False
                        route.abort()
                        return
                if stale_next[0] and request.method == "PATCH" and url.path.startswith(owner_path + "/"):
                    # Simulate a concurrent successful edit before the browser's conditional edit.
                    update = client.patch(path, headers=headers, json={"start_datetime": "2027-01-04T10:30:30.123456"})
                    assert update.status_code == 200
                    stale_next[0] = False
                response = client.request(request.method, path, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                requests.append((request.method, path, response.status_code))
                if drop_next[0] and request.method == "POST" and url.path == owner_path:
                    assert response.status_code == 201
                    drop_next[0] = False
                    route.abort()
                else:
                    route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            page.route("**/*", relay)

            def click(name):
                page.get_by_role("button", name=name, exact=True).click()

            def new_booking(time):
                page.get_by_role("link", name="תור חדש", exact=True).click()
                page.get_by_role("checkbox", name="Haircut").check()
                page.get_by_label("איש צוות לתור").select_option("1")
                page.get_by_label("שעת התור").fill(time)

            page.goto(DEVELOPMENT_ORIGIN + "/b/first")
            page.get_by_label("קוד גישה").fill(codes["OWNER"])
            click("כניסה")
            page.get_by_role("link", name="יומן", exact=True).click()
            expect(page.get_by_label("תאריך ביומן")).to_have_value("2027-01-04")
            expect(page.get_by_role("status").filter(has_text="אין תורים בטווח שנבחר.")).to_be_visible()
            next_day = page.get_by_role("button", name="הבא", exact=True)
            next_day.focus()
            page.keyboard.press("Enter")
            expect(page.get_by_label("תאריך ביומן")).to_have_value("2027-01-05")
            click("היום")
            expect(page.get_by_label("תאריך ביומן")).to_have_value("2027-01-04")

            new_booking("09:00")
            page.get_by_label("חיפוש לקוח").fill("Synthetic")
            click("חיפוש")
            page.get_by_role("radio", name="Synthetic Customer", exact=False).check()
            click("בדיקת זמינות ומחיר")
            expect(page.get_by_role("heading", name="בדיקת פרטים ואישור")).to_be_visible()
            expect(page.get_by_role("heading", name="בדיקת פרטים ואישור")).to_be_focused()
            assert not any(method == "POST" and path == owner_path for method, path, _ in requests)
            click("אישור ושמירת תור")
            expect(page.get_by_text("התור נשמר.", exact=True)).to_be_visible()
            expect(page.get_by_text("Synthetic Customer", exact=True)).to_be_visible()
            expect(page.get_by_text("80.00 ₪", exact=True).first).to_be_visible()
            click("הזזת תור")
            page.get_by_label("שעה חדשה").fill("10:00")
            stale_next[0] = True
            click("שמירת מועד חדש")
            expect(page.get_by_role("alert").filter(has_text="התור עודכן במקום אחר")).to_be_visible()
            expect(page.get_by_text("10:30:30.123456–11:15:30.123456", exact=True)).to_be_visible()
            click("הזזת תור")
            page.get_by_label("תאריך חדש").fill("2027-01-05")
            with page.expect_request(lambda request: request.method == "PATCH") as dated_move:
                click("שמירת מועד חדש")
            assert dated_move.value.post_data_json == {"start_datetime": "2027-01-05T10:30:30.123456"}
            expect(page.get_by_text("התור הוזז.", exact=True)).to_be_visible()
            expect(page.get_by_text("10:30:30.123456–11:15:30.123456", exact=True)).to_be_visible()
            click("הזזת תור")
            page.get_by_label("תאריך חדש").fill("2027-01-04")
            page.get_by_label("שעה חדשה").fill("10:00")
            click("שמירת מועד חדש")
            expect(page.get_by_text("התור הוזז.", exact=True)).to_be_visible()
            expect(page.get_by_text("10:00–10:45", exact=True)).to_be_visible()
            expect(page.get_by_text("80.00 ₪", exact=True).first).to_be_visible()

            page.get_by_role("link", name="חזרה ליומן").click()
            expect(page.get_by_role("link", name="Synthetic Customer")).to_be_visible()
            expect(page.get_by_text("10:00–10:45", exact=True)).to_be_visible()
            expect(page.get_by_text("טלפון", exact=True)).to_have_count(0)
            page.get_by_label("סינון צוות").select_option("2")
            expect(page.get_by_text("אין תורים בטווח שנבחר.", exact=True)).to_be_visible()
            page.get_by_label("טווח תצוגה").select_option("7")
            page.get_by_label("סינון צוות").select_option("")
            expect(page.get_by_role("link", name="Synthetic Customer")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.set_viewport_size({"width": 1280, "height": 900})
            expect(page.get_by_role("link", name="Synthetic Customer")).to_be_visible()

            page.get_by_role("link", name="קביעת תור חדש").click()
            page.get_by_role("checkbox", name="Haircut").check()
            page.get_by_label("איש צוות לתור").select_option("1")
            page.get_by_label("שעת התור").fill("11:30")
            page.get_by_label("סוג לקוח").select_option("NEW")
            page.get_by_label("שם האורח").fill("אורח בדיקה")
            click("בדיקת זמינות ומחיר")
            expect(page.get_by_role("heading", name="בדיקת פרטים ואישור")).to_be_visible()
            drop_next[0] = True
            click("אישור ושמירת תור")
            expect(page.get_by_role("alert").filter(has_text="לא התקבל אישור")).to_be_visible()
            # Back out of the booking and reload the previous document. The only
            # storage value is the opaque attempt key, not the booking or guest.
            page.go_back()
            page.go_back()
            page.reload()
            expect(page.get_by_role("heading", name="בדיקת ניסיון הזמנה")).to_be_visible()
            page.get_by_role("link", name="תור חדש", exact=True).click()
            expect(page.get_by_label("סוג לקוח")).to_have_count(0)
            assert page.evaluate("Object.values(sessionStorage)") == [attempts[-1]]
            assert page.evaluate("localStorage.length") == 0
            click("בדיקת ניסיון ההזמנה")
            expect(page.get_by_text("התור כבר נשמר. אין צורך לקבוע אותו שוב.")).to_be_visible()
            click("פתיחת התור שנשמר")
            expect(page.get_by_role("heading", name="פרטי תור")).to_be_visible()
            expect(page.get_by_text("אורח בדיקה", exact=True)).to_be_visible()
            expect(page.get_by_text("11:30–12:15", exact=True)).to_be_visible()
            assert page.evaluate("sessionStorage.length") == 0

            # The other uncertainty case never reaches the server. Reconciling
            # the key closes that attempt and lets the owner safely start fresh.
            new_booking("13:30")
            page.get_by_label("סוג לקוח").select_option("NEW")
            page.get_by_label("שם האורח").fill("אורח שלא נשמר")
            click("בדיקת זמינות ומחיר")
            drop_before_write[0] = True
            click("אישור ושמירת תור")
            expect(page.get_by_role("heading", name="בדיקת ניסיון הזמנה")).to_be_visible()
            page.reload()
            click("בדיקת ניסיון ההזמנה")
            expect(page.get_by_text("לא נקבע תור. אפשר להתחיל הזמנה חדשה.")).to_be_visible()
            click("חזרה ליומן")
            expect(page.get_by_role("link", name="קביעת תור חדש")).to_be_visible()
            assert page.evaluate("sessionStorage.length") == 0
            assert len(set(attempts)) == len(attempts) == 3
            assert sum(method == "POST" and path == owner_path and status == 201
                       for method, path, status in requests) == 2
            assert not errors
        finally:
            chromium.close()


def test_owner_calendar_status_confirmation_and_live_grace_period(two_businesses, monkeypatch):
    from contextlib import closing
    from playwright.sync_api import expect, sync_playwright
    from app.db import database, repositories
    from zoneinfo import ZoneInfo

    path, codes = two_businesses
    zone = ZoneInfo("Asia/Jerusalem")
    now = datetime(2027, 1, 4, 9, tzinfo=zone)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(owner_appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda value: value == zone.key)
    with closing(database.open_development_database(path)) as db, database.transaction(db):
        for hour, fraction in ((10, ""), (11, ".250000")):
            repositories.create_appointment(
                db, 1, 1, 1, f"2027-01-04T{hour}:00:00{fraction}", f"2027-01-04T{hour}:45:00{fraction}",
                items=[{"service_id": 1, "service_name": "Haircut", "duration_minutes": 45, "price": 80.0}])

    writes = []
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: datetime(2027, 1, 4, 7, tzinfo=timezone.utc))
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            page = chromium.new_page(viewport={"width": 320, "height": 800}, timezone_id="America/New_York")
            page.clock.set_fixed_time(now)

            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                headers = request.all_headers()
                if request.method == "PATCH" and url.path.endswith("/status"):
                    assert headers["if-match"] and headers["x-csrf-token"] and headers["x-barbershop-slug"] == "first"
                    writes.append(request.post_data_json["status"])
                response = client.request(request.method, target, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def button(label):
                return page.get_by_role("button", name=label, exact=True)

            def set_time(hour, minute, millisecond):
                nonlocal now
                now = now.replace(hour=hour, minute=minute, microsecond=millisecond * 1000)
                page.clock.set_fixed_time(now)

            page.route("**/*", relay)
            page.goto(DEVELOPMENT_ORIGIN + "/b/first")
            page.get_by_label("קוד גישה").fill(codes["OWNER"])
            button("כניסה").click()
            page.get_by_role("link", name="יומן", exact=True).click()
            customer_links = page.get_by_role("link", name="Synthetic Customer")
            expect(customer_links).to_have_count(2)
            customer_links.first.click()

            cancel = button("ביטול תור")
            cancel.focus()
            page.keyboard.press("Enter")
            expect(page.get_by_role("heading", name="אישור ביטול תור")).to_be_focused()
            button("חזרה ללא שינוי").click()
            expect(cancel).to_be_focused()
            assert not writes
            cancel.click()
            button("אישור שינוי מצב").click()
            expect(page.get_by_text("התור בוטל.", exact=True)).to_be_visible()
            expect(page.get_by_text("בוטל", exact=True)).to_be_visible()
            expect(cancel).to_have_count(0)
            page.get_by_role("link", name="חזרה ליומן").click()
            expect(page.get_by_text("בוטל", exact=True)).to_be_visible()

            customer_links.last.click()
            expect(cancel).to_be_visible()
            set_time(11, 0, 250)
            expect(button("סימון הגיע")).to_be_visible()
            expect(cancel).to_have_count(0)
            set_time(11, 5, 249)
            page.wait_for_timeout(350)  # allow at least one live eligibility tick
            expect(button("סימון לא הגיע")).to_have_count(0)
            set_time(11, 5, 250)
            button("סימון לא הגיע").click()
            expect(page.get_by_role("heading", name="אישור סימון לא הגיע")).to_be_focused()
            assert writes == ["CANCELLED"]
            button("אישור שינוי מצב").click()
            expect(page.get_by_text("סומן שהלקוח לא הגיע.", exact=True)).to_be_visible()
            expect(page.get_by_text("לא הגיע", exact=True)).to_be_visible()
            assert writes == ["CANCELLED", "NO_SHOW"]
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        finally:
            chromium.close()


def test_customer_cancels_and_owner_gets_notice_and_changes_cutoff(two_businesses, monkeypatch):
    from contextlib import closing
    from playwright.sync_api import expect, sync_playwright
    from test_auth_api import execute
    from app.db import database, repositories
    from app.services import customer_cancellation

    path, codes = two_businesses
    local_now = datetime(2027, 1, 4, 9)
    utc_now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)
    monkeypatch.setattr(customer_cancellation, "cancellation_now", lambda: local_now)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    writes = []
    lost = False
    settings_loss = None
    settings_read_fails = False
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: utc_now)
        execute(path, "UPDATE businesses SET phone='03-555-0100' WHERE id=1")
        with closing(database.open_development_database(path)) as db, database.transaction(db):
            for hour in (12, 13):
                repositories.create_appointment(
                    db, 1, 1, 1, f"2027-01-04T{hour}:00:00", f"2027-01-04T{hour}:45:00",
                    items=[{"service_id": 1, "service_name": "Haircut", "duration_minutes": 45, "price": 80.0}])
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                # Use real cursor pagination with one seeded appointment per page.
                if url.path == "/api/v1/owner/appointments" and request.method == "GET":
                    target = target.replace("limit=50", "limit=1")
                if (settings_read_fails and url.path.endswith("/customer-cancellations")
                        and request.method == "GET"):
                    route.abort("failed")
                    return
                headers = request.all_headers()
                settings_patch = url.path.endswith("/customer-cancellations") and request.method == "PATCH"
                if settings_patch and settings_loss == "before":
                    route.abort("failed")
                    return
                response = client.request(request.method, target, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                cancellation = url.path.endswith("/cancellation") and request.method == "POST"
                if cancellation or request.method == "PATCH":
                    assert headers.get("x-csrf-token") and headers.get("x-barbershop-slug") == "first"
                    if cancellation:
                        assert headers.get("if-match") and request.post_data_json == {"confirm": True}
                    writes.append((request.method, url.path, response.status_code))
                    if (cancellation and lost) or (settings_patch and settings_loss == "after"):
                        assert response.status_code == 204
                        route.abort("failed")
                        return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def signed_in(role, suffix):
                page = chromium.new_page(viewport={"width": 320, "height": 800})
                page.clock.install(time=utc_now)
                page.route("**/*", relay)
                page.goto(DEVELOPMENT_ORIGIN + "/b/first/" + suffix)
                page.get_by_label("קוד גישה").fill(codes[role])
                page.get_by_role("button", name="כניסה", exact=True).click()
                return page

            owner = signed_in("OWNER", "owner/calendar")
            expect(owner.get_by_text("אין ביטולים מצד לקוחות.", exact=True)).to_be_visible()
            owner.get_by_role("button", name="טעינת תורים נוספים").click()
            expect(owner.locator(".owner-agenda li")).to_have_count(2)
            customer = signed_in("CUSTOMER", "appointments")
            expect(customer.get_by_role("link", name="התקשרו למספרה")).to_have_attribute("href", "tel:035550100")
            cancel = customer.get_by_role("button", name="ביטול תור", exact=True)
            expect(cancel).to_have_count(1)
            cancel.focus()
            customer.keyboard.press("Enter")
            expect(customer.get_by_role("heading", name="לבטל את התור?")).to_be_focused()
            customer.get_by_role("button", name="להשאיר את התור").click()
            expect(cancel).to_be_focused()
            assert writes == []
            cancel.click()
            customer.get_by_role("button", name="אישור ביטול תור").click()
            expect(customer.get_by_text("התור בוטל. הוא עדיין מופיע בהיסטוריה.")).to_be_visible()
            expect(customer.get_by_role("heading", name="תור: בוטל")).to_have_count(1)
            owner.clock.run_for(30_010)
            notices = owner.get_by_role("link", name="פרטי התור שבוטל")
            expect(notices).to_have_count(1)
            expect(notices.first).to_have_attribute("href", "/b/first/owner/appointments/2?date=2027-01-04")
            def agenda_state(appointment_id):
                return owner.locator(".owner-agenda li").filter(has=owner.locator(
                    f'a[href="/b/first/owner/appointments/{appointment_id}?date=2027-01-04"]'
                )).locator(".owner-state")

            expect(agenda_state(2)).to_have_text("בוטל")
            expect(agenda_state(1)).to_have_text("נקבע")
            expect(owner.locator(".owner-agenda li")).to_have_count(2)
            owner.get_by_text("מדיניות ביטול ללקוחות", exact=True).click()
            cutoff = owner.get_by_label("כמה שעות מראש אפשר לבטל?")
            expect(cutoff).to_have_value("4")
            expect(owner.get_by_text("סף הביטול השמור: 4 שעות.")).to_be_visible()
            settings_loss = "before"
            settings_read_fails = True
            cutoff.fill("7")
            save = owner.get_by_role("button", name="שמירת מדיניות ביטול")
            save.click()
            expect(owner.get_by_text("לא ניתן לעדכן את רשימת הביטולים כרגע.")).to_be_visible()
            expect(owner.get_by_text("לא ניתן לאמת כרגע את סף הביטול השמור.")).to_be_visible()
            expect(owner.get_by_text("סף הביטול השמור: 4 שעות.")).to_have_count(0)
            expect(save).to_be_disabled()

            settings_read_fails = False
            owner.get_by_role("button", name="רענון התראות").click()
            expect(owner.get_by_role("alert").filter(has_text="הערך שהוזן לא בתוקף")).to_be_visible()
            expect(owner.get_by_text("סף הביטול השמור: 4 שעות.")).to_be_visible()
            expect(cutoff).to_have_value("7")
            assert [row[2] for row in writes] == [204]

            settings_loss = "after"
            owner.get_by_role("button", name="שמירת מדיניות ביטול").click()
            expect(owner.get_by_text("השרת אישר שסף הביטול תואם לערך שהוזן.")).to_be_visible()
            expect(owner.get_by_text("סף הביטול השמור: 7 שעות.")).to_be_visible()
            assert [row[2] for row in writes] == [204, 204]

            settings_loss = None
            cutoff.fill("2")
            owner.get_by_role("button", name="שמירת מדיניות ביטול").click()
            expect(owner.get_by_text("מדיניות הביטול נשמרה.")).to_be_visible()
            owner.reload()
            owner.get_by_text("מדיניות ביטול ללקוחות", exact=True).click()
            expect(cutoff).to_have_value("2")
            customer.reload()
            expect(customer.get_by_role("link", name="התקשרו למספרה")).to_have_count(0)
            expect(cancel).to_have_count(1)
            cancel.click()
            lost = True
            customer.get_by_role("button", name="אישור ביטול תור").click()
            expect(customer.get_by_role("alert").filter(has_text="לא התקבל אישור לביטול")).to_be_visible()
            expect(customer.get_by_role("heading", name="תור: בוטל")).to_have_count(2)
            assert [row[2] for row in writes] == [204, 204, 204, 204]
            owner.get_by_role("button", name="רענון התראות").click()
            expect(notices).to_have_count(2)
            assert customer.evaluate("document.documentElement.scrollWidth === innerWidth")
            assert owner.evaluate("document.documentElement.scrollWidth === innerWidth")
        finally:
            chromium.close()


def test_customer_reschedule_conflict_and_lost_response_refresh_both_views(two_businesses, monkeypatch):
    from contextlib import closing
    from playwright.sync_api import expect, sync_playwright
    from app.db import database, repositories
    from app.services import customer_cancellation

    path, codes = two_businesses
    local_now = datetime(2027, 1, 4, 9)
    utc_now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return utc_now.astimezone(tz) if tz else local_now

    for service in (appointments, availability, owner_appointments):
        monkeypatch.setattr(service, "datetime", SchedulingClock)
    monkeypatch.setattr(customer_cancellation, "cancellation_now", lambda: local_now)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    actual_writes = []

    def seed(start, stop, staff_id=1):
        with closing(database.open_development_database(path)) as db, database.transaction(db):
            return repositories.create_appointment(db, 1, 1, staff_id, start, stop,
                items=[{"service_id": 1, "service_name": "Haircut", "duration_minutes": 45, "price": 80.0}])

    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: utc_now)
        identifier = seed("2027-01-04T13:00:00", "2027-01-04T13:45:00")
        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                headers = request.all_headers()
                target = url.path + (f"?{url.query}" if url.query else "")
                response = client.request(request.method, target, headers=headers, content=request.post_data_buffer,
                                          follow_redirects=False)
                client.cookies.clear()
                if url.path.endswith("/rescheduling") and request.method == "POST":
                    assert headers.get("if-match") and headers.get("x-csrf-token")
                    assert request.post_data_json["confirm"] is True
                    actual_writes.append(response.status_code)
                    if response.status_code == 204:
                        route.abort("failed")
                        return
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def signed_in(role, suffix):
                page = chromium.new_page(viewport={"width": 320, "height": 800})
                page.clock.install(time=utc_now)
                page.route("**/*", relay)
                page.goto(DEVELOPMENT_ORIGIN + "/b/first/" + suffix)
                page.get_by_label("קוד גישה").fill(codes[role])
                page.get_by_role("button", name="כניסה", exact=True).click()
                return page

            owner = signed_in("OWNER", "owner/calendar")
            row = owner.locator(".owner-agenda li").filter(has=owner.locator(
                f'a[href="/b/first/owner/appointments/{identifier}?date=2027-01-04"]'))
            expect(row).to_contain_text("13:00–13:45")
            owner.get_by_label("טווח תצוגה").select_option("7")
            owner.get_by_label("סינון צוות").select_option("1")
            expect(row).to_contain_text("13:00–13:45")

            customer = signed_in("CUSTOMER", "appointments")
            move = customer.get_by_role("button", name="שינוי תור", exact=True)
            move.focus()
            customer.keyboard.press("Enter")
            expect(customer.get_by_role("heading", name="בחירת מועד חדש")).to_be_focused()
            customer.get_by_label("שעה חדשה").select_option("2027-01-04T14:00:00")
            customer.get_by_role("button", name="לבדיקת המועד החדש").click()
            expect(customer.get_by_role("heading", name="לאשר שינוי תור?")).to_be_focused()
            expect(customer.get_by_text("מועד נוכחי:")).to_contain_text("13:00")
            expect(customer.get_by_text("מועד חדש:", exact=False)).to_contain_text("14:00")
            assert not actual_writes

            seed("2027-01-04T14:00:00", "2027-01-04T14:45:00")
            customer.get_by_role("button", name="אישור שינוי תור").click()
            expect(customer.get_by_role("alert")).to_contain_text("לא שינינו את התור המקורי")
            expect(customer.get_by_text("מועד נוכחי:")).to_contain_text("13:00")
            expect(row).to_contain_text("13:00–13:45")

            customer.get_by_label("תאריך חדש").fill("2027-01-05")
            customer.get_by_label("שעה חדשה").select_option("2027-01-05T14:00:00")
            customer.get_by_role("button", name="לבדיקת המועד החדש").click()
            customer.get_by_role("button", name="אישור שינוי תור").click()
            expect(customer.get_by_role("alert")).to_contain_text("לא התקבל אישור לשינוי")
            expect(customer.locator("article").filter(has_text="05/01/2027 · 14:00")).to_have_count(1)
            expect(customer.locator("article").filter(has_text="04/01/2027 · 13:00")).to_have_count(0)
            assert actual_writes == [409, 204]

            row.get_by_role("link").focus()
            owner.clock.run_for(30_010)
            expect(owner.get_by_role("link", name="פרטי התור ששונה")).to_have_count(1)
            notice = owner.get_by_text("לקוח שינה תור:", exact=False)
            expect(notice).to_contain_text("13:00")
            expect(notice).to_contain_text("14:00")
            expect(row).to_contain_text("14:00–14:45")
            expect(row.get_by_role("link")).to_be_focused()
            expect(owner.get_by_label("סינון צוות")).to_have_value("1")
            expect(owner.get_by_label("טווח תצוגה")).to_have_value("7")
            assert customer.evaluate("document.documentElement.scrollWidth === innerWidth")
            assert owner.evaluate("document.documentElement.scrollWidth === innerWidth")
        finally:
            chromium.close()


@pytest.mark.parametrize("burst", [None, "move", "cancel", "paging"],
                         ids=["overnight", "move-overflow", "cancel-overflow", "stale-pagination"])
def test_calendar_refreshes_overnight_rows_with_or_without_notice(two_businesses, monkeypatch, burst):
    from contextlib import closing
    from playwright.sync_api import expect, sync_playwright
    from app.db import database, repositories
    from app.services import customer_cancellation

    path, codes = two_businesses
    local_now = datetime(2027, 1, 4, 9)
    utc_now = datetime(2027, 1, 4, 7, tzinfo=timezone.utc)

    class SchedulingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return utc_now.astimezone(tz) if tz else local_now

    monkeypatch.setattr(appointments, "datetime", SchedulingClock)
    monkeypatch.setattr(customer_cancellation, "cancellation_now", lambda: local_now)
    monkeypatch.setattr(booking_clock, "scheduling_clock_ready", lambda zone: zone == "Asia/Jerusalem")
    fail_first_page = False
    with browser() as client, sync_playwright() as playwright:
        app.state.auth_sessions = InMemorySessionStore(lambda: utc_now)
        with closing(database.open_development_database(path)) as db, database.transaction(db):
            identifier = repositories.create_appointment(
                db, 1, 1, 1, "2027-01-05T23:45:00", "2027-01-06T00:30:00",
                items=[{"service_id": 1, "service_name": "Haircut", "duration_minutes": 45, "price": 80.0}])

            if burst == "paging":
                repositories.create_appointment(
                    db, 1, 1, 1, "2027-01-06T14:00:00", "2027-01-06T14:45:00", status="COMPLETED",
                    items=[{"service_id": 1, "service_name": "Haircut", "duration_minutes": 45, "price": 80.0}])

        chromium = playwright.chromium.launch(executable_path=environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        try:
            def relay(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "127.0.0.1:8000":
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                if burst == "paging" and url.path == "/api/v1/owner/appointments" and request.method == "GET":
                    target = target.replace("limit=50", "limit=1")
                    if fail_first_page and "cursor=" not in url.query:
                        route.abort("failed")
                        return
                response = client.request(request.method, target, headers=request.all_headers(),
                                          content=request.post_data_buffer, follow_redirects=False)
                client.cookies.clear()
                route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

            def signed_in(role, route):
                page = chromium.new_page(viewport={"width": 320, "height": 800})
                page.clock.install(time=utc_now)
                page.route("**/*", relay)
                page.goto(DEVELOPMENT_ORIGIN + "/b/first/" + route)
                page.get_by_label("קוד גישה").fill(codes[role])
                page.get_by_role("button", name="כניסה", exact=True).click()
                return page

            row_link = f'.owner-agenda a[href="/b/first/owner/appointments/{identifier}?date=2027-01-06"]'
            owner = signed_in("OWNER", "owner/calendar")
            other_owner_tab = signed_in("OWNER", "owner/calendar")
            for page in (owner, other_owner_tab):
                page.get_by_label("תאריך ביומן").fill("2027-01-06")
                page.get_by_label("סינון צוות").select_option("1")
                expect(page.locator(row_link)).to_be_visible()
            owner.locator(row_link).focus()
            outside = other_owner_tab.get_by_label("סינון צוות")
            outside.focus()
            expect(outside).to_be_focused()

            if burst in ("move", "cancel"):
                # Simulate a second tab being hidden while the appointment changes.
                other_owner_tab.evaluate("""() => {
                    Object.defineProperty(document, 'visibilityState', {configurable: true, value: 'hidden'});
                    document.dispatchEvent(new Event('visibilitychange'));
                }""")
            customer = signed_in("CUSTOMER", "appointments")
            if burst in ("cancel", "paging"):
                customer.get_by_role("button", name="ביטול תור", exact=True).click()
                customer.get_by_role("button", name="אישור ביטול תור").click()
                expect(customer.get_by_text("התור בוטל.", exact=False)).to_be_visible()
            else:
                customer.get_by_role("button", name="שינוי תור", exact=True).click()
                customer.get_by_label("תאריך חדש").fill("2027-01-07")
                customer.get_by_label("שעה חדשה").select_option("2027-01-07T14:00:00")
                customer.get_by_role("button", name="לבדיקת המועד החדש").click()
                customer.get_by_role("button", name="אישור שינוי תור").click()
                expect(customer.get_by_text("מועד התור שונה.", exact=False)).to_be_visible()

            if burst == "paging":
                fail_first_page = True
                owner.clock.run_for(30_010)
                warning = owner.get_by_role("alert").filter(has_text="מוצגים התורים מהטעינה האחרונה")
                expect(warning).to_be_visible()
                owner.get_by_role("button", name="טעינת תורים נוספים").click()
                expect(owner.locator(".owner-agenda li")).to_have_count(2)
                cancelled_row = owner.locator(row_link).locator("xpath=ancestor::li[1]")
                expect(cancelled_row.locator(".owner-state")).to_have_text("נקבע")
                expect(warning).to_be_visible()
                fail_first_page = False
                owner.get_by_role("button", name="רענון יומן").click()
                expect(cancelled_row.locator(".owner-state")).to_have_text("בוטל")
                expect(warning).to_have_count(0)
                return

            if burst:
                # The only notice relevant to the selected view falls out of
                # the bounded list. The appointments still exist in SQLite.
                with closing(database.open_development_database(path)) as db, database.transaction(db):
                    for day in range(12, 32):
                        when = f"2027-01-{day:02}T14:00:00"
                        end = f"2027-01-{day:02}T14:45:00"
                        other = repositories.create_appointment(db, 1, 1, 1, when, end,
                            status="CANCELLED" if burst == "cancel" else "BOOKED",
                            items=[{"service_id": 1, "service_name": "Haircut", "duration_minutes": 45, "price": 80.0}])
                        if burst == "cancel":
                            repositories.record_customer_cancellation(db, 1, other, f"2099-01-{day:02} 00:00:00")
                        else:
                            repositories.record_customer_reschedule(db, 1, other, 1,
                                previous_start=f"2027-01-{day:02}T11:00:00", previous_end=f"2027-01-{day:02}T11:45:00",
                                new_start=when, new_end=end)
                other_owner_tab.clock.run_for(30_010)
                expect(other_owner_tab.locator(row_link)).to_be_visible()
                expect(other_owner_tab.locator('.owner-agenda .owner-state')).to_have_text("נקבע")
                other_owner_tab.evaluate("""() => {
                    delete document.visibilityState;
                    document.dispatchEvent(new Event('visibilitychange'));
                }""")

            owner.clock.run_for(30_010)
            if not burst:
                other_owner_tab.clock.run_for(30_010)
            for page in (owner, other_owner_tab):
                name = "פרטי התור שבוטל" if burst == "cancel" else "פרטי התור ששונה"
                expect(page.get_by_role("link", name=name)).to_have_count(20 if burst else 1)
                if burst == "cancel":
                    expect(page.locator(".owner-agenda .owner-state")).to_have_text("בוטל")
                else:
                    expect(page.locator(row_link)).to_have_count(0)
                    expect(page.get_by_text("אין תורים בטווח שנבחר.")).to_be_visible()
                expect(page.get_by_label("סינון צוות")).to_have_value("1")
                expect(page.get_by_label("תאריך ביומן")).to_have_value("2027-01-06")
            if burst == "cancel":
                expect(owner.locator(row_link)).to_be_focused()
            else:
                expect(owner.get_by_role("heading", name="יום רביעי, 6 בינואר 2027")).to_be_focused()
            if not burst:
                expect(outside).to_be_focused()
        finally:
            chromium.close()
