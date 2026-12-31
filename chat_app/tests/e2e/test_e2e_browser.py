"""Two fake people chat through the REAL chat service and the REAL window script in a browser (Chromium). No real accounts, mail or WhatsApp."""
import json, os, socket, subprocess, sys, time
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

pw = pytest.importorskip("playwright.sync_api")
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(os.path.dirname(HERE))
WIDGET = os.path.join(APP, "widget", "ibi_chat.js")
PEOPLE = [
    {"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor", "branch": "Pune", "status": "Active"},
    {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive", "branch": "Pune", "status": "Active"},
    {"emp_id": "E3", "name": "Chitra Nair", "dept": "Ops", "desig": "Lead", "branch": "Mumbai", "status": "Probation"},
    {"emp_id": "D1", "name": "Dev Patel", "dept": "Management", "desig": "Director", "branch": "Pune", "status": "Active"},
    {"emp_id": "D2", "name": "Esha Kulkarni", "dept": "Management", "desig": "Director", "branch": "Pune", "status": "Active"},
]
FAKE_SCAN = [sys.executable, "-c", "import sys;sys.exit(2 if b'FAKE-VIRUS' in open(sys.argv[1],'rb').read() else 0)", "{file}"]
NAMES = {p["emp_id"]: p["name"] for p in PEOPLE}


def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_port(p, t=15):
    end = time.time() + t
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", p), 0.3).close(); return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


class Rig:
    def __init__(self, tmp):
        self.tmp = tmp
        self.cport, self.hport = free(), free()
        key = Ed25519PrivateKey.generate()
        self.keyfile = tmp / "k.pem"
        self.keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        (tmp / "credentials").mkdir()
        (tmp / "credentials" / "identity_public.pem").write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        (tmp / "people.json").write_text(json.dumps({"people": PEOPLE}))
        self.origin = f"http://127.0.0.1:{self.hport}"
        (tmp / "config.yaml").write_text(json.dumps({"host": "127.0.0.1", "port": self.cport, "tls_cert": "", "tls_key": "", "db_path": str(tmp / "chat.db"),
                                                     "directory_file": str(tmp / "people.json"), "allowed_origins": [self.origin], "revocation_poll_seconds": 3600, "popup_settle_seconds": 2,
                                                     "files_dir": str(tmp / "files"), "away_file": str(tmp / "away.json"), "away_poll_seconds": 2, "scan_command": FAKE_SCAN, "scan_ok_codes": [0], "scan_threat_codes": [2]}))
        self.chat = self.host = None

    def start_chat(self):
        env = dict(os.environ, CHAT_HOME=str(self.tmp))
        self.chat = subprocess.Popen([sys.executable, os.path.join(HERE, "run_chat.py")], env=env)
        wait_port(self.cport)

    def stop_chat(self):
        if self.chat: self.chat.terminate(); self.chat.wait(10); self.chat = None

    def start(self):
        self.start_chat()
        self.host = subprocess.Popen([sys.executable, os.path.join(HERE, "stub_host.py"), str(self.hport), f"ws://127.0.0.1:{self.cport}/ws", str(self.keyfile), WIDGET,
                                      os.path.join(HERE, "host.html"), json.dumps(NAMES)])
        wait_port(self.hport)

    def stop(self):
        self.stop_chat()
        if self.host: self.host.terminate(); self.host.wait(10)


@pytest.fixture()
def rig(tmp_path):
    r = Rig(tmp_path); r.start()
    yield r
    r.stop()


@pytest.fixture()
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def accept_notice(pg):
    """The first-use notice must be accepted once per person (the answer is kept on the server, so a second window of the same person does not see it)."""
    try:
        pg.wait_for_selector("#ibcNotice [data-a=notice]", state="attached", timeout=6000)
        pg.evaluate("document.querySelector('#ibcNotice [data-a=notice]').click()")
        pg.wait_for_function("document.querySelector('#ibcNotice').hidden", timeout=4000)
    except Exception:
        pass


def person(browser, rig, emp, accept=True):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.add_cookies([{"name": "who", "value": emp, "url": rig.origin}])
    ctx.add_init_script("window.__chimes=0;(function(){var A=window.AudioContext;window.AudioContext=function(){window.__chimes++;return {currentTime:0,destination:{},createOscillator:function(){return {frequency:{},connect(){},start(){},stop(){}}},createGain:function(){return {gain:{setValueAtTime(){},linearRampToValueAtTime(){},exponentialRampToValueAtTime(){}},connect(){}}}}}})();")
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and "WebSocket connection" not in m.text and errs.append(m.text))
    pg.goto(rig.origin + "/")
    pg.wait_for_selector("#ibcBtn", timeout=8000)
    if accept:
        accept_notice(pg)
    return pg, errs


