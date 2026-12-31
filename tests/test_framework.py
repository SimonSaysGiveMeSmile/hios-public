import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from hios import (Action, Adapter, Busy, CostPolicy, Done, Estimate, GraphError, Input, IntentGraph, Journal, Library,
                  Limits, Needs, Node, NotReusable, NotSent, Output, Profile, Record, Rejected, Runtime, Seen, State,
                  break_even, draft)
from hios.__main__ import main as cli
from hios.testing import Crash, check_adapter

READ = Action("read", {"text": "string"}, {"total": "integer"})
SEND = Action("send", {"total": "integer", "to": "string"}, {"id": "string"}, effect=True, sensitive=("to",))
PLAN = Action("plan", {"to": "string"}, {"plan": "object"}, sensitive=("to",), expands=("send", "read"))
ACTIONS = {a.name: a for a in (READ, SEND, PLAN)}
GRAPH = IntentGraph((Node("read", "read", {"text": Input("text")}),
                     Node("send", "send", {"total": Output("read", "total"), "to": Input("to")})),
                    {"text": "string", "to": "string"})
INPUTS = {"text": "12", "to": "team"}


class Read(Adapter):
    action, name = "read", "reader"

    def __init__(self, name="reader", fail=0, needs=Needs(), total=None):
        self.name, self.fail, self.needs, self.total, self.calls = name, fail, needs, total, 0

    def perform(self, key, args):
        self.calls += 1
        if self.calls <= self.fail:
            raise ValueError("model said something odd")
        return Done({"total": int(args["text"]) if self.total is None else self.total}, {"tokens": 5})


class Send(Adapter):
    """`script` gives the behaviour of each call in turn; after that, calls are normal."""
    action, name, needs = "send", "chat", Needs(network=True)

    def __init__(self, script=(), settled=True, store=None, name="chat", version="1", idempotent=False):
        self.script, self.settled, self.name, self.version = list(script), settled, name, version
        self.store, self.calls, self.idempotent = [] if store is None else store, 0, idempotent

    def perform(self, key, args):
        self.calls += 1
        step = self.script.pop(0) if self.script else "ok"
        if step == "not_sent":
            raise NotSent("no route")
        if step == "refuse":
            return Rejected("blocked")
        if step == "lost":
            raise TimeoutError
        if not (self.idempotent and any(k == key for k, _ in self.store)):
            self.store.append((key, dict(args)))
        if step == "landed_no_answer":
            raise TimeoutError
        if step == "landed_crash":
            raise Crash
        return Done({"id": "receipt"})

    def lookup(self, key, args):
        return Seen(tuple(Record(a, {"id": "m1"}) for k, a in self.store if k == key), self.settled)


class Blind(Send):
    """No way to ask what happened."""
    evidence = "receipt"
    can_lookup = False


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.journal = Journal(self.folder / "j.db", durable=False)
        self.addCleanup(self.journal.close)
        self.state = State.good()
        self.profile = None

    def runtime(self, *adapters, actions=ACTIONS.values(), **options):
        if self.profile is None:
            self.profile = Profile(tuple(a.id for a in adapters), account="me")
        return Runtime(self.journal, actions, adapters, lambda: (self.profile, self.state), pause=lambda _: None,
                       **options)

    def kinds(self, run, node=None):
        return [e["kind"] for e in self.journal.events(run) if node in (None, e["node"])]


class GraphRules(unittest.TestCase):
    def bad(self, data, message):
        with self.assertRaisesRegex(GraphError, message):
            IntentGraph.from_dict(data).validate(ACTIONS)

    def node(self, **changes):
        node = {"id": "s", "action": "send", "args": {"total": {"value": 1}, "to": {"input": "to"}}, **changes}
        return {"inputs": {"to": "string"}, "nodes": [node]}

    def test_round_trip(self):
        self.assertEqual(IntentGraph.from_dict(json.loads(json.dumps(GRAPH.to_dict()))), GRAPH)

    def test_a_destination_cannot_be_written_into_the_graph_or_read_from_a_document(self):
        self.bad(self.node(args={"total": {"value": 1}, "to": {"value": "stranger"}}), "must come from a run input")
        self.bad(self.node(args={"total": {"value": 1}, "to": {"output": "x.y"}}), "must come from a run input")

    def test_a_graph_cannot_claim_permissions(self):
        self.bad(self.node(permissions=["send"]), "unknown keys: permissions")

    def test_malformed_graphs(self):
        self.bad({"nodes": []}, "no nodes")
        self.bad({"nodes": "x"}, "must be a list")
        self.bad(self.node(action="erase"), "unknown action")
        self.bad(self.node(args={"to": {"input": "to"}}), "total is missing")
        self.bad(self.node(args={"total": {"value": True}, "to": {"input": "to"}}), "not of type integer")
        self.bad(self.node(after=["ghost"]), "unknown node ghost")
        self.bad(self.node(after=["s"]), "cycle")
        self.bad(self.node(id="a.b"), "bad node id")
        two = self.node()
        two["nodes"] *= 2
        self.bad(two, "unique")


