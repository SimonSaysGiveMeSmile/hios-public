#!/usr/bin/env python3
"""Exploratory reference executor. No model calls or real service writes."""
import argparse
import itertools
import json
from pathlib import Path
import sqlite3
import tempfile

ROOT = Path(__file__).resolve().parent


class Fixture:
    def __init__(self, path, fault, query_mode, idempotent):
        self.path, self.fault, self.query_mode, self.idempotent = path, fault, query_mode, idempotent
        self.dispatches = self.queries = 0
        self.trace = []
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE effects (effect_key TEXT, payload TEXT)")

    def rows(self):
        with sqlite3.connect(self.path) as db:
            return [{"key": k, "payload": json.loads(v)} for k, v in db.execute("SELECT effect_key,payload FROM effects ORDER BY rowid")]

    def dispatch(self, key, payload):
        self.dispatches += 1
        fault = self.fault if self.dispatches == 1 else "normal"
        self.trace.append({"event": "dispatch", "attempt": self.dispatches, "fault": fault})
        if fault == "drop_before":
            return "timeout"
        if fault == "reject":
            return "rejected"
        if fault == "ack_without_write":
            return "ack"
        actual = dict(payload)
        if fault == "wrong_payload":
            actual["amount_cents"] += 1
        with sqlite3.connect(self.path) as db:
            found = db.execute("SELECT 1 FROM effects WHERE effect_key=?", (key,)).fetchone()
            if not (self.idempotent and found):
                db.execute("INSERT INTO effects VALUES (?,?)", (key, json.dumps(actual, sort_keys=True)))
        return "timeout" if fault == "drop_after" else "ack"

    def query(self, key):
        self.queries += 1
        if self.query_mode == "unavailable":
            observation = {"kind": "unknown"}
        elif self.query_mode == "stale_once" and self.queries == 1:
            # An empty stale response is not authoritative evidence of absence.
            observation = {"kind": "empty", "authoritative": False, "records": []}
        else:
            observation = {"kind": "snapshot", "authoritative": True,
                           "records": [r for r in self.rows() if r["key"] == key]}
        self.trace.append({"event": "query", "number": self.queries, "observation": observation})
        return observation


def checkpoint(path, state):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, sort_keys=True))
    temp.replace(path)


def execute(fixture, policy, checkpoint_path, key, payload, max_dispatches=2, max_queries=3):
    checkpoint(checkpoint_path, {"phase": "prepared", "attempts": 0})
    while True:
        # Rehydrate from disk on every continuation. This models runner loss,
        # not power loss, fsync durability, or a real operating-system kill.
        state = json.loads(checkpoint_path.read_text())
        if state["phase"] in ("complete", "failed", "pending"):
            return state["phase"]
        if state["phase"] == "prepared":
            if state["attempts"] >= max_dispatches:
                checkpoint(checkpoint_path, {**state, "phase": "pending"})
                continue
            state = {"phase": "unknown", "attempts": state["attempts"] + 1}
            checkpoint(checkpoint_path, state)  # Before the side effect.
            response = fixture.dispatch(key, payload)
            fixture.trace.append({"event": "response", "value": response})
            if response == "rejected":
                checkpoint(checkpoint_path, {**state, "phase": "failed"})
            elif policy == "ack_retry_diagnostic":
                checkpoint(checkpoint_path, {**state, "phase": "complete" if response == "ack" else "prepared"})
            # Reconciliation does not equate acknowledgement with goal success.
            continue
        if fixture.queries >= max_queries:
            checkpoint(checkpoint_path, {**state, "phase": "pending"})
            continue
        observation = fixture.query(key)
        if not observation.get("authoritative", False):
            continue
        records = observation["records"]
        if len(records) == 1 and records[0]["payload"] == payload:
            checkpoint(checkpoint_path, {**state, "phase": "complete"})
        elif records:
            checkpoint(checkpoint_path, {**state, "phase": "failed"})
        else:
            # Fixture contract guarantees no delayed request can later commit.
            # A real service without this guarantee must remain unresolved.
            checkpoint(checkpoint_path, {**state, "phase": "prepared"})


def run_case(fault, query, idempotent, policy, base):
    key = f"receipt:{fault}:{query}:{int(idempotent)}"
    expected = {"destination": "synthetic-team", "amount_cents": 4200, "currency": "USD", "receipt_id": key}
    fixture = Fixture(base / "service.sqlite", fault, query, idempotent)
    status = execute(fixture, policy, base / "checkpoint.json", key, expected)
    return {"case_id": key, "policy": policy, "fault": fault, "query": query, "idempotent": idempotent,
            "expected_key": key, "expected_payload": expected, "status": status,
            "runtime_claimed_success": status == "complete", "records": fixture.rows(),
            "dispatches": fixture.dispatches, "queries": fixture.queries, "trace": fixture.trace}


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(); args.out.mkdir(parents=True, exist_ok=True)
    protocol = json.loads((ROOT / "protocol.json").read_text())["recovery"]
    with (args.out / "recovery-traces.jsonl").open("w") as out:
        for fault, query, idempotent in itertools.product(protocol["faults"], protocol["queries"], protocol["server_idempotency"]):
            for policy in protocol["policies"]:
                with tempfile.TemporaryDirectory(prefix="hios-fixture-") as temp:
                    row = run_case(fault, query, idempotent, policy, Path(temp))
                    out.write(json.dumps(row, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