def say(pg, text):
    pg.fill("#ibcTa", text); pg.keyboard.press("Enter")


def test_two_people_talk(rig, browser):
    a, ea = person(browser, rig, "E1")
    b, eb = person(browser, rig, "E2")
    # A starts a chat through search
    a.click("#ibcBtn"); a.click("[data-a=new]")
    a.fill("#ibcQ", "bhav"); a.wait_for_selector("[data-p=E2]"); a.click("[data-p=E2]")
    a.wait_for_selector("#ibcHd .who b:has-text('Bhavin Shah')")
    say(a, "Hello Bhavin")
    a.wait_for_selector(".ibc-m.mine .ibc-mt:has-text('Hello Bhavin')")
    # B has not opened the window: badge, toast, tab title, sound
    b.wait_for_selector("#ibcBadge:not([hidden])", timeout=5000)
    assert b.inner_text("#ibcBadge") == "1"
    b.wait_for_selector("#ibcNz .ibc-card")
    assert "Asha Rao" in b.inner_text("#ibcNz") and "Hello Bhavin" in b.inner_text("#ibcNz")
    assert b.title().startswith("(1) ")
    assert b.evaluate("window.__chimes") >= 1
    # A sees "delivered" (double tick, not blue)
    a.wait_for_function("document.querySelectorAll('.ibc-m.mine .ibc-tk').length>0 && !document.querySelector('.ibc-m.mine .ibc-tk.rd') && document.querySelector('.ibc-m.mine .ibc-tk').title==='Delivered'", timeout=5000)
    # B opens it from the pop-up: unread clears, A sees read
    b.click("#ibcNz .ibc-card [data-z^=open]")
    b.wait_for_selector(".ibc-m:not(.mine) .ibc-mt:has-text('Hello Bhavin')")
    b.wait_for_selector("#ibcBadge", state="hidden")
    a.wait_for_selector(".ibc-m.mine .ibc-tk.rd", timeout=5000)
    # typing and reply
    b.type("#ibcTa", "Hi Asha, got it", delay=15)
    a.wait_for_selector("#ibcTy:has-text('is typing')", timeout=5000)
    b.keyboard.press("Enter")
    a.wait_for_selector(".ibc-m:not(.mine) .ibc-mt:has-text('got it')")
    a.screenshot(path=str(rig.tmp / "a.png")); b.screenshot(path=str(rig.tmp / "b.png"))
    # history and message search survive a reload
    a.reload(); a.wait_for_selector("#ibcBtn"); a.click("#ibcBtn")
    a.wait_for_selector(".ibc-li:has-text('Bhavin Shah')")
    a.fill("#ibcQ", "got it"); a.wait_for_selector(".ibc-sec:has-text('Messages')")
    a.click(".ibc-li[data-s]"); a.wait_for_selector(".ibc-m .ibc-mt:has-text('Hello Bhavin')")
    assert not ea and not eb, (ea, eb)


def test_messages_wait_while_the_service_is_down_and_arrive_after(rig, browser):
    a, _ = person(browser, rig, "E1")
    b, _ = person(browser, rig, "E2")
    a.click("#ibcBtn"); a.click("[data-a=new]"); a.fill("#ibcQ", "bhav"); a.click("[data-p=E2]")
    say(a, "first"); a.wait_for_selector(".ibc-m.mine .ibc-tk[title=Delivered]", timeout=5000)
    rig.stop_chat()
    a.wait_for_selector("#ibcConn.on", timeout=8000)
    say(a, "sent while down")
    a.wait_for_selector(".ibc-m.mine .ibc-tk[title=Sending]")
    rig.start_chat()
    a.wait_for_selector(".ibc-m.mine:has-text('sent while down') .ibc-tk[title=Delivered]", timeout=45000)
    b.click("#ibcBtn")
    b.wait_for_selector(".ibc-li:has-text('Asha Rao')"); b.click(".ibc-li:has-text('Asha Rao')")
    b.wait_for_selector(".ibc-mt:has-text('sent while down')")
    assert b.locator(".ibc-mt:has-text('sent while down')").count() == 1        # never duplicated


