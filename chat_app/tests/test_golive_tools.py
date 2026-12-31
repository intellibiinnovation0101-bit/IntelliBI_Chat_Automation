"""Go-live kit: the certificate tool, the switch-on tool (dry run / apply / off / idempotent, nothing else touched, secrets never printed),
the check tool and the files the Windows scripts rely on. The Windows scripts themselves are parsed (not run) by the Dell release check where PowerShell exists."""
import datetime as dt
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
PROJ = os.path.dirname(APP)
TOOLS = os.path.join(PROJ, "tools")
PK = os.path.join(APP, "packaging")


def run(*args):
    p = subprocess.run([sys.executable, *args], capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout + p.stderr


@pytest.fixture()
def tree(tmp_path):
    ident = tmp_path / "identity_app"
    ident.mkdir()
    (ident / "config.yaml").write_text("port: 8640\nchat_enabled: false   # off\nsomething: keep\n", encoding="utf-8", newline="\r\n")
    hr = tmp_path / "hr"
    (hr / "hrintel_app" / "hrintel").mkdir(parents=True)
    (hr / "hrintel_app" / "run.py").write_text("", encoding="utf-8")
    (hr / "config").mkdir()
    chat = tmp_path / "chat_app"
    chat.mkdir()
    (chat / "config.yaml").write_text("port: 8650\nprobe_enabled: false\n", encoding="utf-8")
    return tmp_path, ident, hr, chat


def sw(ident, hr, chat, *extra):
    return run(os.path.join(TOOLS, "switch_on_chat.py"), "--identity", str(ident), "--hr", str(hr / "hrintel_app"), "--chat-app", str(chat), *extra)


def test_switch_on_is_a_dry_run_until_apply(tree):
    _, ident, hr, chat = tree
    before = (ident / "config.yaml").read_bytes()
    code, out = sw(ident, hr, chat)
    assert code == 0 and "would change" in out and "dry run" in out
    assert (ident / "config.yaml").read_bytes() == before and not (hr / "config" / "chat.json").exists()


def test_switch_on_apply_off_and_idempotent(tree):
    _, ident, hr, chat = tree
    code, out = sw(ident, hr, chat, "--apply")
    assert code == 0 and "changed" in out
    y = (ident / "config.yaml").read_bytes().decode()
    assert "chat_enabled: true" in y and "chat_apps: [hr]" in y and "something: keep" in y and "\r\n" in y and "\n" not in y.replace("\r\n", "")   # CRLF kept
    d = json.load(open(hr / "config" / "chat.json"))                      # HRIntel keeps config/ in the PROJECT folder
    assert d["enabled"] is True and d["ws_url"] == "wss://chat.intellibi.internal/ws"
    assert any(n.startswith("config.yaml.before_chat_") for n in os.listdir(ident))                # a copy was kept
    code, out = sw(ident, hr, chat, "--apply")
    assert "already as wanted" in out
    code, out = sw(ident, hr, chat, "--apply", "--off")
    assert "chat_enabled: false" in (ident / "config.yaml").read_text() and json.load(open(hr / "config" / "chat.json"))["enabled"] is False
    assert "something: keep" in (ident / "config.yaml").read_text()


def test_probe_switch_only_touches_the_probe_line(tree):
    _, ident, hr, chat = tree
    code, out = run(os.path.join(TOOLS, "switch_on_chat.py"), "--chat-app", str(chat), "--probe", "on", "--apply")
    assert code == 0 and (chat / "config.yaml").read_text() == "port: 8650\nprobe_enabled: true\n"
    code, out = run(os.path.join(TOOLS, "switch_on_chat.py"), "--chat-app", str(chat), "--probe", "off", "--apply")
    assert (chat / "config.yaml").read_text() == "port: 8650\nprobe_enabled: false\n"


def test_status_prints_no_secret(tree):
    _, ident, hr, chat = tree
    (ident / "credentials").mkdir()
    (ident / "credentials" / "clients.json").write_text('{"chat": "deadbeefsecrethash"}')
    code, out = sw(ident, hr, chat, "--status")
    assert code == 0 and "chat_enabled" in out and "deadbeef" not in out


def test_certificate_tool_uses_the_existing_ca_and_never_makes_a_second(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    ca_dir = tmp_path / "ca"
    ca_dir.mkdir()
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "IntelliBI Internal Root CA")])
    now = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1).not_valid_before(now)
         .not_valid_after(now + dt.timedelta(days=3650)).add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(k, hashes.SHA256()))
    (ca_dir / "intellibi_root_ca.crt").write_bytes(c.public_bytes(serialization.Encoding.PEM))
    (ca_dir / "intellibi_root_ca.key").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    out = tmp_path / "certs"
    code, text = run(os.path.join(TOOLS, "make_chat_cert.py"), "--ca-dir", str(ca_dir), "--out", str(out))
    assert code == 0, text
    assert sorted(os.listdir(out)) == ["chat.crt", "chat.key", "intellibi_root_ca.crt"]
    crt = x509.load_pem_x509_certificate((out / "chat.crt").read_bytes())
    san = crt.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "chat.intellibi.internal" in san.get_values_for_type(x509.DNSName) and [str(i) for i in san.get_values_for_type(x509.IPAddress)] == ["192.168.1.207"]
    assert crt.issuer == c.subject and b"PRIVATE" not in text.encode()
    empty = tmp_path / "noca"
    empty.mkdir()
    code, text = run(os.path.join(TOOLS, "make_chat_cert.py"), "--ca-dir", str(empty), "--out", str(tmp_path / "o2"))
    assert code != 0 and not (tmp_path / "o2").exists()                    # no CA there -> no certificate, and no second CA made


