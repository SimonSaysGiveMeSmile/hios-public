"""The durable record of a run, in one SQLite file.

The runtime writes that it is about to act before it acts. After a crash, the file therefore says
either "not attempted" or "attempted, outcome unknown", and never wrongly says "not attempted".
"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Optional

_TABLES = """
CREATE TABLE IF NOT EXISTS run (id TEXT PRIMARY KEY, graph TEXT, parents TEXT, inputs TEXT, account TEXT,
    deadline REAL, status TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS node (run TEXT, id TEXT, phase TEXT DEFAULT 'waiting', attempts INTEGER DEFAULT 0,
    queries INTEGER DEFAULT 0, adapter TEXT, pinned INTEGER DEFAULT 0, stamp TEXT, evidence TEXT, output TEXT,
    error TEXT, PRIMARY KEY (run, id));
CREATE TABLE IF NOT EXISTS event (seq INTEGER PRIMARY KEY, run TEXT, at REAL, node TEXT, kind TEXT, data TEXT);
"""
_RUN = {"graph", "parents", "inputs", "account", "deadline", "status", "reason"}
_NODE = {"phase", "attempts", "queries", "adapter", "pinned", "stamp", "evidence", "output", "error"}


class Busy(RuntimeError):
    """Another runtime is already driving runs in this journal."""


class Journal:
    def __init__(self, path, durable: bool = True):
        """`durable=False` skips waiting for the disk. Use it only in tests."""
        self.path = Path(path)
        self.db = sqlite3.connect(str(self.path), isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous=" + ("FULL" if durable else "OFF"))
        self.db.executescript(_TABLES)

    def close(self) -> None:
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @contextmanager
    def driving(self):
        """Hold the journal for one runtime. The operating system releases it if the process dies.

        Without this, a second process could look, see nothing yet, and send again.
        """
        lock = sqlite3.connect(str(self.path) + ".lock", isolation_level=None, timeout=0)
        try:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as error:
                raise Busy(f"{self.path} is in use by another runtime") from error
            yield
        finally:
            lock.close()

    @contextmanager
    def change(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # Reads
    def run(self, run_id: str) -> dict:
        row = self.db.execute("SELECT * FROM run WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"no run {run_id}")
        return dict(row)

    def runs(self) -> list:
        return [dict(r) for r in self.db.execute("SELECT id,status,reason FROM run ORDER BY rowid")]

    def unfinished(self) -> list:
        """Runs worth resuming, for example when the app starts."""
        return [r["id"] for r in self.runs() if r["status"] not in ("complete", "failed")]

    def nodes(self, run_id: str) -> dict:
        rows = self.db.execute("SELECT * FROM node WHERE run=? ORDER BY rowid", (run_id,))
        return {r["id"]: dict(r) for r in rows}

    def events(self, run_id: str) -> list:
        rows = self.db.execute("SELECT * FROM event WHERE run=? ORDER BY seq", (run_id,))
        return [{"at": r["at"], "node": r["node"], "kind": r["kind"], **json.loads(r["data"])} for r in rows]

    # Writes; call these inside change()
    def add_run(self, run_id: str, **values: Any) -> None:
        if self.db.execute("SELECT 1 FROM run WHERE id=?", (run_id,)).fetchone():
            raise ValueError(f"run {run_id} already exists; use resume()")
        self.db.execute("INSERT INTO run (id) VALUES (?)", (run_id,))
        self.set_run(run_id, **values)

    def add_nodes(self, run_id: str, ids) -> None:
        self.db.executemany("INSERT INTO node (run,id) VALUES (?,?)", [(run_id, i) for i in ids])

    def set_run(self, run_id: str, **values: Any) -> None:
        self._set("run", _RUN, values, "id=?", (run_id,))

    def set_node(self, run_id: str, node: str, **values: Any) -> None:
        self._set("node", _NODE, values, "run=? AND id=?", (run_id, node))

    def _set(self, table, allowed, values, where, key):
        if set(values) - allowed:
            raise ValueError(f"unknown columns {set(values) - allowed}")
        names = ",".join(f"{name}=?" for name in values)
        self.db.execute(f"UPDATE {table} SET {names} WHERE {where}", (*values.values(), *key))

    def note(self, run_id: str, node: Optional[str], kind: str, **data: Any) -> None:
        self.db.execute("INSERT INTO event (run,at,node,kind,data) VALUES (?,?,?,?,?)",
                        (run_id, time.time(), node, kind, json.dumps(data, sort_keys=True)))
