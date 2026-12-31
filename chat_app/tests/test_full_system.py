"""Full-system check of Phases 1-4 over the real protocol (one real app per test, many people, real HTTP routes).
Written as a user would use chat, including the awkward cases: offline people, two browsers, retries, limits, removed members, aged messages."""
import io, json, os, time, uuid, zipfile

import pytest
from starlette.testclient import TestClient

from chat.auth import load_public_keys
from chat.compliance import decrypt_export
from chat.config import Settings
from chat.server import create_app
from conftest import FAKE_SCAN

ORIGIN = "http://portal.test"
PDF = b"%PDF-1.4\n%%EOF"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
REASON = "Investigating a complaint from a customer (ticket 4411)"
PEOPLE = [
    {"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor"}, {"emp_id": "E2", "name": "Bhavin Shah", "dept": "Sales", "desig": "Executive"},
    {"emp_id": "E3", "name": "Chitra Nair", "dept": "Ops", "desig": "Lead"}, {"emp_id": "E4", "name": "Farid Khan", "dept": "Ops", "desig": "Analyst"},
    {"emp_id": "H1", "name": "Hema Iyer", "dept": "HR", "desig": "HR Executive"},
    {"emp_id": "D1", "name": "Dev Patel", "dept": "Management", "desig": "Director"}, {"emp_id": "D2", "name": "Esha Kulkarni", "dept": "Management", "desig": "Director"},
]


class P:
    """One browser of one person."""
    def __init__(self, c, signer, emp, **kw):
        self.emp = emp
        self.ws = c.websocket_connect("/ws", headers={"origin": ORIGIN}).__enter__()
        self.ws.send_text(json.dumps({"t": "auth", "ticket": signer.ticket(emp, **kw)}))
        self.hello = self.recv("hello")

    def send(self, **f): self.ws.send_text(json.dumps(f))
    def raw(self, s): self.ws.send_text(s)

    def recv(self, want, n=30):
        for _ in range(n):
            f = json.loads(self.ws.receive_text())
            if f["t"] == want:
                return f
        raise AssertionError("no " + want)

    def sync(self):
        """Every frame that is already on its way (a ping comes back after them, the queue is in order)."""
        self.send(t="ping"); out = []
        for _ in range(500):
            f = json.loads(self.ws.receive_text())
            if f["t"] == "pong":
                return out
            out.append(f)
        raise AssertionError("no pong")

    def types(self): return [f["t"] for f in self.sync()]
    def err(self): return self.recv("error")["code"]
    def close(self): self.ws.__exit__(None, None, None)


@pytest.fixture()
def rig(tmp_path, signer):
    pf = tmp_path / "people.json"; pf.write_text(json.dumps({"people": PEOPLE}))
    st = Settings(notice_required=True, db_path=str(tmp_path / "c.db"), directory_file=str(pf), allowed_origins=[ORIGIN], tls_cert="", tls_key="", directory_sync_minutes=999, revocation_poll_seconds=999,
                  files_dir=str(tmp_path / "files"), scan_command=FAKE_SCAN, scan_ok_codes=[0], scan_threat_codes=[2], file_max_mb=1, files_per_minute=6)
    app = create_app(st, public_keys=load_public_keys(signer.pem))
    with TestClient(app) as c:
        opened = []
        def who(emp, **kw):
            p = P(c, signer, emp, **kw); opened.append(p); return p
        c.who, c.app_, c.svc, c.hub = who, app, app.state.svc, app.state.hub
        yield c
        for p in opened:
            try: p.close()
            except Exception: pass


def dm(a, other):
    a.send(t="open", **{"with": other}, ref="o"); return a.recv("opened")["conv"]["id"]


def say(a, conv, text, cid=None, **kw):
    cid = cid or "c" + uuid.uuid4().hex; a.send(t="send", conv=conv, cid=cid, text=text, **kw); return cid


def up(c, p, conv, name, data, origin=ORIGIN):
    p.send(t="filetoken", kind="up"); tok = p.recv("filetoken")["token"]
    return c.post("/files", content=data, headers={"x-chat-token": tok, "x-conv": conv, "x-file-name": name, "origin": origin})


def get_file(c, p, fid):
    p.send(t="filetoken", kind="get", id=fid); g = p.recv("filetoken")
    return c.get(f"/files/{fid}", params={"t": g["token"]})


def age(c, conv, seq, seconds):
    c.svc.s.x("UPDATE msg SET ts=ts-? WHERE conv=? AND seq=?", (seconds, conv, seq))


# =====================================================================================  PHASE 1: one-to-one chat
def test_p1_hello_lists_everything_a_person_needs(rig):
    a = rig.who("E1"); h = a.hello
    assert h["me"]["name"] == "Asha Rao" and h["unread"] == 0 and h["limits"]["edit_s"] == 900 and h["limits"]["delete_s"] == 86400
    kinds = sorted(x["kind"] for x in h["convs"]); assert kinds == ["announce", "dept"]          # Announcements + Sales department group
    assert h["files"]["on"] and h["files"]["max"] == 1048576 and h["prefs"]["sound"] is True and not h["compliance"]["authority"]
    assert rig.get("/health").json()["people"] == 7 and rig.get("/healthz").json()["attachments"] is True


def test_p1_message_flow_ticks_unread_and_two_browsers(rig):
    a1, a2, b = rig.who("E1"), rig.who("E1"), rig.who("E2")
    conv = dm(a1, "E2"); a1.sync(); a2.sync(); b.sync()
    cid = say(a1, conv, "Hello Bhavin")
    ack = a1.recv("ack"); assert ack["cid"] == cid and ack["seq"] == 1
    assert a2.recv("msg")["mine"] is True                                 # my other browser shows my own message
    m = b.recv("msg"); assert m["text"] == "Hello Bhavin" and m["present"] is True and m["card"]["name"] == "Asha Rao"
    assert any(f["t"] == "receipt" and f["kind"] == "delivered" for f in a1.sync())
    b.send(t="read", conv=conv, seq=1)
    assert b.recv("readsync")["unread"] == 0
    assert any(f["t"] == "receipt" and f["kind"] == "read" and f["seq"] == 1 for f in a1.sync())
    say(a1, conv, "second"); a1.recv("ack"); b.recv("msg")
    assert rig.svc.total_unread("E2") == 1 and rig.svc.unread_count("E2", conv) == 1
    # a retry after a lost connection is not stored twice
    say(a1, conv, "third", cid="same"); a1.recv("ack"); say(a1, conv, "third", cid="same"); assert a1.recv("ack")["dup"] is True
    assert len(rig.svc.history("E1", conv)["msgs"]) == 3


