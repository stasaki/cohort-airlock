"""Released results, by key = sha256(spec_id | data_hash | engine_hash | rules_hash).

A value holds what was released (rows after the release check and formatting, or the withheld rows), the
full-precision p values for the ledger, the withheld reason and run metadata. Never individual-level data.
Entries are never overwritten; a change of data, engine or rules gives another key. Entries of a data version
that is no longer current are removed after QUESTIONS_CACHE_DAYS (prune()).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path


def cache_key(spec_id: str, data_hash: str, engine_hash: str, rules_hash: str) -> str:
    return hashlib.sha256("|".join([spec_id, data_hash, engine_hash, rules_hash]).encode()).hexdigest()


class Cache:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("""CREATE TABLE IF NOT EXISTS cache (
            key TEXT PRIMARY KEY, spec_id TEXT, data_hash TEXT, engine_hash TEXT, rules_hash TEXT,
            rows TEXT, p_full TEXT, reason TEXT, meta TEXT, created_at REAL)""")
        self._db.commit()

    def get(self, key: str) -> dict | None:
        with self._lock:
            r = self._db.execute("SELECT rows, p_full, reason, meta FROM cache WHERE key = ?", (key,)).fetchone()
        if r is None:
            return None
        return {"rows": json.loads(r[0]), "p_full": json.loads(r[1]), "reason": r[2], "meta": json.loads(r[3])}

    def put(self, key: str, *, spec_id: str, data_hash: str, engine_hash: str, rules_hash: str, rows: list,
            p_full: list, reason: str | None, meta: dict) -> None:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO cache VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (key, spec_id, data_hash, engine_hash, rules_hash, json.dumps(rows), json.dumps(p_full),
                              reason, json.dumps(meta), time.time()))
            self._db.commit()

    def prune(self, current_data_hash: str, days: float) -> int:
        """Remove entries of another data version older than days. Returns how many."""
        with self._lock:
            n = self._db.execute("DELETE FROM cache WHERE data_hash != ? AND created_at < ?",
                                 (current_data_hash, time.time() - days * 86400)).rowcount
            self._db.commit()
        return n
