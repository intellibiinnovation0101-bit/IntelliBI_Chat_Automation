"""Phase 3 rules: groups, department groups, announcements, edit, delete, pins, mentions. Fictional people; no network."""
import json
import sqlite3

import pytest

from chat import service as S
from chat.service import ChatError, ChatService
from chat.store import Store

PEOPLE = [
    {"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor"},
    {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive"},
    {"emp_id": "E3", "name": "Chitra Nair", "dept": "Sales", "desig": "Lead"},
    {"emp_id": "E4", "name": "Dev Patel", "dept": "Ops", "desig": "Managing Director"},
    {"emp_id": "E5", "name": "Esha Kulkarni", "dept": "Sales", "desig": "Counsellor"},
]


@pytest.fixture()
def svc():
    s = ChatService(Store(":memory:"))
    s.sync_people(PEOPLE)
    return s


@pytest.fixture()
def clock(monkeypatch):
    t = {"v": 1_800_000_000}
    monkeypatch.setattr(S, "now", lambda: t["v"])
    return t


def code(fn, *a, **k):
    with pytest.raises(ChatError) as e:
        fn(*a, **k)
    return e.value.code


def test_announcements_and_department_groups_are_made_from_the_directory(svc):
    ids = {c["id"]: c for c in svc.list_convs("E1")}
    assert set(ids) == {"announce", "d:sales"}                      # Sales has three people; HR and Ops have one each, so no group for them
    assert ids["announce"]["peer"]["name"] == "Announcements" and ids["d:sales"]["peer"]["name"] == "Sales"
    assert [c["id"] for c in svc.list_convs("E2")] == ["announce"]
    svc.sync_people(PEOPLE + [{"emp_id": "E6", "name": "Farah Khan", "dept": "HR", "desig": "Executive"}])
    assert {c["id"] for c in svc.list_convs("E2")} == {"announce", "d:hr"} and "d:hr" in {c["id"] for c in svc.list_convs("E6")}
    svc.sync_people([p for p in PEOPLE if p["emp_id"] != "E5"])      # a leaver is taken out of both
    assert not any(c["id"] in ("announce", "d:sales") for c in svc.list_convs("E5"))
    assert svc.audit_ok()


def test_only_hr_and_directors_can_post_announcements(svc):
    assert svc.can_announce("E2") and svc.can_announce("E4") and not svc.can_announce("E1")
    assert code(svc.send, "E1", conv="announce", cid="a", text="hello all") == "read-only"
    m, new = svc.send("E2", conv="announce", cid="a", text="Holiday on Friday", mentions=["E1"])
    assert new and m["seq"] == 1 and "mentions" not in m                                             # nobody is "mentioned" in an announcement
    assert svc.list_convs("E1")[0]["unread"] == 1 and svc.list_convs("E1")[0]["can_post"] is False
    assert svc.s.one("SELECT COUNT(*) n FROM audit WHERE action='announce.post'")["n"] == 1
    assert "Holiday" not in json.dumps([dict(r) for r in svc.s.q("SELECT * FROM audit")])


def test_group_create_rules_system_line_and_unread(svc):
    assert code(svc.create_group, "E1", "", ["E2"]) == "name"
    assert code(svc.create_group, "E1", "Team", []) == "members"
    assert code(svc.create_group, "E1", "Team", ["E2", "NOPE"]) == "recipient"
    svc.group_max = 3
    assert code(svc.create_group, "E1", "Team", ["E2", "E3", "E4"]) == "too-many"
    svc.group_max = 50
    cid, msgs = svc.create_group("E1", "  Launch team  ", ["E2", "E3", "E2"])
    assert msgs[0]["sys"] and msgs[0]["text"] == "Asha created the group"
    v = {c["id"]: c for c in svc.list_convs("E2")}[cid]
    assert v["peer"]["name"] == "Launch team" and v["kind"] == "group" and v["unread"] == 0 and v["role"] == "member" and len(v["members"]) == 3
    m, _ = svc.send("E2", conv=cid, cid="x", text="hi team")
    assert {c["id"]: c for c in svc.list_convs("E1")}[cid]["unread"] == 1                           # the system line is not unread, the message is
    assert svc.audit_ok()


def test_group_membership_changes_history_and_admins(svc):
    cid, _ = svc.create_group("E1", "Launch", ["E2", "E3"])
    svc.send("E2", conv=cid, cid="1", text="before E4 joined")
    assert code(svc.add_members, "E2", cid, ["E4"]) == "denied"                                      # only an admin adds people
    new, msgs = svc.add_members("E1", cid, ["E4"])
    assert new == ["E4"] and msgs[0]["text"] == "Asha added Dev"
    texts = [m["text"] for m in svc.history("E4", cid)["msgs"]]
    assert texts == ["Asha added Dev"] and svc.since("E4", cid, 0)[0]["text"] == "Asha added Dev"     # a new member sees the group from now on
    assert svc.search("E4", "before")[0:0] == [] and svc.search("E4", "before") == []
    assert [m["text"] for m in svc.history("E2", cid)["msgs"]][-2] == "before E4 joined"
    assert code(svc.remove_member, "E1", cid, "E1") == "members"
    svc.remove_member("E1", cid, "E3")
    assert not svc.is_member(cid, "E3") and code(svc.send, "E3", conv=cid, cid="z", text="still here?") == "no-conv"
    svc.leave_group("E1", cid)                                                                       # the only admin leaves: someone else becomes admin
    assert svc.role_of(cid, "E2") == "admin"
    assert code(svc.leave_group, "E1", cid) == "denied"
    svc.rename_group("E2", cid, "Launch 2027")
    assert {c["id"]: c for c in svc.list_convs("E4")}[cid]["peer"]["name"] == "Launch 2027"
    assert svc.set_admin("E2", cid, "E4", True) == [] and svc.role_of(cid, "E4") == "admin"
    assert code(svc.leave_group, "E2", "d:sales") == "denied"                                        # department groups cannot be left
    assert svc.audit_ok()


def test_group_ticks_mean_everybody(svc):
    cid, _ = svc.create_group("E1", "T", ["E2", "E3"])
    svc.send("E1", conv=cid, cid="1", text="hello")
    v = lambda: {c["id"]: c for c in svc.list_convs("E1")}[cid]
    assert v()["peer_read"] < 2
    svc.mark_read("E2", cid, 2)
    assert v()["peer_read"] < 2                                                                       # E3 has not read it yet
    svc.mark_read("E3", cid, 2)
    assert v()["peer_read"] == 2 and svc.others_min(cid, "E1", "read_seq") == 2


def test_edit_window_owner_only_and_earlier_text_is_kept_hidden(svc, clock):
    m, _ = svc.send("E1", to="E2", cid="1", text="meet at 4")
    conv = m["conv"]
    assert code(svc.edit_message, "E2", conv, 1, "no") == "denied"
    assert code(svc.edit_message, "E1", conv, 1, "meet at 4") == "same"
    clock["v"] += 14 * 60
    e = svc.edit_message("E1", conv, 1, "meet at 5")
    assert e["text"] == "meet at 5" and e["edited"] == clock["v"]
    assert svc.search("E2", "5")[0]["text"] == "meet at 5" and svc.search("E2", "4") == []            # search follows the edit
    assert json.loads(svc.s.one("SELECT prev FROM msg WHERE id=?", (m["id"],))["prev"])[0]["t"] == "meet at 4"   # kept for the authorised export, shown nowhere
    assert "meet at 4" not in json.dumps(svc.history("E2", conv)) and "meet at 4" not in json.dumps(svc.search("E2", "meet"))
    clock["v"] += 2 * 60
    assert code(svc.edit_message, "E1", conv, 1, "meet at 6") == "too-late"                           # 16 minutes after sending
    assert "meet at" not in json.dumps([dict(r) for r in svc.s.q("SELECT * FROM audit")])


def test_delete_for_everyone_marker_protected_text_and_audit(svc, clock):
    m, _ = svc.send("E1", to="E2", cid="1", text="wrong chat, sorry")
    conv = m["conv"]
    assert code(svc.delete_message, "E2", conv, 1) == "denied"
    r = svc.delete_message("E1", conv, 1)
    assert r["deleted"] == clock["v"]
    for who in ("E1", "E2"):
        h = svc.history(who, conv)["msgs"][0]
        assert h["deleted"] and h["text"] == "" and "wrong chat" not in json.dumps(h)
    assert svc.search("E2", "wrong") == [] and {c["id"]: c for c in svc.list_convs("E2")}[conv]["unread"] == 0
    assert svc.s.one("SELECT text FROM msg WHERE id=?", (m["id"],))["text"] == "wrong chat, sorry"   # protected storage keeps it for the authorised export
    assert code(svc.edit_message, "E1", conv, 1, "x") == "deleted" and code(svc.delete_message, "E1", conv, 1) == "deleted"
    assert svc.s.one("SELECT COUNT(*) n FROM audit WHERE action='msg.delete'")["n"] == 1
    m2, _ = svc.send("E1", conv=conv, cid="2", text="old one")
    clock["v"] += 24 * 3600 + 1
    assert code(svc.delete_message, "E1", conv, m2["seq"]) == "too-late"
    assert svc.audit_ok()


def test_pins_limit_permissions_and_deleted_messages_unpin(svc):
    cid, _ = svc.create_group("E1", "P", ["E2"])
    seqs = [svc.send("E1", conv=cid, cid=str(i), text=f"point {i}")[0]["seq"] for i in range(7)]
    assert code(svc.set_pin, "E2", cid, seqs[0], True) == "denied"                                    # in a group, admins pin
    for s_ in seqs[:5]:
        svc.set_pin("E1", cid, s_, True)
    assert code(svc.set_pin, "E1", cid, seqs[5], True) == "too-many"
    assert len(svc.pins(cid)) == 5
    svc.delete_message("E1", cid, seqs[0])
    assert len(svc.pins(cid)) == 4
    svc.set_pin("E1", cid, seqs[1], False)
    assert [p["seq"] for p in svc.pins(cid)] == seqs[2:5]
    dm, _ = svc.send("E1", to="E2", cid="d", text="a note")
    assert svc.set_pin("E2", dm["conv"], 1, True)[0]["text"] == "a note"                              # either person may pin in a one-to-one chat
    assert code(svc.set_pin, "E1", "announce", 1, True) == "denied"


def test_mentions_only_for_people_in_the_conversation(svc):
    cid, _ = svc.create_group("E1", "M", ["E2"])
    m, _ = svc.send("E1", conv=cid, cid="1", text="@Bhavin and @Chitra", mentions=["E2", "E3", "E1", "E2"])
    assert m["mentions"] == ["E2"]
    assert svc.history("E2", cid)["msgs"][-1]["mentions"] == ["E2"]


def test_database_made_before_phase_3_is_upgraded_in_place(tmp_path):
    p = str(tmp_path / "old.db")
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE conv(id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'dm', created INTEGER NOT NULL, last_seq INTEGER NOT NULL DEFAULT 0, last_ts INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE member(conv TEXT NOT NULL, emp_id TEXT NOT NULL, read_seq INTEGER NOT NULL DEFAULT 0, delivered_seq INTEGER NOT NULL DEFAULT 0, mute INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(conv, emp_id));
    CREATE TABLE msg(id INTEGER PRIMARY KEY AUTOINCREMENT, conv TEXT NOT NULL, seq INTEGER NOT NULL, sender TEXT NOT NULL, cid TEXT NOT NULL, text TEXT NOT NULL, ts INTEGER NOT NULL, edited_ts INTEGER NOT NULL DEFAULT 0, del_ts INTEGER NOT NULL DEFAULT 0, UNIQUE(conv, seq), UNIQUE(conv, sender, cid));
    INSERT INTO conv(id,created,last_seq,last_ts) VALUES('dm:E1:E2',1,1,1); INSERT INTO member(conv,emp_id) VALUES('dm:E1:E2','E1'),('dm:E1:E2','E2');
    INSERT INTO msg(conv,seq,sender,cid,text,ts) VALUES('dm:E1:E2',1,'E1','c1','an old message',1);""")
    con.commit(); con.close()
    s = ChatService(Store(p)); s.sync_people(PEOPLE)
    assert s.history("E2", "dm:E1:E2")["msgs"][0]["text"] == "an old message"
    assert s.kind_of("dm:E1:E2") == "dm" and s.list_convs("E2")[0]["last"]["text"] == "an old message"