def test_read_in_one_tab_clears_the_other_and_mute_is_quiet(rig, browser):
    a, _ = person(browser, rig, "E1")
    ctx = browser.new_context(); ctx.add_cookies([{"name": "who", "value": "E2", "url": rig.origin}])
    b1 = ctx.new_page(); b2 = ctx.new_page()
    for p in (b1, b2): p.goto(rig.origin + "/"); p.wait_for_selector("#ibcBtn")
    accept_notice(b1)
    a.click("#ibcBtn"); a.click("[data-a=new]"); a.fill("#ibcQ", "bhav"); a.click("[data-p=E2]")
    say(a, "ping one")
    b1.wait_for_selector("#ibcBadge:not([hidden])"); b2.wait_for_selector("#ibcBadge:not([hidden])")
    b1.bring_to_front(); b1.click("#ibcBtn"); b1.click(".ibc-li:has-text('Asha')")
    b2.wait_for_selector("#ibcBadge", state="hidden", timeout=5000)
    # mute: a message still counts but makes no toast
    b1.click("[data-a=mute]")
    b1.keyboard.press("Escape")
    say(a, "quiet one")
    b2.wait_for_selector("#ibcBadge:not([hidden])", timeout=5000)
    assert b2.locator("#ibcNz .ibc-card").count() == 0


def test_window_follows_sign_in_and_sign_out_without_a_reload(rig, browser):
    """SalesIntel / OperationsIntel switch screens without reloading: chat starts at sign-in, is gone at sign-out, and starts again at the next sign-in."""
    a, ea = person(browser, rig, "E1")
    b, eb = person(browser, rig, "E2")
    a.click("#ibcBtn"); a.click("[data-a=new]"); a.fill("#ibcQ", "bhav"); a.wait_for_selector("[data-p=E2]"); a.click("[data-p=E2]")
    say(a, "before sign-out")
    b.wait_for_selector("#ibcBadge:not([hidden])", timeout=5000)
    b.evaluate("document.getElementById('who').hidden = true")                       # the person signs out in the page
    b.wait_for_selector("#ibcBtn", state="detached", timeout=5000)
    assert b.evaluate("!document.getElementById('ibc') && !document.getElementById('ibcCss')")
    assert not b.title().startswith("(")                                              # the unread count is gone from the tab title
    say(a, "while B is signed out")                                                    # B is offline now: nothing is shown to B
    b.wait_for_timeout(600)
    assert b.locator("#ibcNz").count() == 0
    b.evaluate("document.getElementById('who').hidden = false")                       # signs in again
    b.wait_for_selector("#ibcBtn", timeout=8000)
    b.wait_for_selector("#ibcBadge:not([hidden])", timeout=8000)
    assert b.inner_text("#ibcBadge") == "2"                                            # both messages are waiting
    assert not ea and not eb


def start_chat_between(a, text="Hello Bhavin"):
    a.click("#ibcBtn"); a.click("[data-a=new]"); a.fill("#ibcQ", "bhav"); a.wait_for_selector("[data-p=E2]"); a.click("[data-p=E2]")
    a.wait_for_selector("#ibcHd .who b:has-text('Bhavin Shah')"); say(a, text)
    a.wait_for_selector(".ibc-m.mine .ibc-mt:has-text('%s')" % text)


