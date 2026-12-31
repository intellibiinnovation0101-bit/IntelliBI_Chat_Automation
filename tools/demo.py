"""Try IntelliBI Chat on this computer with FICTIONAL people. Starts the real chat service and a stand-in portal page, then prints three links
(one per fictional person); open two of them in two different browsers (or one normal and one private window) and chat.
Nothing real is touched; everything is deleted when you close this window."""
import json, os, shutil, socket, subprocess, sys, tempfile, time, webbrowser
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(os.path.dirname(HERE), "chat_app")
E2E = os.path.join(APP, "tests", "e2e")
PEOPLE = [{"emp_id": "E1", "name": "Asha Rao", "dept": "Sales", "desig": "Counsellor", "branch": "Pune", "status": "Active"},
          {"emp_id": "E2", "name": "Bhavin Shah", "dept": "HR", "desig": "Executive", "branch": "Pune", "status": "Active"},
          {"emp_id": "E3", "name": "Chitra Nair", "dept": "Operations", "desig": "Team Lead", "branch": "Mumbai", "status": "Probation"}]


def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait(p):
    for _ in range(100):
        try: socket.create_connection(("127.0.0.1", p), 0.2).close(); return
        except OSError: time.sleep(0.1)
    sys.exit("a server did not start")


tmp = tempfile.mkdtemp(prefix="chatdemo-")
key = Ed25519PrivateKey.generate()
os.makedirs(os.path.join(tmp, "credentials"))
open(os.path.join(tmp, "k.pem"), "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
open(os.path.join(tmp, "credentials", "identity_public.pem"), "wb").write(key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
json.dump({"people": PEOPLE}, open(os.path.join(tmp, "people.json"), "w"))
cp, hp = free(), free()
json.dump({"host": "127.0.0.1", "port": cp, "tls_cert": "", "tls_key": "", "db_path": os.path.join(tmp, "chat.db"), "directory_file": os.path.join(tmp, "people.json"),
           "allowed_origins": [f"http://127.0.0.1:{hp}", f"http://localhost:{hp}"]}, open(os.path.join(tmp, "config.yaml"), "w"))
chat = subprocess.Popen([sys.executable, os.path.join(APP, "run.py")], env=dict(os.environ, CHAT_HOME=tmp)); wait(cp)
host = subprocess.Popen([sys.executable, os.path.join(E2E, "stub_host.py"), str(hp), f"ws://127.0.0.1:{cp}/ws", os.path.join(tmp, "k.pem"), os.path.join(APP, "widget", "ibi_chat.js"),
                         os.path.join(E2E, "host.html"), json.dumps({p["emp_id"]: p["name"] for p in PEOPLE})]); wait(hp)
print("\nIntelliBI Chat demo is running (fictional people only).\nOpen each link in a DIFFERENT browser, or one normal and one private window:\n")
for p in PEOPLE:
    print(f"   {p['name']:<14} http://127.0.0.1:{hp}/as/{p['emp_id']}")
print("\nClick the speech-bubble icon at the top right, press +, search a name and write a message.\nClose this window to stop and delete the demo.\n")
webbrowser.open(f"http://127.0.0.1:{hp}/as/E1")
try:
    while True: time.sleep(1)
except KeyboardInterrupt:
    pass
finally:
    chat.terminate(); host.terminate(); shutil.rmtree(tmp, ignore_errors=True)
