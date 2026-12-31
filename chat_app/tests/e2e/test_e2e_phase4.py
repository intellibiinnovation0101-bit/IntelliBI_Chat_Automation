"""Phase 4 in a real browser: first-use notice, sending and downloading files, refused files, compliance export from request to decrypted file."""
import io, json, os, sys, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e_browser as T
rig, browser, person, say = T.rig, T.browser, T.person, T.say
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from chat.compliance import decrypt_export

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"


def open_dm(pg, name, q):
    pg.click("#ibcBtn"); pg.click("[data-a=new]"); pg.fill("#ibcQ", q); pg.wait_for_selector("[data-p]"); pg.click(f"[data-p]:has-text('{name}')")
    pg.wait_for_selector(f"#ibcHd .who b:has-text('{name}')")


def test_first_use_notice_blocks_chat_until_accepted_and_shows_the_yearly_count(rig, browser):
    a, ea = person(browser, rig, "E1", accept=False)
    a.wait_for_selector("#ibcNotice:not([hidden]) [data-a=notice]", state="attached", timeout=6000)
    a.click("#ibcBtn"); assert "3 years" in a.inner_text("#ibcNotice") and "compliance export" in a.inner_text("#ibcNotice")
    a.click("[data-a=notice]"); a.wait_for_function("document.querySelector('#ibcNotice').hidden")
    a.reload(); a.wait_for_selector("#ibcBtn"); a.wait_for_timeout(800); assert a.evaluate("document.querySelector('#ibcNotice').hidden")      # remembered
    a.click("#ibcBtn"); a.click("[data-a=set]"); a.wait_for_selector(".ibc-set:has-text('0 times this year')")
    assert not ea


def test_file_is_sent_downloaded_and_bad_files_are_refused(rig, browser, tmp_path):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")
    open_dm(a, "Bhavin Shah", "bhav")
    f = tmp_path / "Offer letter.pdf"; f.write_bytes(PDF)
    a.fill("#ibcTa", "here is the letter"); a.set_input_files("#ibcAtt", str(f))
    a.wait_for_selector(".ibc-m.mine .ibc-fc:has-text('Offer letter.pdf') [data-a=dl]", timeout=8000)
    b.wait_for_selector("#ibcNz .ibc-card:has-text('here is the letter')", timeout=6000)
    b.click("#ibcBtn"); b.click(".ibc-li:has-text('Asha Rao')")
    b.wait_for_selector(".ibc-m:not(.mine) .ibc-fc:has-text('Offer letter.pdf')")
    if os.environ.get("SHOT_DIR"): b.screenshot(path=os.environ["SHOT_DIR"] + "/file_b.png")
    with b.expect_download() as d:
        b.click(".ibc-m:not(.mine) [data-a=dl]")
    assert d.value.suggested_filename == "Offer letter.pdf" and open(d.value.path(), "rb").read() == PDF
    # refused: a program, and a file the scanner rejects
    (tmp_path / "run.exe").write_bytes(b"MZ" + b"0" * 60); (tmp_path / "bad.pdf").write_bytes(PDF + b"FAKE-VIRUS")
    a.set_input_files("#ibcAtt", str(tmp_path / "run.exe"))
    a.wait_for_selector(".ibc-retry:has-text('cannot be sent')", timeout=6000); a.click(".ibc-retry")
    a.set_input_files("#ibcAtt", str(tmp_path / "bad.pdf"))
    a.wait_for_selector(".ibc-retry:has-text('virus scan')", timeout=6000); a.click(".ibc-retry")
    a.wait_for_selector(".ibc-retry", state="detached")
    assert b.locator(".ibc-fc").count() == 1
    assert not [e for e in ea if '400' not in e] and not eb, (ea, eb)          # the two refused uploads show as 400 in the browser console


def test_compliance_export_from_request_to_decrypted_file(rig, browser):
    e1, a1 = person(browser, rig, "E1"); d1, a2 = person(browser, rig, "D1"); d2, a3 = person(browser, rig, "D2"); e2, a4 = person(browser, rig, "E2")
    open_dm(e1, "Dev Patel", "dev"); say(e1, "a private matter for the Director")
    d1.wait_for_selector("#ibcNz .ibc-card", timeout=6000)
    # an ordinary employee has no export screen
    e2.click("#ibcBtn"); e2.click("[data-a=set]"); e2.wait_for_selector(".ibc-set"); assert e2.locator("[data-a=comp]").count() == 0
    # D1 is in the conversation with E1, so a second approver is needed
    d1.click("#ibcBtn"); d1.click("[data-a=set]"); d1.click("[data-a=comp]")
    d1.fill("#ibcCq", "asha"); d1.wait_for_selector("[data-a=cppick]"); d1.click("[data-a=cppick]")
    d1.fill("#ibcCr", "short"); d1.click("[data-a=cpsend]"); d1.wait_for_selector("#ibcCpNote:has-text('at least 20')")
    d1.fill("#ibcCr", "Investigating a complaint from a customer, ticket 4411"); d1.click("[data-a=cpsend]")
    d1.wait_for_selector(".exr .st:has-text('Waiting for a second approver')", timeout=6000)
    d2.click("#ibcBtn"); d2.click("[data-a=set]"); d2.wait_for_selector("[data-a=comp]:has-text('1 waiting')", timeout=6000); d2.click("[data-a=comp]")
    d2.wait_for_selector("#ibcCpPend [data-a=exdec][data-ok='1']"); d2.click("#ibcCpPend [data-a=exdec][data-ok='1']")
    d1.wait_for_selector("[data-a=exprep]", timeout=6000); d1.click("[data-a=exprep]")
    d1.wait_for_selector(".xr code", timeout=8000)
    if os.environ.get("SHOT_DIR"): d1.screenshot(path=os.environ["SHOT_DIR"] + "/comp_d1.png"); a.screenshot(path=os.environ["SHOT_DIR"] + "/x.png") if False else None
    phrase = d1.inner_text(".xr code").strip()
    with d1.expect_download() as dl:
        d1.click(".xr a.pri")
    blob = open(dl.value.path(), "rb").read()
    assert b"private matter" not in blob
    z = zipfile.ZipFile(io.BytesIO(decrypt_export(blob, phrase)))
    assert any(b"a private matter for the Director" in z.read(n) for n in z.namelist() if n.startswith("conversations/"))
    e2.reload(); e2.wait_for_selector("#ibcBtn"); e2.click("#ibcBtn"); e2.click("[data-a=set]"); e2.wait_for_selector(".ibc-set:has-text('1 time this year')", timeout=6000)
    assert not (a1 or a2 or a3 or a4), (a1, a2, a3, a4)
