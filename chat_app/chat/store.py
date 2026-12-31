"""SQLite (WAL) store for the chat service. Message text lives only in `msg` and its search index; no log ever holds message text."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS person(
  emp_id TEXT PRIMARY KEY, name TEXT NOT NULL, dept TEXT DEFAULT '', desig TEXT DEFAULT '', branch TEXT DEFAULT '', mgr TEXT DEFAULT '',
  status TEXT DEFAULT '', eligible INTEGER NOT NULL DEFAULT 1, last_seen INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS conv(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'dm', created INTEGER NOT NULL, last_seq INTEGER NOT NULL DEFAULT 0, last_ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS member(
  conv TEXT NOT NULL, emp_id TEXT NOT NULL, read_seq INTEGER NOT NULL DEFAULT 0, delivered_seq INTEGER NOT NULL DEFAULT 0,
  mute INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(conv, emp_id));
CREATE INDEX IF NOT EXISTS member_emp ON member(emp_id);
CREATE TABLE IF NOT EXISTS msg(
  id INTEGER PRIMARY KEY AUTOINCREMENT, conv TEXT NOT NULL, seq INTEGER NOT NULL, sender TEXT NOT NULL, cid TEXT NOT NULL,
  text TEXT NOT NULL, ts INTEGER NOT NULL, edited_ts INTEGER NOT NULL DEFAULT 0, del_ts INTEGER NOT NULL DEFAULT 0,
  UNIQUE(conv, seq), UNIQUE(conv, sender, cid));
CREATE INDEX IF NOT EXISTS msg_ts ON msg(ts);
CREATE VIRTUAL TABLE IF NOT EXISTS msg_fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS pref(emp_id TEXT PRIMARY KEY, json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS dismissed(emp_id TEXT NOT NULL, conv TEXT NOT NULL, seq INTEGER NOT NULL, PRIMARY KEY(emp_id, conv));
CREATE TABLE IF NOT EXISTS avatar(emp_id TEXT PRIMARY KEY, mime TEXT NOT NULL, data BLOB NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '', prev TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pin(conv TEXT NOT NULL, seq INTEGER NOT NULL, by TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(conv, seq));
CREATE TABLE IF NOT EXISTS file(
  id TEXT PRIMARY KEY, conv TEXT NOT NULL, uploader TEXT NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
  ts INTEGER NOT NULL, msg_id INTEGER NOT NULL DEFAULT 0, scan TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS file_ts ON file(ts);
CREATE TABLE IF NOT EXISTS ooo_auto(emp_id TEXT PRIMARY KEY, until TEXT NOT NULL DEFAULT '', ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ooo_manual(emp_id TEXT PRIMARY KEY, until TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS export_req(
  id TEXT PRIMARY KEY, requester TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, date_from INTEGER NOT NULL DEFAULT 0, date_to INTEGER NOT NULL DEFAULT 0,
  reason TEXT NOT NULL, party INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, approver TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  created INTEGER NOT NULL, decided INTEGER NOT NULL DEFAULT 0, prepared INTEGER NOT NULL DEFAULT 0, expires INTEGER NOT NULL DEFAULT 0);
"""

# Phase 3 columns (added to an existing database without touching what is already there)
MIGRATE = {
    "conv": [("name", "TEXT NOT NULL DEFAULT ''"), ("creator", "TEXT NOT NULL DEFAULT ''"), ("key", "TEXT NOT NULL DEFAULT ''")],
    "member": [("role", "TEXT NOT NULL DEFAULT 'member'"), ("from_seq", "INTEGER NOT NULL DEFAULT 0"), ("joined", "INTEGER NOT NULL DEFAULT 0")],
    "msg": [("file", "TEXT NOT NULL DEFAULT ''"), ("kind", "TEXT NOT NULL DEFAULT 'text'"), ("mentions", "TEXT NOT NULL DEFAULT ''"), ("prev", "TEXT NOT NULL DEFAULT ''"), ("del_by", "TEXT NOT NULL DEFAULT ''")],
}


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.path = path
        self.con = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self.con.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            if path != ":memory:":
                self.con.execute("PRAGMA journal_mode=WAL")
            self.con.execute("PRAGMA synchronous=NORMAL")
            self.con.execute("PRAGMA foreign_keys=ON")
            self.con.executescript(SCHEMA)
            for table, cols in MIGRATE.items():
                have = {r["name"] for r in self.con.execute("PRAGMA table_info(%s)" % table).fetchall()}
                for name, decl in cols:
                    if name not in have:
                        self.con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, decl))
            self.con.execute("CREATE INDEX IF NOT EXISTS conv_key ON conv(key)")

    @contextmanager
    def tx(self):
        with self.lock:
            self.con.execute("BEGIN IMMEDIATE")
            try:
                yield self
            except BaseException:
                self.con.execute("ROLLBACK")
                raise
            else:
                self.con.execute("COMMIT")

    def x(self, sql: str, args: Iterable[Any] = ()) -> int:
        with self.lock:
            return self.con.execute(sql, tuple(args)).rowcount

    def q(self, sql: str, args: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self.lock:
            return self.con.execute(sql, tuple(args)).fetchall()

    def one(self, sql: str, args: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        with self.lock:
            return self.con.execute(sql, tuple(args)).fetchone()

    def insert(self, sql: str, args: Iterable[Any] = ()) -> int:
        with self.lock:
            return int(self.con.execute(sql, tuple(args)).lastrowid or 0)

    def close(self) -> None:
        with self.lock:
            self.con.close()