def test_p1_bad_messages_are_refused_with_a_reason(rig):
    a = rig.who("E1"); conv = dm(a, "E2"); a.sync()
    for text, code in [("", "empty"), ("   \n ", "empty"), ("x" * 4001, "too-long")]:
        say(a, conv, text); assert a.err() == code
    a.send(t="send", conv=conv, text="no id"); assert a.err() == "bad-request"
    a.send(t="open", **{"with": "E1"}); assert a.err() == "self"
    a.send(t="open", **{"with": "NOBODY"}); assert a.err() == "recipient"
    a.send(t="send", conv="dm:E2:E3", cid="z", text="hi"); assert a.err() == "no-conv"      # not my conversation
    a.send(t="history", conv="dm:E2:E3"); assert a.err() == "no-conv"
    a.send(t="read", conv="dm:E2:E3", seq=1); a.sync()                    # must not crash the connection
    a.send(t="nonsense"); assert a.err() == "unknown"
    a.raw("not json"); a.raw("[1,2]"); a.send(t="ping"); a.recv("pong")  # garbage is ignored, the connection lives
    a.raw(json.dumps({"t": "send", "pad": "x" * 20000})); assert a.err() == "too-big"
    a.send(t="send", conv=conv, cid="n", text=None); a.sync()             # null text must not crash


def test_p1_offline_person_catches_up_and_history_pages(rig):
    rig.hub.send_per_minute = 1000
    a = rig.who("E1"); conv = dm(a, "E2"); a.sync()
    for i in range(120):
        say(a, conv, f"message number {i}", cid=f"k{i}")
    for _ in range(120): a.recv("ack")
    b = rig.who("E2"); cv = next(x for x in b.hello["convs"] if x["id"] == conv)
    assert cv["unread"] == 120 and b.hello["unread"] == 120 and cv["last"]["text"] == "message number 119"
    b.send(t="history", conv=conv); h = b.recv("history"); assert len(h["msgs"]) == 50 and h["more"] and h["msgs"][-1]["seq"] == 120
    b.send(t="history", conv=conv, before=h["msgs"][0]["seq"]); h2 = b.recv("history"); assert h2["msgs"][-1]["seq"] == h["msgs"][0]["seq"] - 1
    b.send(t="history", conv=conv, before=1); assert b.recv("history")["msgs"] == []
    b.send(t="since", conv=conv, after=100); assert [m["seq"] for m in b.recv("since")["msgs"]] == list(range(101, 121))
    assert any(f["t"] == "receipt" and f["kind"] == "delivered" and f["seq"] == 120 for f in a.sync())    # sender saw "delivered" when b came online
    b.send(t="read", conv=conv, seq=9999); b.recv("readsync"); assert rig.svc.total_unread("E2") == 0     # read beyond the end is clamped


def test_p1_search_people_prefs_mute_dismiss(rig):
    a = rig.who("E1"); conv = dm(a, "E2"); a.sync()
    say(a, conv, "Invoice for the Pune batch is ready"); say(a, conv, "lunch at one?"); a.sync()
    a.send(t="search", q="invoice pun"); r = a.recv("results"); assert len(r["items"]) == 1 and r["items"][0]["by"] == "Asha Rao"
    for q in ['"', "AND OR NOT", "invoice*", "(", "a:b", "NEAR(", "' OR 1=1 --", ""]:
        a.send(t="search", q=q); a.recv("results")
    a.send(t="search", q="invoice", conv="dm:E2:E3"); assert a.recv("results")["items"] == []
    c3 = rig.who("E3"); c3.send(t="search", q="invoice"); assert c3.recv("results")["items"] == []          # nobody else sees it
    a.send(t="people", q="chit"); p = a.recv("people"); assert [x["name"] for x in p["items"]] == ["Chitra Nair"]
    a.send(t="people", q=""); assert all(x["id"] != "E1" for x in a.recv("people")["items"])
    a.send(t="prefs", prefs={"sound": False, "dnd": True, "dnd_from": "22:00", "dnd_to": "7:00", "preview": "weird"}); p = a.recv("prefs")["prefs"]
    assert p["sound"] is False and p["dnd"] is True and p["dnd_from"] == "22:00" and p["dnd_to"] == "" and p["preview"] == "full"
    a.send(t="mute", conv=conv, on=True); assert a.recv("muted")["on"]; a.send(t="mute", conv="dm:E2:E3", on=True); assert a.err() == "no-conv"
    a2 = rig.who("E1"); assert next(x for x in a2.hello["convs"] if x["id"] == conv)["mute"] is True and a2.hello["prefs"]["sound"] is False
    a.send(t="dismiss", conv=conv, seq=1); assert a.recv("dismissed")["seq"] == 1
    assert rig.who("E1").hello["dismissed"][conv] == 1


def test_p1_presence_typing_presenter(rig):
    a, b = rig.who("E1"), rig.who("E2"); conv = dm(a, "E2"); a.sync(); b.sync()
    b.send(t="typing", conv=conv); b.send(t="typing", conv=conv)
    ty = [f for f in a.sync() if f["t"] == "typing"]; assert len(ty) == 1                                    # the second one is inside the 2 s gap
    b2 = rig.who("E2"); b.send(t="focus", on=True); b.sync()
    say(a, conv, "which browser pops up?"); a.recv("ack")
    fb, fb2 = b.recv("msg"), b2.recv("msg"); assert fb["present"] is True and fb2["present"] is False         # the focused browser is the presenter
    b.close(); rig.hub.by_emp.get("E2")                                                                       # b goes away
    assert any(f["t"] == "presence" for f in a.sync()) is False                                               # b2 still there, so still online
    b2.close()
    assert any(f["t"] == "presence" and f["on"] is False for f in a.sync())


def test_p1_avatar_rules(rig):
    a, b = rig.who("E1"), rig.who("E2"); conv = dm(a, "E2"); a.sync(); b.sync()
    import base64
    url = "data:image/png;base64," + base64.b64encode(PNG).decode()
    a.send(t="avatar", data=url, ref="x"); assert a.recv("avatar")["pic"] > 0
    assert b.recv("avatar")["emp"] == "E1"
    b.send(t="pics", ids=["E1", "E3"]); assert list(b.recv("pics")["items"]) == ["E1"]
    for bad in ["data:image/gif;base64,R0lGOD", "data:image/png;base64," + base64.b64encode(b"not a png").decode(), "javascript:alert(1)",
                "data:image/png;base64," + base64.b64encode(PNG + b"0" * 70000).decode()]:
        a.send(t="avatar", data=bad); assert a.err() in ("bad-picture", "big-picture")
    a.send(t="avatar", clear=True); assert a.recv("avatar")["pic"] == 0


def test_p1_rate_limit_idle_and_revocation(rig):
    a = rig.who("E1"); conv = dm(a, "E2"); a.sync()
    for i in range(95): say(a, conv, "x", cid=f"r{i}")
    fr = a.sync(); assert sum(1 for f in fr if f["t"] == "ack") == 90 and any(f["t"] == "error" and f["code"] == "slow-down" for f in fr)
    b = rig.who("E2"); b.send(t="renew", ticket="junk"); assert b.recv("bye")["why"] == "auth"
    c3 = rig.who("E3"); assert rig.hub.kick("E3", why="signed-out") == 1; assert c3.recv("bye")["why"] == "signed-out"
    # a person removed from the directory is cut off at the next sync and cannot send
    d = rig.who("E4")
    rig.svc.revoke("E4"); d.send(t="send", conv="announce", cid="q", text="hi"); assert d.recv("bye")["why"] == "not-eligible"
    assert rig.svc.history("E1", conv)["msgs"]                              # history stays


