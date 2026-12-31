"""Out of office. Two sources, shown the same way (a purple dot and "Out of office until ..."):
  * automatic  - HRIntel says the person has leave today and no punch-in 30 minutes after their own shift start (it reaches chat through Identity,
                 as nothing but "this person, until this date"; the leave type and reason never leave HR)
  * manual     - the person sets it themselves in chat settings, with an optional last day and a short line of text
A manual setting wins over the automatic one. Nothing here is ever written to a log with the text of a note."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from .errors import ChatError, now


def today() -> str:
    return time.strftime("%Y-%m-%d")


def _clean_note(n: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(n or "")).strip()[:80]


class AwayMixin:
    s: Any

    def init_away(self, stale_minutes: int = 40) -> None:
        self.away_stale = int(stale_minutes) * 60
        self._ooo_seen: Dict[str, Optional[tuple]] = {}

    # ------------------------------------------------------------------ what is shown
    def ooo_of(self, emp: str, detail: bool = False) -> Optional[Dict[str, Any]]:
        t = today()
        m = self.s.one("SELECT until,note FROM ooo_manual WHERE emp_id=?", (emp,))
        if m and (not m["until"] or m["until"] >= t):
            d = {"until": m["until"], "note": m["note"]}
            if detail:
                d["src"] = "manual"
            return d
        a = self.s.one("SELECT until FROM ooo_auto WHERE emp_id=?", (emp,))
        if a and (not a["until"] or a["until"] >= t):
            d = {"until": a["until"], "note": ""}
            if detail:
                d["src"] = "auto"
            return d
        return None

    # ------------------------------------------------------------------ the person's own setting
    def set_ooo(self, me: str, on: bool, until: str = "", note: str = "") -> None:
        if not self.eligible(me):
            raise ChatError("not-eligible", "Chat is not available for your account.")
        if not on:
            self.s.x("DELETE FROM ooo_manual WHERE emp_id=?", (me,))
            self.audit(me, "ooo.clear", me)
            return
        until = str(until or "").strip()
        if until and (not re.fullmatch(r"\d{4}-\d{2}-\d{2}", until) or until < today()):
            raise ChatError("date", "Choose today or a later day for the last day away.")
        if until:
            try:
                time.strptime(until, "%Y-%m-%d")
            except ValueError:
                raise ChatError("date", "Choose today or a later day for the last day away.")
        self.s.x("INSERT INTO ooo_manual(emp_id,until,note,ts) VALUES(?,?,?,?) ON CONFLICT(emp_id) DO UPDATE SET until=excluded.until,note=excluded.note,ts=excluded.ts",
                 (me, until, _clean_note(note), now()))
        self.audit(me, "ooo.set", me, until or "no end")                # the note is the person's own words and is not logged

    # ------------------------------------------------------------------ what HRIntel says (through Identity)
    def sync_away(self, items: List[Dict[str, Any]], as_of: int) -> None:
        """Replace the automatic list. A list that is too old is treated as empty: nobody is shown away from stale information."""
        rows = []
        if as_of and now() - int(as_of) <= self.away_stale:
            for it in items or []:
                e = str(it.get("emp_id") or "").strip()
                u = str(it.get("until") or "").strip()
                if e and self.eligible(e) and (not u or re.fullmatch(r"\d{4}-\d{2}-\d{2}", u)):
                    rows.append((e, u, now()))
        with self.s.tx():
            self.s.x("DELETE FROM ooo_auto")
            for r in rows:
                self.s.x("INSERT INTO ooo_auto(emp_id,until,ts) VALUES(?,?,?)", r)

    def ooo_changes(self) -> Dict[str, Optional[Dict[str, Any]]]:
        """Everybody whose shown status changed since the last call (a new setting, HR's list, or an end date passing)."""
        ids = {r["emp_id"] for r in self.s.q("SELECT emp_id FROM ooo_auto UNION SELECT emp_id FROM ooo_manual")} | set(self._ooo_seen)
        out: Dict[str, Optional[Dict[str, Any]]] = {}
        for e in ids:
            cur = self.ooo_of(e)
            key = (cur["until"], cur["note"]) if cur else None
            if self._ooo_seen.get(e) != key:
                out[e] = cur
                if key:
                    self._ooo_seen[e] = key
                else:
                    self._ooo_seen.pop(e, None)
        for e in [k for k, v in self._ooo_seen.items() if v is None]:
            self._ooo_seen.pop(e, None)
        return out

    def ooo_everyone(self) -> Dict[str, Dict[str, Any]]:
        ids = {r["emp_id"] for r in self.s.q("SELECT emp_id FROM ooo_auto UNION SELECT emp_id FROM ooo_manual")}
        return {e: o for e in ids if (o := self.ooo_of(e))}
