"""D2 normal browser interaction, including ambiguous mutation replies."""
from datetime import datetime, timedelta, timezone
from os import environ
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from test_guest_booking import guest_clock
from test_guest_view import pilot, salon, book
from test_guest_view_d1 import clocks
from test_guest_management import snapshot


@pytest.mark.parametrize('width,scenario', [
    (320,'move'), (1280,'cancel'), (320,'lost-move'), (320,'lost-cancel'), (320,'hide'),
    (320,'delayed-cancel'), (320,'before-move'),
])
def test_guest_management_browser(pilot,clocks,width,scenario):
    client,path,inbox=pilot
    civil,tick=clocks
    origin=client.headers['Origin']
    payload,link=book(client,salon(client),slot_index=12)
    civil[0]=datetime.fromisoformat(payload['start_datetime'])-timedelta(hours=4)
    original=origin+'/guest-view#'+link
    before,items,_=snapshot(path)
    calls={}
    held=[]
    client.cookies.clear()
    client.headers.clear()

    def relay(route):
        req=route.request
        url=urlsplit(req.url)
        assert url.netloc==urlsplit(origin).netloc
        name=url.path.split('/')[-1]
        calls[name]=calls.get(name,0)+1
        if scenario=='before-move' and name=='move':
            route.abort()
            return
        result=client.request(req.method,url.path+('?' + url.query if url.query else ''),
                              headers=req.all_headers(),content=req.post_data_buffer)
        client.cookies.clear()
        if scenario=='delayed-cancel' and name=='cancel':
            assert result.status_code==200
            held.append((route,result))
            page.evaluate('window.__heldD2Cancel=true')
            return
        if scenario=='hide' and name=='preview':
            assert result.status_code==200
            held.append((route,result))
            page.evaluate('window.__heldD2Preview=true')
            return
        if scenario=='lost-'+name and result.status_code==200:
            route.abort()
            return
        route.fulfill(status=result.status_code,headers=dict(result.headers),body=result.content)

    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=environ.get('BARBERSHOP_CHROMIUM_EXECUTABLE'))
        try:
            page=browser.new_page(viewport={'width':width,'height':840},timezone_id='Asia/Jerusalem')
            page.set_default_timeout(6000)
            page.route('**/*',relay)
            page.clock.install(time=datetime(2027,1,4,7,tzinfo=timezone.utc))
            page.goto(original)
            def verify():
                page.get_by_role('button',name='בקשת קוד לנייד המדומה').click()
                field=page.get_by_label('קוד חד־פעמי')
                expect(field).to_be_visible()
                field.fill(inbox[-1][1])
                field.press('Enter')
            verify()
            expect(page.get_by_text('Demo cut')).to_be_visible()
            page.get_by_role('button',name='ניהול התור').click()
            if scenario=='hide':
                page.wait_for_function('window.__heldD2Preview === true')
                page.evaluate("""() => {
                  Object.defineProperty(document,'hidden',{value:true,configurable:true});
                  document.dispatchEvent(new Event('visibilitychange'));
                }""")
                assert not page.get_by_text('Demo cut').count()
                assert not page.get_by_role('button',name='ביטול תור',exact=True).count()
                route,result=held.pop()
                route.fulfill(status=200,headers=dict(result.headers),body=result.content)
                page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
                expect(page.get_by_text('Demo cut')).to_be_visible()
                assert not page.get_by_role('button',name='ביטול תור',exact=True).count()
                assert calls.get('cancel',0)==calls.get('move',0)==0
                return
            expect(page.get_by_role('button',name='ביטול תור',exact=True)).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth') <= width
            if scenario.endswith('move'):
                page.get_by_role('button',name='שינוי מועד התור').click()
                expect(page.get_by_label('תאריך חדש')).to_have_value('2027-01-04')
                page.get_by_label('תאריך חדש').fill('2027-01-05')
                page.get_by_label('שעה חדשה').select_option('2027-01-05T12:00:00')
                page.get_by_role('button',name='לבדיקת המועד החדש').click()
                expect(page.get_by_role('heading',name='לאשר שינוי תור?')).to_be_visible()
                expect(page.get_by_text('2027-01-05 · 12:00',exact=False)).to_be_visible()
                assert snapshot(path)[0]==before
                page.get_by_role('button',name='אישור שינוי תור').click()
                if scenario=='before-move':
                    expect(page.get_by_text('לא התקבל אישור לפעולה.',exact=False)).to_be_visible()
                    expect(page.get_by_text(payload['start_datetime'][:10]+' · '+payload['start_datetime'][11:16],exact=False)).to_be_visible()
                    assert snapshot(path)==(before,items,[0,0])
                    assert calls['move']==1
                    return
                expect(page.get_by_text('2027-01-05 · 12:00',exact=False)).to_be_visible()
                # Confirmation view must close; only the refreshed receipt is authoritative.
                expect(page.get_by_role('heading',name='לאשר שינוי תור?')).to_have_count(0)
                expect(page.get_by_text('2027-01-05 · 12:00',exact=False)).to_be_visible()
                assert calls['move']==1 and snapshot(path)[2]==[0,1]
                assert snapshot(path)[0][:4]==before[:4] and snapshot(path)[1]==items
                if scenario=='lost-move':
                    expect(page.get_by_text('לא התקבל אישור לפעולה.',exact=False)).to_be_visible()
            else:
                page.get_by_role('button',name='ביטול תור',exact=True).click()
                expect(page.get_by_role('heading',name='לבטל את התור?')).to_be_visible()
                assert snapshot(path)[0]==before
                page.get_by_role('button',name='אישור ביטול תור').click()
                if scenario=='delayed-cancel':
                    page.wait_for_function('window.__heldD2Cancel === true')
                    reads=calls.get('read',0)
                    assert snapshot(path)[0][6]=='CANCELLED'
                    # A formerly scheduled poll would see revoked rights and
                    # swallow the success response. Mutations now own their
                    # independent parent lifetime with the receipt hidden.
                    page.clock.fast_forward(3000)
                    assert calls.get('read',0)==reads
                    assert not page.get_by_text('Demo cut').count()
                    route,result=held.pop()
                    route.fulfill(status=200,headers=dict(result.headers),body=result.content)
                if scenario=='lost-cancel':
                    expect(page.get_by_text('לא התקבל אישור לפעולה.',exact=False)).to_be_visible()
                    expect(page.get_by_role('alert')).to_contain_text('אין גישה')
                    page.goto(original)
                else:
                    expect(page.get_by_role('alert')).to_contain_text('הביטול נשמר')
                assert not page.get_by_text('Demo cut').count()
                verify()
                expect(page.get_by_role('heading',name='התור בוטל')).to_be_visible()
                assert not page.get_by_role('button',name='ניהול התור').count()
                assert not page.get_by_text('Demo cut').count()
                assert calls['cancel']==1 and snapshot(path)[2]==[1,0]
            assert page.evaluate('sessionStorage.length + localStorage.length') == 0
        finally:
            browser.close()
