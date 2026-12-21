#!/usr/bin/env python3
"""Versioned, model-free recovery sensitivity fixture. Python standard library only."""
import argparse
from contextlib import contextmanager
import hashlib
import itertools
import json
from pathlib import Path
import platform
import sqlite3
import tempfile

ROOT = Path(__file__).resolve().parent


@contextmanager
def database(path):
    db = sqlite3.connect(path)
    try:
        with db:
            yield db
    finally:
        db.close()


class Service:
    def __init__(self, path, fault, query_mode, idempotency):
        self.path, self.fault, self.query_mode, self.idempotency = path, fault, query_mode, idempotency
        self.clock = self.dispatches = self.queries = 0
        self.outstanding = []
        self.trace = []
        with database(path) as db:
            db.execute("CREATE TABLE effects (effect_key TEXT, payload TEXT)")
            db.execute("CREATE TABLE keys (effect_key TEXT PRIMARY KEY, committed_at INTEGER)")

    def rows(self):
        with database(self.path) as db:
            return [{"key": key, "payload": json.loads(payload)} for key, payload in
                    db.execute("SELECT effect_key,payload FROM effects ORDER BY rowid")]

    def commit(self, key, payload):
        with database(self.path) as db:
            seen = db.execute("SELECT committed_at FROM keys WHERE effect_key=?", (key,)).fetchone()
            dedup = bool(seen and (self.idempotency == "durable" or
                         (self.idempotency == "expires_2" and self.clock - seen[0] < 2)))
            if not dedup:
                db.execute("INSERT INTO effects VALUES (?,?)", (key, json.dumps(payload, sort_keys=True)))
                db.execute("INSERT OR REPLACE INTO keys VALUES (?,?)", (key, self.clock))
        self.trace.append({"event": "commit", "tick": self.clock, "deduplicated": dedup})

    def advance(self):
        self.clock += 1
        ready = [item for item in self.outstanding if item[0] <= self.clock]
        self.outstanding = [item for item in self.outstanding if item[0] > self.clock]
        for _, key, payload in ready:
            self.commit(key, payload)

    def dispatch(self, key, payload):
        self.advance()
        self.dispatches += 1
        n, fault = self.dispatches, self.fault
        self.trace.append({"event": "dispatch", "number": n, "tick": self.clock})
        before_limit = {"drop_before_once": 1, "drop_before_twice": 2, "drop_before_always": 999}.get(fault, 0)
        if n <= before_limit:
            return "timeout"
        if fault == "reject" and n == 1:
            return "rejected"
        if fault == "ack_without_write_always" or (fault == "ack_without_write_once" and n == 1):
            return "ack"
        actual = dict(payload)
        if n == 1:
            if fault == "wrong_amount":
                actual["amount_cents"] += 1
            elif fault == "wrong_destination":
                actual["destination"] = "synthetic-other-team"
            elif fault == "wrong_currency":
                actual["currency"] = "EUR"
            elif fault in ("delayed_commit", "ack_before_commit"):
                self.outstanding.append((self.clock + 3, key, actual))
                return "timeout" if fault == "delayed_commit" else "ack"
        self.commit(key, actual)
        return "timeout" if fault == "drop_after_always" or (fault == "drop_after_once" and n == 1) else "ack"

    def query(self, key):
        self.advance()
        self.queries += 1
        mode, n = self.query_mode, self.queries
        unavailable = mode == "unavailable_always" or (mode.startswith("unavailable_") and n <= int(mode.rsplit("_", 1)[1]))
        stale = mode.startswith("stale_") and n <= int(mode.rsplit("_", 1)[1])
        if unavailable:
            observation = {"kind": "unknown", "authoritative": False}
        elif stale:
            observation = {"kind": "snapshot", "authoritative": False, "settled": False, "records": []}
        else:
            observation = {"kind": "snapshot", "authoritative": True,
                           "settled": not any(item[1] == key for item in self.outstanding),
                           "records": [r for r in self.rows() if r["key"] == key]}
        self.trace.append({"event": "query", "number": n, "tick": self.clock, "observation": observation})
        return observation

    def settle(self):
        # Ex post audit horizon; these ticks are not controller queries or measured time.
        while self.outstanding:
            self.advance()