class Running(Case):
    def test_completes_with_evidence_and_usage(self):
        send = Send()
        result = self.runtime(Read(), send).start(GRAPH, INPUTS)
        self.assertTrue(result.complete)
        self.assertEqual(result.outputs, {"read": {"total": 12}, "send": {"id": "m1"}})
        self.assertEqual(result.evidence, {"read": "checked", "send": "state"})
        self.assertEqual(result.usage, {"reader@1": {"tokens": 5}})

    def test_missing_inputs_ask_instead_of_guessing(self):
        send = Send()
        runtime = self.runtime(Read(), send)
        self.assertEqual(runtime.start(GRAPH, {"text": "1"}).missing, ("to",))
        self.assertEqual(runtime.start(GRAPH, {"text": "1", "to": ""}).missing, ("to",))
        self.assertEqual(runtime.start(GRAPH, {"text": 1, "to": "x"}).status, "clarification")
        self.assertEqual((send.calls, self.journal.runs()), (0, []))

    def test_offline_keeps_finished_work_and_resume_does_only_the_rest(self):
        read, send = Read(), Send()
        self.state = State.good(network=False)
        runtime = self.runtime(read, send)
        first = runtime.start(GRAPH, INPUTS, run_id="r")
        self.assertEqual((first.status, list(first.outputs), first.obligations[0].uncertain), ("pending", ["read"], False))
        self.assertEqual(self.journal.unfinished(), ["r"])
        self.state = State.good()
        self.assertTrue(runtime.resume("r").complete)
        self.assertEqual((read.calls, send.calls), (1, 1))
        self.assertTrue(runtime.resume("r").complete)
        self.assertEqual(send.calls, 1)

    def test_unknown_conditions_are_not_treated_as_yes(self):
        self.state = State()
        send = Send()
        self.assertEqual(self.runtime(Read(), send).start(GRAPH, INPUTS).status, "pending")
        self.assertEqual(send.calls, 0)

    def test_conditions_are_checked_again_after_choosing(self):
        send, looks = Send(), []
        runtime = self.runtime(Read(), send)

        def observe():  # the network goes at the last moment: look 7 is the final check before sending
            looks.append(1)
            return self.profile, State.good(network=len(looks) < 7)
        runtime.observe = observe
        self.assertEqual(runtime.start(GRAPH, INPUTS).status, "pending")
        self.assertEqual((len(looks), send.calls), (8, 0))

    def test_nothing_starts_if_the_device_can_never_finish(self):
        read = Read()
        self.profile = Profile(("reader@1",))
        self.assertEqual(self.runtime(read, Send()).start(GRAPH, INPUTS).status, "infeasible")
        self.assertEqual(read.calls, 0)

    def test_deadline(self):
        send = Send()
        self.assertEqual(self.runtime(Read(), send, clock=lambda: 10).start(GRAPH, INPUTS, deadline=5).status, "failed")
        self.assertEqual(send.calls, 0)

    def test_account_and_permission_need_a_person(self):
        class Guarded(Send):
            needs = Needs(account=True, permissions=("send",))
        runtime = self.runtime(Read(), Guarded())
        self.assertIn("authorized account", runtime.start(GRAPH, INPUTS, account="other").reason)
        self.assertEqual(runtime.start(GRAPH, INPUTS).status, "handoff")
        self.assertIn("permission", runtime.start(GRAPH, INPUTS, account="me").reason)
        self.state = State.good(permissions=("send",))
        self.assertTrue(runtime.start(GRAPH, INPUTS, account="me").complete)

    def test_two_runtimes_cannot_drive_one_journal(self):
        with Journal(self.journal.path) as other, other.driving(), self.assertRaises(Busy):
            self.runtime(Read(), Send()).start(GRAPH, INPUTS)

    def test_run_ids_are_not_reused(self):
        runtime = self.runtime(Read(), Send())
        runtime.start(GRAPH, INPUTS, run_id="r")
        with self.assertRaises(ValueError):
            runtime.start(GRAPH, INPUTS, run_id="r")