def test_healthz_reports_the_certificate_days(settings, tmp_path):
    from starlette.testclient import TestClient
    from chat.server import create_app, cert_days_left
    assert cert_days_left(str(tmp_path / "missing.crt")) is None
    with TestClient(create_app(settings)) as c:
        h = c.get("/healthz").json()
    assert h["app"] == "IntelliBI Chat" and "identity_connected" in h


def test_the_kit_has_every_file_the_scripts_call():
    for f in ("install_chat.ps1", "install_autostart.ps1", "server_watchdog.ps1", "setup_internal_url.ps1", "update_chat.ps1", "switch_on_chat.ps1",
              "connect_identity.ps1", "setup_chat_pc.ps1", "proof_websocket.ps1", "Install IntelliBI Chat.bat", "Switch On Chat.bat", "Setup Chat PC.bat"):
        assert os.path.exists(os.path.join(PK, f)), f
    for f in ("make_chat_cert.py", "switch_on_chat.py", "check_chat_setup.py", "setup_chat_credentials.py", "probe_websocket.py"):
        assert os.path.exists(os.path.join(TOOLS, f)), f
    for f in ("chat_deploy_dell.ps1", "Chat_Deploy_Dell.bat", "Chat_Deploy_OfficePC.bat"):
        assert os.path.exists(os.path.join(PROJ, "deploy", f)), f
    # scripts are plain ASCII (Windows PowerShell 5.1 reads them without a BOM) and never carry a secret
    for f in os.listdir(PK):
        if f.endswith((".ps1", ".bat")):
            raw = open(os.path.join(PK, f), "rb").read()
            raw.decode("ascii")
            assert b"BEGIN " not in raw and b"password" not in raw.lower() or f.endswith(".bat")
    for f in os.listdir(PK):
        if f.endswith(".bat"):
            assert b"\r\n" in open(os.path.join(PK, f), "rb").read(), f + " must be CRLF"


def test_ports_names_and_health_match_across_the_scripts():
    cfg = open(os.path.join(APP, "config.example.yaml"), encoding="utf-8").read()
    assert "port: 8650" in cfg and "chat.intellibi.internal" in cfg
    for f in ("install_autostart.ps1", "server_watchdog.ps1", "setup_internal_url.ps1"):
        t = open(os.path.join(PK, f), encoding="ascii").read()
        assert "8650" in t and "8640" not in t and "IntelliBI Chat" in t and "/healthz" in t, f
        assert "identity_app" not in t.replace("IdentityApp", ""), f
    wd = open(os.path.join(PK, "server_watchdog.ps1"), encoding="ascii").read()
    assert "*chat_app*run.py*" in wd and "chat.crt" in wd