def save(path, state):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, sort_keys=True))
    temp.replace(path)


def execute(service, policy, checkpoint, key, payload, restart, query_budget, dispatch_budget):
    save(checkpoint, {"phase": "prepared", "reservations": 0, "restart_used": False})
    while True:
        state = json.loads(checkpoint.read_text())
        phase = state["phase"]
        if phase in ("complete", "failed", "pending"):
            return state
        if phase == "prepared":
            if state["reservations"] >= dispatch_budget:
                save(checkpoint, {**state, "phase": "pending"})
                continue
            interrupt = restart != "none" and not state["restart_used"]
            state = {**state, "phase": "unknown", "reservations": state["reservations"] + 1,
                     "restart_used": state["restart_used"] or interrupt}
            save(checkpoint, state)
            if interrupt and restart == "before_dispatch":
                service.trace.append({"event": "restart", "boundary": restart})
                continue
            response = service.dispatch(key, payload)
            if interrupt and restart == "after_dispatch":
                service.trace.append({"event": "restart", "boundary": restart})
                continue
            service.trace.append({"event": "response", "value": response})
            if response == "rejected":
                save(checkpoint, {**state, "phase": "failed"})
            elif policy == "ack_retry":
                save(checkpoint, {**state, "phase": "complete" if response == "ack" else "prepared"})
            continue
        if policy == "ack_retry":
            save(checkpoint, {**state, "phase": "prepared"})
            continue
        if service.queries >= query_budget:
            save(checkpoint, {**state, "phase": "pending"})
            continue
        observation = service.query(key)
        if not observation["authoritative"]:
            continue
        records = observation["records"]
        if records and (len(records) != 1 or records[0]["payload"] != payload):
            save(checkpoint, {**state, "phase": "failed"})
        elif policy == "reconcile" and not observation["settled"]:
            continue
        else:
            save(checkpoint, {**state, "phase": "complete" if records else "prepared"})


def run_case(fault, query, idempotency, restart, query_budget, policy, base, dispatch_budget=3):
    case_id = ":".join(map(str, (fault, query, idempotency, restart, query_budget)))
    key = "synthetic-receipt-001"
    expected = {"destination": "synthetic-team", "amount_cents": 4200,
                "currency": "USD", "receipt_id": key}
    service = Service(base / "service.sqlite", fault, query, idempotency)
    state = execute(service, policy, base / "checkpoint.json", key, expected, restart, query_budget, dispatch_budget)
    at_return = service.rows()
    return_tick = service.clock
    service.settle()
    return {"case_id": case_id, "fault": fault, "query": query, "idempotency": idempotency,
            "restart": restart, "query_budget": query_budget, "policy": policy,
            "status": state["phase"], "reservations": state["reservations"],
            "claimed_success": state["phase"] == "complete", "expected_key": key,
            "expected_payload": expected, "records_at_return": at_return,
            "records_after_settlement": service.rows(), "return_tick": return_tick,
            "dispatches": service.dispatches, "queries": service.queries, "trace": service.trace}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    protocol_bytes = (ROOT / "protocol.json").read_bytes()
    protocol = json.loads(protocol_bytes)
    count = 0
    with (args.out / "traces.jsonl").open("w") as target:
        for fault, query, idempotency, restart, budget, policy in itertools.product(
                protocol["faults"], protocol["queries"], protocol["idempotency"],
                protocol["restart"], protocol["query_budgets"], protocol["policies"]):
            with tempfile.TemporaryDirectory(prefix="hios-recovery-v02-") as temp:
                row = run_case(fault, query, idempotency, restart, budget, policy, Path(temp),
                               protocol["dispatch_reservation_budget"])
                target.write(json.dumps(row, sort_keys=True) + "\n")
                count += 1
    assert count == protocol["expected_traces"]
    provenance = {"protocol_sha256": hashlib.sha256(protocol_bytes).hexdigest(),
                  "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  "python": platform.python_version(), "platform": platform.platform(),
                  "traces": count, "model_calls": 0,
                  "environment": "Host Python reference fixture, not iOS Simulator or native app"}
    (args.out / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    print(json.dumps(provenance, indent=2))


if __name__ == "__main__":
    main()
