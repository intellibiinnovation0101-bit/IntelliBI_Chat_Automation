import time
import pytest
from chat.service import ChatError, ChatService, dm_id
from chat.store import Store
from conftest import PEOPLE


@pytest.fixture()
def svc():
    s = ChatService(Store(":memory:"), max_text=50)
    s.sync_people(PEOPLE)
    return s


def test_dm_id_is_symmetric():
    assert dm_id("E2", "E1") == dm_id("E1", "E2") == "dm:E1:E2"


def test_send_numbers_messages_and_dedupes(svc):
    m1, n1 = svc.send("E1", to="E2", cid="a", text="hello")
    m2, n2 = svc.send("E2", conv=m1["conv"], cid="b", text="hi back")
    assert (m1["seq"], m2["seq"]) == (1, 2) and n1 and n2
    again, new = svc.send("E1", conv=m1["conv"], cid="a", text="hello")   # a retry after a lost connection
    assert not new and again["id"] == m1["id"]
    assert len(svc.history("E1", m1["conv"])["msgs"]) == 2


def test_unread_and_read_position(svc):
    m, _ = svc.send("E1", to="E2", cid="a", text="one")
    svc.send("E1", conv=m["conv"], cid="b", text="two")
    assert svc.unread_count("E2", m["conv"]) == 2 and svc.unread_count("E1", m["conv"]) == 0
    assert svc.total_unread("E2") == 2
    assert svc.mark_read("E2", m["conv"], 1) == 1
    assert svc.unread_count("E2", m["conv"]) == 1
    assert svc.mark_read("E2", m["conv"], 1) is None          # never moves back or repeats
    assert svc.mark_read("E2", m["conv"], 99) == 2            # clamped to the last message


def test_rules(svc):
    with pytest.raises(ChatError): svc.send("E1", to="E1", cid="a", text="x")
    with pytest.raises(ChatError): svc.send("E1", to="E2", cid="a", text="   ")
    with pytest.raises(ChatError): svc.send("E1", to="E2", cid="a", text="x" * 51)
    with pytest.raises(ChatError): svc.send("E1", to="NOPE", cid="a", text="x")
    m, _ = svc.send("E1", to="E2", cid="a", text="x")
    with pytest.raises(ChatError): svc.send("E3", conv=m["conv"], cid="z", text="intruder")   # not a member
    with pytest.raises(ChatError): svc.history("E3", m["conv"])


def test_revoked_person_cannot_send_or_receive(svc):
    m, _ = svc.send("E1", to="E2", cid="a", text="x")
    svc.revoke("E2")
    with pytest.raises(ChatError): svc.send("E2", conv=m["conv"], cid="b", text="y")
    with pytest.raises(ChatError): svc.send("E1", conv=m["conv"], cid="c", text="y")
    assert [p["id"] for p in svc.find_people("E1", "")] == ["E3"]


def test_directory_sync_drops_missing_people(svc):
    r = svc.sync_people(PEOPLE[:2])
    assert r["dropped"] == 1 and not svc.eligible("E3") and svc.eligible("E1")
    svc.sync_people(PEOPLE)                                    # comes back
    assert svc.eligible("E3")


def test_search_only_my_conversations(svc):
    a, _ = svc.send("E1", to="E2", cid="a", text="Invoice for the Pune batch")
    svc.send("E1", to="E3", cid="b", text="Private note about salary")
    assert [m["text"] for m in svc.search("E2", "invoice pun")] == ["Invoice for the Pune batch"]
    assert svc.search("E2", "salary") == []                    # not in E2's conversations
    assert len(svc.search("E3", "salary")) == 1
    assert svc.search("E1", 'x" OR * NEAR(') == []             # no FTS injection, no crash


def test_history_pages(svc):
    m, _ = svc.send("E1", to="E2", cid="c0", text="m0")
    for i in range(1, 7): svc.send("E1", conv=m["conv"], cid=f"c{i}", text=f"m{i}")
    h = svc.history("E2", m["conv"], limit=3)
    assert [x["text"] for x in h["msgs"]] == ["m4", "m5", "m6"] and h["more"]
    h2 = svc.history("E2", m["conv"], before=h["msgs"][0]["seq"], limit=10)
    assert [x["text"] for x in h2["msgs"]] == ["m0", "m1", "m2", "m3"] and not h2["more"]


def test_purge_after_three_years_removes_search_too(svc):
    m, _ = svc.send("E1", to="E2", cid="a", text="old words")
    svc.s.x("UPDATE msg SET ts=?", (int(time.time()) - 4 * 365 * 86400,))
    svc.send("E1", conv=m["conv"], cid="b", text="fresh words")
    assert svc.purge()["messages"] == 1
    assert [x["text"] for x in svc.history("E1", m["conv"])["msgs"]] == ["fresh words"]
    assert svc.search("E1", "old") == []


def test_audit_chain_detects_tampering(svc):
    svc.audit("E1", "connect"); svc.audit("E2", "connect"); svc.audit("E3", "connect")
    assert svc.audit_ok()
    svc.s.x("DELETE FROM audit WHERE id=2")
    assert not svc.audit_ok()


def test_prefs(svc):
    p = svc.set_prefs("E1", {"sound": False, "dnd_from": "22:00", "dnd_to": "99:99", "preview": "hidden"})
    assert p["sound"] is False and p["dnd_from"] == "22:00" and p["dnd_to"] == "" and p["preview"] == "hidden"
