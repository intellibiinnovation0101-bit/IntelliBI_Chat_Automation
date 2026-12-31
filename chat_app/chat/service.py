"""Chat rules and storage (no network here, so every rule is unit-testable). Message text is never written to a log or to the audit trail."""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from .errors import ChatError, now
from .away import AwayMixin
from .compliance import ComplianceMixin
from .files import FilesMixin, Scanner
from .groups import GroupsMixin
from .store import Store

PEOPLE_FIELDS = ("emp_id", "name", "dept", "desig", "branch", "mgr", "status")


def dm_id(a: str, b: str) -> str:
    x, y = sorted([a, b])
    return f"dm:{x}:{y}"


def _fts_query(q: str) -> str:
    """Every word must appear (prefix match on the last one). Punctuation is dropped so a user cannot inject FTS syntax."""
    words = re.findall(r"[\w]+", q or "", flags=re.UNICODE)[:8]
    if not words:
        return ""
    return " ".join('"%s"' % w for w in words[:-1]) + (" " if len(words) > 1 else "") + '"%s"*' % words[-1]


class ChatService(GroupsMixin, FilesMixin, ComplianceMixin, AwayMixin):
    def __init__(self, store: Store, *, notice_required: bool = True, max_text: int = 4000, history_page: int = 50, retention_years: float = 3.0, audit_keep_days: int = 3650,
                 group_max: int = 50, pin_max: int = 5, edit_minutes: int = 15, delete_hours: int = 24, department_groups: bool = True,
                 announcer_departments: Optional[List[str]] = None, announcer_designations: Optional[List[str]] = None,
                 files_dir: Optional[str] = None, scanner: Optional[Scanner] = None, file_max_mb: int = 20, attachments_enabled: bool = True,
                 export_designations: Optional[List[str]] = None, export_second_approvers: Optional[List[str]] = None, export_valid_days: int = 7, export_reason_min: int = 20, away_stale_minutes: int = 40):
        self.s = store
        self.notice_required = notice_required        # False (the live setting since 30-Dec-2026): nobody has to agree to the first-use notice before chatting
        self.group_max, self.pin_max, self.edit_minutes, self.delete_hours = group_max, pin_max, edit_minutes, delete_hours
        self.department_groups = department_groups
        self.announcer_departments = list(announcer_departments if announcer_departments is not None else ["HR"])
        self.announcer_designations = list(announcer_designations if announcer_designations is not None else ["Director"])
        self.max_text, self.history_page = max_text, history_page
        self.retention_years, self.audit_keep_days = retention_years, audit_keep_days
        self.init_export(export_designations if export_designations is not None else ["Director"], export_second_approvers or [], export_valid_days, export_reason_min)
        self.init_away(away_stale_minutes)
        self.init_files(files_dir or tempfile.mkdtemp(prefix="chatfiles-"), scanner or Scanner([]), file_max_mb, attachments_enabled)

    # ------------------------------------------------------------------ people
    def sync_people(self, people: List[Dict[str, Any]]) -> Dict[str, int]:
        """Replace the directory with what Identity says is eligible. Anyone no longer listed becomes ineligible (their history stays)."""
        t, seen, added, dropped = now(), set(), 0, 0
        with self.s.tx():
            for p in people:
                eid = str(p.get("emp_id") or "").strip()
                if not eid or not str(p.get("name") or "").strip():
                    continue
                seen.add(eid)
                row = self.s.one("SELECT eligible FROM person WHERE emp_id=?", (eid,))
                vals = [str(p.get(k) or "")[:120] for k in PEOPLE_FIELDS[1:]]
                if row is None:
                    self.s.x("INSERT INTO person(emp_id,name,dept,desig,branch,mgr,status,eligible,updated) VALUES(?,?,?,?,?,?,?,1,?)", [eid, *vals, t])
                    added += 1
                else:
                    self.s.x("UPDATE person SET name=?,dept=?,desig=?,branch=?,mgr=?,status=?,eligible=1,updated=? WHERE emp_id=?", [*vals, t, eid])
            for r in self.s.q("SELECT emp_id FROM person WHERE eligible=1"):
                if r["emp_id"] not in seen:
                    self.s.x("UPDATE person SET eligible=0,updated=? WHERE emp_id=?", (t, r["emp_id"]))
                    dropped += 1
        self.ensure_system_convs()
        return {"people": len(seen), "added": added, "dropped": dropped}

    def revoke(self, emp_id: str) -> None:
        self.s.x("UPDATE person SET eligible=0,updated=? WHERE emp_id=?", (now(), emp_id))

    def person(self, emp_id: str) -> Optional[Dict[str, Any]]:
        r = self.s.one("SELECT * FROM person WHERE emp_id=?", (emp_id,))
        return dict(r) if r else None

    def eligible(self, emp_id: str) -> bool:
        r = self.s.one("SELECT eligible FROM person WHERE emp_id=?", (emp_id,))
        return bool(r and r["eligible"])

    def card(self, emp_id: str) -> Dict[str, Any]:
        r = self.s.one("SELECT emp_id,name,dept,desig,branch,eligible,last_seen FROM person WHERE emp_id=?", (emp_id,))
        if not r:
            return {"id": emp_id, "name": emp_id, "dept": "", "desig": "", "branch": "", "active": False, "seen": 0}
        a = self.s.one("SELECT ts FROM avatar WHERE emp_id=?", (emp_id,))
        c = {"id": r["emp_id"], "name": r["name"], "dept": r["dept"], "desig": r["desig"], "branch": r["branch"],
             "active": bool(r["eligible"]), "seen": r["last_seen"], "pic": int(a["ts"]) if a else 0}
        o = self.ooo_of(emp_id)
        if o:
            c["ooo"] = o                                   # out of office: shown to everyone as a purple dot
        return c

    def find_people(self, me: str, q: str, limit: int = 20) -> List[Dict[str, Any]]:
        q = (q or "").strip().lower()[:40]
        rows = self.s.q("SELECT emp_id FROM person WHERE eligible=1 AND emp_id<>? ORDER BY name LIMIT 2000", (me,))
        out = []
        for r in rows:
            c = self.card(r["emp_id"])
            if not q or q in (c["name"] + " " + c["dept"] + " " + c["desig"] + " " + c["id"]).lower():
                out.append(c)
                if len(out) >= limit:
                    break
        return out

    def touch_seen(self, emp_id: str) -> None:
        self.s.x("UPDATE person SET last_seen=? WHERE emp_id=?", (now(), emp_id))

    # ------------------------------------------------------------------ conversations
    def open_dm(self, me: str, other: str) -> str:
        if me == other:
            raise ChatError("self", "You cannot start a chat with yourself.")
        if not self.eligible(me):
            raise ChatError("not-eligible", "Chat is not available for your account.")
        if not self.eligible(other):
            raise ChatError("recipient", "This person is not available on chat.")
        cid = dm_id(me, other)
        with self.s.tx():
            if not self.s.one("SELECT 1 FROM conv WHERE id=?", (cid,)):
                self.s.x("INSERT INTO conv(id,kind,created) VALUES(?,?,?)", (cid, "dm", now()))
                self.s.x("INSERT INTO member(conv,emp_id) VALUES(?,?)", (cid, me))
                self.s.x("INSERT INTO member(conv,emp_id) VALUES(?,?)", (cid, other))
        return cid

    def members(self, conv: str) -> List[str]:
        return [r["emp_id"] for r in self.s.q("SELECT emp_id FROM member WHERE conv=?", (conv,))]

    def is_member(self, conv: str, emp: str) -> bool:
        return bool(self.s.one("SELECT 1 FROM member WHERE conv=? AND emp_id=?", (conv, emp)))

    def list_convs(self, me: str) -> List[Dict[str, Any]]:
        rows = self.s.q(
            "SELECT c.id,c.kind,c.name,c.last_seq,c.last_ts,m.read_seq,m.mute,m.role,m.from_seq FROM conv c JOIN member m ON m.conv=c.id WHERE m.emp_id=? ORDER BY c.last_ts DESC", (me,))
        return [self.conv_view(me, r) for r in rows]

    def conv_view(self, me: str, r) -> Dict[str, Any]:
        """One conversation as `me` sees it. A group, department group or announcement channel gets a stand-in `peer` (its name) so every list and header works unchanged."""
        kind = r["kind"]
        others = [e for e in self.members(r["id"]) if e != me]
        last = self.s.one("SELECT sender,text,ts,seq,del_ts,kind,file FROM msg WHERE conv=? AND seq>? ORDER BY seq DESC LIMIT 1", (r["id"], r["from_seq"]))
        peer_read = peer_deliv = 0
        if others:
            lim = others[:1] if kind == "dm" else others
            reads = [self.s.one("SELECT read_seq,delivered_seq FROM member WHERE conv=? AND emp_id=?", (r["id"], e)) for e in lim]
            reads = [x for x in reads if x]
            if reads:                 # in a group a tick turns blue only once everybody has read it
                peer_read, peer_deliv = min(x["read_seq"] for x in reads), min(x["delivered_seq"] for x in reads)
        d: Dict[str, Any] = {"id": r["id"], "kind": kind, "last_seq": r["last_seq"], "read_seq": r["read_seq"], "unread": 0, "mute": bool(r["mute"]),
                             "peer_read": peer_read, "peer_delivered": peer_deliv}
        if kind == "dm":
            d["peer"] = self.card(others[0]) if others else None
            d["pins"] = self.pins(r["id"])                   # pinned messages of a one-to-one chat are kept too (they must still be there after a reload)
        else:
            d["peer"] = {"id": r["id"], "name": r["name"], "group": True, "kind": kind, "on": False, "pic": 0, "count": len(others) + 1}
            d["role"] = r["role"]
            d["can_post"] = self.can_post(r["id"], me)
            d["can_pin"] = self.can_pin(r["id"], me)
            d["pins"] = self.pins(r["id"])
            if kind == "group":
                d["members"] = [dict(self.card(e), role=self.role_of(r["id"], e)) for e in [me] + others]
        if last:
            d["last"] = {"from": last["sender"], "text": ("" if last["del_ts"] else last["text"]), "ts": last["ts"], "seq": last["seq"], "deleted": bool(last["del_ts"]), "sys": last["kind"] == "sys"}
            if last["file"] and not last["del_ts"]:
                d["last"]["file"] = json.loads(last["file"])["name"]
        else:
            d["last"] = None
        d["unread"] = self.unread_count(me, r["id"])
        return d

    def conv_one(self, me: str, conv: str) -> Optional[Dict[str, Any]]:
        r = self.s.one("SELECT c.id,c.kind,c.name,c.last_seq,c.last_ts,m.read_seq,m.mute,m.role,m.from_seq FROM conv c JOIN member m ON m.conv=c.id WHERE m.emp_id=? AND c.id=?", (me, conv))
        return self.conv_view(me, r) if r else None

    def unread_count(self, me: str, conv: str) -> int:
        r = self.s.one("SELECT COUNT(*) n FROM msg x JOIN member m ON m.conv=x.conv AND m.emp_id=? WHERE x.conv=? AND x.seq>m.read_seq AND x.sender<>? AND x.del_ts=0 AND x.kind='text'", (me, conv, me))
        return int(r["n"]) if r else 0

    def total_unread(self, me: str) -> int:
        r = self.s.one("SELECT COUNT(*) n FROM msg x JOIN member m ON m.conv=x.conv AND m.emp_id=? WHERE x.seq>m.read_seq AND x.sender<>? AND x.del_ts=0 AND x.kind='text'", (me, me))
        return int(r["n"]) if r else 0

    # ------------------------------------------------------------------ messages
    def send(self, me: str, *, conv: str = "", to: str = "", cid: str, text: str, mentions: Optional[List[str]] = None, file: str = "") -> Tuple[Dict[str, Any], bool]:
        """Store a message. Returns (message, is_new). A repeated client id (a retry after a lost connection) returns the stored message."""
        text = (text or "").replace("\r\n", "\n").strip()
        cid = str(cid or "")[:64]
        if not cid:
            raise ChatError("bad-request", "Missing message id.")
        if not text and not file:
            raise ChatError("empty", "Type a message first.")
        if len(text) > self.max_text:
            raise ChatError("too-long", f"A message can have at most {self.max_text} characters.")
        if to and not conv:
            conv = self.open_dm(me, to)
        if not conv or not self.is_member(conv, me):
            raise ChatError("no-conv", "This conversation is not available.")
        if not self.eligible(me):
            raise ChatError("not-eligible", "Chat is not available for your account.")
        kind = self.kind_of(conv)
        if kind == "dm":
            for e in self.members(conv):
                if e != me and not self.eligible(e):
                    raise ChatError("recipient", "This person is not available on chat.")
        elif not self.can_post(conv, me):
            raise ChatError("read-only", "Only HR and Directors can post announcements." if kind == "announce" else "You cannot post here.")
        mem = set(self.members(conv))
        ment = [e for e in dict.fromkeys(str(x) for x in (mentions or [])) if e in mem and e != me][:20] if kind != "announce" else []
        finfo = ""
        with self.s.tx():
            dup = self.s.one("SELECT * FROM msg WHERE conv=? AND sender=? AND cid=?", (conv, me, cid))
            if dup:
                return self._msg(dup), False
            if file:
                fr = self.s.one("SELECT * FROM file WHERE id=?", (file,))
                if not fr or fr["uploader"] != me or fr["conv"] != conv or fr["msg_id"] or not self.attach_on:
                    raise ChatError("file-gone", "That file is no longer available. Attach it again.")
                finfo = json.dumps({"id": fr["id"], "name": fr["name"], "size": fr["size"], "mime": fr["mime"]})
            row = self.s.one("SELECT last_seq FROM conv WHERE id=?", (conv,))
            seq, ts = int(row["last_seq"]) + 1, now()
            mid = self.s.insert("INSERT INTO msg(conv,seq,sender,cid,text,ts,mentions,file) VALUES(?,?,?,?,?,?,?,?)", (conv, seq, me, cid, text, ts, ",".join(ment), finfo))
            self.s.x("INSERT INTO msg_fts(rowid,text) VALUES(?,?)", (mid, (text + " " + json.loads(finfo)["name"]).strip() if finfo else text))
            if finfo:
                self.s.x("UPDATE file SET msg_id=? WHERE id=?", (mid, file))
            self.s.x("UPDATE conv SET last_seq=?,last_ts=? WHERE id=?", (seq, ts, conv))
            self.s.x("UPDATE member SET read_seq=?,delivered_seq=MAX(delivered_seq,?) WHERE conv=? AND emp_id=?", (seq, seq, conv, me))
        if kind == "announce":
            self.audit(me, "announce.post", conv, f"#{seq}")
        out = {"id": mid, "conv": conv, "seq": seq, "from": me, "text": text, "ts": ts, "cid": cid}
        if ment:
            out["mentions"] = ment
        if finfo:
            out["file"] = json.loads(finfo)
        return out, True

    @staticmethod
    def _msg(r) -> Dict[str, Any]:
        d: Dict[str, Any] = {"id": r["id"], "conv": r["conv"], "seq": r["seq"], "from": r["sender"], "text": r["text"], "ts": r["ts"], "cid": r["cid"]}
        if r["kind"] == "sys":
            d["sys"] = True
        if r["edited_ts"] and not r["del_ts"]:
            d["edited"] = r["edited_ts"]
        if r["del_ts"]:
            d["text"], d["deleted"] = "", r["del_ts"]        # the earlier text never leaves protected storage
        if r["mentions"]:
            d["mentions"] = r["mentions"].split(",")
        if r["file"] and not r["del_ts"]:
            d["file"] = json.loads(r["file"])
        return d

    def senders(self, msgs: List[Dict[str, Any]], me: str) -> Dict[str, Dict[str, Any]]:
        """Small cards for the people who wrote these messages (a group shows names above bubbles)."""
        return {e: self.card(e) for e in {m["from"] for m in msgs if m["from"] != me}}

    def history(self, me: str, conv: str, before: int = 0, limit: int = 0) -> Dict[str, Any]:
        if not self.is_member(conv, me):
            raise ChatError("no-conv", "This conversation is not available.")
        limit = max(1, min(int(limit or self.history_page), 100))
        if before and before > 0:
            rows = self.s.q("SELECT * FROM msg WHERE conv=? AND seq<? AND seq>? ORDER BY seq DESC LIMIT ?", (conv, before, self._from(me, conv), limit + 1))
        else:
            rows = self.s.q("SELECT * FROM msg WHERE conv=? AND seq>? ORDER BY seq DESC LIMIT ?", (conv, self._from(me, conv), limit + 1))
        more = len(rows) > limit
        msgs = [self._msg(r) for r in rows[:limit]][::-1]
        return {"conv": conv, "msgs": msgs, "more": more, "people": self.senders(msgs, me)}

    def _from(self, me: str, conv: str) -> int:
        r = self.s.one("SELECT from_seq FROM member WHERE conv=? AND emp_id=?", (conv, me))
        return int(r["from_seq"]) if r else 0

    def since(self, me: str, conv: str, after_seq: int, limit: int = 500) -> List[Dict[str, Any]]:
        """Catch-up after a reconnect: everything newer than what the browser already has."""
        if not self.is_member(conv, me):
            return []
        rows = self.s.q("SELECT * FROM msg WHERE conv=? AND seq>? ORDER BY seq LIMIT ?", (conv, max(int(after_seq), self._from(me, conv)), limit))
        return [self._msg(r) for r in rows]

    def mark_delivered(self, me: str) -> List[Tuple[str, int, str]]:
        """Everything addressed to `me` counts as delivered once one of their browsers is connected. Returns [(conv, seq, sender)] that changed."""
        out = []
        for r in self.s.q("SELECT m.conv,m.delivered_seq,c.last_seq,c.kind FROM member m JOIN conv c ON c.id=m.conv WHERE m.emp_id=? AND c.last_seq>m.delivered_seq", (me,)):
            self.s.x("UPDATE member SET delivered_seq=? WHERE conv=? AND emp_id=?", (r["last_seq"], r["conv"], me))
            if r["kind"] not in ("dm", "group"):
                continue                      # department groups and announcements show no ticks, so nobody is told
            for o in self.members(r["conv"]):
                if o != me:
                    out.append((r["conv"], r["last_seq"], o))
        return out

    def others_min(self, conv: str, emp: str, field: str) -> int:
        """The lowest read / delivered position among everybody in the conversation except `emp` (what a group tick means)."""
        assert field in ("read_seq", "delivered_seq")
        r = self.s.one(f"SELECT MIN({field}) v FROM member WHERE conv=? AND emp_id<>?", (conv, emp))
        return int(r["v"] or 0) if r else 0

    def mark_read(self, me: str, conv: str, seq: int) -> Optional[int]:
        """Move my read position forward (never back). Returns the new position when it changed, else None."""
        if not self.is_member(conv, me):
            raise ChatError("no-conv", "This conversation is not available.")
        last = self.s.one("SELECT last_seq FROM conv WHERE id=?", (conv,))["last_seq"]
        seq = max(0, min(int(seq), last))
        with self.s.tx():
            cur = self.s.one("SELECT read_seq FROM member WHERE conv=? AND emp_id=?", (conv, me))["read_seq"]
            if seq <= cur:
                return None
            self.s.x("UPDATE member SET read_seq=?,delivered_seq=MAX(delivered_seq,?) WHERE conv=? AND emp_id=?", (seq, seq, conv, me))
        return seq

    def search(self, me: str, q: str, conv: str = "", limit: int = 30) -> List[Dict[str, Any]]:
        fq = _fts_query(q)
        if not fq:
            return []
        sql = ("SELECT x.* FROM msg_fts f JOIN msg x ON x.id=f.rowid JOIN member m ON m.conv=x.conv AND m.emp_id=? "
               "WHERE msg_fts MATCH ? AND x.del_ts=0 AND x.kind='text' AND x.seq>m.from_seq")
        args: List[Any] = [me, fq]
        if conv:
            sql += " AND x.conv=?"
            args.append(conv)
        sql += " ORDER BY x.ts DESC LIMIT ?"
        args.append(max(1, min(limit, 100)))
        out = []
        for r in self.s.q(sql, args):
            m = self._msg(r)
            others = [e for e in self.members(r["conv"]) if e != me]
            k = self.kind_of(r["conv"])
            if k == "dm":
                m["peer"] = self.card(others[0]) if others else None
            else:
                cv = self.s.one("SELECT name FROM conv WHERE id=?", (r["conv"],))
                m["peer"] = {"id": r["conv"], "name": cv["name"] if cv else "", "group": True, "kind": k, "on": False, "pic": 0}
            m["by"] = self.card(r["sender"])["name"]
            out.append(m)
        return out

    # ------------------------------------------------------------------ preferences
    def prefs(self, me: str, waive: bool = True) -> Dict[str, Any]:
        r = self.s.one("SELECT json FROM pref WHERE emp_id=?", (me,))
        base = {"sound": True, "dnd": False, "dnd_from": "", "dnd_to": "", "preview": "full", "badge_only": False, "notice": 0}
        if r:
            try:
                base.update(json.loads(r["json"]))
            except ValueError:
                pass
        if waive and not self.notice_required and not base.get("notice"):
            base["notice"] = 1                       # shown as already accepted (nothing is recorded as an agreement)
        return base

    def set_prefs(self, me: str, d: Dict[str, Any]) -> Dict[str, Any]:
        cur = self.prefs(me, waive=False)
        if "sound" in d:
            cur["sound"] = bool(d["sound"])
        if "dnd" in d:
            cur["dnd"] = bool(d["dnd"])
        if "badge_only" in d:
            cur["badge_only"] = bool(d["badge_only"])
        for k in ("dnd_from", "dnd_to"):
            if k in d and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d|", str(d[k])):
                cur[k] = str(d[k])
        if d.get("notice") is True and not cur.get("notice"):       # the first-use notice: accepted once, recorded with the time
            cur["notice"] = now()
            self.audit(me, "notice.accepted", "", "")
        if d.get("preview") in ("full", "sender", "hidden"):
            cur["preview"] = d["preview"]
        self.s.x("INSERT INTO pref(emp_id,json) VALUES(?,?) ON CONFLICT(emp_id) DO UPDATE SET json=excluded.json", (me, json.dumps(cur)))
        if not self.notice_required and not cur.get("notice"):
            # 30-Dec-2026: the answer is shown the same way as prefs(): with the notice not required, a settings change (sound,
            # Do Not Disturb, pop-up preview...) must not bring the "I understand and agree" window up. Nothing is recorded.
            cur = dict(cur, notice=1)
        return cur

    # ------------------------------------------------------------------ pop-up dismissals (shared by every portal the person has open)
    def dismiss(self, me: str, conv: str, seq: int = 0) -> int:
        """Remembers that the pop-up for this conversation was dismissed up to this message. A later message brings it back."""
        if not self.is_member(conv, me):
            raise ChatError("no-conv", "This conversation is not available.")
        r = self.s.one("SELECT last_seq FROM conv WHERE id=?", (conv,))
        top = int(r["last_seq"]) if r else 0
        seq = min(top, seq) if seq > 0 else top
        self.s.x("INSERT INTO dismissed(emp_id,conv,seq) VALUES(?,?,?) ON CONFLICT(emp_id,conv) DO UPDATE SET seq=MAX(seq,excluded.seq)", (me, conv, seq))
        return seq

    def dismissed(self, me: str) -> Dict[str, int]:
        return {r["conv"]: int(r["seq"]) for r in self.s.q("SELECT conv,seq FROM dismissed WHERE emp_id=?", (me,))}

    # ------------------------------------------------------------------ profile pictures
    _MAGIC = (("image/png", b"\x89PNG\r\n\x1a\n"), ("image/jpeg", b"\xff\xd8\xff"), ("image/webp", b"RIFF"))

    def set_avatar(self, me: str, data_url: str, max_bytes: int = 60000) -> int:
        """A small square picture the person chose. Only PNG, JPEG or WebP, checked by content, never by what the browser says."""
        import base64
        m = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", data_url or "")
        if not m:
            raise ChatError("bad-picture", "Choose a PNG, JPEG or WebP picture.")
        if len(m.group(2)) > max_bytes * 4 // 3 + 8:
            raise ChatError("big-picture", "That picture is too large. Choose a smaller one.")
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except ValueError:
            raise ChatError("bad-picture", "Choose a PNG, JPEG or WebP picture.")
        mime = next((mt for mt, sig in self._MAGIC if raw.startswith(sig) and (mt != "image/webp" or raw[8:12] == b"WEBP")), "")
        if not mime or len(raw) > max_bytes:
            raise ChatError("bad-picture", "Choose a PNG, JPEG or WebP picture under %d KB." % (max_bytes // 1000))
        ts = now()
        self.s.x("INSERT INTO avatar(emp_id,mime,data,ts) VALUES(?,?,?,?) ON CONFLICT(emp_id) DO UPDATE SET mime=excluded.mime,data=excluded.data,ts=excluded.ts", (me, mime, raw, ts))
        return ts

    def clear_avatar(self, me: str) -> None:
        self.s.x("DELETE FROM avatar WHERE emp_id=?", (me,))

    def pictures(self, ids: List[str]) -> Dict[str, Dict[str, Any]]:
        import base64
        out: Dict[str, Dict[str, Any]] = {}
        for i in list(dict.fromkeys(ids))[:30]:
            r = self.s.one("SELECT mime,data,ts FROM avatar WHERE emp_id=?", (str(i),))
            if r:
                out[str(i)] = {"url": "data:%s;base64,%s" % (r["mime"], base64.b64encode(r["data"]).decode()), "ts": r["ts"]}
        return out

    def set_mute(self, me: str, conv: str, mute: bool) -> None:
        if not self.is_member(conv, me):
            raise ChatError("no-conv", "This conversation is not available.")
        self.s.x("UPDATE member SET mute=? WHERE conv=? AND emp_id=?", (1 if mute else 0, conv, me))

    # ------------------------------------------------------------------ audit and retention
    def audit(self, actor: str, action: str, target: str = "", detail: str = "") -> None:
        """Who did what, never what was said. Each row carries a hash of the row before it, so a removed row shows."""
        with self.s.tx():
            last = self.s.one("SELECT hash FROM audit ORDER BY id DESC LIMIT 1")
            if last:
                prev = last["hash"]
            else:
                an = self.s.one("SELECT v FROM meta WHERE k='audit_anchor'")
                prev = an["v"] if an else ""
            ts = now()
            h = hashlib.sha256(f"{prev}|{ts}|{actor}|{action}|{target}|{detail}".encode()).hexdigest()
            self.s.x("INSERT INTO audit(ts,actor,action,target,detail,prev,hash) VALUES(?,?,?,?,?,?,?)", (ts, actor, action, target[:200], detail[:500], prev, h))

    def audit_ok(self) -> bool:
        a = self.s.one("SELECT v FROM meta WHERE k='audit_anchor'")
        prev = a["v"] if a else ""
        for r in self.s.q("SELECT * FROM audit ORDER BY id"):
            if r["prev"] != prev or r["hash"] != hashlib.sha256(f"{prev}|{r['ts']}|{r['actor']}|{r['action']}|{r['target']}|{r['detail']}".encode()).hexdigest():
                return False
            prev = r["hash"]
        return True

    def purge(self, at: Optional[int] = None) -> Dict[str, int]:
        """Nightly: remove messages older than the retention period (3 years), and audit rows beyond their own limit."""
        t = at if at is not None else now()
        cutoff = t - int(self.retention_years * 365.25 * 86400)
        ids = [r["id"] for r in self.s.q("SELECT id FROM msg WHERE ts<?", (cutoff,))]
        with self.s.tx():
            for i in ids:
                self.s.x("DELETE FROM msg_fts WHERE rowid=?", (i,))
            self.s.x("DELETE FROM pin WHERE NOT EXISTS (SELECT 1 FROM msg WHERE msg.conv=pin.conv AND msg.seq=pin.seq)")
            self.s.x("DELETE FROM msg WHERE ts<?", (cutoff,))
        out = {"messages": len(ids)}
        out.update(self.purge_files(cutoff))
        out["audit"] = self.purge_audit(t)
        return out

    def purge_audit(self, t: int) -> int:
        """Audit rows older than their own limit (10 years by default). The hash chain stays checkable: the hash of the last removed row is kept as the new start."""
        cut = t - self.audit_keep_days * 86400
        last = self.s.one("SELECT id,hash FROM audit WHERE ts<? ORDER BY id DESC LIMIT 1", (cut,))
        if not last:
            return 0
        with self.s.tx():
            n = self.s.x("DELETE FROM audit WHERE id<=?", (last["id"],))
            self.s.x("INSERT INTO meta(k,v) VALUES('audit_anchor',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (last["hash"],))
        return n
