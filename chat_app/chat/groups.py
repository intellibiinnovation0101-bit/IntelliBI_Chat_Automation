"""Phase 3 rules: groups, department groups, announcements, edit, delete, pins and mentions. No network here, so every rule is unit-testable.
Message text is never written to a log or to the audit trail. A message that is edited or deleted keeps its earlier text in protected storage
(msg.prev / msg.text) that no screen reads; only the authorised, audit-logged compliance export (a later phase) may."""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

ANNOUNCE = "announce"


def _clean_name(n: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", "", str(n or "")).strip()[:60]


def _slug(dept: str) -> str:
    return "d:" + re.sub(r"[^a-z0-9]+", "-", dept.lower()).strip("-")[:40]


class GroupsMixin:
    # these come from ChatService
    s: Any
    group_max = 50
    pin_max = 5
    edit_minutes = 15
    delete_hours = 24
    department_groups = True
    announcer_departments: List[str] = ["HR"]
    announcer_designations: List[str] = ["Director"]

    # ------------------------------------------------------------------ who may do what
    def can_announce(self, emp: str) -> bool:
        p = self.person(emp)
        if not p or not p.get("eligible", 1):
            return False
        d, g = (p.get("dept") or "").strip().lower(), (p.get("desig") or "").lower()
        return d in [x.lower() for x in self.announcer_departments] or any(x.lower() in g for x in self.announcer_designations if x)

    def kind_of(self, conv: str) -> str:
        r = self.s.one("SELECT kind FROM conv WHERE id=?", (conv,))
        return r["kind"] if r else ""

    def role_of(self, conv: str, emp: str) -> str:
        r = self.s.one("SELECT role FROM member WHERE conv=? AND emp_id=?", (conv, emp))
        return r["role"] if r else ""

    def can_post(self, conv: str, emp: str) -> bool:
        k = self.kind_of(conv)
        if not self.is_member(conv, emp):
            return False
        return self.can_announce(emp) if k == "announce" else True

    def can_manage(self, conv: str, emp: str) -> bool:
        return self.kind_of(conv) == "group" and self.role_of(conv, emp) == "admin"

    def can_pin(self, conv: str, emp: str) -> bool:
        k = self.kind_of(conv)
        if not self.is_member(conv, emp):
            return False
        if k == "dm":
            return True
        if k == "group":
            return self.role_of(conv, emp) == "admin"
        return self.can_announce(emp)                       # department group and announcements: HR and Directors

    # ------------------------------------------------------------------ system conversations (kept in step with the directory)
    def ensure_system_convs(self) -> Dict[str, int]:
        """The Announcements channel (everyone who is eligible) and one group per department. Safe to run again; called after every directory sync."""
        from .service import now
        t, changed = now(), 0
        with self.s.tx():
            if not self.s.one("SELECT 1 FROM conv WHERE id=?", (ANNOUNCE,)):
                self.s.x("INSERT INTO conv(id,kind,created,name,key) VALUES(?,?,?,?,?)", (ANNOUNCE, "announce", t, "Announcements", ANNOUNCE))
            want: Dict[str, set] = {ANNOUNCE: set()}
            names: Dict[str, str] = {}
            people = self.s.q("SELECT emp_id,dept FROM person WHERE eligible=1")
            for r in people:
                want[ANNOUNCE].add(r["emp_id"])
                d = (r["dept"] or "").strip()
                if self.department_groups and d:
                    want.setdefault(_slug(d), set()).add(r["emp_id"]); names[_slug(d)] = d
            for cid, ids in want.items():
                if cid != ANNOUNCE and len(ids) < 2:             # a department of one person has nobody to talk to ...
                    for e in self.members(cid):                  # ... but whoever left or moved to another department must still lose access to what is said there
                        if e not in ids:
                            self.s.x("DELETE FROM member WHERE conv=? AND emp_id=?", (cid, e)); changed += 1
                    continue
                if cid != ANNOUNCE and not self.s.one("SELECT 1 FROM conv WHERE id=?", (cid,)):
                    self.s.x("INSERT INTO conv(id,kind,created,name,key) VALUES(?,?,?,?,?)", (cid, "dept", t, names.get(cid, cid), cid))
                last = self.s.one("SELECT last_seq FROM conv WHERE id=?", (cid,))["last_seq"]
                have = {r["emp_id"] for r in self.s.q("SELECT emp_id FROM member WHERE conv=?", (cid,))}
                for e in sorted(ids - have):
                    self.s.x("INSERT INTO member(conv,emp_id,read_seq,delivered_seq,from_seq,joined) VALUES(?,?,?,?,?,?)", (cid, e, last, last, last, t)); changed += 1
                for e in sorted(have - ids):
                    self.s.x("DELETE FROM member WHERE conv=? AND emp_id=?", (cid, e)); changed += 1
            for r in self.s.q("SELECT id FROM conv WHERE kind='dept'"):              # a department that no longer exists loses its members
                if r["id"] not in want:
                    self.s.x("DELETE FROM member WHERE conv=?", (r["id"],))
        return {"changed": changed}

    # ------------------------------------------------------------------ groups
    def _sys(self, conv: str, actor: str, text: str) -> Dict[str, Any]:
        """A line in the conversation that says what happened ("Asha added Bhavin"). Never counts as unread."""
        from .service import now
        ts = now()
        row = self.s.one("SELECT last_seq FROM conv WHERE id=?", (conv,))
        seq = int(row["last_seq"]) + 1
        mid = self.s.insert("INSERT INTO msg(conv,seq,sender,cid,text,ts,kind) VALUES(?,?,?,?,?,?,'sys')", (conv, seq, actor, "sys-" + uuid.uuid4().hex[:16], text, ts))
        self.s.x("UPDATE conv SET last_seq=?,last_ts=? WHERE id=?", (seq, ts, conv))
        return {"id": mid, "conv": conv, "seq": seq, "from": actor, "text": text, "ts": ts, "cid": "", "sys": True}

    def _first(self, emp: str) -> str:
        p = self.person(emp)
        return ((p or {}).get("name") or emp).split(" ")[0]

    def create_group(self, me: str, name: str, members: List[str]) -> Tuple[str, List[Dict[str, Any]]]:
        from .service import ChatError, now
        if not self.eligible(me):
            raise ChatError("not-eligible", "Chat is not available for your account.")
        name = _clean_name(name)
        if not name:
            raise ChatError("name", "Give the group a name.")
        ids = [e for e in dict.fromkeys(str(x) for x in members) if e and e != me]
        if not ids:
            raise ChatError("members", "Choose at least one person.")
        if len(ids) + 1 > self.group_max:
            raise ChatError("too-many", f"A group can have at most {self.group_max} people.")
        for e in ids:
            if not self.eligible(e):
                raise ChatError("recipient", "One of the people is not available on chat.")
        cid, t = "g:" + uuid.uuid4().hex[:16], now()
        with self.s.tx():
            self.s.x("INSERT INTO conv(id,kind,created,name,creator) VALUES(?,?,?,?,?)", (cid, "group", t, name, me))
            self.s.x("INSERT INTO member(conv,emp_id,role,joined) VALUES(?,?,?,?)", (cid, me, "admin", t))
            for e in ids:
                self.s.x("INSERT INTO member(conv,emp_id,joined) VALUES(?,?,?)", (cid, e, t))
            sysm = self._sys(cid, me, f"{self._first(me)} created the group")
            self.s.x("UPDATE member SET read_seq=?,delivered_seq=? WHERE conv=?", (sysm["seq"], sysm["seq"], cid))
        self.audit(me, "group.create", cid, f"{len(ids) + 1} people")
        return cid, [sysm]

    def add_members(self, me: str, conv: str, emps: List[str]) -> Tuple[List[str], List[Dict[str, Any]]]:
        from .service import ChatError, now
        if not self.can_manage(conv, me):
            raise ChatError("denied", "Only a group admin can do that.")
        have = set(self.members(conv))
        new = [e for e in dict.fromkeys(str(x) for x in emps) if e and e not in have]
        if not new:
            raise ChatError("members", "Choose someone who is not already in the group.")
        if len(have) + len(new) > self.group_max:
            raise ChatError("too-many", f"A group can have at most {self.group_max} people.")
        for e in new:
            if not self.eligible(e):
                raise ChatError("recipient", "One of the people is not available on chat.")
        msgs = []
        with self.s.tx():
            last = self.s.one("SELECT last_seq FROM conv WHERE id=?", (conv,))["last_seq"]
            for e in new:     # a new member sees the group from now on, not what was said before
                self.s.x("INSERT INTO member(conv,emp_id,read_seq,delivered_seq,from_seq,joined) VALUES(?,?,?,?,?,?)", (conv, e, last, last, last, now()))
            m = self._sys(conv, me, f"{self._first(me)} added " + ", ".join(self._first(e) for e in new))
            msgs.append(m)
            self.s.x("UPDATE member SET read_seq=MAX(read_seq,?),delivered_seq=MAX(delivered_seq,?) WHERE conv=? AND emp_id IN (%s)" % ",".join("?" * len(new)), (m["seq"], m["seq"], conv, *new))
        self.audit(me, "group.add", conv, ",".join(new))
        return new, msgs

    def remove_member(self, me: str, conv: str, emp: str) -> List[Dict[str, Any]]:
        from .service import ChatError
        if not self.can_manage(conv, me):
            raise ChatError("denied", "Only a group admin can do that.")
        if emp == me or not self.is_member(conv, emp):
            raise ChatError("members", "That person is not in the group.")
        with self.s.tx():
            self.s.x("DELETE FROM member WHERE conv=? AND emp_id=?", (conv, emp))
            m = self._sys(conv, me, f"{self._first(me)} removed {self._first(emp)}")
        self.audit(me, "group.remove", conv, emp)
        return [m]

    def leave_group(self, me: str, conv: str) -> List[Dict[str, Any]]:
        from .service import ChatError
        if self.kind_of(conv) != "group" or not self.is_member(conv, me):
            raise ChatError("denied", "You cannot leave this conversation.")
        with self.s.tx():
            self.s.x("DELETE FROM member WHERE conv=? AND emp_id=?", (conv, me))
            left = self.s.q("SELECT emp_id,role FROM member WHERE conv=? ORDER BY joined,rowid", (conv,))
            if left and not any(r["role"] == "admin" for r in left):          # the group is never left without an admin
                self.s.x("UPDATE member SET role='admin' WHERE conv=? AND emp_id=?", (conv, left[0]["emp_id"]))
            m = self._sys(conv, me, f"{self._first(me)} left") if left else None
        self.audit(me, "group.leave", conv)
        return [m] if m else []

    def rename_group(self, me: str, conv: str, name: str) -> List[Dict[str, Any]]:
        from .service import ChatError
        if not self.can_manage(conv, me):
            raise ChatError("denied", "Only a group admin can do that.")
        name = _clean_name(name)
        if not name:
            raise ChatError("name", "Give the group a name.")
        with self.s.tx():
            self.s.x("UPDATE conv SET name=? WHERE id=?", (name, conv))
            m = self._sys(conv, me, f"{self._first(me)} renamed the group to \"{name}\"")
        self.audit(me, "group.rename", conv)
        return [m]

    def set_admin(self, me: str, conv: str, emp: str, on: bool) -> List[Dict[str, Any]]:
        from .service import ChatError
        if not self.can_manage(conv, me):
            raise ChatError("denied", "Only a group admin can do that.")
        if not self.is_member(conv, emp) or emp == me:
            raise ChatError("members", "That person is not in the group.")
        self.s.x("UPDATE member SET role=? WHERE conv=? AND emp_id=?", ("admin" if on else "member", conv, emp))
        self.audit(me, "group.admin" if on else "group.unadmin", conv, emp)
        return []

    # ------------------------------------------------------------------ edit, delete, pin
    def _own_message(self, me: str, conv: str, seq: int):
        from .service import ChatError
        if not self.is_member(conv, me):
            raise ChatError("no-conv", "This conversation is not available.")
        r = self.s.one("SELECT * FROM msg WHERE conv=? AND seq=?", (conv, int(seq)))
        if not r or r["kind"] != "text":
            raise ChatError("no-msg", "That message is not available.")
        return r

    def edit_message(self, me: str, conv: str, seq: int, text: str) -> Dict[str, Any]:
        from .service import ChatError, now
        r = self._own_message(me, conv, seq)
        if r["sender"] != me:
            raise ChatError("denied", "You can only edit your own messages.")
        if r["del_ts"]:
            raise ChatError("deleted", "That message was deleted.")
        t = now()
        if t - r["ts"] > self.edit_minutes * 60:
            raise ChatError("too-late", f"A message can be edited for {self.edit_minutes} minutes after it is sent.")
        text = (text or "").replace("\r\n", "\n").strip()
        if not text:
            raise ChatError("empty", "Type a message first.")
        if len(text) > self.max_text:
            raise ChatError("too-long", f"A message can have at most {self.max_text} characters.")
        if text == r["text"]:
            raise ChatError("same", "Nothing was changed.")
        hist = json.loads(r["prev"] or "[]") + [{"t": r["text"], "at": r["edited_ts"] or r["ts"]}]
        with self.s.tx():
            self.s.x("UPDATE msg SET text=?,edited_ts=?,prev=? WHERE id=?", (text, t, json.dumps(hist), r["id"]))
            self.s.x("DELETE FROM msg_fts WHERE rowid=?", (r["id"],))
            self.s.x("INSERT INTO msg_fts(rowid,text) VALUES(?,?)", (r["id"], (text + " " + json.loads(r["file"])["name"]).strip() if r["file"] else text))     # a file is still found by its name after the text is edited
        self.audit(me, "msg.edit", f"{conv}#{seq}")
        return self._msg(self.s.one("SELECT * FROM msg WHERE id=?", (r["id"],)))

    def delete_message(self, me: str, conv: str, seq: int) -> Dict[str, Any]:
        from .service import ChatError, now
        r = self._own_message(me, conv, seq)
        if r["sender"] != me:
            raise ChatError("denied", "You can only delete your own messages.")
        if r["del_ts"]:
            raise ChatError("deleted", "That message was already deleted.")
        t = now()
        if t - r["ts"] > self.delete_hours * 3600:
            raise ChatError("too-late", f"A message can be deleted for {self.delete_hours} hours after it is sent.")
        with self.s.tx():
            self.s.x("UPDATE msg SET del_ts=?,del_by=? WHERE id=?", (t, me, r["id"]))    # the text stays in protected storage; no screen or search reads it
            self.s.x("DELETE FROM msg_fts WHERE rowid=?", (r["id"],))
            self.s.x("DELETE FROM pin WHERE conv=? AND seq=?", (conv, int(seq)))
        self.audit(me, "msg.delete", f"{conv}#{seq}")
        return {"conv": conv, "seq": int(seq), "id": r["id"], "deleted": t}

    def set_pin(self, me: str, conv: str, seq: int, on: bool) -> List[Dict[str, Any]]:
        from .service import ChatError, now
        if not self.can_pin(conv, me):
            raise ChatError("denied", "You cannot pin messages here.")
        r = self.s.one("SELECT * FROM msg WHERE conv=? AND seq=?", (conv, int(seq)))
        if not r or r["kind"] != "text" or r["del_ts"]:
            raise ChatError("no-msg", "That message is not available.")
        if on:
            if not self.s.one("SELECT 1 FROM pin WHERE conv=? AND seq=?", (conv, int(seq))):
                if self.s.one("SELECT COUNT(*) n FROM pin WHERE conv=?", (conv,))["n"] >= self.pin_max:
                    raise ChatError("too-many", f"At most {self.pin_max} messages can be pinned. Unpin one first.")
                self.s.x("INSERT INTO pin(conv,seq,by,ts) VALUES(?,?,?,?)", (conv, int(seq), me, now()))
        else:
            self.s.x("DELETE FROM pin WHERE conv=? AND seq=?", (conv, int(seq)))
        self.audit(me, "msg.pin" if on else "msg.unpin", f"{conv}#{seq}")
        return self.pins(conv)

    def pins(self, conv: str) -> List[Dict[str, Any]]:
        rows = self.s.q("SELECT m.seq,m.sender,m.text,m.ts,p.by FROM pin p JOIN msg m ON m.conv=p.conv AND m.seq=p.seq WHERE p.conv=? AND m.del_ts=0 ORDER BY p.ts", (conv,))
        return [{"seq": r["seq"], "from": r["sender"], "text": r["text"][:300], "ts": r["ts"], "by": r["by"]} for r in rows]
