from contextlib import closing, contextmanager
import json
from pathlib import Path
import secrets
import sqlite3
import time

from .settings import digest


SESSION_SECONDS = 7 * 24 * 3600
ALERT_SECONDS = SESSION_SECONDS
MAX_SUBSCRIPTIONS = 8


class Store:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY, device TEXT NOT NULL, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS subscriptions (
                    endpoint TEXT PRIMARY KEY, device TEXT NOT NULL, details TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS alerts (
                    id TEXT PRIMARY KEY, created REAL NOT NULL, state TEXT NOT NULL,
                    accepted INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0
                );
                UPDATE alerts SET state='interrupted' WHERE state='pending';
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def session(self, token):
        if not token or len(token) != 43:
            return None
        with self.connect() as db:
            row = db.execute("SELECT device FROM sessions WHERE token=? AND expires>?",
                             (digest(token), time.time())).fetchone()
            return row["device"] if row else None

    def login(self, old_token):
        token = secrets.token_urlsafe(32)
        device = self.session(old_token) or secrets.token_hex(16)
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            if old_token:
                db.execute("DELETE FROM sessions WHERE token=?", (digest(old_token),))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (digest(token), device, now + SESSION_SECONDS))
            db.execute("DELETE FROM sessions WHERE token IN (SELECT token FROM sessions ORDER BY expires DESC LIMIT -1 OFFSET 32)")
            db.execute("DELETE FROM subscriptions WHERE device NOT IN (SELECT device FROM sessions)")
        return token

    def logout(self, token, device):
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE token=?", (digest(token),))
            db.execute("DELETE FROM subscriptions WHERE device=?", (device,))

    def subscribe(self, device, subscription):
        endpoint = subscription["endpoint"]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT 1 FROM subscriptions WHERE device=? OR endpoint=?", (device, endpoint))
            count = db.execute("SELECT count(*) FROM subscriptions").fetchone()[0]
            if count >= MAX_SUBSCRIPTIONS and not current.fetchone():
                return False
            db.execute("DELETE FROM subscriptions WHERE device=? OR endpoint=?", (device, endpoint))
            db.execute("INSERT INTO subscriptions VALUES (?, ?, ?)",
                       (endpoint, device, json.dumps(subscription, separators=(",", ":"))))
            return True

    def unsubscribe(self, device):
        with self.connect() as db:
            db.execute("DELETE FROM subscriptions WHERE device=?", (device,))

    def subscribed(self, device):
        with self.connect() as db:
            return bool(db.execute("SELECT 1 FROM subscriptions WHERE device=?", (device,)).fetchone())

    def subscriptions(self):
        with self.connect() as db:
            db.execute("DELETE FROM subscriptions WHERE device NOT IN (SELECT device FROM sessions WHERE expires>?)",
                       (time.time(),))
            return [json.loads(row["details"]) for row in db.execute("SELECT details FROM subscriptions")]

    def start_alert(self, ident, push_enabled):
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM alerts WHERE created>?", (now - 15,)).fetchone():
                return False
            db.execute("INSERT INTO alerts (id,created,state) VALUES (?,?,?)",
                       (ident, now, "pending" if push_enabled else "local"))
            db.execute("DELETE FROM alerts WHERE created<? OR id IN (SELECT id FROM alerts ORDER BY created DESC LIMIT -1 OFFSET 50)",
                       (now - ALERT_SECONDS,))
        return True

    def finish_alert(self, ident, accepted, failed, expired):
        state = ("partial" if accepted and failed else "accepted" if accepted else
                 "failed" if failed else "no_devices")
        with self.connect() as db:
            db.executemany("DELETE FROM subscriptions WHERE endpoint=? AND details=?", expired)
            db.execute("UPDATE alerts SET state=?,accepted=?,failed=? WHERE id=?", (state, accepted, failed, ident))

    def alerts(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM alerts WHERE created>? ORDER BY created DESC LIMIT 8",
                                                   (time.time() - ALERT_SECONDS,))]