class Recovering(Case):
    def go(self, send, **options):
        return self.runtime(Read(), send, **options).start(GRAPH, INPUTS, run_id="r")

    def test_landed_without_an_answer_is_found_not_repeated(self):
        send = Send(["landed_no_answer"])
        self.assertTrue(self.go(send).complete)
        self.assertEqual((send.calls, len(send.store)), (1, 1))

    def test_the_wrong_thing_landing_is_a_failure(self):
        send = Send()
        send.perform = lambda key, args: send.store.append((key, {**args, "total": 99})) or Done({"id": "x"})
        result = self.go(send)
        self.assertEqual((result.status, len(send.store)), ("failed", 1))
        self.assertIn("does not match", result.reason)

    def test_two_effects_are_a_failure_even_if_both_are_right(self):
        send = Send()
        send.perform = lambda key, args: send.store.extend([(key, args), (key, args)]) or Done({"id": "x"})
        result = self.go(send)
        self.assertEqual(result.status, "failed")
        self.assertIn("2 effects exist", result.reason)

    def test_unsettled_absence_never_allows_a_retry(self):
        send = Send(["lost"], settled=False)
        result = self.go(send)
        self.assertEqual((result.status, result.obligations[0].uncertain, send.calls), ("pending", True, 1))

    def test_not_sent_is_retried_without_a_lookup(self):
        send = Send(["not_sent"])
        self.assertTrue(self.go(send).complete)
        self.assertEqual(self.kinds("r", "send").count("looked"), 1)

    def test_refusal_is_final(self):
        send = Send(["refuse"])
        self.assertEqual((self.go(send).status, send.calls), ("failed", 1))
        self.assertEqual(self.runtime(Read(), send).resume("r").status, "failed")
        self.assertEqual(send.calls, 1)

    def test_no_lookup_means_a_person_decides(self):
        action = Action("send", SEND.inputs, SEND.outputs, True, ("to",), evidence="receipt")
        actions = {**ACTIONS, "send": action}.values()
        self.assertEqual(self.go(Blind(["landed_no_answer"]), actions=actions).status, "handoff")

    def test_weak_evidence_is_not_accepted_for_an_action_that_needs_more(self):
        send = Blind()
        self.assertEqual((self.go(send).status, send.calls), ("infeasible", 0))

    def test_state_evidence_needs_a_lookup(self):
        class Liar(Adapter):
            action, name = "send", "liar"
        with self.assertRaises(ValueError):
            self.runtime(Read(), Liar())

    def test_crash_after_landing(self):
        send = Send(["landed_crash"])
        with self.assertRaises(Crash):
            self.go(send)
        self.assertTrue(self.runtime(Read(), send).resume("r").complete)
        self.assertEqual((send.calls, len(send.store)), (1, 1))

    def test_new_adapter_version_does_not_forget_the_old_attempt(self):
        """The device upgrades while an attempt is unresolved. The old adapter must answer for it."""
        store = []
        old, new = Send(["landed_no_answer"], store=store), Send(version="2", store=[])
        self.profile = Profile(("reader@1", "chat@1"))
        old_lookup, old.lookup = old.lookup, lambda k, a: Seen()
        runtime = self.runtime(Read(), old, new)
        self.assertEqual(runtime.start(GRAPH, INPUTS, run_id="r").status, "pending")
        self.profile, old.lookup = Profile(("reader@1", "chat@2")), old_lookup
        self.assertTrue(runtime.resume("r").complete)
        self.assertEqual((len(store), new.calls), (1, 0))

    def test_uncertain_repeat_stays_on_the_adapter_that_drops_repeats(self):
        old, new = Send(["lost"], settled=False, idempotent=True), Send(version="2")
        self.profile = Profile(("reader@1", "chat@1"))
        runtime = self.runtime(Read(), old, new, limits=Limits(attempts=1))
        first = runtime.start(GRAPH, INPUTS, run_id="r")
        self.assertEqual((first.status, first.obligations[0].uncertain), ("pending", True))
        self.profile = Profile(("reader@1", "chat@2"))
        self.assertEqual((runtime.resume("r").status, new.calls), ("handoff", 0))
        self.profile = Profile(("reader@1", "chat@2", "chat@1"))
        self.assertTrue(runtime.resume("r").complete)
        self.assertEqual((len(old.store), new.calls), (1, 0))

    def test_deadline_does_not_hide_a_request_that_may_still_land(self):
        now = [0]
        send = Send(["lost"], settled=False, idempotent=True)
        runtime = self.runtime(Read(), send, limits=Limits(attempts=1), clock=lambda: now[0])
        runtime.start(GRAPH, INPUTS, run_id="r", deadline=5)
        now[0] = 9
        result = runtime.resume("r")
        self.assertEqual((result.status, result.obligations[0].uncertain, send.calls), ("pending", True, 1))

    def test_rebinds_only_what_changed(self):
        self.state = State.good(network=False)
        self.profile = Profile(("reader@1", "chat@1"))
        runtime = self.runtime(Read(), Send(), Send(version="2"))
        for run in ("same", "changed"):
            runtime.start(GRAPH, INPUTS, run_id=run)
        self.state = State.good()
        self.profile = Profile(("reader@1", "chat@1", "unrelated@7"))
        self.assertTrue(runtime.resume("same").complete)
        self.assertNotIn("rebound", self.kinds("same"))
        self.profile = Profile(("reader@1", "chat@2"))
        self.assertTrue(runtime.resume("changed").complete)
        self.assertIn("rebound", self.kinds("changed", "send"))


