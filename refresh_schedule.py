"""Shared, persistent refresh policy for the dashboard and active monitors."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import time


DEFAULT_SECONDS = 21600
CHOICES = {0, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 14400, 18000, 21600}


@contextmanager
def schedule(data_dir, timeout=90):
    """Serialize checks across processes; store quota-only state, never credentials."""
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(Path(data_dir) / "refresh-state.sqlite3", timeout=timeout)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("BEGIN IMMEDIATE")
        yield State(db)


class State:
    def __init__(self, db):
        self.db = db

    def get(self, key):
        row = self.db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, json.dumps(value)))

    def preference(self):
        saved = self.get("preference")
        if saved and (saved.get("expiresAt") is None or saved["expiresAt"] > time.time() * 1000):
            return saved
        return {"seconds": DEFAULT_SECONDS}

    def configure(self, seconds):
        if type(seconds) is not int or seconds not in CHOICES:
            raise ValueError("Invalid refresh interval")
        saved = {"seconds": seconds}
        if seconds not in (0, DEFAULT_SECONDS):
            saved["expiresAt"] = int((time.time() + DEFAULT_SECONDS) * 1000)
        self.put("preference", saved)
        return saved

    def due(self, key):
        seconds = self.preference()["seconds"]
        last = self.get(key)
        return seconds != 0 and (last is None or time.time() - last >= seconds)
