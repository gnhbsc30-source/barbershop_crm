"""Owner setup persistence and first booking through the supported local launcher."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import json
import os
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect, sync_playwright

from app.core.local_security import DEVELOPMENT_ORIGIN
from app.db import database, repositories
from test_tenant_context import http_data, two_businesses


def test_setup_draft_and_first_booking_survive_real_restarts(two_businesses):
    with socket.socket() as probe:
        # Match the launcher's address reuse so an earlier browser case's
        # closed connections do not look like a live listener.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", 8000))
        except OSError:
            pytest.skip("Port 8000 is occupied or loopback binding is unavailable")
    path, codes = two_businesses
    # Seed one existing staff-specific price into this test's synthetic fixture
    # (not through owner setup), retaining real startup validation on every run.
    with closing(database.open_development_database(path)) as connection:
        with database.transaction(connection):
            connection.execute("UPDATE staff_services SET price=55.5 WHERE staff_id=1 AND service_id=1")
        manifest_path = path.parent / "fixture-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["fixture"] = repositories.get_development_fixture_snapshot(connection, 1)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    this_day = datetime.now(ZoneInfo("Asia/Jerusalem")).date() + timedelta(days=1)
    while this_day.weekday() in (4, 5):
        this_day += timedelta(days=1)

    @contextmanager
    def launcher(*, fresh):
        env = {**os.environ, "DATABASE_PATH": str(path), "ENVIRONMENT": "development",
               "TZ":"Asia/Jerusalem","WEB_CONCURRENCY":"1","BARBERSHOP_DEV_SLUGS":'{"first":1,"other":2}'}
        if fresh:
            env["BARBERSHOP_DEV_SETUP_SLUG"] = "first"
        else:
            env.pop("BARBERSHOP_DEV_SETUP_SLUG", None)
        with subprocess.Popen([sys.executable, "-m", "app.dev_server"], env=env) as server:
            try:
                deadline = monotonic() + 10
                while monotonic() < deadline and server.poll() is None:
                    try:
                        with urlopen(DEVELOPMENT_ORIGIN + "/health", timeout=.5) as ping:
                            if ping.status == 200:
                                break
                    except URLError:
                        sleep(.1)
                else:
                    pytest.fail(f"Supported launcher did not start after restart, exit={server.poll()}")
                yield
            finally:
                server.terminate()
                server.wait(timeout=5)

    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(executable_path=os.environ.get("BARBERSHOP_CHROMIUM_EXECUTABLE"))
        owner = chromium.new_page(viewport={"width": 320,"height": 760})
        owner.set_default_timeout(7000)
        customer = chromium.new_page(viewport={"width": 320,"height": 760})

        customer.set_default_timeout(7000)

        def sign_in(page, role, screen):
            page.goto(f"{DEVELOPMENT_ORIGIN}/b/first/{screen}")
            page.get_by_label("קוד גישה").fill(codes[role])
            page.get_by_role("button", name="כניסה", exact=True).click()

        try:
            # A legacy draft exists before the operator chooses first opening.
            with launcher(fresh=False):
                sign_in(owner, "OWNER", "owner/setup")
                owner.get_by_label("שם המספרה", exact=True).fill("טיוטת דמו ראשונה")
                owner.get_by_role("button", name="שמירת טיוטה").click()
                expect(owner.get_by_role("status")).to_contain_text("הטיוטה נשמרה")
            with launcher(fresh=True):
                sign_in(customer,"CUSTOMER","book")
                expect(customer.get_by_role("alert")).to_contain_text("עדיין לא פתחה")
                sign_in(owner,"OWNER","owner/setup")
                expect(owner.get_by_label("שם המספרה", exact=True)).to_have_value("טיוטת דמו ראשונה")
                owner.get_by_label("שם המספרה", exact=True).fill("מספרת ההקמה")
                owner.get_by_label("טלפון המספרה", exact=True).fill("050-555-0199")
                first_service = owner.get_by_role("group",name="שירות 1",exact=True)
                first_service.get_by_label("מחיר בשקלים").fill("91.50")
                first_service.get_by_label("משך בדקות").fill("25")
                owner.get_by_role("group",name="שירות 2",exact=True).get_by_label("שירות פעיל").uncheck()
                owner.get_by_role("group",name="ספר 2",exact=True).get_by_label("ספר פעיל להזמנות").uncheck()
                staff = owner.get_by_role("group",name="ספר 1",exact=True)
                staff.get_by_role("button",name="הוספה להפסקות הספר").click()
                pause = staff.get_by_role("group",name="הפסקות הספר 1",exact=True)
                pause.get_by_label("יום",exact=True).select_option(str((this_day.weekday()+1) % 7))
                pause.get_by_label("משעה").fill("09:00")
                pause.get_by_label("עד שעה").fill("10:00")
                assert owner.evaluate("document.documentElement.scrollWidth === innerWidth")
                owner.get_by_role("button",name="שמירת טיוטה").click()
                expect(owner.get_by_role("status")).to_contain_text("הטיוטה נשמרה")
                owner.goto(f"{DEVELOPMENT_ORIGIN}/b/other/owner/setup")
                expect(owner.get_by_role("alert")).to_contain_text("החיבור אינו מתאים")
            with launcher(fresh=False):
                sign_in(customer,"CUSTOMER","book")
                expect(customer.get_by_role("alert")).to_contain_text("עדיין לא פתחה")
                sign_in(owner,"OWNER","owner/setup")
                expect(owner.get_by_label("שם המספרה", exact=True)).to_have_value("מספרת ההקמה")
                expect(first_service.get_by_label("מחיר בשקלים")).to_have_value("91.5")
                effective = first_service.get_by_role("region",name="מחיר ומשך לפי ספר")
                expect(effective).to_contain_text("Synthetic Barber A")
                expect(effective).to_contain_text("55.50 ₪")
                expect(effective).to_contain_text("25 דקות")
                expect(owner.get_by_text("הזזה עצמית של תור קיים", exact=False)).to_contain_text("לפחות 4 שעות")
                assert owner.evaluate("document.documentElement.scrollWidth === innerWidth")
                expect(pause.get_by_label("עד שעה")).to_have_value("10:00")
                owner.get_by_label("אני מאשר להפעיל את ההגדרות להזמנות").check()
                owner.get_by_role('button', name='החלת הגדרות ללא פתיחה', exact=True).click()
                expect(owner.get_by_role('status')).to_contain_text('הקישור נשאר סגור')
                owner.reload()
                owner.get_by_label('בדקתי ידנית', exact=False).check()
                owner.get_by_role("button",name="פתיחת הזמנות",exact=True).click()
                expect(owner.get_by_role("status")).to_contain_text("הזמנת תורים פתוחה")
                customer.reload()
                customer.get_by_role("checkbox",name="Haircut").check()
                expect(customer.get_by_role("checkbox",name="Beard trim")).to_have_count(0)
                customer.get_by_role("button",name="לבחירת צוות ויום").click()
                customer.get_by_label("תאריך").fill(this_day.isoformat())
                customer.get_by_label("איש צוות").select_option("1")
                expect(customer.get_by_role("radio",name="10:00",exact=True)).to_be_visible()
                expect(customer.get_by_role("radio",name="09:00",exact=True)).to_have_count(0)
                customer.get_by_role("radio",name="10:00",exact=True).check()
                customer.get_by_role("button",name="לבדיקת מחיר ופרטי תור").click()
                expect(customer.get_by_text("55.50 ₪",exact=True).last).to_be_visible()
                expect(customer.get_by_role("region",name="בדיקת פרטי התור").get_by_role("listitem")).to_contain_text("25 דקות")
                customer.get_by_role("button",name="אישור וקביעת תור").click()
                expect(customer.get_by_role("heading",name="התור נקבע")).to_be_focused()
            with launcher(fresh=False):
                sign_in(customer,"CUSTOMER","appointments")
                expect(customer.get_by_role("heading",name="תור: נקבע")).to_have_count(1)
                expect(customer.get_by_text("55.50 ₪",exact=True).last).to_be_visible()
                sign_in(owner,"OWNER","owner/calendar?date="+this_day.isoformat())
                expect(owner.get_by_text("Synthetic Customer",exact=True).first).to_be_visible()
                expect(owner.get_by_role("heading",name="מספרת ההקמה",exact=True)).to_be_visible()
        finally:
            chromium.close()


def test_legacy_linked_staff_no_booking_only_affordance(two_businesses):
    """Actual normal-owner screen; do not promise legacy account retention."""
    from urllib.parse import urlsplit
    from test_tenant_context import browser
    from test_staff_calendar_api import provision_staff
    path,codes=two_businesses
    with browser() as client:
        provision_staff(path,account=20,staff=1)
        with sync_playwright() as pw:
            chromium=pw.chromium.launch(executable_path=os.environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
            try:
                page=chromium.new_page(viewport={'width':320,'height':840})
                def relay(route):
                    req=route.request
                    url=urlsplit(req.url)
                    assert url.netloc==urlsplit(DEVELOPMENT_ORIGIN).netloc
                    response=client.request(req.method,url.path+('?' + url.query if url.query else ''),
                                            headers=req.all_headers(),content=req.post_data_buffer)
                    client.cookies.clear()
                    route.fulfill(status=response.status_code,headers=dict(response.headers),body=response.content)
                page.route('**/*',relay)
                page.goto(DEVELOPMENT_ORIGIN+'/b/first/owner/setup')
                page.get_by_label('קוד גישה').fill(codes['OWNER'])
                page.get_by_role('button',name='כניסה',exact=True).click()
                legacy=page.get_by_role('group',name='ספר 1',exact=True)
                unlinked=page.get_by_role('group',name='ספר 2',exact=True)
                expect(legacy.get_by_text('עצירת הזמנות בלבד אינה זמינה',exact=False)).to_be_visible()
                expect(legacy.get_by_role('button',name='הפסקת הזמנות לספר זה')).to_have_count(0)
                expect(legacy.get_by_label('השבתה גם חוסמת',exact=False)).to_be_visible()
                expect(unlinked.get_by_role('button',name='הפסקת הזמנות לספר זה')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth') <= 320
            finally:
                chromium.close()
