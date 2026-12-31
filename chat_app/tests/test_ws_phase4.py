"""Phase 4 over the real protocol: upload, send, download with one-time tokens; compliance export from request to the encrypted download."""
import io, json, zipfile

import pytest
from starlette.testclient import TestClient

from chat.auth import load_public_keys
from chat.compliance import decrypt_export
from chat.config import Settings
from chat.server import create_app
from conftest import FAKE_SCAN
from test_ws import recv, send

PEOPLE = [
    {"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor"}, {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive"},
    {"emp_id": "E3", "name": "Chitra Nair", "dept": "Ops", "desig": "Lead"}, {"emp_id": "D1", "name": "Dev Patel", "dept": "Management", "desig": "Director"},
    {"emp_id": "D2", "name": "Esha Kulkarni", "dept": "Management", "desig": "Director"},
]
PDF = b"%PDF-1.4\n%%EOF"


def open_ws(client, signer, emp):
    ws = client.websocket_connect("/ws", headers={"origin": "http://portal.test"}).__enter__()
    ws.send_text(json.dumps({"t": "auth", "ticket": signer.ticket(emp)}))
    return ws

REASON = "Investigating a complaint from a customer (ticket 4411)"


@pytest.fixture()
def app4(tmp_path, signer):
    pf = tmp_path / "people.json"; pf.write_text(json.dumps({"people": PEOPLE}))
    st = Settings(db_path=str(tmp_path / "c.db"), directory_file=str(pf), allowed_origins=["http://portal.test"], tls_cert="", tls_key="", directory_sync_minutes=999, revocation_poll_seconds=999,
                  files_dir=str(tmp_path / "files"), scan_command=FAKE_SCAN, scan_ok_codes=[0], scan_threat_codes=[2], file_max_mb=1)
    return create_app(st, public_keys=load_public_keys(signer.pem))


def up(c, ws, conv, name, data, origin="http://portal.test"):
    send(ws, t="filetoken", kind="up"); tok = recv(ws, "filetoken")["token"]
    return tok, c.post("/files", content=data, headers={"x-chat-token": tok, "x-conv": conv, "x-file-name": name, "origin": origin})


def test_file_goes_up_is_sent_and_comes_down_with_one_time_tokens(app4, signer):
    with TestClient(app4) as c:
        a = open_ws(c, signer, "E1"); h = recv(a, "hello"); assert h["files"]["on"] and h["files"]["scan"]
        b = open_ws(c, signer, "E2"); recv(b, "hello")
        send(a, t="open", **{"with": "E2"}, ref="o"); dm = recv(a, "opened")["conv"]["id"]
        tok, r = up(c, a, dm, "Offer letter.pdf", PDF)
        assert r.status_code == 200 and r.json()["ok"] and r.headers["access-control-allow-origin"] == "http://portal.test"
        fid = r.json()["file"]["id"]
        assert c.post("/files", content=PDF, headers={"x-chat-token": tok, "x-conv": dm, "x-file-name": "x.pdf", "origin": "http://portal.test"}).status_code == 401          # token is single use
        assert c.post("/files", content=PDF, headers={"x-chat-token": "nope", "x-conv": dm, "x-file-name": "x.pdf", "origin": "http://portal.test"}).status_code == 401
        assert c.post("/files", content=PDF, headers={"origin": "http://evil.test"}).status_code == 403
        assert c.options("/files", headers={"origin": "http://portal.test"}).headers["access-control-allow-headers"].find("x-chat-token") >= 0
        send(a, t="send", conv=dm, cid="m1", text="here you go", file=fid); recv(a, "ack")
        m = recv(b, "msg"); assert m["file"]["name"] == "Offer letter.pdf" and m["text"] == "here you go"
        send(b, t="filetoken", kind="get", id=fid); g = recv(b, "filetoken")
        d = c.get(f"/files/{fid}", params={"t": g["token"]})
        assert d.status_code == 200 and d.content == PDF and "attachment" in d.headers["content-disposition"] and d.headers["x-content-type-options"] == "nosniff"
        assert d.headers["content-type"] == "application/octet-stream"
        assert c.get(f"/files/{fid}", params={"t": g["token"]}).status_code == 404                                                         # one time
        o = open_ws(c, signer, "E3")
        recv(o, "hello"); send(o, t="filetoken", kind="get", id=fid); assert recv(o, "error")["code"] == "file-gone"                      # not in the conversation
        for w in (a, b, o): w.__exit__(None, None, None)


def test_refused_held_and_oversized_uploads_say_why(app4, signer):
    with TestClient(app4) as c:
        a = open_ws(c, signer, "E1"); recv(a, "hello")
        send(a, t="open", **{"with": "E2"}, ref="o"); dm = recv(a, "opened")["conv"]["id"]
        for name, data, code, status in [("run.exe", b"MZ" + b"0" * 40, "file-type", 400), ("x.pdf", PDF + b"FAKE-VIRUS", "file-threat", 400), ("big.pdf", PDF + b"0" * 1_100_000, "file-big", 413)]:
            _, r = up(c, a, dm, name, data)
            assert r.status_code == status and r.json()["code"] == code and r.json()["text"], name
        a.__exit__(None, None, None)


def test_compliance_export_end_to_end(app4, signer):
    with TestClient(app4) as c:
        e1 = open_ws(c, signer, "E1"); recv(e1, "hello")
        d1 = open_ws(c, signer, "D1"); h = recv(d1, "hello"); assert h["compliance"]["authority"] and not h["compliance"]["year"]
        d2 = open_ws(c, signer, "D2"); recv(d2, "hello")
        e2 = open_ws(c, signer, "E2"); h2 = recv(e2, "hello"); assert not h2["compliance"]["authority"]
        send(e1, t="open", **{"with": "D1"}, ref="o"); dm = recv(e1, "opened")["conv"]["id"]
        send(e1, t="send", conv=dm, cid="m", text="a private matter"); recv(e1, "ack"); recv(d1, "msg")
        send(e2, t="export_request", kind="person", value="E1", reason=REASON); assert recv(e2, "error")["code"] == "denied"
        send(d1, t="export_request", kind="person", value="E1", reason=REASON, ref="r"); ex = recv(d1, "exports")
        row = ex["mine"][0]; assert row["status"] == "pending" and "second approver" in ex["note"]           # D1 is a party (the DM is with D1)
        assert recv(d2, "exportpending")["count"] == 1
        send(d1, t="export_decide", id=row["id"], ok=True); assert recv(d1, "error")["code"] == "denied"
        send(d2, t="export_decide", id=row["id"], ok=True, note="ok"); recv(d2, "exports")
        assert recv(d1, "exports")["note"].startswith("Your export request was approved")
        send(d1, t="export_prepare", id=row["id"]); r = recv(d1, "export_ready")
        blob = c.get(f"/exports/{row['id']}", params={"t": r["token"]})
        assert blob.status_code == 200 and b"a private matter" not in blob.content
        z = zipfile.ZipFile(io.BytesIO(decrypt_export(blob.content, r["passphrase"])))
        assert any(b"a private matter" in z.read(n) for n in z.namelist() if n.startswith("conversations/"))
        assert c.get(f"/exports/{row['id']}", params={"t": r["token"]}).status_code == 404                  # downloaded once
        send(d1, t="export_prepare", id=row["id"]); assert recv(d1, "error")["code"] == "bad-request"
        w = open_ws(c, signer, "E3"); assert recv(w, "hello")["compliance"]["year"] == 1                     # every employee can see the yearly count
        for x in (e1, d1, d2, e2, w): x.__exit__(None, None, None)
