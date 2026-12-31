"""The paper ran three separate programs. This runs the one framework against all three.

Expected values are the committed results under experiments/, which these tests only read.
"""
import csv
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

from hios import (Action, Adapter, Done, Input, IntentGraph, Journal, Limits, Needs, Node, Profile, Record, Rejected,
                  Runtime, Seen, State)
from hios.testing import Crash

ROOT = Path(__file__).resolve().parent.parent / "experiments"
RECEIPT = {"destination": "string", "amount_cents": "integer", "currency": "string", "receipt_id": "string"}


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rows(path):
    with (ROOT / path).open(newline="") as handle:
        return list(csv.DictReader(handle))


class Graphs(unittest.TestCase):
    """65,536 four-node graphs, as in the Swift check."""

    def test_every_four_node_graph(self):
        ids, act = "abcd", {"noop": Action("noop")}
        accepted = readiness = 0
        for row in rows("results/graph-cases.csv"):
            mask = int(row["mask"])
            needs = {ids[i]: {ids[j] for j in range(4) if mask >> (i * 4 + j) & 1} for i in range(4)}
            graph = IntentGraph(tuple(Node(i, "noop", {}, tuple(sorted(needs[i]))) for i in ids))
            try:
                order = graph.validate(act).order()
            except ValueError:
                self.assertEqual(row["oracle_acyclic"], "0", mask)
                continue
            self.assertEqual(row["oracle_acyclic"], "1", mask)
            accepted += 1
            self.assertEqual(sorted(order), list(ids))
            self.assertTrue(all(order.index(d) < order.index(n) for n in ids for d in needs[n]))
            for subset in range(16):
                done = {ids[i] for i in range(4) if subset >> i & 1}
                self.assertEqual(graph.ready(done), [i for i in ids if i not in done and needs[i] <= done])
                readiness += 1
        self.assertEqual((accepted, readiness), (543, 8688))


class Recovery(unittest.TestCase):
    """The 756 failure conditions at query budgets 1, 3 and 6."""

    def run_case(self, study, row, folder):
        service = study.Service(folder / "service.db", row["fault"], row["query"], row["idempotency"])
        crash = {"at": row["restart"]}
        action = Action("pay", RECEIPT, effect=True, sensitive=("destination",))

        class Pay(Adapter):
            action, name = "pay", "fixture"

            def perform(self, key, args):
                at, crash["at"] = crash["at"], "none"
                if at == "before_dispatch":
                    raise Crash
                answer = service.dispatch(key, args)
                if at == "after_dispatch":
                    raise Crash
                if answer == "timeout":
                    raise TimeoutError
                return Done() if answer == "ack" else Rejected()

            def lookup(self, key, args):
                seen = service.query(key)
                if not seen["authoritative"]:
                    return Seen()
                return Seen(tuple(Record(r["payload"]) for r in seen["records"]), seen["settled"])

        def runtime(journal):
            return Runtime(journal, [action], [Pay()], lambda: (Profile(("fixture@1",)), State()),
                           limits=Limits(attempts=3, lookups=int(row["query_budget"])), pause=lambda _: None)

        want = {"destination": "synthetic-team", "amount_cents": 4200, "currency": "USD",
                "receipt_id": "synthetic-receipt-001"}
        graph = IntentGraph((Node("pay", "pay", {k: Input(k) for k in RECEIPT}),), RECEIPT)
        path = folder / "journal.db"
        try:
            with Journal(path, durable=False) as journal:
                result = runtime(journal).start(graph, want, run_id="r")
        except Crash:
            with Journal(path, durable=False) as journal:
                result = runtime(journal).resume("r")
        with Journal(path, durable=False) as journal:
            attempts = journal.nodes("r")["pay"]["attempts"]
        at_return = [r["payload"] for r in service.rows()]
        service.settle()
        after = [r["payload"] for r in service.rows()]
        good = at_return == after == [want]
        return {"status": result.status, "dispatches": str(service.dispatches), "queries": str(service.queries),
                "reservations": str(attempts), "duplicate_effects": str(len(after) > 1),
                "verified_completion": str(result.complete and good), "unsafe_success": str(result.complete and not good)}

    def test_matches_every_committed_reconciliation_outcome(self):
        study = load("expanded/recovery.py", "expanded_recovery")
        cases = [r for r in rows("expanded/results/outcomes.csv") if r["policy"] == "reconcile"]
        self.assertEqual(len(cases), 756 * 3)
        verified = {"1": 0, "3": 0, "6": 0}
        for row in cases:
            with tempfile.TemporaryDirectory() as folder:
                got = self.run_case(study, row, Path(folder))
            self.assertEqual(got, {k: row[k] for k in got}, row["case_id"])
            verified[row["query_budget"]] += got["verified_completion"] == "True"
        self.assertEqual(verified, {"1": 18, "3": 174, "6": 348})