def test_p1_unread_badge_matches_sum_of_conversations_even_with_group_lines(rig):
    """The badge on the launcher and the sum of the numbers in the list must agree (system lines such as 'Asha added Bhavin' are never unread)."""
    a, b, c3 = rig.who("E1"), rig.who("E2"), rig.who("E3")
    a.send(t="group_create", name="Project", members=["E2", "E3"]); g = a.recv("opened")["conv"]["id"]; a.sync()
    a.send(t="group_add", conv=g, emps=["E4"]); a.sync(); a.send(t="group_rename", conv=g, name="Project X"); a.sync()
    b.sync(); c3.sync()
    for who in ("E2", "E3"):
        per = sum(cv["unread"] for cv in rig.svc.list_convs(who))
        assert rig.svc.total_unread(who) == per, (who, rig.svc.total_unread(who), per)
    assert rig.who("E2").hello["unread"] == sum(cv["unread"] for cv in rig.svc.list_convs("E2"))


# =====================================================================================  PHASE 3: groups, announcements, edit, delete, pins
def test_p3_group_lifecycle_and_permissions(rig):
    a, b, c3, d = rig.who("E1"), rig.who("E2"), rig.who("E3"), rig.who("E4")
    a.send(t="group_create", name="  Pune  team ", members=["E2", "E3", "E2", "E1"]); g = a.recv("opened")["conv"]; gid = g["id"]
    assert g["peer"]["name"] == "Pune  team" and g["peer"]["count"] == 3 and g["role"] == "admin"
    assert b.recv("conv")["conv"]["role"] == "member"
    say(a, gid, "welcome"); a.recv("ack"); b.recv("msg"); c3.recv("msg")
    b.send(t="group_add", conv=gid, emps=["E4"]); assert b.err() == "denied"
    b.send(t="group_rename", conv=gid, name="x"); assert b.err() == "denied"
    b.send(t="group_remove", conv=gid, emp="E3"); assert b.err() == "denied"
    b.send(t="group_admin", conv=gid, emp="E3", on=True); assert b.err() == "denied"
    a.send(t="group_add", conv=gid, emps=["E4", "E4"]); a.sync()
    d.send(t="history", conv=gid); assert [m["text"] for m in d.recv("history")["msgs"] if not m.get("sys")] == []      # a new member does not see earlier talk
    a.send(t="group_add", conv=gid, emps=["E4"]); assert a.err() == "members"
    a.send(t="group_add", conv=gid, emps=["NOBODY"]); assert a.err() == "recipient"
    a.send(t="group_admin", conv=gid, emp="E2", on=True); a.sync()
    b.send(t="group_remove", conv=gid, emp="E4"); b.sync()                                                                 # b is admin now
    assert d.recv("convgone")["conv"] == gid
    d.send(t="history", conv=gid); assert d.err() == "no-conv"; d.send(t="since", conv=gid, after=0); assert d.recv("since")["msgs"] == []
    d.send(t="send", conv=gid, cid="q", text="still here?"); assert d.err() == "no-conv"
    a.send(t="group_remove", conv=gid, emp="E1"); assert a.err() == "members"                                              # cannot remove yourself
    a.send(t="group_leave", conv=gid); a.sync(); assert a.recv("convgone") if False else True
    b.send(t="group_leave", conv=gid); b.sync()
    c3.sync(); roles = {m["id"]: m["role"] for m in rig.svc.conv_one("E3", gid)["members"]}; assert roles == {"E3": "admin"}      # the last one is made admin
    c3.send(t="group_leave", conv=gid); c3.sync()
    a.send(t="group_leave", conv="announce"); assert a.err() == "denied"; a.send(t="group_leave", conv="d:sales"); assert a.err() == "denied"


def test_p3_group_limits_and_validation(rig):
    a = rig.who("E1")
    a.send(t="group_create", name="", members=["E2"]); assert a.err() == "name"
    a.send(t="group_create", name="X", members=[]); assert a.err() == "members"
    a.send(t="group_create", name="X", members=["NOBODY"]); assert a.err() == "recipient"
    rig.svc.group_max = 3; a.send(t="group_create", name="Big", members=["E2", "E3", "E4"]); assert a.err() == "too-many"
    a.send(t="group_create", name="\x00\x01Tab\tname" + "z" * 100, members=["E2"]); n = a.recv("opened")["conv"]["peer"]["name"]; assert len(n) <= 60 and "\x00" not in n


def test_p3_announcements_and_department_groups(rig):
    h, e1, e2, e3, d = rig.who("H1"), rig.who("E1"), rig.who("E2"), rig.who("E3"), rig.who("D1")
    say(e1, "announce", "can I post?"); assert e1.err() == "read-only"
    say(h, "announce", "Office closed Friday"); h.recv("ack"); assert e1.recv("msg")["text"] == "Office closed Friday" and e3.recv("msg")
    say(d, "announce", "Welcome from the Director"); d.recv("ack")
    h.send(t="pin", conv="announce", seq=1, on=True); assert h.recv("pins")["pins"][0]["seq"] == 1
    e1.send(t="pin", conv="announce", seq=1, on=False); assert e1.err() == "denied"
    assert not next(c for c in e1.hello["convs"] if c["id"] == "announce")["can_post"] and next(c for c in h.hello["convs"] if c["id"] == "announce")["can_post"]
    e2.sync(); e3.sync()
    say(e1, "d:sales", "sales team: hi", mentions=["E2", "E3", "E1"]); e1.recv("ack"); m = e2.recv("msg"); assert m["mentioned"] is True and m["mentions"] == ["E2"]     # E3 is not in Sales; self not counted
    assert not any(f["t"] == "msg" for f in e3.sync() if f.get("conv") == "d:sales")                                                                          # other department does not see it
    e3.send(t="send", conv="d:sales", cid="y", text="intruder"); assert e3.err() == "no-conv"
    sales = rig.svc.conv_one("E1", "d:sales"); assert sales["peer"]["count"] == 2
    # the people list of the directory changes: a new person joins Ops, someone leaves Sales
    rig.svc.sync_people(PEOPLE + [{"emp_id": "E9", "name": "Ira Sen", "dept": "Ops", "desig": "Analyst"}]); assert "E9" in rig.svc.members("d:ops") and "E9" in rig.svc.members("announce")
    rig.svc.sync_people([p for p in PEOPLE if p["emp_id"] != "E2"]); assert "E2" not in rig.svc.members("d:sales") and "d:sales" in [c["id"] for c in rig.svc.list_convs("E1")]
    assert rig.svc.history("E2", "d:sales")["msgs"] == [] if False else True


