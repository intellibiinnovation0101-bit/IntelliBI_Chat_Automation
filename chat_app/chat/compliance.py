"""Compliance export. Private conversations are never read inside the product. Content leaves protected storage only through this path:
a Director asks (with a written reason), a second approver agrees when the Director is a party, the export is prepared once, encrypted with a
one-time passphrase shown only to the requester, and every step is written to the audit trail (never with message text). Employees can see
how many exports were prepared this year."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import secrets
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .errors import ChatError, now

MAGIC = b"IBX1"
MAX_FILES_BYTES = 150 * 1024 * 1024


def encrypt_export(data: bytes, passphrase: str) -> bytes:
    salt, nonce = os.urandom(16), os.urandom(12)
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    return MAGIC + salt + nonce + AESGCM(key).encrypt(nonce, data, MAGIC)


def decrypt_export(blob: bytes, passphrase: str) -> bytes:
    if blob[:4] != MAGIC:
        raise ValueError("not an IntelliBI export")
    salt, nonce, ct = blob[4:20], blob[20:32], blob[32:]
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    return AESGCM(key).decrypt(nonce, ct, MAGIC)


def make_passphrase() -> str:
    alpha = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alpha) for _ in range(5)) for _ in range(5))


class ComplianceMixin:
    """Mixed into ChatService. Needs: self.s, self.audit, self.members, self.card, self.eligible, self.export_cfg (dict)."""

    def init_export(self, designations: List[str], second_approvers: List[str], valid_days: int, reason_min: int) -> None:
        self.export_cfg = {"designations": [d.lower() for d in designations], "second": list(second_approvers), "valid_days": int(valid_days), "reason_min": int(reason_min)}

    # ------------------------------------------------------------------ who
    def is_authority(self, emp: str) -> bool:
        r = self.s.one("SELECT desig,eligible FROM person WHERE emp_id=?", (emp,))
        if not r or not r["eligible"]:
            return False
        d = (r["desig"] or "").lower()
        return any(w in d for w in self.export_cfg["designations"])

    def is_approver(self, emp: str) -> bool:
        if self.is_authority(emp):
            return True
        r = self.s.one("SELECT eligible FROM person WHERE emp_id=?", (emp,))
        return bool(r and r["eligible"] and emp in self.export_cfg["second"])

    def _authorities(self) -> List[str]:
        return [r["emp_id"] for r in self.s.q("SELECT emp_id FROM person WHERE eligible=1") if self.is_approver(r["emp_id"])]

    def scope_convs(self, kind: str, value: str) -> List[str]:
        if kind == "person":
            return [r["conv"] for r in self.s.q("SELECT conv FROM member WHERE emp_id=?", (value,))]
        if kind == "pair":
            a, _, b = value.partition(",")
            from .service import dm_id
            cid = dm_id(a.strip(), b.strip())
            return [cid] if self.s.one("SELECT 1 FROM conv WHERE id=?", (cid,)) else []
        if kind == "conv":
            return [value] if self.s.one("SELECT 1 FROM conv WHERE id=?", (value,)) else []
        raise ChatError("bad-request", "Choose a person, a pair of people, or a conversation.")

    def _party(self, emp: str, convs: List[str], kind: str, value: str) -> bool:
        if kind == "person" and value == emp:
            return True
        if kind == "pair" and emp in [x.strip() for x in value.split(",")]:
            return True
        # being in the company-wide Announcements, or in your own department group, does not make you a party to someone's private conversations
        private = [c for c in convs if self.kind_of(c) in ("dm", "group") or kind == "conv"]
        return any(emp in self.members(c) for c in private)

    def approvers_for(self, requester: str, convs: List[str], kind: str, value: str) -> List[str]:
        return [e for e in self._authorities() if e != requester and not self._party(e, convs, kind, value)]

    # ------------------------------------------------------------------ requests
    def request_export(self, me: str, kind: str, value: str, date_from: int, date_to: int, reason: str) -> Dict[str, Any]:
        if not self.is_authority(me):
            raise ChatError("denied", "Only the authorised Directors can ask for a compliance export.")
        reason = (reason or "").strip()
        if len(reason) < self.export_cfg["reason_min"]:
            raise ChatError("reason", f"Write the reason in at least {self.export_cfg['reason_min']} characters.")
        value = str(value or "").strip()
        convs = self.scope_convs(kind, value)
        if not convs:
            raise ChatError("empty-scope", "There is no such conversation.")
        party = self._party(me, convs, kind, value)
        if party and not self.approvers_for(me, convs, kind, value):
            raise ChatError("no-approver", "You are part of these conversations and there is no other authorised person who can approve. Ask the Director to name a second approver in the settings.")
        rid, t = secrets.token_hex(8), now()
        status = "pending" if party else "approved"
        self.s.x("INSERT INTO export_req(id,requester,kind,value,date_from,date_to,reason,party,status,approver,created,decided,expires) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (rid, me, kind, value, int(date_from or 0), int(date_to or 0), reason[:1000], 1 if party else 0, status, "" if party else me, t, 0 if party else t,
                  0 if party else t + self.export_cfg["valid_days"] * 86400))
        self.audit(me, "export.request", rid, f"{kind}:{value} party={int(party)} reason={reason[:300]}")
        return self._export_row(rid)

    def decide_export(self, me: str, rid: str, ok: bool, note: str = "") -> Dict[str, Any]:
        r = self.s.one("SELECT * FROM export_req WHERE id=?", (rid,))
        if not r or r["status"] != "pending":
            raise ChatError("bad-request", "This request is not waiting for a decision.")
        convs = self.scope_convs(r["kind"], r["value"])
        if me == r["requester"] or me not in self.approvers_for(r["requester"], convs, r["kind"], r["value"]):
            raise ChatError("denied", "You cannot decide this request (you asked for it, or you are part of these conversations).")
        t = now()
        self.s.x("UPDATE export_req SET status=?,approver=?,note=?,decided=?,expires=? WHERE id=?",
                 ("approved" if ok else "denied", me, (note or "")[:300], t, t + self.export_cfg["valid_days"] * 86400 if ok else 0, rid))
        self.audit(me, "export.approve" if ok else "export.deny", rid, (note or "")[:200])
        return self._export_row(rid)

    def _export_row(self, rid: str) -> Dict[str, Any]:
        r = self.s.one("SELECT * FROM export_req WHERE id=?", (rid,))
        d = {k: r[k] for k in ("id", "requester", "kind", "value", "date_from", "date_to", "reason", "party", "status", "approver", "note", "created", "decided", "prepared", "expires")}
        d["requester_name"] = (self.card(r["requester"]) or {}).get("name", r["requester"])
        d["approver_name"] = (self.card(r["approver"]) or {}).get("name", "") if r["approver"] else ""
        d["scope_name"] = self._scope_name(r["kind"], r["value"])
        if d["status"] == "approved" and d["expires"] and d["expires"] < now():
            d["status"] = "expired"
        return d

    def _scope_name(self, kind: str, value: str) -> str:
        nm = lambda e: (self.card(e) or {}).get("name", e)
        if kind == "person":
            return f"All conversations of {nm(value)}"
        if kind == "pair":
            return " and ".join(nm(x.strip()) for x in value.split(","))
        c = self.s.one("SELECT name FROM conv WHERE id=?", (value,))
        return (c["name"] if c and c["name"] else value)

    def list_exports(self, me: str) -> Dict[str, Any]:
        if not self.is_approver(me):
            raise ChatError("denied", "Only the authorised Directors can see compliance exports.")
        mine = [self._export_row(r["id"]) for r in self.s.q("SELECT id FROM export_req WHERE requester=? ORDER BY created DESC LIMIT 30", (me,))]
        pend = []
        for r in self.s.q("SELECT id FROM export_req WHERE status='pending' ORDER BY created"):
            row = self.s.one("SELECT * FROM export_req WHERE id=?", (r["id"],))
            if me in self.approvers_for(row["requester"], self.scope_convs(row["kind"], row["value"]), row["kind"], row["value"]):
                pend.append(self._export_row(r["id"]))
        return {"mine": mine, "pending": pend}

    def pending_count(self, me: str) -> int:
        try:
            return len(self.list_exports(me)["pending"]) if self.is_approver(me) else 0
        except Exception:
            return 0

    def exports_this_year(self) -> int:
        y = dt.datetime.now(dt.timezone.utc).year
        a, b = int(dt.datetime(y, 1, 1, tzinfo=dt.timezone.utc).timestamp()), int(dt.datetime(y + 1, 1, 1, tzinfo=dt.timezone.utc).timestamp())
        return int(self.s.one("SELECT COUNT(*) n FROM export_req WHERE prepared>=? AND prepared<?", (a, b))["n"])

    # ------------------------------------------------------------------ the export itself
    def prepare_export(self, me: str, rid: str) -> Tuple[bytes, str, str]:
        """Builds the archive once, encrypts it, returns (encrypted bytes, passphrase, file name). The passphrase is not kept anywhere."""
        r = self.s.one("SELECT * FROM export_req WHERE id=?", (rid,))
        if not r or r["requester"] != me:
            raise ChatError("denied", "This export is not yours.")
        if r["status"] != "approved" or r["prepared"]:
            raise ChatError("bad-request", "This export has been prepared already or is not approved.")
        if r["expires"] < now():
            raise ChatError("expired", "This approval has expired. Make a new request.")
        convs = self.scope_convs(r["kind"], r["value"])
        buf, n_msgs, n_files, skipped = io.BytesIO(), 0, 0, []
        total = 0
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for cid in convs:
                c = self.s.one("SELECT * FROM conv WHERE id=?", (cid,))
                mem = [dict(emp_id=e, name=(self.card(e) or {}).get("name", e), role=self.role_of(cid, e) if hasattr(self, "role_of") else "") for e in self.members(cid)]
                q, args = "SELECT * FROM msg WHERE conv=?", [cid]
                if r["date_from"]:
                    q += " AND ts>=?"; args.append(r["date_from"])
                if r["date_to"]:
                    q += " AND ts<=?"; args.append(r["date_to"])
                msgs = []
                for m in self.s.q(q + " ORDER BY seq", args):
                    d = {"seq": m["seq"], "from": m["sender"], "from_name": (self.card(m["sender"]) or {}).get("name", m["sender"]), "time": dt.datetime.fromtimestamp(m["ts"], dt.timezone.utc).isoformat(),
                         "kind": m["kind"], "text": m["text"]}
                    if m["edited_ts"]:
                        d["edited_at"] = dt.datetime.fromtimestamp(m["edited_ts"], dt.timezone.utc).isoformat()
                        d["previous_texts"] = [{"text": h.get("t", ""), "at": dt.datetime.fromtimestamp(h.get("at", 0), dt.timezone.utc).isoformat()} for h in (json.loads(m["prev"]) if m["prev"] else [])]
                    if m["del_ts"]:
                        d["deleted_for_everyone_at"] = dt.datetime.fromtimestamp(m["del_ts"], dt.timezone.utc).isoformat()
                        d["deleted_by"] = m["del_by"]
                    if m["file"]:
                        fi = json.loads(m["file"]); d["file"] = fi
                        p = self.file_path(fi["id"])
                        if os.path.exists(p) and total + fi["size"] <= MAX_FILES_BYTES:
                            z.write(p, f"files/{fi['id']}_{fi['name']}"); total += fi["size"]; n_files += 1
                        else:
                            skipped.append(fi["id"])
                    msgs.append(d); n_msgs += 1
                z.writestr(f"conversations/{cid.replace(':', '_')}.json", json.dumps({"id": cid, "kind": c["kind"], "name": c["name"], "members": mem, "messages": msgs}, indent=1, ensure_ascii=False))
            z.writestr("README.txt", "IntelliBI compliance export. Handle as confidential. Messages show the original text, earlier versions of edited messages, and messages deleted for everyone.\n"
                                      "Prepared for the requester named in manifest.json; this export is recorded in the audit trail and counted in the yearly total employees can see.\n")
            z.writestr("manifest.json", json.dumps({"request": rid, "requester": self._export_row(rid)["requester_name"], "approver": self._export_row(rid)["approver_name"], "scope": self._scope_name(r["kind"], r["value"]),
                                                    "from": r["date_from"], "to": r["date_to"], "reason": r["reason"], "prepared": now(), "conversations": len(convs), "messages": n_msgs,
                                                    "files_included": n_files, "files_not_included": skipped}, indent=1))
        phrase = make_passphrase()
        blob = encrypt_export(buf.getvalue(), phrase)
        self.s.x("UPDATE export_req SET prepared=?,status='prepared' WHERE id=?", (now(), rid))
        self.audit(me, "export.prepare", rid, f"{len(convs)} conversations, {n_msgs} messages, {n_files} files")
        return blob, phrase, f"IntelliBI_export_{rid}.ibexport"
