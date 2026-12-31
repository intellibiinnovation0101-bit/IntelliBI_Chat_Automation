import base64, json, os, sys, time
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from chat.config import Settings
from chat.server import create_app

PEOPLE = [
    {"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor", "branch": "Pune", "status": "Active"},
    {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive", "branch": "Pune", "status": "Active"},
    {"emp_id": "E3", "name": "Chitra Nair", "dept": "Ops", "desig": "Lead", "branch": "Mumbai", "status": "Probation"},
]


FAKE_SCAN = [sys.executable, "-c", "import sys;sys.exit(2 if b'FAKE-VIRUS' in open(sys.argv[1],'rb').read() else 0)", "{file}"]


def b64(b): return base64.urlsafe_b64encode(b).decode().rstrip("=")


class Signer:
    def __init__(self):
        self.key = Ed25519PrivateKey.generate()
        self.pem = self.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    def ticket(self, emp, sid="S-" + "1", *, aud="chat", typ="chat-ticket", ttl=90, iat=None, name=""):
        t = int(time.time()) if iat is None else iat
        body = json.dumps({"iss": "intellibi-identity", "aud": aud, "typ": typ, "sub": emp, "name": name or emp, "sid": sid, "iat": t, "exp": t + ttl}, separators=(",", ":"), sort_keys=True).encode()
        return "ibi1." + b64(body) + "." + b64(self.key.sign(body))


@pytest.fixture()
def signer():
    return Signer()


@pytest.fixture()
def people_file(tmp_path):
    p = tmp_path / "people.json"
    p.write_text(json.dumps({"people": PEOPLE}))
    return p


@pytest.fixture()
def settings(tmp_path, people_file):
    from chat.auth import load_public_keys
    return Settings(db_path=str(tmp_path / "chat.db"), directory_file=str(people_file), allowed_origins=[], tls_cert="", tls_key="",
                    directory_sync_minutes=999, revocation_poll_seconds=999, probe_enabled=True,
                    files_dir=str(tmp_path / "files"), scan_command=FAKE_SCAN, scan_ok_codes=[0], scan_threat_codes=[2])


@pytest.fixture()
def app(settings, signer):
    from chat.auth import load_public_keys
    return create_app(settings, public_keys=load_public_keys(signer.pem))


@pytest.fixture(autouse=True)
def _no_hang(request):
    """A test that waits for a frame that never comes fails after 20 seconds instead of hanging the whole run (Linux/macOS)."""
    import signal
    if not hasattr(signal, "SIGALRM") or "e2e" in str(request.node.fspath):
        yield; return
    def boom(*_):
        raise TimeoutError("test waited more than 20 s for a frame (a WebSocket reply that never came)")
    old = signal.signal(signal.SIGALRM, boom); signal.setitimer(signal.ITIMER_REAL, 20, 4)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, old)