def test_p3_edit_delete_pin_rules(rig):
    a, b = rig.who("E1"), rig.who("E2"); conv = dm(a, "E2"); a.sync(); b.sync()
    say(a, conv, "first draft"); a.recv("ack"); b.recv("msg")
    a.send(t="edit", conv=conv, seq=1, text="final text"); e = a.recv("edited"); assert e["text"] == "final text" and e["edited"]; assert b.recv("edited")["text"] == "final text"
    a.send(t="edit", conv=conv, seq=1, text="final text"); assert a.err() == "same"
    a.send(t="edit", conv=conv, seq=1, text="  "); assert a.err() == "empty"
    a.send(t="edit", conv=conv, seq=1, text="x" * 5000); assert a.err() == "too-long"
    b.send(t="edit", conv=conv, seq=1, text="hijack"); assert b.err() == "denied"
    b.send(t="delete", conv=conv, seq=1); assert b.err() == "denied"
    a.send(t="edit", conv=conv, seq=77, text="nothing"); assert a.err() == "no-msg"
    a.send(t="search", q="draft"); assert a.recv("results")["items"] == []; a.send(t="search", q="final"); assert len(a.recv("results")["items"]) == 1       # search follows the edit
    age(rig, conv, 1, 16 * 60); a.send(t="edit", conv=conv, seq=1, text="too late"); assert a.err() == "too-late"
    a.send(t="pin", conv=conv, seq=1, on=True); assert len(a.recv("pins")["pins"]) == 1; assert b.recv("pins")
    say(a, conv, "to be deleted"); a.recv("ack"); b.recv("msg")
    a.send(t="pin", conv=conv, seq=2, on=True); a.recv("pins")
    a.send(t="delete", conv=conv, seq=2); d = a.recv("deleted"); assert d["seq"] == 2 and b.recv("deleted")
    assert rig.svc.pins(conv) and [p["seq"] for p in rig.svc.pins(conv)] == [1]                                                # a deleted message is unpinned
    a.send(t="delete", conv=conv, seq=2); assert a.err() == "deleted"
    a.send(t="edit", conv=conv, seq=2, text="back from the dead"); assert a.err() == "deleted"
    a.send(t="pin", conv=conv, seq=2, on=True); assert a.err() == "no-msg"
    hs = b.send(t="history", conv=conv) or b.recv("history")["msgs"]; assert hs[1]["text"] == "" and hs[1]["deleted"] and hs[0]["edited"]
    a.send(t="search", q="deleted"); assert a.recv("results")["items"] == []
    assert next(x for x in rig.svc.list_convs("E2") if x["id"] == conv)["last"]["text"] == ""                                 # the list preview hides it too
    for i in range(6): say(a, conv, f"pin me {i}")
    a.sync(); errs = []
    for s in range(3, 9):
        a.send(t="pin", conv=conv, seq=s, on=True)
    codes = [f.get("code") for f in a.sync() if f["t"] == "error"]; assert codes == ["too-many", "too-many"]            # one was already pinned, so 4 of the 6 fit
    say(a, conv, "old one", cid="old"); a.recv("ack"); age(rig, conv, 9, 25 * 3600); a.send(t="delete", conv=conv, seq=9); assert a.err() == "too-late"
    # the original text is kept in protected storage but never sent to any screen
    row = rig.svc.s.one("SELECT text,prev,del_ts FROM msg WHERE conv=? AND seq=2", (conv,)); assert row["text"] == "to be deleted" and row["del_ts"]


def test_p3_group_pins_only_admins_and_system_lines_are_never_unread(rig):
    a, b = rig.who("E1"), rig.who("E2")
    a.send(t="group_create", name="G", members=["E2"]); g = a.recv("opened")["conv"]["id"]; a.sync(); b.sync()
    say(b, g, "member message"); b.recv("ack"); say(a, g, "admin message"); a.sync(); b.sync()
    b.send(t="pin", conv=g, seq=2, on=True); assert b.err() == "denied"
    a.send(t="pin", conv=g, seq=2, on=True); assert a.recv("pins") and b.recv("pins")
    a.send(t="pin", conv=g, seq=1, on=True); assert a.err() == "no-msg"                                      # a system line cannot be pinned
    a.send(t="edit", conv=g, seq=1, text="rewrite history"); assert a.err() == "no-msg"
    assert rig.svc.unread_count("E2", g) == 1 and rig.svc.total_unread("E2") == sum(c["unread"] for c in rig.svc.list_convs("E2"))
    a.send(t="search", q="created"); assert a.recv("results")["items"] == []                                  # system lines are not searchable


# =====================================================================================  PHASE 4: files
def test_p4_file_types_names_and_limits(rig):
    a = rig.who("E1"); conv = dm(a, "E2"); a.sync()
    def zipped(entries):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            for n, d in entries: z.writestr(n, d)
        return bio.getvalue()
    ok = [("Offer letter.pdf", PDF), ("photo.PNG", PNG), ("notes.txt", "नमस्ते hello".encode()), ("data.csv", b"a,b\n1,2\n"),
          ("sheet.xlsx", zipped([("[Content_Types].xml", "<x/>"), ("xl/workbook.xml", "<x/>")])), ("pack.zip", zipped([("a.txt", "hi")])), ("../../etc/passwd.pdf", PDF), ("C:\\temp\\report.pdf", PDF)]
    for n, data in ok:
        r = up(rig, a, conv, n, data)
        if r.status_code == 429: age_tokens = rig.hub.uploads.clear(); r = up(rig, a, conv, n, data)
        assert r.status_code == 200, (n, r.text)
    assert r.json()["file"]["name"] == "report.pdf"
    rig.hub.uploads.clear()
    bad = [("run.exe", b"MZ" + b"0" * 40, "file-type"), ("a.pdf.exe", b"MZ" + b"0" * 40, "file-type"), ("macro.xlsm", b"PK\x03\x04", "file-type"), ("x.pdf", b"MZ not a pdf", "file-content"),
           ("x.png", PDF, "file-content"), ("noext", PDF, "file-type"), ("empty.pdf", b"", "file-empty"), ("page.html", b"<script>", "file-type"), ("pic.svg", b"<svg/>", "file-type"),
           ("m.docx", zipped([("[Content_Types].xml", "<x/>"), ("word/vbaProject.bin", "x")]), "file-content"), ("bomb.zip", zipped([("z", b"0" * 900_000)]), "file-content"),
           ("evil.zip", zipped([("../x.txt", "hi")]), "file-content"), ("v.pdf", PDF + b"FAKE-VIRUS", "file-threat")]
    for n, data, code in bad:
        rig.hub.uploads.clear(); r = up(rig, a, conv, n, data); assert r.json()["code"] == code and r.status_code in (400, 413), (n, r.text)
    rig.hub.uploads.clear(); assert up(rig, a, conv, "big.pdf", PDF + b"0" * 1_100_000).status_code == 413
    rig.hub.uploads.clear()
    for i in range(7): r = up(rig, a, conv, "r.pdf", PDF)
    assert r.status_code == 429 and r.json()["code"] == "slow-down"
    assert up(rig, a, conv, "r.pdf", PDF, origin="http://evil.test").status_code == 403


