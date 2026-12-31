import hashlib, json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)


def test_built_widget_is_up_to_date():
    w = os.path.join(APP, "widget")
    js = open(os.path.join(w, "chat.js"), encoding="utf-8").read()
    css = " ".join(l.strip() for l in open(os.path.join(w, "chat.css"), encoding="utf-8").read().splitlines() if l.strip())
    assert open(os.path.join(w, "ibi_chat.js"), encoding="utf-8").read() == js.replace("'__CSS__'", json.dumps(css)), "run widget/build_widget.py"


def test_widget_has_no_storage_and_no_dynamic_code():
    t = open(os.path.join(APP, "widget", "ibi_chat.js"), encoding="utf-8").read()
    for bad in ("localStorage", "sessionStorage", "eval(", "new Function", "document.write", "innerHTML = s"):
        assert bad not in t


def test_credentials_tool_never_prints_the_secret(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    idc = tmp_path / "identity_app" / "credentials"; idc.mkdir(parents=True)
    (idc / "identity_signing.key").write_bytes(Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (idc / "clients.json").write_text(json.dumps({"hr": "x"}))
    tool = os.path.join(os.path.dirname(APP), "tools", "setup_chat_credentials.py")
    r = subprocess.run([sys.executable, tool, "--identity", str(tmp_path / "identity_app"), "--chat-credentials", str(tmp_path / "chatcred")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    secret = open(str(tmp_path / "chatcred" / "chat_client.secret")).read().strip()
    assert secret not in r.stdout and secret not in r.stderr
    d = json.load(open(idc / "clients.json"))
    assert d["chat"] == hashlib.sha256(secret.encode()).hexdigest() and d["hr"] == "x"
    assert os.path.exists(str(tmp_path / "chatcred" / "identity_public.pem"))
    assert "PRIVATE" not in open(str(tmp_path / "chatcred" / "identity_public.pem")).read()
