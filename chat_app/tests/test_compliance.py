"""Phase 4: the compliance export. Fictional people only."""
import io, json, sys, zipfile

import pytest

from chat import service as S
from chat.compliance import decrypt_export
from chat.errors import ChatError
from chat.files import Scanner
from chat.service import ChatService
from chat.store import Store

PEOPLE = [
    {"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor"},
    {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive"},
    {"emp_id": "E3", "name": "Chitra Nair", "dept": "Ops", "desig": "Lead"},
    {"emp_id": "D1", "name": "Dev Patel", "dept": "Management", "desig": "Director"},
    {"emp_id": "D2", "name": "Esha Kulkarni", "dept": "Management", "desig": "Director"},
]
FAKE = [sys.executable, "-c", "import sys;sys.exit(0)", "{file}"]
PDF = b"%PDF-1.4\n%%EOF"


@pytest.fixture()
def svc(tmp_path):
    s = ChatService(Store(":memory:"), files_dir=str(tmp_path / "f"), scanner=Scanner(FAKE, [0], [2]))
    s.sync_people(PEOPLE)
    return s


def code(fn, *a, **k):
    with pytest.raises(ChatError) as e:
        fn(*a, **k)
    return e.value.code


REASON = "Investigating a complaint made by a customer on 12 Dec"


def talk(svc):
    dm = svc.open_dm("E1", "E2")
    svc.send("E1", conv=dm, cid="1", text="secret original text")
    m, _ = svc.send("E2", conv=dm, cid="2", text="this will be deleted")
    svc.delete_message("E2", dm, m["seq"])
    svc.send("E1", conv=dm, cid="3", text="first version")
    svc.edit_message("E1", dm, 3, "second version")
    f = svc.save_upload("E1", dm, "proof.pdf", PDF); svc.send("E1", conv=dm, cid="4", text="", file=f["id"])
    return dm


def test_only_a_director_may_ask_and_a_written_reason_is_needed(svc):
    talk(svc)
    assert code(svc.request_export, "E1", "person", "E2", 0, 0, REASON) == "denied"
    assert code(svc.request_export, "D1", "person", "E2", 0, 0, "too short") == "reason"
    assert code(svc.request_export, "D1", "person", "NOBODY", 0, 0, REASON) == "empty-scope"
    assert code(svc.list_exports, "E1") == "denied"


def test_a_director_who_is_not_a_party_is_approved_at_once_and_exports_once_with_everything(svc):
    dm = talk(svc)
    r = svc.request_export("D1", "pair", "E1,E2", 0, 0, REASON)
    assert r["status"] == "approved" and not r["party"] and r["approver"] == "D1"
    blob, phrase, name = svc.prepare_export("D1", r["id"])
    assert name.endswith(".ibexport") and b"secret original text" not in blob           # encrypted
    with pytest.raises(Exception):
        decrypt_export(blob, "wrong-passphrase")
    z = zipfile.ZipFile(io.BytesIO(decrypt_export(blob, phrase)))
    conv = json.loads(z.read([n for n in z.namelist() if n.startswith("conversations/")][0]))
    texts = {m["seq"]: m for m in conv["messages"]}
    assert texts[1]["text"] == "secret original text"
    assert texts[2]["text"] == "this will be deleted" and "deleted_for_everyone_at" in texts[2]       # the hidden original comes out here only
    assert texts[3]["text"] == "second version" and texts[3]["previous_texts"][0]["text"] == "first version"
    assert texts[4]["file"]["name"] == "proof.pdf" and any(n.endswith("proof.pdf") for n in z.namelist())
    assert json.loads(z.read("manifest.json"))["reason"] == REASON
    assert code(svc.prepare_export, "D1", r["id"]) == "bad-request"                               # once only
    assert svc.exports_this_year() == 1
    acts = [(a["action"], a["actor"]) for a in svc.s.q("SELECT action,actor FROM audit")]
    assert ("export.request", "D1") in acts and ("export.prepare", "D1") in acts
    assert not any("secret original" in (a["detail"] + a["target"]) for a in svc.s.q("SELECT * FROM audit"))
    assert svc.audit_ok()


def test_a_director_who_is_a_party_needs_a_different_director_who_is_not(svc):
    dm = svc.open_dm("D1", "E1"); svc.send("E1", conv=dm, cid="1", text="to the director")
    r = svc.request_export("D1", "person", "E1", 0, 0, REASON)
    assert r["status"] == "pending" and r["party"]
    assert code(svc.prepare_export, "D1", r["id"]) == "bad-request"                               # not before approval
    assert code(svc.decide_export, "D1", r["id"], True) == "denied"                               # cannot approve own request
    assert code(svc.decide_export, "E2", r["id"], True) == "denied"
    assert svc.list_exports("D2")["pending"][0]["id"] == r["id"] and svc.pending_count("D2") == 1 and svc.pending_count("D1") == 0
    assert svc.decide_export("D2", r["id"], True, "Agreed")["status"] == "approved"
    assert svc.prepare_export("D1", r["id"])[1]
    r2 = svc.request_export("D1", "person", "E1", 0, 0, REASON)
    assert svc.decide_export("D2", r2["id"], False, "No")["status"] == "denied" and code(svc.prepare_export, "D1", r2["id"]) == "bad-request"


def test_no_other_approver_is_refused_up_front_and_named_second_approvers_work(tmp_path):
    s = ChatService(Store(":memory:"), files_dir=str(tmp_path / "f"), scanner=Scanner(FAKE), export_second_approvers=["E3"])
    s.sync_people(PEOPLE[:4])                                    # only one Director
    s.send("E1", conv=s.open_dm("D1", "E1"), cid="1", text="hi")
    r = s.request_export("D1", "person", "E1", 0, 0, REASON)     # E3 is named as the second approver
    assert r["status"] == "pending" and s.is_approver("E3") and not s.is_authority("E3")
    assert code(s.request_export, "E3", "person", "E1", 0, 0, REASON) == "denied"               # a second approver cannot ask
    assert s.decide_export("E3", r["id"], True)["status"] == "approved"
    t = ChatService(Store(":memory:"), files_dir=str(tmp_path / "g"), scanner=Scanner(FAKE))
    t.sync_people(PEOPLE[:4]); t.send("E1", conv=t.open_dm("D1", "E1"), cid="1", text="hi")
    assert code(t.request_export, "D1", "person", "E1", 0, 0, REASON) == "no-approver"


def test_approvals_expire_and_date_range_limits_what_is_exported(svc, monkeypatch):
    import chat.compliance as C
    dm = svc.open_dm("E1", "E2"); svc.send("E1", conv=dm, cid="1", text="march message")
    t0 = S.now()
    r = svc.request_export("D1", "conv", dm, t0 + 1000, t0 + 2000, REASON)                     # a range that holds nothing
    blob, phrase, _ = svc.prepare_export("D1", r["id"])
    z = zipfile.ZipFile(io.BytesIO(decrypt_export(blob, phrase)))
    assert json.loads(z.read([n for n in z.namelist() if n.startswith("conversations/")][0]))["messages"] == []
    r2 = svc.request_export("D1", "conv", dm, 0, 0, REASON)
    monkeypatch.setattr(C, "now", lambda: t0 + 8 * 86400)
    assert code(svc.prepare_export, "D1", r2["id"]) == "expired"


def test_the_open_export_tool_opens_a_real_export_and_refuses_a_wrong_passphrase(svc, tmp_path, monkeypatch):
    import getpass, importlib.util, os
    talk(svc)
    r = svc.request_export("D1", "pair", "E1,E2", 0, 0, REASON)
    blob, phrase, name = svc.prepare_export("D1", r["id"])
    f = tmp_path / name; f.write_bytes(blob)
    spec = importlib.util.spec_from_file_location("open_export", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools", "open_export.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    monkeypatch.setattr(sys, "argv", ["open_export.py", str(f), str(tmp_path / "out")])
    monkeypatch.setattr(getpass, "getpass", lambda *_: "wrong"); assert m.main() == 1
    monkeypatch.setattr(getpass, "getpass", lambda *_: phrase); assert m.main() == 0
    assert (tmp_path / "out" / "manifest.json").exists() and any((tmp_path / "out" / "conversations").iterdir())