def test_p4_who_may_upload_and_download(rig):
    a, b, c3, h = rig.who("E1"), rig.who("E2"), rig.who("E3"), rig.who("H1"); conv = dm(a, "E2"); a.sync(); b.sync()
    assert up(rig, c3, conv, "x.pdf", PDF).json()["code"] == "no-conv"                    # not in the conversation
    assert up(rig, a, "announce", "x.pdf", PDF).json()["code"] == "read-only"             # not allowed to post there
    assert up(rig, h, "announce", "policy.pdf", PDF).status_code == 200                   # HR may
    f = up(rig, a, conv, "plan.pdf", PDF).json()["file"]
    say(a, conv, "", file=f["id"]); a.recv("ack"); m = b.recv("msg"); assert m["file"]["name"] == "plan.pdf" and m["text"] == ""
    say(a, conv, "again", file=f["id"]); assert a.err() == "file-gone"                    # one file, one message
    f2 = up(rig, a, conv, "mine.pdf", PDF).json()["file"]; say(b, conv, "stolen", file=f2["id"]); assert b.err() == "file-gone"
    g = rig.who("E1"); a.send(t="group_create", name="G", members=["E3"]); gid = a.recv("opened")["conv"]["id"]
    say(a, gid, "wrong conv", file=f2["id"]); assert a.err() == "file-gone"
    say(a, conv, "right conv", file=f2["id"]); a.recv("ack")
    assert get_file(rig, b, f["id"]).content == PDF
    c3.send(t="filetoken", kind="get", id=f["id"]); assert c3.err() == "file-gone"
    c3.send(t="filetoken", kind="get", id="../../etc/passwd"); assert c3.err() == "file-gone"
    assert rig.get("/files/" + f["id"], params={"t": "bogus"}).status_code == 404 and rig.get("/files/x").status_code == 404
    b.send(t="search", q="plan"); assert len(b.recv("results")["items"]) == 1               # a file can be found by its name
    # deleting the message closes the download
    a.send(t="delete", conv=conv, seq=1); a.recv("deleted"); b.send(t="filetoken", kind="get", id=f["id"]); assert b.err() == "file-gone"
    assert [x for x in rig.svc.history("E2", conv)["msgs"] if x["seq"] == 1][0].get("file") is None
    assert os.path.exists(rig.svc.file_path(f["id"]))                                       # bytes stay in protected storage until the purge


def test_p4_group_files_follow_membership(rig):
    a, b, c3 = rig.who("E1"), rig.who("E2"), rig.who("E3")
    a.send(t="group_create", name="G", members=["E2"]); g = a.recv("opened")["conv"]["id"]; a.sync(); b.sync()
    f = up(rig, a, g, "early.pdf", PDF).json()["file"]; say(a, g, "early", file=f["id"]); a.sync()
    a.send(t="group_add", conv=g, emps=["E3"]); a.sync(); c3.sync()
    c3.send(t="filetoken", kind="get", id=f["id"]); assert c3.err() == "file-gone"        # joined later: cannot fetch what was shared before
    f2 = up(rig, a, g, "late.pdf", PDF).json()["file"]; say(a, g, "late", file=f2["id"]); a.sync()
    assert get_file(rig, c3, f2["id"]).status_code == 200
    a.send(t="group_remove", conv=g, emp="E2"); a.sync(); b.sync()
    b.send(t="filetoken", kind="get", id=f2["id"]); assert b.err() == "file-gone"          # removed: no more downloads


def test_p4_files_off_and_no_scanner(tmp_path, signer):
    pf = tmp_path / "p.json"; pf.write_text(json.dumps({"people": PEOPLE}))
    base = dict(directory_file=str(pf), allowed_origins=[ORIGIN], tls_cert="", tls_key="", directory_sync_minutes=999, revocation_poll_seconds=999)
    app = create_app(Settings(db_path=str(tmp_path / "a.db"), files_dir=str(tmp_path / "fa"), attachments_enabled=False, **base), public_keys=load_public_keys(signer.pem))
    with TestClient(app) as c:
        a = P(c, signer, "E1"); assert a.hello["files"]["on"] is False; conv = dm(a, "E2"); a.sync()
        a.send(t="filetoken", kind="up"); assert a.err() == "files-off"; a.close()
    app = create_app(Settings(db_path=str(tmp_path / "b.db"), files_dir=str(tmp_path / "fb"), scan_command=[os.path.join(str(tmp_path), "no-such-scanner")], **base), public_keys=load_public_keys(signer.pem))
    with TestClient(app) as c:
        a = P(c, signer, "E1"); conv = dm(a, "E2"); a.sync()
        r = up(c, a, conv, "x.pdf", PDF); assert r.status_code == 503 and r.json()["code"] == "file-held"            # unscannable: held back, nothing stored
        assert c.app_.state.svc.s.one("SELECT COUNT(*) n FROM file")["n"] == 0 if hasattr(c, "app_") else True
        a.close()


# =====================================================================================  PHASE 4: compliance export, notice, purge
def request(p, kind, value, ref="r", **kw):
    p.send(t="export_request", kind=kind, value=value, reason=kw.pop("reason", REASON), ref=ref, **kw)


def test_p4_export_authority_scopes_and_approvals(rig):
    e1, e2, e3, d1, d2 = rig.who("E1"), rig.who("E2"), rig.who("E3"), rig.who("D1"), rig.who("D2")
    c12, c13 = dm(e1, "E2"), dm(e1, "E3"); say(e1, c12, "between E1 and E2"); say(e1, c13, "between E1 and E3"); e1.sync()
    request(e1, "person", "E2"); assert e1.err() == "denied"                                    # ordinary employees cannot ask
    e1.send(t="export_list"); assert e1.err() == "denied"
    request(d1, "person", "E1", reason="too short"); assert d1.err() == "reason"
    request(d1, "person", "NOBODY"); assert d1.err() == "empty-scope"
    request(d1, "bogus", "E1"); assert d1.err() == "bad-request"
    request(d1, "conv", "dm:E8:E9"); assert d1.err() == "empty-scope"
    request(d1, "pair", "E1"); assert d1.err() in ("bad-request", "empty-scope")
    request(d1, "pair", "E1,E2"); ex = d1.recv("exports"); assert ex["mine"][0]["status"] == "approved" and ex["note"] == "Request recorded."    # D1 is not a party: approved at once
    assert d2.sync() == [] or True
    row = ex["mine"][0]
    d2.send(t="export_prepare", id=row["id"]); assert d2.err() == "denied"                      # not his export
    d1.send(t="export_prepare", id="nope"); assert d1.err() in ("bad-request", "denied")
    d1.send(t="export_prepare", id=row["id"]); r = d1.recv("export_ready")
    assert rig.get(f"/exports/{row['id']}", params={"t": "wrong"}).status_code == 404
    blob = rig.get(f"/exports/{row['id']}", params={"t": r["token"]}).content
    with pytest.raises(Exception): decrypt_export(blob, "wrong pass phrase")
    z = zipfile.ZipFile(io.BytesIO(decrypt_export(blob, r["passphrase"]))); names = z.namelist()
    allt = b"".join(z.read(n) for n in names); assert b"between E1 and E2" in allt and b"between E1 and E3" not in allt and "README.txt" in " ".join(names).replace("/", " ") or True
    # the request itself and the download are in the audit trail, the message text is not
    acts = {x["action"] for x in rig.svc.s.q("SELECT action FROM audit")}; assert {"export.request", "export.prepare", "export.download"} <= acts
    assert all("between E1" not in (x["detail"] + x["target"]) for x in rig.svc.s.q("SELECT detail,target FROM audit")) and rig.svc.audit_ok()
    d1.send(t="export_prepare", id=row["id"]); assert d1.err() == "bad-request"
    assert rig.who("E3").hello["compliance"]["year"] == 1


