"""Phase 3 in a real browser: groups, announcements, mentions, edit, delete, pins. Fictional people only."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_e2e_browser as T
rig, browser, person, say = T.rig, T.browser, T.person, T.say


def test_group_chat_mentions_edit_delete_pin_and_rename(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2"); c, ec = person(browser, rig, "E3")
    a.click("#ibcBtn"); a.click("[data-a=new]"); a.click("[data-a=ng]")
    assert a.is_disabled("#ibcGGo")
    a.fill("#ibcGN", "Launch 2027")
    a.fill("#ibcQ", "bhav"); a.wait_for_selector("[data-p=E2]"); a.click("[data-p=E2]")
    a.fill("#ibcQ", "chit"); a.wait_for_selector("[data-p=E3]"); a.click("[data-p=E3]")
    a.wait_for_selector("#ibcGC .chip:has-text('Chitra Nair')")
    a.click("#ibcGGo")
    a.wait_for_selector("#ibcHd .who b:has-text('Launch 2027')"); assert "3 members" in a.inner_text("#ibcHd")
    a.wait_for_selector(".ibc-sys:has-text('created the group')")
    # the others get the group in their list and see the system line
    b.click("#ibcBtn"); b.wait_for_selector(".ibc-li:has-text('Launch 2027')"); b.click(".ibc-li:has-text('Launch 2027')")
    b.wait_for_selector(".ibc-sys:has-text('created the group')")
    # @mention with the suggestion list
    a.click("#ibcTa"); a.keyboard.type("@Bh", delay=20)
    a.wait_for_selector("#ibcMn:not([hidden]) button:has-text('Bhavin Shah')")
    a.keyboard.press("Enter"); a.keyboard.type("please check the date", delay=5); a.keyboard.press("Enter")
    b.wait_for_selector(".ibc-m:not(.mine) .ibc-mn.me:has-text('@Bhavin Shah')", timeout=6000)
    assert "Asha Rao" in b.inner_text(".ibc-m.grp:not(.mine) .ibc-mh")                     # sender name shows in a group
    c.click("#ibcBtn"); c.click(".ibc-li:has-text('Launch 2027')"); c.wait_for_selector(".ibc-mn:not(.me)")   # Chitra sees it, not highlighted as hers
    # edit within the window
    a.click(".ibc-m.mine .ibc-mb2", force=True); a.click("[data-a=edit]")
    a.fill("#ibcEd", "@Bhavin Shah please check the new date"); a.click("[data-a=edsave]")
    b.wait_for_selector(".ibc-m:not(.mine) .ibc-ed:has-text('edited')", timeout=6000)
    assert "new date" in b.inner_text(".ibc-m:not(.mine) .ibc-mt")
    # pin (the creator is the admin); others see the strip
    a.click(".ibc-m.mine .ibc-mb2", force=True); a.click("[data-a=pin]")
    b.wait_for_selector(".ibc-pins:has-text('Pinned message')", timeout=6000)
    assert b.locator("[data-a=pin]").count() == 0                                      # B is not an admin: no unpin button
    if os.environ.get("SHOT_DIR"): a.screenshot(path=os.environ["SHOT_DIR"] + "/group_a.png"); b.screenshot(path=os.environ["SHOT_DIR"] + "/group_b.png")
    # a non-sender cannot edit or delete: B has no options on A's message
    assert b.locator(".ibc-m:not(.mine) .ibc-mb2").count() == 0
    # group info: members, rename
    a.click("[data-a=info]"); a.wait_for_selector("#ibcInfo:not([hidden]) .mrow:has-text('Chitra Nair')")
    a.fill("#ibcRn", "Launch 2028"); a.click("[data-a=rnsave]")
    b.wait_for_selector("#ibcHd .who b:has-text('Launch 2028')", timeout=6000)
    a.click("#ibcInfo [data-a=info]")
    # delete for everyone (with confirmation) leaves a marker for both
    a.click(".ibc-m.mine .ibc-mb2", force=True); a.click("[data-a=del]"); a.click("[data-a=deldo]")
    b.wait_for_selector(".ibc-mt.del:has-text('This message was deleted')", timeout=6000)
    a.wait_for_selector(".ibc-mt.del:has-text('This message was deleted')")
    assert b.locator(".ibc-pins").count() == 0                                          # a deleted message is unpinned
    # removing a member ends their access to the group
    a.click("[data-a=info]"); a.click("[data-a=rmmem][data-id=E3]")
    c.wait_for_selector(".ibc-li:has-text('Launch')", state="detached", timeout=6000)
    assert not ea and not eb and not ec, (ea, eb, ec)


def test_announcements_only_hr_and_directors_post(rig, browser):
    a, ea = person(browser, rig, "E1"); b, eb = person(browser, rig, "E2")             # E1 Sales counsellor, E2 HR
    a.click("#ibcBtn"); a.click(".ibc-li:has-text('Announcements')")
    a.wait_for_selector("#ibcRo:not([style*='none'])"); assert a.is_hidden("#ibcComp")
    b.click("#ibcBtn"); b.click(".ibc-li:has-text('Announcements')")
    b.wait_for_selector("#ibcComp"); assert b.is_hidden("#ibcRo")
    say(b, "Office closed on Friday")
    a.wait_for_selector(".ibc-m:not(.mine) .ibc-mt:has-text('Office closed on Friday')", timeout=6000)
    assert a.locator(".ibc-m:not(.mine) .ibc-tk").count() == 0                         # no read ticks on announcements
    assert not ea and not eb, (ea, eb)