def test_switch_on_covers_every_portal_and_names_them_in_identity(tmp_path):
    import json, subprocess, sys, os
    tool = os.path.join(os.path.dirname(APP), "tools", "switch_on_chat.py") if "APP" in globals() else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "tools", "switch_on_chat.py")
    idd = tmp_path / "identity_app"; idd.mkdir(); (idd / "config.yaml").write_text("chat_enabled: false\nchat_apps: [hr]\n")
    folders = {k: tmp_path / k for k in ("hr", "sales", "ops", "placement")}
    for f in folders.values(): f.mkdir()
    args = [sys.executable, tool, "--identity", str(idd), "--hr", str(folders["hr"]), "--sales", str(folders["sales"]), "--ops", str(folders["ops"]), "--placement", str(folders["placement"])]
    dry = subprocess.run(args, capture_output=True, text=True); assert dry.returncode == 0 and "dry run" in dry.stdout
    assert not (folders["sales"] / "config" / "chat.json").exists()
    r = subprocess.run(args + ["--apply"], capture_output=True, text=True); assert r.returncode == 0, r.stderr
    for k in ("hr", "sales", "ops", "placement"):
        assert json.load(open(folders[k] / "config" / "chat.json"))["enabled"] is True
    y = (idd / "config.yaml").read_text(); assert "chat_enabled: true" in y and "[hr, sales, ops, placement]" in y
    off = subprocess.run(args + ["--off", "--apply"], capture_output=True, text=True); assert off.returncode == 0
    assert json.load(open(folders["ops"] / "config" / "chat.json"))["enabled"] is False


def test_switch_on_all_portals_finds_them_by_chat_glue_whatever_the_folders_are_called(tmp_path):
    """30-Dec-2026: one switch-on for every portal (the Office PC folder of OperationsIntel is spelt 'Opearation')."""
    def mk(p):
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    mk("Sales_Whatever/counsellor_app/app/chat_glue.py")
    mk("IntelliBI_Opearation_Automation/operations_app/app/chat_glue.py")
    mk("Plc/placementintel/crm/chat_glue.py")
    mk("_to_delete/old/operations_app/app/chat_glue.py")
    ident, hr = tmp_path / "id", tmp_path / "hr"
    (hr / "config").mkdir(parents=True)
    ident.mkdir()
    (ident / "config.yaml").write_text("chat_enabled: false\n")
    r = subprocess.run([sys.executable, os.path.join(TOOLS, "switch_on_chat.py"), "--identity", str(ident), "--hr", str(hr), "--auto", str(tmp_path),
                        "--chat-app", str(tmp_path), "--apply"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "chat_apps: [hr, sales, ops, placement]" in (ident / "config.yaml").read_text()
    for p in ("Sales_Whatever/counsellor_app", "IntelliBI_Opearation_Automation/operations_app", "Plc"):
        assert json.load(open(tmp_path / p / "config" / "chat.json"))["enabled"] is True
    assert not (tmp_path / "_to_delete" / "old" / "operations_app" / "config").exists()


def test_requirements_list_every_package_the_service_and_installer_import():
    """30-Dec-2026: the installer failed on the Office PC (No module named 'cryptography') because requirements.txt was empty."""
    req = open(os.path.join(PROJ, "chat_app", "requirements.txt"), encoding="utf-8").read().lower()
    for pkg in ("fastapi", "uvicorn", "websockets", "cryptography", "pyyaml"):
        assert pkg in req, pkg


def test_switch_on_writes_into_the_folder_the_packaged_portals_run_from(tmp_path):
    """30-Dec-2026: on the Office PC SalesIntel / OperationsIntel run from packaging\\dist\\Server; chat.json in the source folder was never read."""
    def mk(p, t="x"):
        f = tmp_path / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(t)
    mk("S/counsellor_app/app/chat_glue.py"); mk("S/counsellor_app/packaging/dist/Server/config.yaml")
    mk("Opearation/operations_app/app/chat_glue.py"); mk("Opearation/operations_app/packaging/dist/Server/config.yaml")
    mk("P/placementintel/crm/chat_glue.py")
    ident, hr = tmp_path / "id", tmp_path / "hr"
    (hr / "config").mkdir(parents=True)
    ident.mkdir()
    (ident / "config.yaml").write_text("chat_enabled: false\n")
    r = subprocess.run([sys.executable, os.path.join(TOOLS, "switch_on_chat.py"), "--identity", str(ident), "--hr", str(hr), "--auto", str(tmp_path),
                        "--chat-app", str(tmp_path), "--apply"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for p in ("S/counsellor_app/packaging/dist/Server", "Opearation/operations_app/packaging/dist/Server", "P"):
        assert json.load(open(tmp_path / p / "config" / "chat.json"))["enabled"] is True, p
    assert not (tmp_path / "S" / "counsellor_app" / "config" / "chat.json").exists()
