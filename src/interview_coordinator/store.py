from __future__ import annotations

from contextlib import contextmanager
import json
import sqlite3


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS records (
            kind TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(kind, id));
          CREATE TABLE IF NOT EXISTS decisions (
            id TEXT PRIMARY KEY, body TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS proposals (
            id TEXT PRIMARY KEY, version INTEGER NOT NULL, body TEXT NOT NULL,
            approved_by TEXT, approved_at TEXT);
          CREATE TABLE IF NOT EXISTS operations (
            id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL, booking_id TEXT NOT NULL,
            state TEXT NOT NULL, body TEXT NOT NULL,
            FOREIGN KEY(proposal_id) REFERENCES proposals(id));
          CREATE UNIQUE INDEX IF NOT EXISTS one_inflight_operation
            ON operations(booking_id) WHERE state IN ('pending','uncertain','conflict');
          CREATE TABLE IF NOT EXISTS reservations (
            person TEXT NOT NULL, cell INTEGER NOT NULL, booking_id TEXT NOT NULL,
            phase TEXT NOT NULL, PRIMARY KEY(person,cell));
          CREATE TABLE IF NOT EXISTS audit (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
            action TEXT NOT NULL, entity TEXT NOT NULL, body TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def get(self, kind, key, default=None):
        row = self.db.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, key)).fetchone()
        return json.loads(row["body"]) if row else default

    def all(self, kind):
        return [json.loads(r["body"]) for r in self.db.execute("SELECT body FROM records WHERE kind=? ORDER BY id", (kind,))]

    def put(self, kind, key, body):
        self.db.execute("INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body", (kind, key, encode(body)))

    def log(self, at, action, entity, body=None):
        self.db.execute("INSERT INTO audit(at,action,entity,body) VALUES(?,?,?,?)", (at, action, entity, encode(body or {})))
