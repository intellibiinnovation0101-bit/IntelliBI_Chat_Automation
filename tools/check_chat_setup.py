"""Plain-words check of the chat set-up on this PC (changes nothing, prints no secret).
    python tools/check_chat_setup.py --identity <identity_app> --hr <HRIntel project folder>
Each line starts with OK, WARN or FAIL. FAIL = chat cannot work yet; WARN = fine if that is intended (e.g. chat is still off)."""
from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from switch_on_chat import hr_cfg_path, read_yaml_key  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get(url: str, verify: bool = True):
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with urllib.request.urlopen(url, timeout=10, context=ctx) as r:
        return json.loads(r.read().decode("utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--identity", default="")
    ap.add_argument("--hr", default="")
    ap.add_argument("--chat-app", default=os.path.join(HERE, "chat_app"))
    ap.add_argument("--host", default="chat.intellibi.internal")
    a = ap.parse_args(argv)
    bad = 0

    def line(level: str, text: str):
        nonlocal bad
        bad += level == "FAIL"
        print(f"{level:5} {text}")

    cred = os.path.join(a.chat_app, "credentials")
    for f, why in (("chat_client.secret", "chat's own key at Identity"), ("identity_public.pem", "Identity's public key")):
        line("OK" if os.path.exists(os.path.join(cred, f)) else "FAIL", f"credentials\\{f} ({why})" + ("" if os.path.exists(os.path.join(cred, f)) else " is missing - run 'Connect Chat To Identity.bat'"))
    for f in ("chat.crt", "chat.key"):
        line("OK" if os.path.exists(os.path.join(a.chat_app, "certs", f)) else "FAIL", f"certs\\{f}")
    try:
        h = get(f"https://{a.host}/healthz")
        line("OK", f"https://{a.host}/healthz answers (version {h.get('version')}, certificate {h.get('certificate_days_left')} days left)")
        line("OK" if h.get("identity_connected") else "WARN", "chat service is connected to IntelliBI Identity" if h.get("identity_connected") else
             f"chat service is NOT connected to Identity yet ({h.get('directory_error') or 'not synced yet'}) - normal until Identity has chat_enabled and was restarted")
        if h.get("attachments", True):
            line("OK" if h.get("scanner") else "WARN", "a virus scanner was found for attachments" if h.get("scanner") else
                 "NO virus scanner was found, so every attached file is held back (not sent). Windows Defender is used automatically when present; otherwise set scan_command in config.yaml")
        line("WARN" if h.get("probe") else "OK", "WebSocket proof mode (probe) is ON - switch it off when done" if h.get("probe") else "WebSocket proof mode is off")
    except Exception as e:
        line("FAIL", f"https://{a.host}/healthz does not answer from this PC ({type(e).__name__}: {str(e)[:120]})")
    if a.identity:
        en = read_yaml_key(os.path.join(a.identity, "config.yaml"), "chat_enabled")
        line("OK" if en == "true" else "WARN", f"Identity chat_enabled: {en}" + ("" if en == "true" else "  (chat is off until you run 'Switch On Chat.bat')"))
    if a.hr:
        try:
            d = json.load(open(hr_cfg_path(a.hr), encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        line("OK" if d.get("enabled") is True else "WARN", f"HRIntel chat enabled: {d.get('enabled') is True}" + ("" if d.get("enabled") is True else "  (chat is off until you run 'Switch On Chat.bat')"))
    print("\nDONE." if not bad else "\nNOT READY - fix the FAIL lines above.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
