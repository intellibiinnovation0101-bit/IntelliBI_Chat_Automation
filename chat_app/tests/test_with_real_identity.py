"""Phase 2: the REAL Identity service issues the chat ticket (fictional people, no network: Identity is a TestClient) and the REAL chat service
accepts it. Also proves the per-person chat switch: a person the director switched off gets no ticket and no connection.
Skipped when the identity project is not next to this one."""
import importlib.util, json, os, sys
import pytest
from starlette.testclient import TestClient

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ID_APP = os.path.join(ROOT, "IntelliBI_Identity_Automation", "identity_app")
pytestmark = pytest.mark.skipif(not os.path.isdir(ID_APP), reason="the identity project is not here")
if os.path.isdir(ID_APP):
    sys.path.insert(0, ID_APP)
    _spec = importlib.util.spec_from_file_location("ibi_world", os.path.join(ID_APP, "tests", "world.py"))
    W = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(W)

from chat.auth import load_public_keys
from chat.config import Settings
from chat.server import create_app


def test_identity_ticket_opens_a_chat_connection_and_the_director_switch_closes_the_door(tmp_path):
    svc, clock, s = W.build(tmp_path / "idp", real_time=True)
    cp = svc.s.path(svc.s.clients_path); d = json.load(open(cp)); d["chat"] = W.sha("s-chat-secret"); json.dump(d, open(cp, "w"))
    s.chat_enabled, s.chat_apps = True, ["hr", "sales", "ops", "placement"]
    idc = W.identity_client(svc, s)
    W.central_sign_in(idc, "neha@co.test")
    sid = svc.db.one("SELECT sid FROM session WHERE emp_id='IBI-0002' AND revoked_at=0")["sid"]
    ask = lambda app: idc.post("/api/chat/ticket", json={"app": app, "secret": W.SECRETS[app], "sid": sid}).json()
    people = tmp_path / "people.json"
    people.write_text(json.dumps({"people": [{"emp_id": "IBI-0002", "name": "Neha", "dept": "HR", "desig": "Executive", "branch": "Pune", "status": "Active"},
                                             {"emp_id": "IBI-0001", "name": "Aditi", "dept": "HR", "desig": "Director", "branch": "Pune", "status": "Active"}]}))
    st = Settings(db_path=str(tmp_path / "chat.db"), directory_file=str(people), allowed_origins=[], tls_cert="", tls_key="", directory_sync_minutes=999, revocation_poll_seconds=999)
    app = create_app(st, public_keys=load_public_keys(svc.public_pem))
    with TestClient(app) as c:
        for portal in ("hr", "sales", "ops"):                              # every portal can ask for the same person
            if portal not in W.SECRETS:
                continue
            t = ask(portal)
            if portal != "hr" and not t["ok"]:
                assert t == {"ok": False, "why": "not-eligible"}          # a portal the person does not hold cannot ask on their behalf
                continue
            assert t["ok"], (portal, t)
            with c.websocket_connect("/ws") as ws:
                ws.send_text(json.dumps({"t": "auth", "ticket": t["ticket"]}))
                h = json.loads(ws.receive_text())
                assert h["t"] == "hello" and h["me"]["id"] == "IBI-0002"
        svc.set_chat_access("IBI-0001", "IBI-0002", False, "127.0.0.1")    # the director switches this person's chat off
        assert ask("hr") == {"ok": False, "why": "not-eligible"}
        svc.set_chat_access("IBI-0001", "IBI-0002", True, "127.0.0.1")
        assert ask("hr")["ok"] is True
