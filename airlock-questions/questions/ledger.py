"""The multiplicity ledger: families of questions and what was released for each.

A family belongs to a project (the caller's, never a person) and is named "<project>/<name>". Mode:
- open: questions join the family as they are asked;
- declared: the full list of questions is fixed in advance (declare_family), like a preregistration; only those
  can be asked.
The same question (spec_id) counts once per family.

fdr is the Benjamini-Hochberg adjusted p over the family's non-missing p values, withheld results included (they
were tests too; their values are never shown):
- open family: each row's fdr is the largest value it has had as the family grew. BH alone can lower an earlier
  row's adjusted p when a small p joins the family, so asking more questions could make earlier results look
  stronger; taking the running maximum means a reported fdr never decreases.
- declared family: declared questions that have not run yet count with p = 1, so every fdr shown is conservative
  for the full declared family; the values settle when all have run.
n_tests is the number of p values counted (including placeholders in a declared family).

Stored per entry: family, question (canonical spec, spec_id), caller project, time, data hash, the released rows
and the full-precision p values (for BH). Never data rows, IDs, residuals, fitted values or model objects.
Nothing is deleted.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

FAMILY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def bh(ps: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p values (as R's p.adjust(method = "BH"))."""
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i])
    adj = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, ps[i] * m / rank)
        adj[i] = min(running, 1.0)
    return adj


class Ledger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS families (id TEXT PRIMARY KEY, owner TEXT, purpose TEXT, mode TEXT,
                                                 created_at TEXT);
            CREATE TABLE IF NOT EXISTS declared (family TEXT, spec_id TEXT, n_p INTEGER, canonical TEXT,
                                                 PRIMARY KEY (family, spec_id));
            CREATE TABLE IF NOT EXISTS entries (seq INTEGER PRIMARY KEY AUTOINCREMENT, family TEXT, spec_id TEXT,
                                                canonical TEXT, caller TEXT, created_at TEXT, data_hash TEXT,
                                                rows TEXT, p_full TEXT, released TEXT, UNIQUE (family, spec_id));
        """)
        # The question as asked (run_family runs it later); families declared before this column have none.
        if "question" not in {r[1] for r in self._db.execute("PRAGMA table_info(declared)")}:
            self._db.execute("ALTER TABLE declared ADD COLUMN question TEXT")
        self._db.commit()

    # ---------------------------------------------------------------- families
    def family(self, fid: str) -> dict | None:
        with self.lock:
            r = self._db.execute("SELECT id, owner, purpose, mode, created_at FROM families WHERE id = ?",
                                 (fid,)).fetchone()
        return None if r is None else dict(zip(["id", "owner", "purpose", "mode", "created_at"], r))

    def create_family(self, fid: str, owner: str, purpose: str, mode: str, declared: list[tuple] = ()) -> bool:
        """False if the family exists already. declared: (spec_id, n_p, canonical[, question as asked])."""
        with self.lock:
            try:
                self._db.execute("INSERT INTO families VALUES (?,?,?,?,?)",
                                 (fid, owner, purpose, mode, time.strftime("%Y-%m-%dT%H:%M:%S%z")))
            except sqlite3.IntegrityError:
                return False
            self._db.executemany(
                "INSERT OR IGNORE INTO declared (family, spec_id, n_p, canonical, question) VALUES (?,?,?,?,?)",
                [(fid, d[0], d[1], json.dumps(d[2], sort_keys=True),
                  json.dumps(d[3], sort_keys=True) if len(d) > 3 else None) for d in declared])
            self._db.commit()
        return True

    def families_of(self, owner: str) -> list[str]:
        with self.lock:
            return [r[0] for r in self._db.execute("SELECT id FROM families WHERE owner = ? ORDER BY id", (owner,))]

    def declared(self, fid: str) -> dict[str, int]:
        with self.lock:
            return dict(self._db.execute("SELECT spec_id, n_p FROM declared WHERE family = ?", (fid,)).fetchall())

    def declared_questions(self, fid: str) -> dict[str, dict | None]:
        """spec_id -> the question as declared (None for families declared before questions were stored)."""
        with self.lock:
            rows = self._db.execute("SELECT spec_id, question FROM declared WHERE family = ? ORDER BY rowid",
                                    (fid,)).fetchall()
        return {sid: (json.loads(q) if q else None) for sid, q in rows}

    # ---------------------------------------------------------------- entries
    _COLS = ["seq", "family", "spec_id", "canonical", "caller", "created_at", "data_hash", "rows", "p_full", "released"]

    def _entry(self, r) -> dict:
        e = dict(zip(self._COLS, r))
        for k in ("canonical", "rows", "p_full"):
            e[k] = json.loads(e[k])
        return e

    def entry(self, fid: str, spec_id: str) -> dict | None:
        with self.lock:
            r = self._db.execute(f"SELECT {','.join(self._COLS)} FROM entries WHERE family = ? AND spec_id = ?",
                                 (fid, spec_id)).fetchone()
        return None if r is None else self._entry(r)

    def entries(self, fid: str) -> list[dict]:
        with self.lock:
            rows = self._db.execute(f"SELECT {','.join(self._COLS)} FROM entries WHERE family = ? ORDER BY seq",
                                    (fid,)).fetchall()
        return [self._entry(r) for r in rows]

    def add_entry(self, fid: str, spec_id: str, canonical: dict, caller: str, data_hash: str, rows: list,
                  p_full: list, released: str) -> bool:
        """False if the question is in the family already (it counts once)."""
        with self.lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO entries (family, spec_id, canonical, caller, created_at, data_hash, rows, "
                "p_full, released) VALUES (?,?,?,?,?,?,?,?,?)",
                (fid, spec_id, json.dumps(canonical, sort_keys=True), caller, time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                 data_hash, json.dumps(rows), json.dumps(p_full), released))
            self._db.commit()
            return cur.rowcount == 1

    # ---------------------------------------------------------------- multiplicity
    def adjusted(self, fid: str) -> tuple[dict[tuple[int, int], float], int]:
        """({(seq, row index): fdr}, n_tests) for the family as it is now (see the module docstring)."""
        fam = self.family(fid)
        entries = self.entries(fid)
        tests = [((e["seq"], i), p) for e in entries for i, p in enumerate(e["p_full"]) if p is not None]
        if fam and fam["mode"] == "declared":
            ran = {e["spec_id"] for e in entries}
            placeholders = sum(n for sid, n in self.declared(fid).items() if sid not in ran)
            ps = [p for _, p in tests] + [1.0] * placeholders
            adj = bh(ps) if ps else []
            return {key: adj[k] for k, (key, _) in enumerate(tests)}, len(ps)
        best: dict[tuple[int, int], float] = {}
        seqs = [e["seq"] for e in entries]
        for upto in seqs:  # the family after each question joined it
            sub = [(key, p) for key, p in tests if key[0] <= upto]
            for (key, _), a in zip(sub, bh([p for _, p in sub])):
                best[key] = max(best.get(key, 0.0), a)
        return best, len(tests)