def test_popup_card_shrinks_to_bubble_stays_until_read_and_comes_back_on_next_message(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    start_chat_between(a)
    b.wait_for_selector("#ibcNz .ibc-card")
    b.wait_for_selector("#ibcNz .ibc-cl", timeout=8000)                     # settle time (2 s here) passed: a small bubble, not gone
    assert b.locator("#ibcNz .ibc-card").count() == 0 and b.inner_text("#ibcBadge") == "1"
    b.click("#ibcNz .ibc-cl")                                               # tapping the bubble opens the card again
    b.wait_for_selector("#ibcNz .ibc-card")
    b.click("#ibcNz [data-z^=dismiss]")                                     # dismiss: pop-up gone, badge stays
    b.wait_for_selector("#ibcNz .ibc-card", state="detached")
    assert b.locator("#ibcNz .ibc-cl").count() == 0 and b.inner_text("#ibcBadge") == "1"
    say(a, "second one")                                                    # a new message brings the pop-up back
    b.wait_for_selector("#ibcNz .ibc-card"); assert b.inner_text("#ibcBadge") == "2"
    assert not ea and not eb


def test_dismissal_and_read_are_shared_between_two_windows_of_the_same_person(rig, browser):
    a, ea = person(browser, rig, "E1"); b1, e1 = person(browser, rig, "E2"); b2, e2 = person(browser, rig, "E2")
    start_chat_between(a)
    b1.wait_for_selector("#ibcNz .ibc-card"); b2.wait_for_selector("#ibcNz .ibc-card")
    b1.click("#ibcNz [data-z^=dismiss]")
    b2.wait_for_selector("#ibcNz .ibc-card, #ibcNz .ibc-cl", state="detached", timeout=5000)      # the other window drops it too
    b3, e3 = person(browser, rig, "E2")                                                          # a window opened later knows about the dismissal
    b3.wait_for_selector("#ibcBadge:not([hidden])"); b3.wait_for_timeout(500)
    assert b3.locator("#ibcNz .ibc-card").count() == 0
    say(a, "again"); b3.wait_for_selector("#ibcNz .ibc-card")
    b1.click("#ibcBtn"); b1.click(".ibc-li:has-text('Asha')")                                      # read in one window clears the other pop-ups
    b3.wait_for_selector("#ibcNz .ibc-card", state="detached", timeout=5000); b2.wait_for_selector("#ibcBadge", state="hidden", timeout=5000)
    assert not (ea or e1 or e2 or e3)


def test_quick_reply_from_the_popup_marks_read_and_reaches_the_sender(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    start_chat_between(a)
    b.wait_for_selector("#ibcNz .ibc-card"); b.click("#ibcNz [data-z^=reply]")
    b.fill("#qrIn", "On it, thanks"); b.keyboard.press("Enter")
    a.wait_for_selector(".ibc-m:not(.mine) .ibc-mt:has-text('On it, thanks')", timeout=5000)
    b.wait_for_selector("#ibcBadge", state="hidden", timeout=5000)
    b.wait_for_selector("#ibcNz .ibc-card", state="detached")
    assert not ea and not eb


def test_badge_only_live_counselling_and_privacy_settings(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    # privacy: sender only
    b.click("#ibcBtn"); b.click("[data-a=set]"); b.select_option("#ibcPV", "sender"); b.keyboard.press("Escape")
    start_chat_between(a, "secret plan")
    b.wait_for_selector("#ibcNz .ibc-card")
    t = b.inner_text("#ibcNz"); assert "Asha Rao" in t and "secret plan" not in t and "Sent you a message" in t
    # live counselling: details hidden and quiet
    b.evaluate("document.getElementById('live').hidden = false")
    b.wait_for_selector("#ibcNz .ibc-cl.quiet", timeout=5000)
    t = b.inner_text("#ibcNz"); assert "Asha" not in t and "secret" not in t and "quiet during live counselling" in t
    b.evaluate("document.getElementById('live').hidden = true")
    b.wait_for_selector("#ibcNz .ibc-cl.quiet", state="detached", timeout=5000)
    # header badge only: the pop-up is never shown, the badge still counts
    b.click("#ibcNz [data-z^=read]") if b.locator("#ibcNz [data-z^=read]").count() else None
    b.click("#ibcBtn"); b.click("[data-a=set]"); b.check("#ibcBO"); b.keyboard.press("Escape")
    say(a, "second"); b.wait_for_function("document.getElementById('ibcBadge').textContent >= '1'")
    b.wait_for_timeout(500); assert b.locator("#ibcNz .ibc-card, #ibcNz .ibc-cl").count() == 0
    assert not ea and not eb


def test_profile_picture_upload_is_seen_by_the_other_person_and_can_be_removed(rig, browser, tmp_path):
    import base64
    # a real 40x40 PNG made in the page itself
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    png = a.evaluate("(()=>{const c=document.createElement('canvas');c.width=c.height=40;const g=c.getContext('2d');g.fillStyle='#c33';g.fillRect(0,0,40,40);return c.toDataURL('image/png')})()")
    f = tmp_path / "me.png"; f.write_bytes(base64.b64decode(png.split(",", 1)[1]))
    start_chat_between(a)
    a.click("[data-a=back]"); a.click("[data-a=set]")
    a.set_input_files("#ibcFile", str(f))
    a.wait_for_selector(".ibc-set .ibc-av img", timeout=6000)
    b.wait_for_selector("#ibcNz .ibc-card .ibc-av img", timeout=6000)                    # B's pop-up shows A's picture
    a.click("[data-a=nopic]"); a.wait_for_selector(".ibc-set .ibc-av img", state="detached", timeout=5000)
    b.wait_for_selector("#ibcNz .ibc-card .ibc-av img", state="detached", timeout=5000)
    a.set_input_files("#ibcFile", files=[{"name": "x.png", "mimeType": "image/png", "buffer": b"not a picture"}])    # a fake picture is refused
    a.wait_for_selector(".ibc-set .err", timeout=5000)
    assert not ea and not eb