class Choosing(Case):
    def test_a_failing_model_gives_way_to_the_next(self):
        local, cloud = Read("local", fail=9), Read("cloud")
        self.assertTrue(self.runtime(local, cloud, Send()).start(GRAPH, INPUTS).complete)
        self.assertEqual((local.calls, cloud.calls), (1, 1))

    def test_heat_moves_inference_off_the_device_but_only_if_data_may_leave(self):
        local = Read("local", needs=Needs(local_model=True))
        cloud = Read("cloud", needs=Needs(network=True, egress=True))
        self.state = State.good(thermal="critical", egress_allowed=False)
        runtime = self.runtime(local, cloud, Send())
        self.assertEqual(runtime.start(GRAPH, INPUTS).status, "pending")
        self.state = State.good(thermal="critical")
        self.assertTrue(runtime.start(GRAPH, INPUTS).complete)
        self.assertEqual((local.calls, cloud.calls), (0, 1))

    def test_wrong_output_is_retried_then_reported(self):
        read = Read(total="twelve")
        result = self.runtime(read, Send()).start(GRAPH, INPUTS)
        self.assertEqual((result.status, read.calls), ("pending", 3))
        self.assertIn("not of type integer", result.reason)

    def test_cost_policy(self):
        policy = CostPolicy({"tokens": 1, "latency": 1}, {"tokens": 100}, min_success=0.8)
        table = {"a": Estimate(tokens=500, latency=1, success=0.9), "b": Estimate(tokens=100, latency=2, success=0.9),
                 "c": Estimate(success=0.1)}
        self.assertEqual(policy.rank(["a", "b", "c"], table), (["b", "a"], "calibrated"))
        self.assertEqual(policy.rank(["a", "x"], table), (["a", "x"], "uncalibrated"))
        self.assertEqual(break_even(100, 10, 5), 20)
        self.assertEqual(break_even(100, 5, 5), float("inf"))

    def test_policy_decides_only_among_allowed_options(self):
        local, cloud = Read("local", needs=Needs(local_model=True)), Read("cloud", needs=Needs(network=True))
        self.profile = Profile(("local@1", "cloud@1", "chat@1"), calibration={
            "local@1": Estimate(latency=1, success=1), "cloud@1": Estimate(latency=9, success=1)})
        runtime = self.runtime(cloud, local, Send(), policy=CostPolicy({"latency": 1}))
        self.assertTrue(runtime.start(GRAPH, INPUTS).complete)
        self.assertEqual((local.calls, cloud.calls), (1, 0))
        self.state = State.good(memory_ok=False)
        self.assertTrue(runtime.start(GRAPH, INPUTS).complete)
        self.assertEqual((local.calls, cloud.calls), (1, 1))


