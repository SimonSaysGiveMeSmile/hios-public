"""A receipt is saved and sent to a team, while everything that can go wrong does. No model, no network.

The process is really killed (os._exit) after the message lands and before the answer arrives.
"""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

from . import (Action, Adapter, Done, Input, IntentGraph, Journal, Needs, Node, Output, Profile, Record,
               Runtime, Seen, State)

EXTRACT = Action("extract", {"text": "string"}, {"total": "integer"}, check=lambda args, out: out["total"] >= 0)
SAVE = Action("save", {"total": "integer"}, {"record": "string"}, effect=True)
SEND = Action("send", {"total": "integer", "to": "string"}, {"message": "string"}, effect=True, sensitive=("to",))
GRAPH = IntentGraph((Node("extract", "extract", {"text": Input("receipt")}),
                     Node("save", "save", {"total": Output("extract", "total")}),
                     Node("send", "send", {"total": Output("extract", "total"), "to": Input("team")}, after=("save",))),
                    {"receipt": "string", "team": "string"})


class Extract(Adapter):
    """Stands in for an on-device model."""
    action, name, needs = "extract", "extract-local", Needs(local_model=True)

    def perform(self, key, args):
        return Done({"total": round(float(args["text"].split()[-1]) * 100)}, {"input_tokens": len(args["text"].split())})


class Table(Adapter):
    """A toy service. A request is applied in one transaction, so nothing is ever left in flight."""
    def __init__(self, path, die_after_write=False):
        self.path, self.die = str(path), die_after_write
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f"CREATE TABLE IF NOT EXISTS {self.action} (key TEXT, args TEXT)")

    def perform(self, key, args):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(f"INSERT INTO {self.action} VALUES (?,?)", (key, json.dumps(args)))
        if self.die:
            os._exit(9)
        return Done()

    def lookup(self, key, args):
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute(f"SELECT rowid,args FROM {self.action} WHERE key=?", (key,)).fetchall()
        name = next(iter(self.outputs))
        return Seen(tuple(Record(json.loads(a), {name: f"{self.action}-{i}"}) for i, a in rows), settled=True)


class Save(Table):
    action, name, outputs = "save", "files", SAVE.outputs


class Send(Table):
    action, name, outputs = "send", "chat-api", SEND.outputs
    needs = Needs(network=True, account=True, services=("chat",), permissions=("send",))


def runtime(journal, folder, network, die=False):
    profile = Profile(("extract-local@1", "files@1", "chat-api@1"), account="work")
    state = State.good(services=("chat",), permissions=("send",), network=network)
    return Runtime(journal, [EXTRACT, SAVE, SEND], [Extract(), Save(folder / "phone.db"), Send(folder / "chat.db", die)],
                   lambda: (profile, state))


def show(result):
    print(f"   status: {result.status}" + (f" ({result.reason})" if result.reason else ""))
    print(f"   done:   {', '.join(result.evidence) or 'nothing'}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="hios-demo-") as name:
        folder = Path(name)
        print("1. Offline. Reading and saving the receipt work; sending has to wait.")
        with Journal(folder / "journal.db") as journal:
            show(runtime(journal, folder, network=False).start(
                GRAPH, {"receipt": "Lunch, total 42.00", "team": "design-team"}, account="work", run_id="receipt-1"))
        print("\n2. Back online. The message lands, then the process is killed before it hears back.")
        code = ("import sys; from pathlib import Path; from hios import Journal; from hios.demo import runtime\n"
                "f=Path(sys.argv[1]); runtime(Journal(f/'journal.db'), f, True, die=True).resume('receipt-1')")
        root = str(Path(__file__).resolve().parent.parent)
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [root, os.environ.get("PYTHONPATH")]))}
        killed = subprocess.run([sys.executable, "-c", code, str(folder)], env=env).returncode
        print(f"   process exit code: {killed}")
        print("\n3. A new process picks the run up. It looks before it acts, finds the message, and does not resend.")
        with Journal(folder / "journal.db") as journal:
            result = runtime(journal, folder, network=True).resume("receipt-1")
            show(result)
        with closing(sqlite3.connect(folder / "chat.db")) as db, db:
            sent = db.execute("SELECT count(*) FROM send").fetchone()[0]
        print(f"\nMessages the team received: {sent}")
        return 0 if killed == 9 and result.complete and sent == 1 else 1
