"""The loop that carries a graph out on a device.

Each pass: settle anything uncertain, observe the device, pick an allowed adapter, observe again,
record the attempt, act, check, commit. Work that cannot go ahead is kept as an obligation and the
rest continues. Nothing is reported complete until every node has the evidence its action asks for.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import time
from typing import Any, Callable, Iterable, Mapping, Optional
import uuid

from .adapter import Adapter, Done, NotSent, Rejected, Seen, judge
from .cost import CostPolicy
from .device import Profile, State, Verdict, admit, stamp
from .graph import EVIDENCE, Action, GraphError, Input, IntentGraph, Node, Output, type_errors
from .journal import Journal

# When several things block a run, the one that most needs a person comes first.
_SEVERITY = ("failed", "infeasible", "handoff", "clarification", "pending")


@dataclass(frozen=True)
class Limits:
    """Per node, per start() or resume()."""
    attempts: int = 3
    lookups: int = 3
    nodes: int = 64


@dataclass(frozen=True)
class Obligation:
    """Something still owed. If `uncertain`, an attempt was made and its outcome is unknown."""
    node: str
    action: str
    reason: str
    uncertain: bool = False


@dataclass(frozen=True)
class Result:
    """status is one of:

    complete       every node is committed with the evidence it needs
    pending        waiting for a condition or an answer; resume() later
    handoff        a person must act: a permission, an account, or an outcome that cannot be checked
    clarification  an input is missing or makes no sense
    infeasible     this device has no adapter for something the graph needs
    failed         something was refused, was wrong, or missed the deadline
    """
    status: str
    reason: str = ""
    run_id: Optional[str] = None
    outputs: Mapping[str, dict] = field(default_factory=dict)
    evidence: Mapping[str, str] = field(default_factory=dict)
    obligations: tuple = ()
    missing: tuple = ()
    usage: Mapping[str, dict] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.status == "complete"


def _backoff(tries: int) -> None:
    time.sleep(min(0.25 * 2 ** tries, 5.0))


def _plain(value: Any) -> Any:
    """What the journal would give back, so that values compare the same before and after a restart."""
    return json.loads(json.dumps(value))


class Runtime:
    """
    observe  returns (Profile, State) as they are right now. Called before every decision.
    policy   optional CostPolicy; without one, the profile's order of preference decides.
    pause    called with the number of tries so far, between tries. Defaults to a short backoff.
    """

    def __init__(self, journal: Journal, actions: Iterable[Action], adapters: Iterable[Adapter],
                 observe: Callable[[], tuple], *, limits: Limits = Limits(), policy: Optional[CostPolicy] = None,
                 clock: Callable[[], float] = time.time, pause: Callable[[int], None] = _backoff):
        self.journal, self.observe, self.limits, self.policy = journal, observe, limits, policy
        self.clock, self.pause = clock, pause
        self.actions = {a.name: a for a in actions}
        self.adapters = {}
        for adapter in adapters:
            if adapter.action not in self.actions:
                raise ValueError(f"adapter {adapter.id}: unknown action {adapter.action!r}")
            if adapter.id in self.adapters:
                raise ValueError(f"adapter {adapter.id} is registered twice")
            if adapter.evidence not in EVIDENCE:
                raise ValueError(f"adapter {adapter.id}: unknown evidence level {adapter.evidence!r}")
            if self.actions[adapter.action].effect and adapter.evidence == "state" and not adapter.can_lookup:
                raise ValueError(f"adapter {adapter.id} promises state evidence but has no lookup()")
            self.adapters[adapter.id] = adapter

    # Public calls
    def start(self, graph: IntentGraph, inputs: Mapping[str, Any], *, account: Optional[str] = None,
              deadline: Optional[float] = None, run_id: Optional[str] = None) -> Result:
        """Validate and run. Pass your own run_id if you want to resume() it after a crash."""
        graph.validate(self.actions, self.limits.nodes)
        missing = [name for name in graph.inputs if name not in inputs or inputs[name] is None]
        missing += [name for name in graph.sensitive_inputs(self.actions)
                    if name not in missing and inputs[name] in ("", [], {})]
        if missing:
            return Result("clarification", "missing: " + ", ".join(missing), missing=tuple(missing))
        problems = type_errors(inputs, graph.inputs)
        if problems:
            return Result("clarification", "; ".join(problems))
        inputs = _plain(dict(inputs))
        for node in graph.nodes:
            problem = self._rule(node, inputs, {})
            if problem:
                return Result("clarification", f"{node.id}: {problem}")
        run_id = run_id or uuid.uuid4().hex
        with self.journal.driving():
            with self.journal.change():
                self.journal.add_run(run_id, inputs=json.dumps(inputs), account=account, deadline=deadline,
                                     status="running", reason="", **self._pack(graph))
                self.journal.add_nodes(run_id, [n.id for n in graph.nodes])
            self._bind(run_id, graph)
            return self._drive(run_id)

    def resume(self, run_id: str) -> Result:
        """Carry on after a crash or a wait. Committed work is kept, never repeated."""
        with self.journal.driving():
            run = self.journal.run(run_id)
            if run["status"] == "complete":
                return self.result(run_id)
            with self.journal.change():
                if run["status"] != "running":  # a deliberate stop earns a fresh budget; a crash does not
                    for name, node in self.journal.nodes(run_id).items():
                        if node["phase"] in ("waiting", "unknown"):
                            self.journal.set_node(run_id, name, attempts=0, queries=0)
                self.journal.set_run(run_id, status="running", reason="")
                self.journal.note(run_id, None, "resumed")
            return self._drive(run_id)

    def result(self, run_id: str) -> Result:
        """The last recorded outcome, without doing any work."""
        run, nodes, graph = self.journal.run(run_id), self.journal.nodes(run_id), self.graph(run_id)
        usage: dict = {}
        events = self.journal.events(run_id)
        for event in events:
            for unit, amount in (event.get("usage") or {}).items():
                total = usage.setdefault(event["adapter"], {})
                total[unit] = total.get(unit, 0) + amount
        done = {name: n for name, n in nodes.items() if n["phase"] == "committed"}
        owed = tuple(Obligation(n.id, n.action, nodes[n.id]["error"] or "not reached", nodes[n.id]["phase"] == "unknown" or bool(nodes[n.id]["pinned"]))
                     for n in graph.nodes if n.id not in done)
        return Result(run["status"], run["reason"], run_id, {k: json.loads(n["output"]) for k, n in done.items()},
                      {k: n["evidence"] for k, n in done.items()}, owed, (), usage)

    def graph(self, run_id: str) -> IntentGraph:
        run = self.journal.run(run_id)
        graph, parents = IntentGraph.from_dict(json.loads(run["graph"])), json.loads(run["parents"])
        return IntentGraph(tuple(Node(n.id, n.action, n.args, n.after, parents.get(n.id)) for n in graph.nodes),
                           graph.inputs)

    # The loop
    def _drive(self, run_id: str) -> Result:
        blocked: dict = {}
        tries: dict = {}  # (node, adapter) -> failed tries, so that a failing model gives way to the next one
        while True:
            graph, nodes = self.graph(run_id), self.journal.nodes(run_id)
            unknown = [n for n in nodes if nodes[n]["phase"] == "unknown" and n not in blocked]
            if unknown:
                name = unknown[0]
                verdict = self._settle(run_id, graph.by_id()[name], nodes)
            else:
                if any(n["phase"] == "failed" for n in nodes.values()):
                    break
                stuck = self._unsupported(graph, nodes)
                if stuck:
                    blocked.update(stuck)
                    break
                committed = {n for n in nodes if nodes[n]["phase"] == "committed"}
                ready = [n for n in graph.ready(committed) if n not in blocked]
                if not ready:
                    break
                name = ready[0]
                verdict = self._advance(run_id, graph.by_id()[name], nodes, tries)
            if verdict:
                blocked[name] = verdict
                with self.journal.change():
                    self.journal.set_node(run_id, name, error=verdict.reason,
                                          **({"phase": "failed"} if verdict.status == "failed" else {}))
                    self.journal.note(run_id, name, "blocked", status=verdict.status, reason=verdict.reason)
        return self._finish(run_id, blocked)

    def _finish(self, run_id: str, blocked: dict) -> Result:
        nodes = self.journal.nodes(run_id)
        failed = {name: Verdict("failed", n["error"] or "") for name, n in nodes.items() if n["phase"] == "failed"}
        if all(n["phase"] == "committed" for n in nodes.values()):
            status, reason = "complete", ""
        else:
            name, verdict = min({**blocked, **failed}.items(), key=lambda item: _SEVERITY.index(item[1].status))
            status, reason = verdict.status, f"{name}: {verdict.reason}"
        with self.journal.change():
            for name, verdict in blocked.items():
                self.journal.set_node(run_id, name, error=verdict.reason)
            self.journal.set_run(run_id, status=status, reason=reason)
            self.journal.note(run_id, None, "stopped", status=status, reason=reason)
        return self.result(run_id)

    # Binding
    def _supported(self, action: Action, profile: Profile) -> list:
        """Adapters here that can do this action with strong enough evidence, best first."""
        found = [self.adapters[i] for i in profile.adapters if i in self.adapters]
        return [a for a in found if a.action == action.name and
                (not action.effect or EVIDENCE.index(a.evidence) >= EVIDENCE.index(action.evidence))]

    def _bind(self, run_id: str, graph: IntentGraph) -> None:
        profile, _ = self.observe()
        with self.journal.change():
            for node in graph.nodes:
                options = self._supported(self.actions[node.action], profile)
                if options:
                    self.journal.set_node(run_id, node.id, adapter=options[0].id, stamp=stamp(options[0].id, profile))
                    self.journal.note(run_id, node.id, "bound", adapter=options[0].id)

    def _unsupported(self, graph: IntentGraph, nodes: dict) -> dict:
        profile, _ = self.observe()
        return {n.id: Verdict("infeasible", f"no adapter on this device for {n.action}") for n in graph.nodes
                if nodes[n.id]["phase"] == "waiting" and not self._supported(self.actions[n.action], profile)}

    def _choose(self, node: Node, row: dict, account: Optional[str], tries: dict):
        """Returns (adapter, how it was chosen) or (None, Verdict)."""
        profile, state = self.observe()
        options = self._supported(self.actions[node.action], profile)
        if row["pinned"]:
            options = [a for a in options if a.id == row["adapter"]]
            if not options:
                return None, Verdict("handoff", f"only {row['adapter']} can safely finish this, and it is gone")
        verdicts = {a.id: admit(a.needs, profile, state, account) for a in options}
        allowed = [a.id for a in options if verdicts[a.id] is None]
        if not allowed:
            # One option that only has to wait beats another that needs a person.
            return None, max(verdicts.values(), key=lambda v: _SEVERITY.index(v.status)) if verdicts else \
                Verdict("infeasible", f"no adapter on this device for {node.action}")
        how = "preference"
        if self.policy and len(allowed) > 1:
            allowed, how = self.policy.rank(allowed, profile.calibration)
            if not allowed:
                return None, Verdict("pending", "no option meets the success floor")
        allowed.sort(key=lambda i: tries.get((node.id, i), 0))
        return self.adapters[allowed[0]], how

    # Acting
    def _args(self, node: Node, inputs: dict, nodes: dict) -> dict:
        args = {}
        for name, value in node.args.items():
            if isinstance(value, Input):
                value = inputs[value.name]
            elif isinstance(value, Output):
                value = json.loads(nodes[value.node]["output"])[value.field]
            args[name] = value
        return _plain(args)

    def _rule(self, node: Node, inputs: dict, nodes: dict) -> Optional[str]:
        rule = self.actions[node.action].rule
        if rule is None or any(isinstance(v, Output) and v.node not in nodes for v in node.args.values()):
            return None
        return rule(self._args(node, inputs, nodes))

    def _advance(self, run_id: str, node: Node, nodes: dict, tries: dict) -> Optional[Verdict]:
        run, row, action = self.journal.run(run_id), nodes[node.id], self.actions[node.action]
        if run["deadline"] is not None and self.clock() >= run["deadline"]:
            if row["pinned"]:
                return Verdict("pending", "the deadline passed, but an earlier request could still take effect")
            return Verdict("failed", "the deadline passed")
        if row["attempts"] >= self.limits.attempts:
            return Verdict("pending", f"gave up after {row['attempts']} attempts"
                           + (f": {row['error']}" if row["error"] else ""))
        inputs = json.loads(run["inputs"])
        problem = self._rule(node, inputs, nodes)
        if problem:
            return Verdict("clarification", problem)
        args = self._args(node, inputs, nodes)
        adapter, how = self._choose(node, row, run["account"], tries)
        if adapter is None:
            return how
        profile, state = self.observe()  # conditions may have changed while choosing
        if adapter.id not in profile.adapters:
            return Verdict("pending", f"{adapter.id} was removed just before use")
        refused = admit(adapter.needs, profile, state, run["account"])
        if refused:
            return refused
        now = stamp(adapter.id, profile)
        with self.journal.change():  # before the side effect, always
            if row["stamp"] != now:
                self.journal.note(run_id, node.id, "rebound", before=row["adapter"], adapter=adapter.id)
            self.journal.set_node(run_id, node.id, attempts=row["attempts"] + 1, adapter=adapter.id, stamp=now,
                                  error=None, **({"phase": "unknown"} if action.effect else {}))
            self.journal.note(run_id, node.id, "attempt", number=row["attempts"] + 1, adapter=adapter.id, chosen=how)
        try:
            answer = adapter.perform(f"{run_id}:{node.id}", args)
        except NotSent as error:
            return self._again(run_id, node, row, f"not sent: {error}", tries, adapter)
        except Exception as error:
            if action.effect:
                self._note(run_id, node, "no answer", error=repr(error))
                return None  # stays unknown; the next pass settles it
            return self._again(run_id, node, row, repr(error), tries, adapter)
        if isinstance(answer, Rejected):
            if action.effect and not row["pinned"]:
                return Verdict("failed", f"refused: {answer.reason}")
            if action.effect:  # an earlier request with this key may have landed; the lookup decides
                self._note(run_id, node, "refused", reason=answer.reason)
                return None
            return self._again(run_id, node, row, f"refused: {answer.reason}", tries, adapter)
        if not isinstance(answer, Done):
            raise TypeError(f"{adapter.id}.perform() must return Done or Rejected, not {type(answer).__name__}")
        self._note(run_id, node, "answered", adapter=adapter.id, usage=dict(answer.usage))
        if not action.effect:
            problem = self._bad_output(action, args, answer.output)
            if not problem:
                problem = self._commit(run_id, node, answer.output, "checked")
            return self._again(run_id, node, row, problem, tries, adapter) if problem else None
        if adapter.evidence == "state":
            return None  # an answer is a claim; the next pass looks
        problem = self._bad_output(action, args, answer.output)
        if problem:
            return Verdict("failed", f"it was done, but {problem}")
        self._commit(run_id, node, answer.output, adapter.evidence)
        return None

    def _again(self, run_id, node, row, reason, tries, adapter) -> None:
        """This try left nothing behind, so another is safe (unless an earlier one is still pinned)."""
        tries[(node.id, adapter.id)] = tries.get((node.id, adapter.id), 0) + 1
        with self.journal.change():
            self.journal.set_node(run_id, node.id, phase="waiting", error=reason)
            self.journal.note(run_id, node.id, "try failed", reason=reason)
        if row["attempts"] + 1 < self.limits.attempts:
            self.pause(row["attempts"])

    def _settle(self, run_id: str, node: Node, nodes: dict) -> Optional[Verdict]:
        """An attempt was made and its outcome is unknown. Find out before doing anything else.

        The adapter that made the attempt is the one that looks, even if the device now prefers
        another: only it knows where the effect would be.
        """
        run, row, action = self.journal.run(run_id), nodes[node.id], self.actions[node.action]
        adapter = self.adapters.get(row["adapter"])
        if adapter is None:
            return Verdict("handoff", f"cannot check the earlier attempt: {row['adapter']} is not registered")
        if not adapter.can_lookup:
            if not adapter.idempotent:
                return Verdict("handoff", "no answer, and this service cannot be asked what happened")
            self._retry(run_id, node, pinned=True)
            return None
        args = self._args(node, json.loads(run["inputs"]), nodes)
        why = "not checked yet"
        for count in range(row["queries"], self.limits.lookups):
            profile, state = self.observe()
            refused = admit(adapter.needs, profile, state, run["account"], lookup=True)
            if refused:
                return Verdict(refused.status, f"cannot check the earlier attempt: {refused.reason}")
            with self.journal.change():
                self.journal.set_node(run_id, node.id, queries=count + 1)
            try:
                seen = adapter.lookup(f"{run_id}:{node.id}", args)
            except Exception as error:
                seen, why = Seen(), repr(error)
            if not isinstance(seen, Seen):
                raise TypeError(f"{adapter.id}.lookup() must return Seen, not {type(seen).__name__}")
            verdict, detail = judge(seen, args, adapter.idempotent)
            self._note(run_id, node, "looked", number=count + 1, verdict=verdict,
                       found=None if seen.records is None else len(seen.records), settled=seen.settled)
            if verdict == "failed":
                return Verdict("failed", detail)
            if verdict == "committed":
                problem = self._bad_output(action, args, detail.output)
                if problem:
                    return Verdict("failed", f"it was done, but {problem}")
                self._commit(run_id, node, detail.output, adapter.evidence)
                return None
            if verdict == "absent":
                self._retry(run_id, node, pinned=not seen.settled)
                return None
            why = detail
            if count + 1 < self.limits.lookups:
                self.pause(count)
        return Verdict("pending", f"outcome still unknown: {why}")

    def _retry(self, run_id: str, node: Node, pinned: bool) -> None:
        """Pinned: an earlier request may still land, so only the same key on the same adapter is safe."""
        with self.journal.change():
            self.journal.set_node(run_id, node.id, phase="waiting", pinned=int(pinned))
            self.journal.note(run_id, node.id, "retry allowed", pinned=pinned)

    # Results of acting
    @staticmethod
    def _bad_output(action: Action, args: dict, output: Any) -> Optional[str]:
        problems = type_errors(output, action.outputs)
        if problems:
            return "the output is wrong: " + "; ".join(problems)
        if action.check and not action.check(args, dict(output)):
            return "the output failed its check"
        return None

    def _commit(self, run_id: str, node: Node, output: Mapping, evidence: str) -> Optional[str]:
        action = self.actions[node.action]
        grown = None
        if action.expands:
            try:
                before = self.graph(run_id)
                grown = before.splice(node.id, output["plan"], action.expands)
                grown.validate(self.actions, self.limits.nodes)
                # An ordinary input may hold text a model suggested, so a plan cannot promote one to a
                # recipient. It may only use inputs that were already confirmed as sensitive.
                new = set(grown.sensitive_inputs(self.actions)) - set(before.sensitive_inputs(self.actions))
                if new:
                    raise GraphError("not confirmed as a destination: " + ", ".join(sorted(new)))
            except GraphError as error:
                return f"the plan was refused: {error}"
        with self.journal.change():
            self.journal.set_node(run_id, node.id, phase="committed", evidence=evidence, pinned=0, error=None,
                                  output=json.dumps(dict(output)))
            self.journal.note(run_id, node.id, "committed", evidence=evidence)
            if grown:
                new = [n.id for n in grown.nodes if n.parent == node.id]
                self.journal.set_run(run_id, **self._pack(grown))
                self.journal.add_nodes(run_id, new)
                self.journal.note(run_id, node.id, "expanded", added=new)
        return None

    def _note(self, run_id: str, node: Node, kind: str, **data: Any) -> None:
        with self.journal.change():
            self.journal.note(run_id, node.id, kind, **data)

    @staticmethod
    def _pack(graph: IntentGraph) -> dict:
        return {"graph": json.dumps(graph.to_dict()),
                "parents": json.dumps({n.id: n.parent for n in graph.nodes if n.parent})}
