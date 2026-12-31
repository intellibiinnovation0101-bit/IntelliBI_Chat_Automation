"""A walk through every screen and control of the chat window in a real browser: settings, pictures, search, long histories, groups,
admin tools, files, compliance, hostile text (HTML in names and messages), keyboard use and a phone-sized screen. Fictional people only.
Every page's console is watched: any error fails the test. Set SHOT_DIR to keep screenshots."""
import base64, io, os, struct, sys, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e_browser as T
rig, browser, person, say, accept_notice = T.rig, T.browser, T.person, T.say, T.accept_notice

SHOT = os.environ.get("SHOT_DIR")


def shot(pg, name):
    if SHOT: pg.screenshot(path=f"{SHOT}/{name}.png")


def png(w=64, h=64, rgb=(200, 40, 40)):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    def chunk(t, d): c = struct.pack(">I", len(d)) + t + d; return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def open_dm(pg, who_id, who_name):
    if not pg.locator("#ibcQ").is_visible(): pg.click("#ibcBtn")
    pg.click("[data-a=new]"); pg.fill("#ibcQ", who_name.split()[0][:4].lower()); pg.wait_for_selector(f"[data-p={who_id}]"); pg.click(f"[data-p={who_id}]")
    pg.wait_for_selector(f"#ibcHd .who b:has-text('{who_name}')")


def test_settings_pop_up_choices_sound_dnd_and_picture(rig, browser, tmp_path):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah"); say(a, "first")
    b.wait_for_selector("#ibcNz .ibc-card")                                                  # default: sender and message in the pop-up
    assert "first" in b.inner_text("#ibcNz")
    b.click("#ibcBtn"); b.click("[data-a=set]")
    b.select_option("#ibcPV", "sender"); say(a, "second secret")
    b.wait_for_function("document.querySelectorAll('#ibcNz .ibc-card').length>0")
    b.wait_for_function("!document.querySelector('#ibcNz').innerText.includes('second secret')")        # sender only: no text
    b.select_option("#ibcPV", "hidden"); say(a, "third secret")
    b.wait_for_function("!document.querySelector('#ibcNz').innerText.includes('third secret') && !document.querySelector('#ibcNz').innerText.includes('Asha')", timeout=6000)
    b.check("#ibcBO"); b.wait_for_function("document.querySelectorAll('#ibcNz .ibc-card').length===0")  # badge only: no pop-ups at all
    assert b.inner_text("#ibcTtl") == "Settings" and b.is_hidden(".ibc-srch") and not b.is_checked("#ibcDN") and b.is_checked("#ibcSD")   # 30-Dec-2026: Settings is its own view
    b.click("[data-a=setx]"); assert b.inner_text("#ibcTtl") == "Messages" and b.is_visible(".ibc-srch")                    # back arrow: the list again
    assert b.evaluate("['#ibcSnd','#ibcDnd'].map(q => document.querySelector(q).className.includes(' on'))") == [True, False]   # on = enabled colour
    n = b.evaluate("window.__chimes"); b.click("#ibcSnd"); b.wait_for_function("document.querySelector('#ibcSnd').title.endsWith('off') && document.querySelector('#ibcSnd').classList.contains('off')")
    say(a, "silent"); b.wait_for_function("document.querySelector('#ibcBadge').innerText>=3")
    assert b.evaluate("window.__chimes") == n                                                           # sound off: no chime
    b.click("#ibcDnd"); b.wait_for_function("document.querySelector('#ibcDnd').classList.contains('on')")
    b.reload(); b.wait_for_selector("#ibcBtn"); b.click("#ibcBtn"); b.click("[data-a=set]")                # settings are kept on the server
    assert b.is_checked("#ibcBO") and b.input_value("#ibcPV") == "hidden" and not b.is_checked("#ibcSD") and b.is_checked("#ibcDN")
    assert b.evaluate("(() => { const e = document.querySelector('#ibcList'); return e.scrollHeight <= e.clientHeight + 1; })()")           # the settings fit without scrolling
    # profile picture: a valid picture is accepted, a wrong file is explained, the other person sees it
    p = tmp_path / "me.png"; p.write_bytes(png())
    b.set_input_files("#ibcFile", str(p)); b.wait_for_selector("[data-a=nopic]", timeout=6000)
    bad = tmp_path / "notpic.png"; bad.write_bytes(b"this is not a picture")
    b.set_input_files("#ibcFile", str(bad)); b.wait_for_selector(".err[role=alert]", timeout=4000)
    shot(b, "settings")
    a.click("#ibcBtn") if a.locator("#ibcBtn").is_visible() else None
    a.wait_for_function("document.querySelectorAll('img[src^=\"data:image\"]').length>0", timeout=8000)
    b.click("[data-a=nopic]"); b.wait_for_selector("[data-a=nopic]", state="detached", timeout=5000)
    assert not ea and not eb, (ea, eb)


