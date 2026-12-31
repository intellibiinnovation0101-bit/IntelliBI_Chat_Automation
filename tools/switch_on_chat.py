"""Switch chat on (or off) in the places that need it, without printing any secret.   Dry run unless --apply.

    python tools/switch_on_chat.py --identity <identity_app> --hr <HRIntel project folder> --apply        switch chat on for HRIntel
    python tools/switch_on_chat.py --identity <identity_app> --hr <HRIntel project folder> --off --apply  switch it off again (nothing else changes)
    python tools/switch_on_chat.py --chat-app <chat_app> --probe on --apply                               WebSocket proof mode on (then --probe off)
    python tools/switch_on_chat.py --identity ... --hr ... --status

What it changes (each file is copied to <name>.before_chat_<time> first):
  * Identity  config.yaml : chat_enabled: true, chat_apps: [hr]            (restart Identity afterwards)
  * HRIntel   config/chat.json : {"enabled": true, "ws_url": "wss://chat.intellibi.internal/ws"}   (restart HRIntel afterwards)
  * chat      config.yaml : probe_enabled: true|false                      (restart the chat service afterwards)
Chat people only appear if the person is signed in with IntelliBI Sign-in, so HRIntel's sign-in (config/sso.json) must already be on."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time

TS = time.strftime("%Y%m%d_%H%M%S")


def backup(path: str) -> None:
    if os.path.exists(path):
        shutil.copy2(path, f"{path}.before_chat_{TS}")


def set_yaml_keys(path: str, values: dict, apply: bool) -> list:
    """Sets top-level `key: value` lines in a YAML file by text edit (keeps comments and everything else). Returns the changes made."""
    raw = open(path, "r", encoding="utf-8", newline="").read() if os.path.exists(path) else ""
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(nl) if raw else []
    changes = []
    for key, val in values.items():
        rx = re.compile(r"^" + re.escape(key) + r"\s*:")
        idx = [i for i, ln in enumerate(lines) if rx.match(ln)]
        new = f"{key}: {val}"
        if idx:
            cur = re.sub(r"\s+#.*$", "", lines[idx[0]]).strip()
            if cur != new:
                changes.append(f"{key}: {cur.split(':', 1)[1].strip()} -> {val}")
                lines[idx[0]] = new
        else:
            changes.append(f"{key}: (not set) -> {val}")
            while lines and lines[-1] == "":
                lines.pop()
            lines.append(new)
            lines.append("")
    if changes and apply:
        backup(path)
        open(path, "w", encoding="utf-8", newline="").write(nl.join(lines))
    return changes


def read_yaml_key(path: str, key: str) -> str:
    try:
        for ln in open(path, "r", encoding="utf-8"):
            m = re.match(r"^" + re.escape(key) + r"\s*:\s*([^#\r\n]*)", ln)
            if m:
                return m.group(1).strip()
    except OSError:
        pass
    return "(not set)"


def hr_cfg_path(hr: str) -> str:
    """HRIntel keeps config/ in the PROJECT folder (the parent of hrintel_app); accept either."""
    if os.path.isdir(os.path.join(hr, "hrintel")) and os.path.exists(os.path.join(hr, "run.py")):
        hr = os.path.dirname(os.path.abspath(hr))
    return os.path.join(hr, "config", "chat.json")


def find_portals(parent: str) -> dict:
    """sales / ops / placement folders under `parent`, found by their chat_glue.py (a project folder may be named anything, e.g. a misspelt one)."""
    marks = {"sales": ("counsellor_app", "app"), "ops": ("operations_app", "app"), "placement": ("placementintel", "crm")}
    out = {}
    try:
        subs = sorted(d for d in os.listdir(parent) if os.path.isdir(os.path.join(parent, d)) and d.lower() not in ("_to_delete", "archive"))
    except OSError:
        return out
    for d in subs:
        for key, (top, sub) in marks.items():
            if key in out:
                continue
            if os.path.exists(os.path.join(parent, d, top, sub, "chat_glue.py")):
                root = os.path.join(parent, d, top) if key != "placement" else os.path.join(parent, d)
                # 30-Dec-2026: SalesIntel and OperationsIntel run as programs from <project>\packaging\dist\Server (the folder that holds their config.yaml and
                # config\sso.json): the chat setting must be written THERE, the source folder's config\ is not read by the running program
                frozen = os.path.join(root, "packaging", "dist", "Server")
                out[key] = frozen if key in ("sales", "ops") and os.path.isfile(os.path.join(frozen, "config.yaml")) else root
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--identity", default="", help="Identity's identity_app folder")
    ap.add_argument("--hr", default="", help="HRIntel project folder (or hrintel_app)")
    ap.add_argument("--sales", default="", help="SalesIntel counsellor_app folder (Phase 2)")
    ap.add_argument("--ops", default="", help="OperationsIntel operations_app folder (Phase 2)")
    ap.add_argument("--placement", default="", help="PlacementIntel project folder (Phase 2)")
    ap.add_argument("--auto", default="", metavar="PARENT", help="find SalesIntel / OperationsIntel / PlacementIntel next to Identity: every folder under PARENT is "
                                                              "recognised by its chat_glue.py (folder names on a PC do not matter)")
    ap.add_argument("--chat-app", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chat_app"))
    ap.add_argument("--ws-url", default="wss://chat.intellibi.internal/ws")
    ap.add_argument("--probe", choices=["on", "off"], default="")
    ap.add_argument("--off", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    done = []
    if a.auto:
        found = find_portals(a.auto)
        for k in ("sales", "ops", "placement"):
            if not getattr(a, k) and found.get(k):
                setattr(a, k, found[k])
        print("portals found:", ", ".join(f"{k}={found[k]}" for k in found) or "none", "| not found:", ", ".join(k for k in ("sales", "ops", "placement") if k not in found) or "none")
    others = {"sales": a.sales, "ops": a.ops, "placement": a.placement}          # Phase 2 portals: their own config/chat.json under the folder given
    wanted = [k for k, v in (("hr", a.hr), *others.items()) if v]
    if a.status:
        if a.identity:
            c = os.path.join(a.identity, "config.yaml")
            print("Identity chat_enabled:", read_yaml_key(c, "chat_enabled"), "  chat_apps:", read_yaml_key(c, "chat_apps"))
        if a.hr:
            p = hr_cfg_path(a.hr)
            try:
                d = json.load(open(p, encoding="utf-8"))
            except (OSError, ValueError):
                d = {}
            print("HRIntel chat enabled:", d.get("enabled") is True, "  ws_url:", d.get("ws_url", ""))
        print("chat probe_enabled:", read_yaml_key(os.path.join(a.chat_app, "config.yaml"), "probe_enabled"))
        return 0
    if a.probe:
        ch = set_yaml_keys(os.path.join(a.chat_app, "config.yaml"), {"probe_enabled": "true" if a.probe == "on" else "false"}, a.apply)
        done += [("chat config.yaml", c) for c in ch]
    if a.identity:
        vals = {"chat_enabled": "false" if a.off else "true"}
        if not a.off:
            vals["chat_apps"] = "[" + ", ".join(wanted or ["hr"]) + "]"       # exactly the portals being switched on now (HRIntel only when none is named)
        done += [("Identity config.yaml", c) for c in set_yaml_keys(os.path.join(a.identity, "config.yaml"), vals, a.apply)]
    if a.hr:
        p = hr_cfg_path(a.hr)
        try:
            cur = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            cur = {}
        new = dict(cur, enabled=not a.off, ws_url=cur.get("ws_url") or a.ws_url)
        if new != cur:
            done.append(("HRIntel config/chat.json", f"enabled: {cur.get('enabled', False)} -> {new['enabled']}"))
            if a.apply:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                backup(p)
                json.dump(new, open(p, "w", encoding="utf-8"), indent=2)
    for key, folder in others.items():
        if not folder:
            continue
        p = os.path.join(folder, "config", "chat.json")
        try:
            cur = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            cur = {}
        new = dict(cur, enabled=not a.off, ws_url=cur.get("ws_url") or a.ws_url)
        if new != cur:
            done.append((key + " config/chat.json", f"enabled: {cur.get('enabled', False)} -> {new['enabled']}"))
            if a.apply:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                backup(p)
                json.dump(new, open(p, "w", encoding="utf-8"), indent=2)
    if not (a.probe or a.identity or a.hr or any(others.values())):
        print("nothing to do: give --identity and/or a portal (--hr, --sales, --ops, --placement), or --probe on|off", file=sys.stderr)
        return 2
    for where, what in done:
        print(("changed  " if a.apply else "would change  ") + where + ": " + what)
    if not done:
        print("already as wanted - nothing changed")
    elif not a.apply:
        print("(dry run - add --apply to make the change)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