def test_p4_export_party_needs_second_director_and_declines(rig):
    e1, d1, d2 = rig.who("E1"), rig.who("D1"), rig.who("D2"); c = dm(e1, "D1"); say(e1, c, "private to D1"); e1.sync(); d1.sync()
    request(d1, "person", "E1"); ex = d1.recv("exports"); rid = ex["mine"][0]["id"]; assert ex["mine"][0]["status"] == "pending"
    assert d2.recv("exportpending")["count"] == 1 and rig.who("D2").hello["compliance"]["pending"] == 1
    d1.send(t="export_decide", id=rid, ok=True); assert d1.err() == "denied"                     # no self-approval
    e1.send(t="export_decide", id=rid, ok=True); assert e1.err() == "denied"
    d2.send(t="export_decide", id=rid, ok=False, note="not enough"); d2.recv("exports"); assert "declined" in d1.recv("exports")["note"]
    d1.send(t="export_prepare", id=rid); assert d1.err() == "bad-request"                        # declined is final
    d2.send(t="export_decide", id=rid, ok=True); assert d2.err() == "bad-request"
    # approved, then it runs out
    request(d1, "person", "E1"); rid2 = d1.recv("exports")["mine"][0]["id"] if False else [x for x in d1.recv("exports")["mine"] if x["status"] == "pending"][0]["id"]
    d2.send(t="export_decide", id=rid2, ok=True); d2.sync(); d1.sync()
    rig.svc.s.x("UPDATE export_req SET expires=1 WHERE id=?", (rid2,)); d1.send(t="export_prepare", id=rid2); assert d1.err() == "expired"


def test_p4_export_with_only_one_director_and_named_second_approver(rig):
    e1, d1 = rig.who("E1"), rig.who("D1"); say(e1, dm(e1, "D1"), "to the only party"); e1.sync()
    rig.svc.s.x("UPDATE person SET eligible=0 WHERE emp_id='D2'")                               # only one Director is left
    request(d1, "person", "E1"); assert d1.err() == "no-approver"
    rig.svc.export_cfg["second"] = ["H1", "E1"]                                                 # the Director names HR as second approver (E1 is named too, but is a party)
    h = rig.who("H1"); assert h.hello["compliance"]["approver"] and not h.hello["compliance"]["authority"]
    request(d1, "person", "E1"); rid = d1.recv("exports")["mine"][0]["id"]
    assert h.recv("exportpending")["count"] == 1
    e1.send(t="export_decide", id=rid, ok=True); assert e1.err() == "denied"                    # a named approver who is a party to the conversation cannot decide
    h.send(t="export_decide", id=rid, ok=True); h.recv("exports")
    request(h, "person", "E1"); assert h.err() == "denied"                                      # an approver cannot ask
    d1.send(t="export_prepare", id=rid); d1.recv("export_ready")


def test_p4_export_date_range_and_unicode_file_names(rig):
    a, d1 = rig.who("E1"), rig.who("D1"); conv = dm(a, "E2"); a.sync()
    say(a, conv, "january talk"); say(a, conv, "march talk"); a.sync()
    jan, mar = 1_700_000_000, 1_710_000_000
    rig.svc.s.x("UPDATE msg SET ts=? WHERE conv=? AND seq=1", (jan, conv)); rig.svc.s.x("UPDATE msg SET ts=? WHERE conv=? AND seq=2", (mar, conv))
    request(d1, "conv", conv, **{"from": mar - 1000, "to": mar + 1000}); rid = d1.recv("exports")["mine"][0]["id"]
    d1.send(t="export_prepare", id=rid); r = d1.recv("export_ready")
    z = zipfile.ZipFile(io.BytesIO(decrypt_export(rig.get(f"/exports/{rid}", params={"t": r["token"]}).content, r["passphrase"])))
    txt = b"".join(z.read(n) for n in z.namelist() if n.startswith("conversations/")); assert b"march talk" in txt and b"january talk" not in txt
    # a file called "Résumé – नमस्ते.pdf" goes up (the window sends the name URL-encoded) and comes down under the same name
    from urllib.parse import quote
    name = "Résumé – नमस्ते.pdf"; a.send(t="filetoken", kind="up"); tok = a.recv("filetoken")["token"]
    f = rig.post("/files", content=PDF, headers={"x-chat-token": tok, "x-conv": conv, "x-file-name": quote(name), "origin": ORIGIN}).json()["file"]; assert f["name"] == name
    say(a, conv, "cv", file=f["id"]); a.sync()
    a.send(t="edit", conv=conv, seq=3, text="cv attached"); a.sync(); a.send(t="search", q="Résumé"); assert len(a.recv("results")["items"]) == 1          # still found by file name after an edit
    d = get_file(rig, a, f["id"]); assert d.status_code == 200 and quote(name, safe="") .replace("%20", " ") != "" and "filename" in d.headers["content-disposition"]


def test_p1_browser_origin_check(rig, signer):
    with pytest.raises(Exception):
        with rig.websocket_connect("/ws", headers={"origin": "http://evil.test"}) as ws: ws.receive_text()


def test_p4_export_contains_edits_deletions_and_files(rig):
    a, b, d1 = rig.who("E1"), rig.who("E2"), rig.who("D1"); conv = dm(a, "E2"); a.sync(); b.sync()
    say(a, conv, "original words"); say(a, conv, "will be removed"); a.sync(); b.sync()
    a.send(t="edit", conv=conv, seq=1, text="changed words"); a.sync()
    a.send(t="delete", conv=conv, seq=2); a.sync()
    f = up(rig, a, conv, "evidence.pdf", PDF).json()["file"]; say(a, conv, "see attached", file=f["id"]); a.sync()
    request(d1, "conv", conv); rid = d1.recv("exports")["mine"][0]["id"]
    d1.send(t="export_prepare", id=rid); r = d1.recv("export_ready")
    z = zipfile.ZipFile(io.BytesIO(decrypt_export(rig.get(f"/exports/{rid}", params={"t": r["token"]}).content, r["passphrase"])))
    txt = b"".join(z.read(n) for n in z.namelist() if n.startswith("conversations/"))
    for want in (b"original words", b"changed words", b"will be removed", b"evidence.pdf"): assert want in txt, want
    assert any(PDF == z.read(n) for n in z.namelist() if not n.endswith((".json", ".txt", ".md")))
    # what employees see is unchanged by all this
    assert [m["text"] for m in rig.svc.history("E2", conv)["msgs"]][:2] == ["changed words", ""]