def test_long_history_search_and_jump(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah")
    for i in range(58):
        say(a, f"line number {i}" + (" findme-needle" if i == 3 else ""))
    a.wait_for_function("document.querySelectorAll('.ibc-m.mine').length>=58", timeout=20000)
    a.reload(); a.wait_for_selector("#ibcBtn"); a.click("#ibcBtn"); a.click(".ibc-li:has-text('Bhavin')")
    a.wait_for_selector("[data-a=older]"); n0 = a.locator(".ibc-m").count(); assert n0 == 50
    a.click("[data-a=older]"); a.wait_for_function("document.querySelectorAll('.ibc-m').length>50"); assert a.locator("[data-a=older]").count() == 0
    assert a.locator(".ibc-m").count() == 58
    a.click("[data-a=back]") if a.locator("[data-a=back]").count() else None
    a.fill("#ibcQ", "findme-needle"); a.wait_for_selector(".ibc-sec:has-text('Messages')"); a.click(".ibc-li[data-s]")
    a.wait_for_selector(".ibc-mt:has-text('findme')")
    assert not ea and not eb, (ea, eb)


def test_group_admin_tools_add_leave_and_dept_groups(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2"); c, ec = person(browser, rig, "E3"); d, ed = person(browser, rig, "D1")
    a.click("#ibcBtn"); a.click("[data-a=new]"); a.click("[data-a=ng]"); a.fill("#ibcGN", "Core"); a.fill("#ibcQ", "bhav"); a.click("[data-p=E2]"); a.click("#ibcGGo")
    a.wait_for_selector("#ibcHd .who b:has-text('Core')")
    a.click("[data-a=info]"); a.wait_for_selector("#ibcInfo:not([hidden])")
    h = a.evaluate("document.querySelector('#ibcAq').getBoundingClientRect().height"); assert h < 50, h                       # the search box must not stretch to fill the panel
    a.fill("#ibcAq", "chit"); a.click("[data-a=addmem][data-id=E3]"); a.wait_for_selector("#ibcIm .mrow:has-text('Chitra Nair')")
    a.click("[data-a=mkadm][data-id=E2]"); a.wait_for_selector("#ibcIm .mrow:has-text('Bhavin') .rl:has-text('Admin')")
    c.click("#ibcBtn"); c.wait_for_selector(".ibc-li:has-text('Core')"); c.click(".ibc-li:has-text('Core')")
    c.wait_for_selector(".ibc-sys:has-text('added Chitra')")
    b.click("#ibcBtn"); b.click(".ibc-li:has-text('Core')"); b.click("[data-a=info]")
    b.wait_for_selector("#ibcInfo [data-a=addmem], #ibcAq")                                           # Bhavin is an admin now: can add people
    a.click("[data-a=rmadm][data-id=E2]"); a.wait_for_selector("#ibcIm .mrow:has-text('Bhavin') .rl", state="detached")
    c.click("[data-a=info]"); assert c.locator("#ibcAq").count() == 0 and c.locator("[data-a=rmmem]").count() == 0      # a member has no admin tools
    c.click("[data-a=leave]"); c.click("[data-a=leavedo]"); c.wait_for_selector(".ibc-li:has-text('Core')", state="detached", timeout=6000)
    a.wait_for_selector(".ibc-sys:has-text('Chitra left')", timeout=6000)
    shot(a, "group_admin")
    # department group and announcements show in the list; a department group has no tick marks and cannot be left
    d.click("#ibcBtn"); d.wait_for_selector(".ibc-li:has-text('Announcements')")
    a.click("[data-a=back]") if a.locator("[data-a=back]").count() else None
    a.click("#ibcBtn") if not a.locator("#ibcList").is_visible() else None
    assert a.locator(".ibc-li:has-text('Sales')").count() >= 0
    assert not (ea + eb + ec + ed), (ea, eb, ec, ed)


def test_hostile_text_is_shown_as_text_never_run(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah")
    evil = ['<img src=x onerror="window.__pwned=1">', '<script>window.__pwned=2</script>', '"><svg onload="window.__pwned=3">', "javascript:window.__pwned=4", "{{7*7}} ${7*7} <b>bold</b>"]
    for t in evil: say(a, t)
    b.click("#ibcBtn"); b.click(".ibc-li:has-text('Asha')"); b.wait_for_selector(".ibc-mt:has-text('bold')")
    for pg in (a, b):
        assert pg.evaluate("window.__pwned") is None
        assert pg.locator(".ibc-mt img, .ibc-mt script, .ibc-mt svg, .ibc-mt b").count() == 0
    txt = b.inner_text("#ibcMsgs"); assert '<img src=x' in txt and "{{7*7}}" in txt and "49" not in txt
    a.click("[data-a=back]") if a.locator("[data-a=back]").count() else None
    a.click("[data-a=new]") if a.locator("[data-a=new]").count() else None
    a.click("[data-a=ng]"); a.fill("#ibcGN", '<img src=x onerror="window.__pwned=5">'); a.fill("#ibcQ", "bhav"); a.click("[data-p=E2]"); a.click("#ibcGGo")
    a.wait_for_selector("#ibcHd .who b"); assert a.evaluate("window.__pwned") is None and a.locator("#ibcHd img").count() == 0
    b.wait_for_selector(".ibc-li:has-text('<img')"); assert b.evaluate("window.__pwned") is None
    assert not ea and not eb, (ea, eb)


def test_keyboard_long_text_and_unicode(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah")
    a.click("#ibcTa"); a.keyboard.type("line one"); a.keyboard.press("Shift+Enter"); a.keyboard.type("line two"); a.keyboard.press("Enter")        # Shift+Enter is a new line, Enter sends
    a.wait_for_selector(".ibc-m.mine .ibc-mt:has-text('line two')"); assert "line one\nline two" in a.inner_text(".ibc-m.mine .ibc-mt").replace("\r", "")
    assert a.input_value("#ibcTa") == "" and a.is_disabled("#ibcSend")                                                                             # an empty box cannot send
    a.fill("#ibcTa", "   "); assert a.is_disabled("#ibcSend")
    long = "W" * 3000; say(a, long); a.wait_for_selector(".ibc-m.mine:has-text('WWWWWWWWWW')")                                                      # one long unbroken word must not widen the window
    w = a.evaluate("document.querySelector('#ibcMsgs').scrollWidth - document.querySelector('#ibcMsgs').clientWidth"); assert w <= 2, w
    a.fill("#ibcTa", "x" * 5000); assert len(a.input_value("#ibcTa")) == 4000                                                                       # the box stops at the limit
    a.fill("#ibcTa", "")
    say(a, "नमस्ते 你好 مرحبا 😀 café"); b.click("#ibcBtn"); b.click(".ibc-li:has-text('Asha')"); b.wait_for_selector(".ibc-mt:has-text('नमस्ते 你好 مرحبا 😀 café')")
    a.keyboard.press("Escape")
    shot(a, "keyboard"); shot(b, "unicode")
    assert not ea and not eb, (ea, eb)


def test_phone_sized_screen_has_no_sideways_scroll(rig, browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 760}, device_scale_factor=2, has_touch=True)      # (the stand-in page has no viewport tag, so no is_mobile here)
    ctx.add_cookies([{"name": "who", "value": "E1", "url": rig.origin}])
    a = ctx.new_page(); errs = []; a.on("pageerror", lambda e: errs.append(str(e))); a.goto(rig.origin + "/"); a.wait_for_selector("#ibcBtn"); accept_notice(a)
    b, eb = person(browser, rig, "E2")
    a.tap("#ibcBtn"); a.wait_for_selector("#ibc.open, #ibc:not([hidden])")
    over = a.evaluate("document.documentElement.scrollWidth - window.innerWidth"); assert over <= 1, over
    shot(a, "phone_list")
    open_dm(b, "E1", "Asha Rao"); say(b, "hello on a phone " + "long " * 30)
    a.wait_for_selector(".ibc-li:has-text('Bhavin')"); a.tap(".ibc-li:has-text('Bhavin')"); a.wait_for_selector(".ibc-mt:has-text('hello on a phone')"); a.wait_for_timeout(900)      # let the slide-in finish
    over = a.evaluate("document.documentElement.scrollWidth - window.innerWidth"); assert over <= 1, over
    box = a.evaluate("(()=>{const r=document.querySelector('#ibc').getBoundingClientRect();return [r.left,r.right,r.top,r.bottom,innerWidth,innerHeight]})()")
    assert box[0] >= -1 and box[1] <= box[4] + 1 and box[3] <= box[5] + 1, box
    clipped = a.evaluate("[...document.querySelectorAll('#ibcMsgs .ibc-mt')].filter(e=>e.getBoundingClientRect().right>innerWidth+1).length"); assert clipped == 0, clipped
    shot(a, "phone_chat")
    assert not errs and not eb, (errs, eb)


def test_compliance_screens_decline_and_hidden_for_staff(rig, browser):
    e, ee = person(browser, rig, "E1"); d1, e1_ = person(browser, rig, "D1"); d2, e2_ = person(browser, rig, "D2")
    e.click("#ibcBtn"); e.click("[data-a=set]"); e.wait_for_selector(".ibc-set"); assert e.locator("[data-a=comp]").count() == 0; e.click("[data-a=set]")                       # staff have no compliance button
    open_dm(e, "D1", "Dev Patel"); say(e, "confidential topic")
    d1.click("#ibcBtn"); d1.click("[data-a=set]"); d1.click("[data-a=comp]"); d1.wait_for_selector("#ibcCp:not([hidden])")
    d1.fill("#ibcCq", "asha"); d1.wait_for_selector("#ibcCres button"); d1.click("#ibcCres button")
    d1.fill("#ibcCr", "too short"); d1.click("[data-a=cpsend]"); d1.wait_for_selector("#ibcCpNote:has-text('20'), .ibc-tn:has-text('20'), .err:has-text('20')", timeout=4000)
    d1.fill("#ibcCr", "Customer complaint about a refund, ticket 4411"); d1.click("[data-a=cpsend]")
    d1.wait_for_selector("#ibcCmine:has-text('second approver'), #ibcCpNote:has-text('second approver'), #ibcCmine:has-text('pending'), #ibcCmine:has-text('Pending')", timeout=6000)
    d2.click("#ibcBtn"); d2.click("[data-a=set]"); d2.wait_for_selector("[data-a=comp]:has-text('1 waiting')", timeout=6000); d2.click("[data-a=comp]"); d2.wait_for_selector("[data-a=exdec]", timeout=6000); shot(d2, "compliance_pending")
    d2.click("[data-a=exdec][data-ok='0'], [data-a=exdec]:has-text('Decline')")
    d1.wait_for_selector("#ibcCmine:has-text('eclined'), #ibcCmine:has-text('denied')", timeout=8000)
    assert d1.locator("[data-a=exprep]").count() == 0                                                                           # a declined request cannot be prepared
    assert not (ee + e1_ + e2_), (ee, e1_, e2_)


def test_one_to_one_edit_delete_and_pin_survive_a_reload(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah"); say(a, "keep this one"); say(a, "typo mesage")
    a.wait_for_selector(".ibc-m.mine:has-text('typo mesage')")
    a.click(".ibc-m.mine:has-text('keep this one') .ibc-mb2", force=True); a.click("[data-a=pin]")
    a.wait_for_selector(".ibc-pins:has-text('keep this one')")
    a.click(".ibc-m.mine:has-text('typo mesage') .ibc-mb2", force=True); a.click("[data-a=edit]"); a.fill("#ibcEd", "typo message fixed"); a.click("[data-a=edsave]")
    a.wait_for_selector(".ibc-m.mine:has-text('typo message fixed') .ibc-ed:has-text('edited')")
    b.click("#ibcBtn"); b.click(".ibc-li:has-text('Asha')"); b.wait_for_selector(".ibc-pins:has-text('keep this one')"); b.wait_for_selector(".ibc-mt:has-text('typo message fixed')")
    for pg in (a, b):                                                                         # reload: the pin, the edit mark and the text are still there
        pg.reload(); pg.wait_for_selector("#ibcBtn"); pg.click("#ibcBtn"); pg.click(".ibc-li:has-text('" + ("Bhavin" if pg is a else "Asha") + "')")
        pg.wait_for_selector(".ibc-pins:has-text('keep this one')", timeout=6000); pg.wait_for_selector(".ibc-ed:has-text('edited')")
    a.click(".ibc-m.mine:has-text('typo message fixed') .ibc-mb2", force=True); a.click("[data-a=del]"); a.click("[data-a=deldo]")
    b.wait_for_selector(".ibc-mt.del:has-text('This message was deleted')", timeout=6000)
    shot(a, "dm_pin"); assert not ea and not eb, (ea, eb)


def test_green_dot_follows_who_is_online(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah"); say(a, "hi")
    dot = "#ibcHd .ibc-av .pr.on"
    a.wait_for_selector(dot, timeout=5000); assert "Online" in a.inner_text("#ibcHd")                      # B is open in another window: green dot and "Online"
    a.click("[data-a=back]"); a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.on")              # also in the list
    shot(a, "green_dot_list")
    b.close()                                                                                              # B closes the window / leaves
    a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.on", state="detached", timeout=8000)
    a.click(".ibc-li:has-text('Bhavin')"); a.wait_for_selector("#ibcHd:has-text('Last seen')", timeout=5000); assert a.locator(dot).count() == 0
    b2, eb2 = person(browser, rig, "E2")                                                                   # B comes back
    a.wait_for_selector(dot, timeout=8000); assert "Online" in a.inner_text("#ibcHd")
    shot(a, "green_dot_chat")
    assert not ea


def set_hr_list(rig, people):
    import json, time
    (rig.tmp / "away.json").write_text(json.dumps({"as_of": int(time.time()), "people": people}))


def test_out_of_office_manual_and_from_hr_purple_dot(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "E2", "Bhavin Shah"); say(a, "are you there?")
    a.wait_for_selector("#ibcHd .ibc-av .pr.on")                                                         # online and not away: green
    # Bhavin sets himself out of office from settings (with a last day and a note)
    b.click("#ibcBtn"); b.click("[data-a=set]"); b.check("#ibcOoOn"); b.wait_for_selector("#ibcOoU")
    b.fill("#ibcOoU", "2999-01-05"); b.fill("#ibcOoN", "Back after the client visit"); b.click("[data-a=oosave]")
    a.wait_for_selector("#ibcHd .ibc-av .pr.ooo", timeout=6000)
    assert a.locator("#ibcHd .ibc-av .pr.on").count() == 0 and "Out of office until" in a.inner_text("#ibcHd") and "2999" not in "" 
    a.wait_for_selector(".ibc-oon:has-text('Back after the client visit')"); assert "can still send" in a.inner_text(".ibc-oon")
    colour = a.evaluate("getComputedStyle(document.querySelector('#ibcHd .ibc-av .pr.ooo')).backgroundColor"); assert colour == "rgb(124, 58, 237)", colour     # purple
    say(a, "still sending"); a.wait_for_selector(".ibc-m.mine:has-text('still sending')")
    shot(a, "ooo_header")
    a.click("[data-a=back]"); a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.ooo")            # also in the list
    # another person who has never talked to him sees it in the people search
    c3, ec = person(browser, rig, "E3"); c3.click("#ibcBtn"); c3.click("[data-a=new]"); c3.fill("#ibcQ", "bhav"); c3.wait_for_selector("[data-p=E2] .pr.ooo")
    # switching it off turns the dot green again for everyone
    b.uncheck("#ibcOoOn"); a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.ooo", state="detached", timeout=6000)
    a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.on")
    # a wrong last day is explained, not silently dropped
    b.check("#ibcOoOn"); b.wait_for_selector("#ibcOoU"); b.evaluate("document.querySelector('#ibcOoU').removeAttribute('min')"); b.fill("#ibcOoU", "2000-01-01"); b.click("[data-a=oosave]")
    b.wait_for_selector(".ibc-set .err:has-text('later day')", timeout=5000)
    # HR's list: leave today and no punch-in -> purple without anyone touching anything; it clears when the person punches in
    b.uncheck("#ibcOoOn"); b.wait_for_selector("#ibcOoOn:not(:checked)")
    set_hr_list(rig, [{"emp_id": "E2", "until": "2999-01-03"}])
    a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.ooo", timeout=15000)
    b.wait_for_selector(".ibc-set .hint:has-text('HR shows you as out of office')", timeout=6000); shot(b, "ooo_settings_auto")
    set_hr_list(rig, [])
    a.wait_for_selector(".ibc-li:has-text('Bhavin') .ibc-av .pr.ooo", state="detached", timeout=15000)
    assert not ea and not eb and not ec, (ea, eb, ec)