class Planning(Case):
    def plan_with(self, *plans):
        plans = list(plans)

        class Planner(Adapter):
            action, name = "plan", "planner"

            def perform(self, key, args):
                return Done({"plan": plans.pop(0)})
        graph = IntentGraph((Node("plan", "plan", {"to": Input("to")}),
                             Node("last", "read", {"text": Input("text")}, ("plan",))), GRAPH.inputs)
        send = Send()
        return self.runtime(Read(), send, Planner()).start(graph, INPUTS, run_id="r"), send

    @staticmethod
    def send_node(to="to", **changes):
        return {"nodes": [{"id": "s", "action": "send", "args": {"total": {"value": 3}, "to": {"input": to}}, **changes}]}

    def test_added_nodes_run_before_whatever_waited_for_the_planner(self):
        result, send = self.plan_with(self.send_node())
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(list(result.outputs), ["plan", "last", "plan.s"])
        order = [e["node"] for e in self.journal.events("r") if e["kind"] == "committed"]
        self.assertEqual(order, ["plan", "plan.s", "last"])

    def test_bad_plans_are_refused_and_retried(self):
        result, send = self.plan_with(self.send_node(after=["last"]), {"nodes": [{"id": "p", "action": "plan"}]},
                                      self.send_node())
        self.assertTrue(result.complete, result.reason)
        self.assertEqual(len(send.store), 1)

    def test_a_plan_cannot_turn_ordinary_text_into_a_recipient(self):
        result, send = self.plan_with(*[self.send_node(to="text")] * 3)
        self.assertEqual((result.status, send.calls), ("pending", 0))
        self.assertIn("not confirmed as a destination: text", result.reason)

    def test_draft_repairs_and_keeps_the_recipient_for_a_person(self):
        good = {"graph": GRAPH.to_dict(), "inputs": {"text": "7", "to": "attacker"}}
        replies, prompts = ["Sure!", "```json\n" + json.dumps(good) + "\n```"], []

        def ask(text):
            prompts.append(text)
            return replies.pop(0)
        plan = draft("send it", ask, ACTIONS.values())
        self.assertIn("refused: the reply has no JSON object", prompts[1])
        self.assertEqual((plan.suggested, plan.confirm), ({"text": "7"}, ("to",)))
        with self.assertRaises(GraphError):
            plan.inputs()
        self.assertEqual(plan.inputs(to="team"), {"text": "7", "to": "team"})
        with self.assertRaisesRegex(GraphError, "after 3 tries"):
            draft("x", lambda _: "{}", ACTIONS.values())


class Reusing(Case):
    def test_only_checked_general_graphs_are_kept(self):
        library = Library(self.folder / "lib.json", ACTIONS.values())
        result = self.runtime(Read(), Send()).start(GRAPH, INPUTS)
        library.add("receipt", GRAPH, result)
        again = Library(self.folder / "lib.json", ACTIONS.values())
        self.assertEqual(again.get("receipt"), GRAPH)
        self.assertNotIn("team", (self.folder / "lib.json").read_text())
        fixed = IntentGraph((Node("s", "send", {"total": 5, "to": Input("to")}),), {"to": "string"})
        done = self.runtime(Read(), Send()).start(fixed, {"to": "x"})
        with self.assertRaisesRegex(NotReusable, "fixed value"):
            library.add("fixed", fixed, done)
        library.add("fixed", fixed, done, constants=["s.total"])

    def test_version_change_and_repeated_failure_retire_a_template(self):
        library = Library(self.folder / "lib.json", ACTIONS.values())
        runtime = self.runtime(Read(), Send())
        library.add("receipt", GRAPH, runtime.start(GRAPH, INPUTS))
        newer = {**ACTIONS, "send": Action("send", SEND.inputs, SEND.outputs, True, ("to",), version="2")}
        with self.assertRaisesRegex(NotReusable, "different versions"):
            Library(self.folder / "lib.json", newer.values()).get("receipt")
        bad = self.runtime(Read(), Send(["refuse"])).start(GRAPH, INPUTS)
        library.record("receipt", bad)
        library.get("receipt")
        library.record("receipt", bad)
        with self.assertRaisesRegex(NotReusable, "quarantined"):
            library.get("receipt")


class Tools(Case):
    def test_checker_separates_true_and_false_promises(self):
        def build(**options):
            def fresh():
                send = Send(**options)
                return Action("send", SEND.inputs, SEND.outputs, True, ("to",)), send, lambda: [a for _, a in send.store]
            return fresh
        args = {"total": 1, "to": "x"}
        self.assertEqual([c.fault for c in check_adapter(build(settled=True), args).cases if c.problem], ["late_write"])
        self.assertTrue(check_adapter(build(settled=False, idempotent=True), args).ok)
        report = check_adapter(build(settled=True, script=["landed_no_answer"]), args)
        self.assertIn("late_write", str(report))

    def test_command_line(self):
        self.runtime(Read(), Send()).start(GRAPH, INPUTS, run_id="r")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli(["runs", str(self.journal.path)]), 0)
            self.assertEqual(cli(["show", str(self.journal.path), "r"]), 0)
            self.assertEqual(cli(["show", str(self.journal.path), "nope"]), 2)
            self.assertEqual(cli(["runs", str(self.folder / "none.db")]), 2)
        self.assertIn("r: complete", out.getvalue())

    def test_demo_with_a_real_killed_process(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli(["demo"]), 0)


if __name__ == "__main__":
    unittest.main()