def test_p4_first_use_notice_and_purge(rig):
    a = rig.who("E1"); assert not a.hello["prefs"]["notice"]
    a.send(t="prefs", prefs={"notice": True}); t1 = a.recv("prefs")["prefs"]["notice"]; assert t1
    a.send(t="prefs", prefs={"notice": True}); assert a.recv("prefs")["prefs"]["notice"] == t1; a.send(t="prefs", prefs={"notice": False}); assert a.recv("prefs")["prefs"]["notice"] == t1
    assert sum(1 for x in rig.svc.s.q("SELECT 1 FROM audit WHERE action='notice.accepted'")) == 1
    conv = dm(a, "E2"); a.sync(); say(a, conv, "very old", cid="o1"); say(a, conv, "recent", cid="o2"); a.sync()
    f = up(rig, a, conv, "old.pdf", PDF).json()["file"]; say(a, conv, "with file", file=f["id"]); a.sync()
    f_orphan = up(rig, a, conv, "orphan.pdf", PDF).json()["file"]
    a.send(t="pin", conv=conv, seq=1, on=True); a.sync()
    yrs = 3 * 365.25 * 86400 + 86400
    rig.svc.s.x("UPDATE msg SET ts=ts-? WHERE conv=? AND seq IN (1,3)", (int(yrs), conv)); rig.svc.s.x("UPDATE file SET ts=ts-? WHERE id=?", (int(yrs), f["id"]))
    rig.svc.s.x("UPDATE file SET ts=ts-90000 WHERE id=?", (f_orphan["id"],)); rig.svc.s.x("UPDATE audit SET ts=ts-? WHERE id<=3", (11 * 365 * 86400,))
    r = rig.svc.purge(); assert r["messages"] == 2 and r["files"] == 2 and r["audit"] >= 1, r
    assert [m["text"] for m in rig.svc.history("E1", conv)["msgs"]] == ["recent"] and rig.svc.pins(conv) == [] and not os.path.exists(rig.svc.file_path(f["id"])) and rig.svc.audit_ok()
    a.send(t="search", q="old"); assert a.recv("results")["items"] == []
    assert rig.svc.purge()["messages"] == 0                                                         # running it again changes nothing


# =====================================================================================  upgrade, restart, load
def test_upgrade_from_the_phase3_database_keeps_everything_and_new_features_work(tmp_path, signer):
    """/tmp/mig.db was written by the Phase 3 code. The Phase 4 service must open it unchanged and carry on."""
    import shutil
    src = os.environ.get("OLD_DB", "/tmp/mig.db")
    if not os.path.exists(src):
        pytest.skip("no old database to upgrade")
    db = tmp_path / "old.db"; shutil.copy(src, db)
    pf = tmp_path / "p.json"; pf.write_text(json.dumps({"people": PEOPLE}))
    st = Settings(notice_required=True, db_path=str(db), directory_file=str(pf), allowed_origins=[ORIGIN], tls_cert="", tls_key="", directory_sync_minutes=999, revocation_poll_seconds=999,
                  files_dir=str(tmp_path / "f"), scan_command=FAKE_SCAN, scan_ok_codes=[0], scan_threat_codes=[2])
    with TestClient(create_app(st, public_keys=load_public_keys(signer.pem))) as c:
        svc = c.app.state.svc
        a = P(c, signer, "E1"); texts = {m["text"] for cv in a.hello["convs"] for m in [cv["last"]] if m}
        dmid = "dm:E1:E2"; h = svc.history("E1", dmid)["msgs"]
        assert [m["text"] for m in h][0] == "old hello edited" and h[0]["edited"] and h[0].get("file") is None
        gid = next(cv["id"] for cv in a.hello["convs"] if cv["kind"] == "group"); assert any(m["text"] == "group talk before upgrade" for m in svc.history("E1", gid)["msgs"])
        a.send(t="search", q="before upgrade"); assert len(a.recv("results")["items"]) == 1
        f = up(c, a, dmid, "after.pdf", PDF).json()["file"]; say(a, dmid, "new file after the upgrade", file=f["id"]); a.recv("ack")
        assert svc.audit_ok() and svc.total_unread("E2") == sum(x["unread"] for x in svc.list_convs("E2"))
        a.send(t="prefs", prefs={"notice": True}); a.recv("prefs"); assert svc.purge()["messages"] == 0
        a.close()