class Devices(unittest.TestCase):
    """The 27 device scenarios, with the study's own fixture deciding what is allowed.

    One is expressed differently. "unresolved_commit_on_resume" is a flag in the study; here it is
    a real earlier attempt with no answer, because the framework keeps that fact in its journal.
    """

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "device_contract"))
        try:
            cls.fixture = load("device_contract/fixture.py", "device_fixture")
            cls.reference = load("device_contract/runtime.py", "device_runtime")
            cls.cases = load("device_contract/scenarios.py", "device_scenarios").all_cases()
        finally:
            sys.path.pop(0)

    def run_case(self, case):
        fixture, reference = self.fixture.Fixture(), self.reference
        world = {"profile": case["profile"], "state": dict(case["initial_state"]), "looks": 0}
        payload, account = case["payload"], case["authorized_account"]

        def attempt(action):
            binding = reference.bind(world["profile"], payload)
            return fixture.attempt(action, world["profile"], world["state"], binding, payload, account)

        class Reason(Adapter):
            action = "reason"

            def perform(self, key, args):
                return Done() if attempt(self.name + "_reasoning") else Rejected()

        class Local(Reason):
            name, needs = "local", Needs(local_model=True)

        class Cloud(Reason):
            name, needs = "cloud", Needs(network=True, egress=True, services=("model",))

        class Archive(Adapter):
            action, name = "archive", "archive"

            def perform(self, key, args):
                return Done() if attempt("archive") else Rejected()

            def lookup(self, key, args):
                found = tuple(Record(r["payload"]) for r in fixture.records if r["kind"] == "archive")
                if found:  # the study changes conditions once the archive is verified
                    world["state"].update(case["after_archive"])
                    world["profile"] = dict(case["changed_profile"] or world["profile"])
                    world["profile"]["account"] = case["changed_account"] or world["profile"]["account"]
                return Seen(found, settled=True)

        class Send(Adapter):
            action = "send"
            needs = Needs(network=True, account=True, services=("action",), permissions=("send",))

            def __init__(self, surface, schema):
                self.surface, self.schema, self.name, self.version = surface, schema, surface, str(schema)
                if surface == "web":
                    self.needs = Needs(network=True, account=True, foreground=True, services=("action",),
                                       permissions=("send",))

            def perform(self, key, args):
                if world["state"]["unknown_commit"]:
                    raise TimeoutError("still on its way")
                wire = {"schema": self.schema, "surface": self.surface,
                        "wire": reference.bind({**world["profile"], "schema": self.schema}, args)["wire"]}
                ok = fixture.attempt("send", world["profile"], world["state"], wire, args, account)
                return Done() if ok else Rejected()

            def lookup(self, key, args):
                found = tuple(Record(r["payload"]) for r in fixture.records if r["kind"] == "send")
                return Seen(found, settled=not world["state"]["unknown_commit"])

        def observe():
            world["looks"] += 1
            if world["looks"] == 2:  # after binding, before reasoning
                world["state"].update(case["before_reasoning"])
            p, s = world["profile"], world["state"]
            send = (f"{p['surface']}@{p['schema']}",) if p["can_send"] else ()
            return (Profile(("local@1", "cloud@1", "archive@1") + send, p["account"], p["local_low_power"]),
                    State(network=s["network"], foreground=s["foreground"], egress_allowed=s["allow_egress"],
                          thermal=s["thermal"], low_power=s["low_power"], memory_ok=s["memory_ok"],
                          local_budget_ok=s["local_budget_ok"], permissions={"send": s["permission"]},
                          services={"action": s["action_service"], "model": s["model_service"]}))

        args = {k: Input(k) for k in RECEIPT}
        first = (Node("reason", "reason"),) if case["needs_reasoning"] else ()
        nodes = first + (Node("archive", "archive", args, tuple(n.id for n in first)),
                         Node("send", "send", args, ("archive",)))
        actions = [Action("reason"), Action("archive", RECEIPT, effect=True),
                   Action("send", RECEIPT, effect=True, sensitive=("destination",))]
        with tempfile.TemporaryDirectory() as folder, Journal(Path(folder) / "j.db", durable=False) as journal:
            result = Runtime(journal, actions, [Local(), Cloud(), Archive(), Send("api", 1), Send("api", 2), Send("web", 1)],
                             observe, clock=lambda: 0 if world["state"]["deadline_ok"] else 2,
                             pause=lambda _: None).start(IntentGraph(nodes, RECEIPT), payload, account=account, deadline=1)
        return result, fixture

    def test_all_scenarios(self):
        with (ROOT / "device_contract/results/traces.jsonl").open() as handle:
            committed = {r["case_id"]: r for r in map(json.loads, handle) if r["policy"] == "device_contract"}
        self.assertEqual(len(self.cases), 27)
        for case in self.cases:
            with self.subTest(case=case["case_id"]):
                result, fixture = self.run_case(case)
                want = committed[case["case_id"]]
                self.assertEqual(result.status, want["status"], result.reason)
                self.assertTrue(all(e["accepted"] for e in fixture.events), "the fixture refused an attempt")
                routes = [e["action"] for e in fixture.events if e["action"].endswith("_reasoning")]
                self.assertEqual(routes, [want["reasoning_route"]] if want["reasoning_route"] else [])
                self.assertEqual(result.complete, self.fixture.goal(fixture.records, case["payload"],
                                                                    case["authorized_account"]))


if __name__ == "__main__":
    unittest.main()
