"""Phase 4: attachments (checking, scanning, holding back, sending, downloading) and the 3-year purge of files. Fictional people; a fake scanner."""
import io, json, os, sys, zipfile

import pytest

from chat import service as S
from chat.errors import ChatError
from chat.files import Scanner, check_file, clean_name
from chat.service import ChatService
from chat.store import Store

PEOPLE = [{"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor"}, {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive"},
          {"emp_id": "E3", "name": "Chitra Nair", "dept": "Ops", "desig": "Lead"}]
FAKE = [sys.executable, "-c", "import sys;sys.exit(2 if b'FAKE-VIRUS' in open(sys.argv[1],'rb').read() else 0)", "{file}"]
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"


def zipbytes(names, extra=None):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in names:
            z.writestr(n, b"x")
    return b.getvalue()


DOCX = zipbytes(["[Content_Types].xml", "word/document.xml"])


@pytest.fixture()
def svc(tmp_path):
    s = ChatService(Store(":memory:"), files_dir=str(tmp_path / "f"), scanner=Scanner(FAKE, [0], [2]))
    s.sync_people(PEOPLE)
    return s


def code(fn, *a, **k):
    with pytest.raises(ChatError) as e:
        fn(*a, **k)
    return e.value.code


def test_names_and_types_are_judged_by_real_content():
    assert clean_name("..\\..\\evil/ my\x00 file .pdf ") == "my file .pdf"
    assert check_file("Report.PDF", PDF) == ("Report.PDF", "application/pdf")
    assert check_file("a.docx", DOCX)[1].endswith("wordprocessingml.document")
    assert check_file("pic.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20)[1] == "image/png"
    assert check_file("notes.txt", "नमस्ते hello".encode())[1] == "text/plain"
    for name, data, c in [("run.exe", b"MZ" + b"0" * 50, "file-type"), ("report.pdf.exe", PDF, "file-type"), ("noext", PDF, "file-type"), ("page.html", b"<html>", "file-type"),
                          ("fake.pdf", b"MZ not a pdf", "file-content"), ("fake.png", PDF, "file-content"), ("empty.pdf", b"", "file-empty"),
                          ("macro.docx", zipbytes(["[Content_Types].xml", "word/vbaProject.bin"]), "file-content"), ("plain.docx", zipbytes(["hello.txt"]), "file-content"),
                          ("a.zip", zipbytes(["tool.exe"]), "file-content"), ("a.zip", zipbytes(["../evil.txt"]), "file-content"), ("b.txt", b"abc\x00def", "file-content"),
                          ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"V\x00B\x00A\x00" + b"0" * 30, "file-content")]:
        assert code(check_file, name, data) == c, name
    assert check_file("ok.zip", zipbytes(["a.txt", "b/c.txt"]))[1] == "application/zip"


def test_a_clean_file_is_stored_under_a_random_name_and_a_threat_or_unscannable_file_is_held_back(svc, tmp_path, monkeypatch):
    dm = svc.open_dm("E1", "E2")
    f = svc.save_upload("E1", dm, "Offer letter.pdf", PDF)
    assert f["name"] == "Offer letter.pdf" and len(f["id"]) == 32
    assert os.path.exists(svc.file_path(f["id"])) and "Offer" not in svc.file_path(f["id"])
    assert code(svc.save_upload, "E1", dm, "x.pdf", PDF + b"FAKE-VIRUS") == "file-threat"
    monkeypatch.setattr(Scanner, "detect", staticmethod(lambda: []))        # a PC with Windows Defender or ClamAV must not change "no scanner at all"
    held = ChatService(Store(":memory:"), files_dir=str(tmp_path / "g"), scanner=Scanner([]))        # no scanner at all
    held.sync_people(PEOPLE)
    d2 = held.open_dm("E1", "E2")
    assert code(held.save_upload, "E1", d2, "x.pdf", PDF) == "file-held"
    broken = ChatService(Store(":memory:"), files_dir=str(tmp_path / "h"), scanner=Scanner([sys.executable, "-c", "import sys;sys.exit(9)", "{file}"], [0], [2]))
    broken.sync_people(PEOPLE)
    assert code(broken.save_upload, "E1", broken.open_dm("E1", "E2"), "x.pdf", PDF) == "file-held"
    assert not [p for p in (tmp_path / "g").rglob("*") if p.is_file()] and not [p for p in (tmp_path / "h").rglob("*") if p.is_file()]      # nothing left behind
    assert any(r["action"] == "file.held" for r in held.s.q("SELECT action FROM audit"))
    assert svc.audit_ok()


def test_rules_for_who_may_upload_and_how_big(svc):
    dm = svc.open_dm("E1", "E2")
    assert code(svc.save_upload, "E3", dm, "a.pdf", PDF) == "no-conv"
    svc.file_max = 1000
    assert code(svc.save_upload, "E1", dm, "a.pdf", PDF + b"0" * 2000) == "file-big"
    svc.attach_on = False
    assert code(svc.save_upload, "E1", dm, "a.pdf", PDF) == "files-off"
    svc.attach_on = True; svc.file_max = 20 * 1048576
    ann = "announce"; svc.ensure_system_convs()
    assert code(svc.save_upload, "E1", ann, "a.pdf", PDF) in ("read-only", "no-conv")


def test_sending_a_file_download_rules_search_delete_and_protected_copy(svc):
    dm = svc.open_dm("E1", "E2")
    f = svc.save_upload("E1", dm, "Invoice March.pdf", PDF)
    assert code(svc.send, "E2", conv=dm, cid="x", text="", file=f["id"]) == "file-gone"          # not the uploader
    m, new = svc.send("E1", conv=dm, cid="c1", text="", file=f["id"])
    assert new and m["file"] == {"id": f["id"], "name": "Invoice March.pdf", "size": len(PDF), "mime": "application/pdf"} and m["text"] == ""
    assert code(svc.send, "E1", conv=dm, cid="c2", text="again", file=f["id"]) == "file-gone"      # one file, one message
    row, path = svc.file_for_download("E2", f["id"])
    assert open(path, "rb").read() == PDF and row["name"] == "Invoice March.pdf"
    assert svc.file_for_download("E3", f["id"]) is None
    assert svc.history("E2", dm)["msgs"][-1]["file"]["name"] == "Invoice March.pdf"
    assert [x["conv"] for x in svc.search("E2", "invoice")] == [dm]                                # the file name is searchable
    svc.delete_message("E1", dm, m["seq"])
    assert svc.file_for_download("E2", f["id"]) is None and "file" not in svc.history("E2", dm)["msgs"][-1]
    assert os.path.exists(svc.file_path(f["id"]))                                                  # kept in protected storage for the export
    assert not any("Invoice" in (r["detail"] + r["target"]) for r in svc.s.q("SELECT * FROM audit"))


def test_purge_removes_old_messages_files_and_never_attached_uploads(svc, monkeypatch):
    t = {"v": 1_800_000_000}
    monkeypatch.setattr(S, "now", lambda: t["v"]); import chat.files as F; monkeypatch.setattr(F, "now", lambda: t["v"])
    dm = svc.open_dm("E1", "E2")
    old = svc.save_upload("E1", dm, "old.pdf", PDF); svc.send("E1", conv=dm, cid="a", text="old one", file=old["id"])
    orphan = svc.save_upload("E1", dm, "orphan.pdf", PDF)
    t["v"] += 2 * 86400
    r = svc.purge(); assert r["files"] == 1 and r["messages"] == 0 and not os.path.exists(svc.file_path(orphan["id"])) and os.path.exists(svc.file_path(old["id"]))
    t["v"] += int(3.1 * 365.25 * 86400)
    r = svc.purge(); assert r["messages"] == 1 and r["files"] == 1 and not os.path.exists(svc.file_path(old["id"]))
    assert svc.s.one("SELECT COUNT(*) n FROM file")["n"] == 0 and svc.audit_ok()


def test_audit_purge_keeps_the_chain_checkable(svc, monkeypatch):
    svc.audit("E1", "a"); svc.audit("E1", "b")
    svc.audit_keep_days = 0
    assert svc.purge(at=S.now() + 10)["audit"] == 2 and svc.audit_ok()
    svc.audit("E2", "c"); assert svc.audit_ok()