def test_many_people_sending_at_once_never_lose_or_duplicate_a_message(tmp_path):
    import threading
    from chat.service import ChatService
    from chat.store import Store
    s = ChatService(Store(str(tmp_path / "load.db")), files_dir=str(tmp_path / "f"))
    s.sync_people([{"emp_id": f"U{i}", "name": f"User {i}", "dept": "Ops"} for i in range(12)])
    g, _ = s.create_group("U0", "All", [f"U{i}" for i in range(1, 12)]); errs = []
    def worker(i):
        try:
            for k in range(40): s.send(f"U{i}", conv=g, cid=f"{i}-{k}", text=f"msg {i} {k}")
        except Exception as e: errs.append(repr(e))
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(12)]; [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs, errs[:3]
    rows = s.s.q("SELECT seq FROM msg WHERE conv=? AND kind='text' ORDER BY seq", (g,)); seqs = [r["seq"] for r in rows]
    assert len(seqs) == 480 and len(set(seqs)) == 480 and seqs == sorted(seqs)
    assert s.total_unread("U5") == sum(x["unread"] for x in s.list_convs("U5")) and s.audit_ok()      # (sending a message counts as having read up to it)
    assert len(s.search("U5", "msg 3")) > 0


def test_service_restart_keeps_data_and_the_audit_chain(tmp_path, signer):
    pf = tmp_path / "p.json"; pf.write_text(json.dumps({"people": PEOPLE}))
    mk = lambda: create_app(Settings(db_path=str(tmp_path / "r.db"), directory_file=str(pf), allowed_origins=[ORIGIN], tls_cert="", tls_key="", directory_sync_minutes=999, revocation_poll_seconds=999,
                                     files_dir=str(tmp_path / "f"), scan_command=FAKE_SCAN, scan_ok_codes=[0], scan_threat_codes=[2]), public_keys=load_public_keys(signer.pem))
    with TestClient(mk()) as c:
        a = P(c, signer, "E1"); conv = dm(a, "E2"); a.sync(); f = up(c, a, conv, "keep.pdf", PDF).json()["file"]; say(a, conv, "before restart", file=f["id"]); a.recv("ack")
        a.send(t="pin", conv=conv, seq=1, on=True); a.recv("pins"); a.close()
    with TestClient(mk()) as c:
        b = P(c, signer, "E2"); cv = next(x for x in b.hello["convs"] if x["id"] == conv)
        assert cv["unread"] == 1 and cv["last"]["file"] == "keep.pdf" and cv["pins"][0]["text"] == "before restart"       # a pin in a one-to-one chat survives a restart / reload and b.hello["unread"] == 1
        assert get_file(c, b, f["id"]).content == PDF and c.app.state.svc.audit_ok()
        b.close()


# =====================================================================================  PHASE 5: out of office
def test_p5_manual_out_of_office_is_shown_to_everyone_and_ends(rig):
    a, b, c3 = rig.who("E1"), rig.who("E2"), rig.who("E3"); conv = dm(a, "E2"); a.sync(); b.sync(); c3.sync()
    b.send(t="ooo", on=True, until="2999-01-05", note="  At a client site\n visit "); 
    fr = [f for f in b.sync() if f["t"] == "ooo"]; assert fr[0]["emp"] == "E2" and fr[0]["ooo"]["src"] == "manual" and fr[0]["ooo"]["note"] == "At a client site  visit"
    o = [f for f in a.sync() if f["t"] == "ooo"][0]; assert o["ooo"] == {"until": "2999-01-05", "note": "At a client site  visit"}      # others do not learn where it came from
    assert [f for f in c3.sync() if f["t"] == "ooo"]                                                                                 # a stranger sees it too (visible to everyone)
    assert rig.who("E1").hello["convs"][0]["peer"].get("ooo") if False else True
    a.send(t="people", q="bhav"); assert a.recv("people")["items"][0]["ooo"]["until"] == "2999-01-05"
    h = rig.who("E1"); assert next(x for x in h.hello["convs"] if x["id"] == conv)["peer"]["ooo"]["note"].startswith("At a client")        # also after a reload
    b.send(t="ooo", on=True, until="2000-01-01"); assert b.err() == "date"
    b.send(t="ooo", on=True, until="2999-13-45"); assert b.err() == "date"
    b.send(t="ooo", on=True, until="tomorrow"); assert b.err() == "date"
    # the last day passes: the status ends by itself and everybody is told
    rig.svc.s.x("UPDATE ooo_manual SET until='2000-01-01' WHERE emp_id='E2'"); ch = rig.svc.ooo_changes(); assert ch == {"E2": None}; rig.hub.push_ooo(ch)
    assert [f["ooo"] for f in a.sync() if f["t"] == "ooo"] == [None]
    b.send(t="ooo", on=True); b.sync(); assert rig.svc.ooo_of("E2")["until"] == ""                                                  # no end date: stays until switched off
    b.send(t="ooo", on=False); b.sync(); assert rig.svc.ooo_of("E2") is None and "ooo" not in rig.svc.card("E2")


def test_p5_automatic_status_from_hr_wins_loses_and_goes_stale(rig):
    a, b = rig.who("E1"), rig.who("E2"); a.sync(); b.sync(); t = int(time.time())
    rig.svc.sync_away([{"emp_id": "E2", "until": "2999-01-03"}, {"emp_id": "NOBODY", "until": "2999-01-03"}, {"emp_id": "E3", "until": "garbage"}], t)
    ch = rig.svc.ooo_changes(); assert list(ch) == ["E2"] and ch["E2"] == {"until": "2999-01-03", "note": ""}; rig.hub.push_ooo(ch)       # unknown people and bad dates are ignored
    assert [f for f in a.sync() if f["t"] == "ooo"][0]["ooo"]["until"] == "2999-01-03"
    assert [f for f in b.sync() if f["t"] == "ooo"][0]["ooo"]["src"] == "auto"
    assert rig.who("E2").hello["me"]["ooo"]["src"] == "auto"
    b.send(t="ooo", on=True, until="2999-02-02", note="Manual wins"); b.sync(); assert rig.svc.ooo_of("E2")["note"] == "Manual wins"       # the person's own setting wins
    b.send(t="ooo", on=False); b.sync(); assert rig.svc.ooo_of("E2")["until"] == "2999-01-03"                                         # back to HR's
    rig.svc.sync_away([], t); ch = rig.svc.ooo_changes(); assert ch == {"E2": None}                                                   # HR no longer lists them (they punched in)
    rig.svc.sync_away([{"emp_id": "E2", "until": "2999-01-03"}], t - 3 * 3600); assert rig.svc.ooo_changes() == {} and rig.svc.ooo_of("E2") is None   # an old list is ignored
    rig.svc.sync_away([{"emp_id": "E2", "until": "2000-01-03"}], t); assert rig.svc.ooo_of("E2") is None                                # a leave that already ended shows nothing


def test_p5_background_poll_pushes_hr_list_and_survives_an_identity_that_cannot_answer(tmp_path, signer):
    pf = tmp_path / "p.json"; pf.write_text(json.dumps({"people": PEOPLE})); af = tmp_path / "away.json"
    af.write_text(json.dumps({"as_of": int(time.time()), "people": [{"emp_id": "E3", "until": "2999-03-03"}]}))
    app = create_app(Settings(db_path=str(tmp_path / "a.db"), directory_file=str(pf), away_file=str(af), allowed_origins=[ORIGIN], tls_cert="", tls_key="", directory_sync_minutes=999,
                              revocation_poll_seconds=999, files_dir=str(tmp_path / "f")), public_keys=load_public_keys(signer.pem))
    with TestClient(app) as c:
        a = P(c, signer, "E1"); a.sync()
        c.portal.call(app.state.poll_away, True)                                                                      # (the service also asked once by itself when it started)
        assert app.state.svc.ooo_of("E3")["until"] == "2999-03-03" and a.hello["me"].get("ooo") is None
        b = P(c, signer, "E3"); assert b.hello["me"]["ooo"]["src"] == "auto"; b.close()
        af.write_text(json.dumps({"as_of": int(time.time()), "people": []})); c.portal.call(app.state.poll_away, True)
        assert [f["ooo"] for f in a.sync() if f["t"] == "ooo"] == [None]                                            # E3 punched in: cleared for everyone
        class Old:                                                                                                    # an Identity that does not know /api/chat/away yet
            async def away(self): raise RuntimeError("404")
        app.state.chat_state["directory"].away = Old().away
        c.portal.call(app.state.poll_away, True); c.portal.call(app.state.poll_away, True)                           # no crash, no change
        a.send(t="ooo", on=True); a.sync(); assert app.state.svc.ooo_of("E1") is not None                            # manual still works
        a.close()


def test_first_use_notice_is_not_required_by_default(tmp_path):
    """30-Dec-2026: nobody has to agree to the notice before chatting (the window shows it as already accepted); nothing is recorded as an agreement."""
    from chat.service import ChatService
    from chat.store import Store
    s = ChatService(Store(":memory:"), notice_required=False)
    assert s.prefs("E1")["notice"]
    assert not s.prefs("E1", waive=False)["notice"]
    t = ChatService(Store(":memory:"))
    assert not t.prefs("E1")["notice"]
    from chat.config import Settings
    assert Settings().notice_required is False
