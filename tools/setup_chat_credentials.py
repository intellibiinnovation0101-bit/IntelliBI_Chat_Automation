"""One step that connects the chat service to IntelliBI Identity, without printing or committing any secret:
  1. makes the chat service's own client secret -> chat_app/credentials/chat_client.secret (not printed)
  2. adds only the SHA-256 of that secret to Identity's credentials/clients.json as client "chat" (a copy of clients.json is kept first)
  3. writes Identity's PUBLIC key (made from its signing key, which is only read) -> chat_app/credentials/identity_public.pem
Run it on the PC that holds both folders.   python setup_chat_credentials.py --identity "<...>\\IntelliBI_Identity_Automation\\identity_app"
It never overwrites an existing chat secret unless --rotate is given."""
import argparse, hashlib, json, os, secrets, shutil, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("--identity", required=True, help="the identity_app folder")
ap.add_argument("--rotate", action="store_true")
ap.add_argument("--chat-credentials", default="", help="where to write the chat service files (default: chat_app/credentials; tests use another folder)")
a = ap.parse_args()
here = os.path.dirname(os.path.abspath(__file__))
cred = a.chat_credentials or os.path.join(os.path.dirname(here), "chat_app", "credentials")
os.makedirs(cred, exist_ok=True)
sec = os.path.join(cred, "chat_client.secret")
id_cred = os.path.join(a.identity, "credentials")
clients, keyf = os.path.join(id_cred, "clients.json"), os.path.join(id_cred, "identity_signing.key")
if not (os.path.isfile(clients) and os.path.isfile(keyf)):
    sys.exit("Identity's credentials folder is not where expected: " + id_cred)
from cryptography.hazmat.primitives import serialization
if os.path.exists(sec) and not a.rotate:
    secret = open(sec, encoding="utf-8").read().strip()
    print("chat secret already exists - kept (use --rotate to replace)")
else:
    secret = secrets.token_urlsafe(32)
    fd = os.open(sec, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(secret)
    print("chat secret written to", sec)
d = json.load(open(clients, encoding="utf-8"))
want = hashlib.sha256(secret.encode()).hexdigest()
if d.get("chat") != want:
    shutil.copy2(clients, clients + ".before_chat_" + time.strftime("%Y%m%d_%H%M%S"))
    d["chat"] = want
    with open(clients, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    print("added client 'chat' to Identity's clients.json (hash only; a copy of the old file was kept beside it)")
else:
    print("Identity already knows the chat secret")
key = serialization.load_pem_private_key(open(keyf, "rb").read(), password=None)
pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
open(os.path.join(cred, "identity_public.pem"), "wb").write(pub)
print("Identity's public key written to chat_app/credentials/identity_public.pem")
print("Next: in Identity's config.yaml set  chat_enabled: true  and restart Identity (only when you decide to switch chat on).")
