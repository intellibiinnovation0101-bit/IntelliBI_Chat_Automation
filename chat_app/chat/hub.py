"""Live connections: who is online, which browser shows the pop-up/sound ("presenter"), typing, fan-out of messages and receipts."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

from .service import ChatError, ChatService, now


class Conn:
    def __init__(self, ws, emp: str, sid: str, name: str):
        self.ws, self.emp, self.sid, self.name = ws, emp, sid, name
        self.connected = time.time()
        self.focus_ts = 0.0           # last time this browser tab reported being focused
        self.focused = False
        self.ticket_at = time.time()  # last accepted ticket
        self.last_frame = time.time()
        self.sent: Deque[float] = deque()
        self.typing_at: Dict[str, float] = {}
        self.pics_at: Deque[float] = deque()   # picture changes and picture requests, to keep a runaway page from flooding the service
        self.closed = False
        self.queue: "asyncio.Queue[Optional[str]]" = asyncio.Queue(maxsize=500)

    def put(self, obj: Dict[str, Any]) -> None:
        if self.closed:
            return
        try:
            self.queue.put_nowait(json.dumps(obj, separators=(",", ":")))
        except asyncio.QueueFull:     # a browser that cannot keep up is dropped; it reconnects and catches up from its own seq numbers
            self.closed = True
            try:
                self.queue.get_nowait()
            except Exception:
                pass
            self.queue.put_nowait(None)


class Hub:
    def __init__(self, svc: ChatService, *, send_per_minute: int = 90, typing_gap: float = 2.0, settle: int = 25, avatar_max: int = 60000):
        self.svc = svc
        self.by_emp: Dict[str, List[Conn]] = {}
        self.send_per_minute, self.typing_gap = send_per_minute, typing_gap
        self.settle, self.avatar_max = settle, avatar_max
        self.stats = {"connections": 0, "messages": 0, "rejected": 0}
        self.tokens: Dict[str, Any] = {}          # one-time tokens for an upload, a download or an export file
        self.export_blobs: Dict[str, Any] = {}    # a prepared export waits here (memory only) until it is downloaded once or 10 minutes pass
        self.uploads: Dict[str, Deque[float]] = {}

    # ------------------------------------------------------------------ one-time tokens (uploads, downloads, exports)
    def issue_token(self, emp: str, kind: str, ref: str = "") -> str:
        t = time.time()
        for k in [k for k, v in self.tokens.items() if v[3] < t]:
            self.tokens.pop(k, None)
        for k in [k for k, v in self.export_blobs.items() if v[3] < t]:
            self.export_blobs.pop(k, None)
        if len(self.tokens) >= 2000 or sum(1 for v in self.tokens.values() if v[0] == emp) >= 40:       # a runaway page cannot pile these up
            raise ChatError("slow-down", "Too many requests. Wait a moment.")
        tok = secrets.token_urlsafe(24)
        self.tokens[tok] = (emp, kind, ref, t + 120)
        return tok

    def take_token(self, tok: str, kind: str, ref: str = "") -> Optional[str]:
        v = self.tokens.pop(tok or "", None)
        if not v or v[3] < time.time() or v[1] != kind or v[2] != ref:
            return None
        return v[0]

    def upload_ok(self, emp: str, per_minute: int) -> bool:
        q, t = self.uploads.setdefault(emp, deque()), time.time()
        while q and t - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            return False
        q.append(t)
        return True

    # ------------------------------------------------------------------ connections
    def online(self, emp: str) -> bool:
        return bool(self.by_emp.get(emp))

    def conns(self, emp: str) -> List[Conn]:
        return self.by_emp.get(emp, [])

    def count(self) -> int:
        return sum(len(v) for v in self.by_emp.values())

    def add(self, c: Conn) -> None:
        first = not self.by_emp.get(c.emp)
        self.by_emp.setdefault(c.emp, []).append(c)
        self.stats["connections"] += 1
        if first:
            self._presence(c.emp, True)

    def remove(self, c: Conn) -> None:
        lst = self.by_emp.get(c.emp, [])
        if c in lst:
            lst.remove(c)
        c.closed = True
        if not lst:
            self.by_emp.pop(c.emp, None)
            self.svc.touch_seen(c.emp)
            self._presence(c.emp, False)

    def _presence(self, emp: str, on: bool) -> None:
        for peer in self._peers(emp):
            self.send_to(peer, {"t": "presence", "emp": emp, "on": on, "seen": now()})

    def _peers(self, emp: str) -> List[str]:
        """Everyone who shares a conversation with `emp` and is online."""
        rows = self.svc.s.q("SELECT DISTINCT b.emp_id FROM member a JOIN member b ON a.conv=b.conv AND b.emp_id<>a.emp_id WHERE a.emp_id=?", (emp,))
        return [r["emp_id"] for r in rows if self.online(r["emp_id"])]

    def presenter(self, emp: str) -> Optional[Conn]:
        """One browser per person plays the sound and shows the pop-up: the one used most recently, else the newest."""
        cs = self.conns(emp)
        if not cs:
            return None
        return max(cs, key=lambda c: (c.focused, c.focus_ts, c.connected))

    def send_to(self, emp: str, obj: Dict[str, Any]) -> None:
        for c in list(self.conns(emp)):
            c.put(obj)

    def push_ooo(self, changes: Dict[str, Any]) -> None:
        """Out of office is shown to everyone, so a change goes to every connected person (the person themself also learns where it came from)."""
        for emp, o in changes.items():
            mine = self.svc.ooo_of(emp, detail=True) if o else None
            for cs in list(self.by_emp.values()):
                for c in list(cs):
                    c.put({"t": "ooo", "emp": emp, "ooo": mine if c.emp == emp else o})

    def kick(self, emp: str, sid: str = "", why: str = "revoked") -> int:
        n = 0
        for c in list(self.conns(emp)):
            if not sid or c.sid == sid:
                c.put({"t": "bye", "why": why})
                c.put({"t": "__close__"})
                n += 1
        return n

    # ------------------------------------------------------------------ frames from a browser
    def hello(self, c: Conn) -> Dict[str, Any]:
        me = c.emp
        changed = self.svc.mark_delivered(me)
        for conv, seq, other in changed:
            if self.svc.kind_of(conv) == "dm":
                self.send_to(other, {"t": "receipt", "conv": conv, "emp": me, "kind": "delivered", "seq": seq})
            else:
                self.send_to(other, {"t": "receipt", "conv": conv, "emp": "", "kind": "delivered", "seq": self.svc.others_min(conv, other, "delivered_seq")})
        convs = self.svc.list_convs(me)
        for cv in convs:
            if cv["peer"]:
                cv["peer"]["on"] = self.online(cv["peer"]["id"])
        card = self.svc.card(me)
        if card.get("ooo"):
            card["ooo"] = self.svc.ooo_of(me, detail=True)
        return {"t": "hello", "me": card, "convs": convs, "unread": self.svc.total_unread(me),
                "prefs": self.svc.prefs(me), "dismissed": self.svc.dismissed(me),
                "settle": self.settle, "server_time": now(), "files": {"on": self.svc.attach_on, "max": self.svc.file_max, "scan": self.svc.scanner.available},
                "compliance": {"year": self.svc.exports_this_year(), "authority": self.svc.is_authority(me), "approver": self.svc.is_approver(me), "pending": self.svc.pending_count(me)},
                "limits": {"edit_s": self.svc.edit_minutes * 60, "delete_s": self.svc.delete_hours * 3600, "group_max": self.svc.group_max, "pin_max": self.svc.pin_max}}

    def handle(self, c: Conn, f: Dict[str, Any]) -> None:
        t, me = f.get("t"), c.emp
        c.last_frame = time.time()
        if t == "ping":
            c.put({"t": "pong", "ts": now()})
        elif t == "focus":
            c.focused = bool(f.get("on"))
            if c.focused:
                c.focus_ts = time.time()
        elif t == "send":
            self._send(c, f)
        elif t == "read":
            conv = str(f.get("conv") or "")
            seq = self.svc.mark_read(me, conv, int(f.get("seq") or 0))
            if seq is not None:
                for other in self.svc.members(conv):
                    if other == me:
                        self.send_to(me, {"t": "readsync", "conv": conv, "seq": seq, "unread": self.svc.unread_count(me, conv), "total": self.svc.total_unread(me)})
                    elif self.svc.kind_of(conv) == "dm":
                        self.send_to(other, {"t": "receipt", "conv": conv, "emp": me, "kind": "read", "seq": seq})
                    elif self.svc.kind_of(conv) == "group":
                        self.send_to(other, {"t": "receipt", "conv": conv, "emp": "", "kind": "read", "seq": self.svc.others_min(conv, other, "read_seq")})
        elif t == "typing":
            conv = str(f.get("conv") or "")
            if self.svc.is_member(conv, me) and time.time() - c.typing_at.get(conv, 0) >= self.typing_gap:
                c.typing_at[conv] = time.time()
                for other in self.svc.members(conv):
                    if other != me:
                        self.send_to(other, {"t": "typing", "conv": conv, "emp": me})
        elif t == "open":
            try:
                conv = self.svc.open_dm(me, str(f.get("with") or ""))
            except ChatError as e:
                c.put({"t": "error", "code": e.code, "text": e.text, "ref": f.get("ref")})
                return
            cv = next((x for x in self.svc.list_convs(me) if x["id"] == conv), None)
            if cv and cv["peer"]:
                cv["peer"]["on"] = self.online(cv["peer"]["id"])
            c.put({"t": "opened", "conv": cv, "ref": f.get("ref")})
        elif t == "history":
            try:
                r = self.svc.history(me, str(f.get("conv") or ""), int(f.get("before") or 0), int(f.get("limit") or 0))
            except ChatError as e:
                c.put({"t": "error", "code": e.code, "text": e.text, "ref": f.get("ref")})
                return
            r.update({"t": "history", "ref": f.get("ref")})
            c.put(r)
        elif t == "since":
            conv = str(f.get("conv") or "")
            c.put({"t": "since", "conv": conv, "msgs": self.svc.since(me, conv, int(f.get("after") or 0)), "ref": f.get("ref")})
        elif t == "search":
            c.put({"t": "results", "q": str(f.get("q") or "")[:100], "items": self.svc.search(me, str(f.get("q") or ""), str(f.get("conv") or "")), "ref": f.get("ref")})
        elif t == "people":
            lst = self.svc.find_people(me, str(f.get("q") or ""))
            for p in lst:
                p["on"] = self.online(p["id"])
            c.put({"t": "people", "items": lst, "ref": f.get("ref")})
        elif t == "prefs":
            p = self.svc.set_prefs(me, f.get("prefs") or {})
            self.send_to(me, {"t": "prefs", "prefs": p})
        elif t == "dismiss":
            # the pop-up was dismissed (not read): every portal this person has open drops it, the unread badge stays
            try:
                seq = self.svc.dismiss(me, str(f.get("conv") or ""), int(f.get("seq") or 0))
            except ChatError as e:
                c.put({"t": "error", "code": e.code, "text": e.text})
                return
            self.send_to(me, {"t": "dismissed", "conv": f.get("conv"), "seq": seq})
        elif t in ("pics", "avatar") and not self._pic_ok(c, 30):
            c.put({"t": "error", "code": "slow-down", "text": "Too many picture requests. Wait a moment.", "ref": f.get("ref")})
        elif t == "pics":
            ids = [str(x) for x in (f.get("ids") or [])][:30]
            c.put({"t": "pics", "items": self.svc.pictures(ids), "ref": f.get("ref")})
        elif t == "avatar":
            try:
                if f.get("clear"):
                    self.svc.clear_avatar(me)
                else:
                    self.svc.set_avatar(me, str(f.get("data") or ""), self.avatar_max)
            except ChatError as e:
                c.put({"t": "error", "code": e.code, "text": e.text, "ref": f.get("ref")})
                return
            card = self.svc.card(me)
            self.send_to(me, {"t": "avatar", "emp": me, "pic": card.get("pic", 0), "ref": f.get("ref")})
            # people who share a conversation with me learn that the picture changed and fetch it when they next need it
            seen = set()
            for cv in self.svc.list_convs(me):
                for other in self.svc.members(cv["id"]):
                    if other != me and other not in seen:
                        seen.add(other)
                        self.send_to(other, {"t": "avatar", "emp": me, "pic": card.get("pic", 0)})
        elif t in ("filetoken", "export_list", "export_request", "export_decide", "export_prepare"):
            self._phase4(c, t, f)
        elif t in ("group_create", "group_add", "group_remove", "group_leave", "group_rename", "group_admin", "edit", "delete", "pin"):
            self._phase3(c, t, f)
        elif t == "ooo":
            try:
                self.svc.set_ooo(me, bool(f.get("on")), str(f.get("until") or ""), str(f.get("note") or ""))
            except ChatError as e:
                c.put({"t": "error", "code": e.code, "text": e.text, "ref": f.get("ref") or "ooo"})
                return
            self.push_ooo(self.svc.ooo_changes())
        elif t == "mute":
            try:
                self.svc.set_mute(me, str(f.get("conv") or ""), bool(f.get("on")))
            except ChatError as e:
                c.put({"t": "error", "code": e.code, "text": e.text})
                return
            self.send_to(me, {"t": "muted", "conv": f.get("conv"), "on": bool(f.get("on"))})
        else:
            c.put({"t": "error", "code": "unknown", "text": "Unknown request."})

    # ------------------------------------------------------------------ Phase 3: groups, edit, delete, pins
    def _fanout_msgs(self, conv: str, msgs: List[Dict[str, Any]]) -> None:
        """Lines such as "Asha added Bhavin": shown in the conversation, never counted as unread, never a pop-up."""
        for m in msgs:
            card = self.svc.card(m["from"])
            for e in self.svc.members(conv):
                for oc in self.conns(e):
                    oc.put({"t": "msg", **m, "present": False, "card": card})

    def _push_conv(self, conv: str, people: Optional[List[str]] = None) -> None:
        """Send the conversation, as each member sees it, to everyone in it (names, members, pins, who may post)."""
        for e in (people if people is not None else self.svc.members(conv)):
            if self.conns(e):
                cv = self.svc.conv_one(e, conv)
                if cv:
                    self.send_to(e, {"t": "conv", "conv": cv})

    # ------------------------------------------------------------------ Phase 4: files and compliance export
    def _phase4(self, c: Conn, t: str, f: Dict[str, Any]) -> None:
        me, ref = c.emp, f.get("ref")
        try:
            if t == "filetoken":
                if f.get("kind") == "get":
                    fid = str(f.get("id") or "")
                    if not self.svc.file_for_download(me, fid):
                        raise ChatError("file-gone", "That file is no longer available.")
                    c.put({"t": "filetoken", "kind": "get", "id": fid, "token": self.issue_token(me, "get", fid), "ref": ref})
                else:
                    if not self.svc.attach_on:
                        raise ChatError("files-off", "Sending files is switched off.")
                    c.put({"t": "filetoken", "kind": "up", "token": self.issue_token(me, "up"), "ref": ref})
            elif t == "export_list":
                c.put({"t": "exports", **self.svc.list_exports(me), "year": self.svc.exports_this_year(), "ref": ref})
            elif t == "export_request":
                row = self.svc.request_export(me, str(f.get("kind") or ""), str(f.get("value") or ""), int(f.get("from") or 0), int(f.get("to") or 0), str(f.get("reason") or ""))
                c.put({"t": "exports", **self.svc.list_exports(me), "year": self.svc.exports_this_year(), "ref": ref, "note": "Request recorded." if row["status"] == "approved" else "Request recorded. It needs a second approver."})
                if row["status"] == "pending":
                    convs = self.svc.scope_convs(row["kind"], row["value"])
                    for e in self.svc.approvers_for(me, convs, row["kind"], row["value"]):
                        self.send_to(e, {"t": "exportpending", "count": self.svc.pending_count(e)})
            elif t == "export_decide":
                row = self.svc.decide_export(me, str(f.get("id") or ""), bool(f.get("ok")), str(f.get("note") or ""))
                c.put({"t": "exports", **self.svc.list_exports(me), "year": self.svc.exports_this_year(), "ref": ref})
                self.send_to(row["requester"], {"t": "exports", **self.svc.list_exports(row["requester"]), "year": self.svc.exports_this_year(), "note": "Your export request was " + ("approved." if row["status"] == "approved" else "declined.")})
            elif t == "export_prepare":
                blob, phrase, name = self.svc.prepare_export(me, str(f.get("id") or ""))
                tok = self.issue_token(me, "export", str(f.get("id")))
                self.export_blobs[tok] = (blob, name, me, time.time() + 600)
                c.put({"t": "export_ready", "id": f.get("id"), "token": tok, "passphrase": phrase, "name": name, "size": len(blob), "ref": ref})
                c.put({"t": "exports", **self.svc.list_exports(me), "year": self.svc.exports_this_year()})
        except ChatError as e:
            c.put({"t": "error", "code": e.code, "text": e.text, "ref": ref or t})

    def _phase3(self, c: Conn, t: str, f: Dict[str, Any]) -> None:
        me, conv, ref = c.emp, str(f.get("conv") or ""), f.get("ref")
        try:
            if t == "group_create":
                cid, msgs = self.svc.create_group(me, str(f.get("name") or ""), [str(x) for x in (f.get("members") or [])][:60])
                self._push_conv(cid)
                self._fanout_msgs(cid, msgs)
                c.put({"t": "opened", "conv": self.svc.conv_one(me, cid), "ref": ref})
            elif t == "group_add":
                new, msgs = self.svc.add_members(me, conv, [str(x) for x in (f.get("emps") or [])][:60])
                self._push_conv(conv); self._fanout_msgs(conv, msgs)
            elif t == "group_remove":
                emp = str(f.get("emp") or "")
                msgs = self.svc.remove_member(me, conv, emp)
                self.send_to(emp, {"t": "convgone", "conv": conv}); self._push_conv(conv); self._fanout_msgs(conv, msgs)
            elif t == "group_leave":
                msgs = self.svc.leave_group(me, conv)
                self.send_to(me, {"t": "convgone", "conv": conv}); self._push_conv(conv); self._fanout_msgs(conv, msgs)
            elif t == "group_rename":
                msgs = self.svc.rename_group(me, conv, str(f.get("name") or ""))
                self._push_conv(conv); self._fanout_msgs(conv, msgs)
            elif t == "group_admin":
                self.svc.set_admin(me, conv, str(f.get("emp") or ""), bool(f.get("on")))
                self._push_conv(conv)
            elif t == "edit":
                m = self.svc.edit_message(me, conv, int(f.get("seq") or 0), str(f.get("text") or ""))
                for e in self.svc.members(conv):
                    self.send_to(e, {"t": "edited", **m})
                if self.svc.pins(conv):
                    self._push_conv(conv)
            elif t == "delete":
                r = self.svc.delete_message(me, conv, int(f.get("seq") or 0))
                for e in self.svc.members(conv):
                    self.send_to(e, {"t": "deleted", **r})
                self._push_conv(conv)
            elif t == "pin":
                pins = self.svc.set_pin(me, conv, int(f.get("seq") or 0), bool(f.get("on")))
                for e in self.svc.members(conv):
                    self.send_to(e, {"t": "pins", "conv": conv, "pins": pins})
        except ChatError as e:
            c.put({"t": "error", "code": e.code, "text": e.text, "ref": ref, "conv": conv})

    def _pic_ok(self, c: Conn, per_minute: int) -> bool:
        t0 = time.time()
        while c.pics_at and t0 - c.pics_at[0] > 60:
            c.pics_at.popleft()
        if len(c.pics_at) >= per_minute * 2:
            return False
        c.pics_at.append(t0)
        return True

    def _send(self, c: Conn, f: Dict[str, Any]) -> None:
        me, cid = c.emp, str(f.get("cid") or "")
        t0 = time.time()
        while c.sent and t0 - c.sent[0] > 60:
            c.sent.popleft()
        if len(c.sent) >= self.send_per_minute:
            self.stats["rejected"] += 1
            c.put({"t": "error", "code": "slow-down", "text": "You are sending messages too fast. Wait a moment.", "cid": cid})
            return
        c.sent.append(t0)
        try:
            msg, new = self.svc.send(me, conv=str(f.get("conv") or ""), to=str(f.get("to") or ""), cid=cid, text=str(f.get("text") or ""), mentions=[str(x) for x in (f.get("mentions") or [])][:20], file=str(f.get("file") or ""))
        except ChatError as e:
            c.put({"t": "error", "code": e.code, "text": e.text, "cid": cid})
            return
        if not new:
            self.send_to(me, {"t": "ack", "cid": cid, **{k: msg[k] for k in ("conv", "seq", "id", "ts")}, "dup": True})
            return
        self.stats["messages"] += 1
        conv, seq = msg["conv"], msg["seq"]
        kind = self.svc.kind_of(conv)
        # to the sender: confirm (every browser of the sender sees their own message)
        for sc in self.conns(me):
            sc.put({"t": "ack" if sc is c else "msg", **(({k: msg[k] for k in ("conv", "seq", "id", "ts")} | {"cid": cid}) if sc is c else msg), "mine": True})
        for other in self.svc.members(conv):
            if other == me:
                continue
            pres = self.presenter(other)
            card = self.svc.card(me)
            for oc in self.conns(other):
                oc.put({"t": "msg", **msg, "present": oc is pres, "card": card, "mentioned": other in (msg.get("mentions") or [])})
            if self.online(other):
                self.svc.s.x("UPDATE member SET delivered_seq=MAX(delivered_seq,?) WHERE conv=? AND emp_id=?", (seq, conv, other))
                if kind == "dm":
                    self.send_to(me, {"t": "receipt", "conv": conv, "emp": other, "kind": "delivered", "seq": seq})
        if kind == "group":
            self.send_to(me, {"t": "receipt", "conv": conv, "emp": "", "kind": "delivered", "seq": self.svc.others_min(conv, me, "delivered_seq")})
