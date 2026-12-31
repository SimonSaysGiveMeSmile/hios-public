"""Portable intent: what the user wants done, with no reference to any device.

A graph is a finite set of typed actions. Every node is an obligation: a run is complete only
when all of them are committed. Graphs are plain data, so a person, a template or a model can
write one, and all three go through the same validator.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Callable, Mapping, Optional

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}
EVIDENCE = ("observed", "receipt", "state")  # weakest to strongest
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


class GraphError(ValueError):
    """The graph is malformed or asks for something it may not have."""


@dataclass(frozen=True)
class Input:
    """A value supplied when the run starts."""
    name: str


@dataclass(frozen=True)
class Output:
    """A committed output of an earlier node."""
    node: str
    field: str


@dataclass(frozen=True)
class Action:
    """A kind of work, described without saying how any device performs it.

    effect     True if it changes something. Effects are never blindly retried.
    sensitive  Arguments that decide where an effect lands (a recipient, an account). They must
               come from run inputs, never from a literal in the graph or from another node's
               output, so neither a model nor a document it read can redirect the action.
    evidence   Weakest evidence that counts as done, for effects: "state" (looked up afterwards),
               "receipt" (the service said so) or "observed" (for example a screen change).
    rule       args -> None, or a reason the arguments make no sense.
    check      (args, output) -> bool, an extra postcondition for work that has no effect.
    expands    Names of actions this node may add to the graph through its "plan" output. Added
               nodes may only send to inputs that some node, such as this one, already lists as
               sensitive.
    """
    name: str
    inputs: Mapping[str, str] = field(default_factory=dict)
    outputs: Mapping[str, str] = field(default_factory=dict)
    effect: bool = False
    sensitive: tuple = ()
    evidence: str = "state"
    rule: Optional[Callable[[dict], Optional[str]]] = None
    check: Optional[Callable[[dict, dict], bool]] = None
    expands: tuple = ()
    version: str = "1"

    def __post_init__(self):
        for kind in (*self.inputs.values(), *self.outputs.values()):
            if kind not in TYPES:
                raise GraphError(f"action {self.name}: unknown type {kind!r}")
        if self.evidence not in EVIDENCE:
            raise GraphError(f"action {self.name}: unknown evidence level {self.evidence!r}")
        if set(self.sensitive) - set(self.inputs):
            raise GraphError(f"action {self.name}: sensitive names must be inputs")
        if self.expands and (self.effect or self.outputs.get("plan") != "object"):
            raise GraphError(f"action {self.name}: an expanding action has no effect and outputs plan: object")

    def signature(self) -> list:
        return [self.name, self.version, sorted(self.inputs.items()), sorted(self.outputs.items()),
                self.effect, sorted(self.sensitive), self.evidence, sorted(self.expands)]


def is_type(value: Any, kind: str) -> bool:
    if isinstance(value, bool):
        return kind == "boolean"
    return isinstance(value, TYPES[kind])


def type_errors(values: Mapping[str, Any], schema: Mapping[str, str]) -> list:
    problems = [f"{name} is missing" for name in schema if name not in values]
    problems += [f"{name} is not declared" for name in values if name not in schema]
    problems += [f"{name} is not of type {schema[name]}" for name in values
                 if name in schema and not is_type(values[name], schema[name])]
    return problems


@dataclass(frozen=True)
class Node:
    id: str
    action: str
    args: Mapping[str, Any] = field(default_factory=dict)
    after: tuple = ()
    parent: Optional[str] = None  # set by the runtime when a node was added by another node


def _only(data: Any, allowed: set, where: str) -> None:
    if not isinstance(data, dict):
        raise GraphError(f"{where} must be an object")
    extra = set(data) - allowed
    if extra:
        raise GraphError(f"{where} has unknown keys: {', '.join(sorted(map(str, extra)))}")


def _arg_from(data: Any, where: str) -> Any:
    _only(data, {"input", "output", "value"}, where)
    if len(data) != 1:
        raise GraphError(f"{where} needs exactly one of input, output or value")
    (kind, value), = data.items()
    if kind == "value":
        return value
    if not isinstance(value, str):
        raise GraphError(f"{where}: {kind} must be a string")
    if kind == "input":
        return Input(value)
    node, dot, name = value.rpartition(".")
    if not dot:
        raise GraphError(f"{where}: output must look like node.field")
    return Output(node, name)


def _arg_to(value: Any) -> dict:
    if isinstance(value, Input):
        return {"input": value.name}
    if isinstance(value, Output):
        return {"output": f"{value.node}.{value.field}"}
    return {"value": value}


def nodes_from(items: Any) -> tuple:
    if not isinstance(items, list):
        raise GraphError("nodes must be a list")
    nodes = []
    for item in items:
        _only(item, {"id", "action", "args", "after"}, "node")
        name, action, args, after = item.get("id"), item.get("action"), item.get("args", {}), item.get("after", [])
        if not isinstance(name, str) or not isinstance(action, str):
            raise GraphError("every node needs a string id and action")
        if not isinstance(args, dict) or not isinstance(after, list) or not all(isinstance(a, str) for a in after):
            raise GraphError(f"node {name}: args must be an object and after a list of ids")
        nodes.append(Node(name, action, {k: _arg_from(v, f"{name}.{k}") for k, v in args.items()}, tuple(after)))
    return tuple(nodes)


@dataclass(frozen=True)
class IntentGraph:
    nodes: tuple
    inputs: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Any) -> "IntentGraph":
        """Read an untrusted graph. Unknown keys are refused, so a graph cannot claim a permission."""
        _only(data, {"inputs", "nodes"}, "graph")
        inputs = data.get("inputs", {})
        if not isinstance(inputs, dict) or not all(isinstance(v, str) for v in inputs.values()):
            raise GraphError("inputs must map names to types")
        return cls(nodes_from(data.get("nodes")), dict(inputs))

    def to_dict(self) -> dict:
        return {"inputs": dict(self.inputs),
                "nodes": [{"id": n.id, "action": n.action, "args": {k: _arg_to(v) for k, v in n.args.items()},
                           "after": list(n.after)} for n in self.nodes]}

    def by_id(self) -> dict:
        return {n.id: n for n in self.nodes}

    def dependencies(self) -> dict:
        """What each node waits for. Waiting for a node includes waiting for nodes it added."""
        parents = {n.id: n.parent for n in self.nodes}

        def ancestors(name):
            seen = []
            while parents.get(name) and parents[name] not in seen:
                name = parents[name]
                seen.append(name)
            return seen

        lineage = {n.id: ancestors(n.id) for n in self.nodes}
        result = {}
        for node in self.nodes:
            direct = set(node.after) | {a.node for a in node.args.values() if isinstance(a, Output)}
            if node.parent:
                direct.add(node.parent)
            added = {n.id for n in self.nodes for d in direct
                     if d in lineage[n.id] and d not in lineage[node.id]}
            result[node.id] = direct | added
        return result

    def order(self) -> list:
        """A dependency order that keeps the written order where it can. Raises on a cycle."""
        waiting = self.dependencies()
        done, ordered = set(), []
        while waiting:
            ready = [name for name, needs in waiting.items() if needs <= done]
            if not ready:
                raise GraphError("the graph has a cycle or a missing dependency: " + ", ".join(sorted(waiting)))
            for name in ready:
                ordered.append(name)
                done.add(name)
                del waiting[name]
        return ordered

    def ready(self, committed: set) -> list:
        needs = self.dependencies()
        return [n.id for n in self.nodes if n.id not in committed and needs[n.id] <= committed]

    def validate(self, actions: Mapping[str, Action], max_nodes: int = 64) -> "IntentGraph":
        nodes = self.by_id()
        if not self.nodes:
            raise GraphError("the graph has no nodes")
        if len(self.nodes) > max_nodes:
            raise GraphError(f"the graph has {len(self.nodes)} nodes; the limit is {max_nodes}")
        if len(nodes) != len(self.nodes):
            raise GraphError("node ids must be unique")
        for name, kind in self.inputs.items():
            if kind not in TYPES:
                raise GraphError(f"input {name}: unknown type {kind!r}")
        for node in self.nodes:
            own = node.id[len(node.parent) + 1:] if node.parent else node.id
            if not _ID.fullmatch(own):
                raise GraphError(f"bad node id {node.id!r}")
            if node.action not in actions:
                raise GraphError(f"node {node.id}: unknown action {node.action!r}")
            action = actions[node.action]
            for name in set(action.inputs) ^ set(node.args):
                raise GraphError(f"node {node.id}: argument {name} is "
                                 + ("missing" if name in action.inputs else "not declared by the action"))
            for other in node.after:
                if other not in nodes:
                    raise GraphError(f"node {node.id}: waits for unknown node {other}")
            for name, value in node.args.items():
                self._check_arg(node, name, value, action, actions, nodes)
        self.order()
        return self

    def _check_arg(self, node, name, value, action, actions, nodes):
        want, where = action.inputs[name], f"node {node.id}, argument {name}"
        if name in action.sensitive and not isinstance(value, Input):
            raise GraphError(f"{where}: must come from a run input, because it decides where the action lands")
        if isinstance(value, Input):
            have = self.inputs.get(value.name)
            if have is None:
                raise GraphError(f"{where}: unknown input {value.name}")
        elif isinstance(value, Output):
            source = nodes.get(value.node)
            have = actions[source.action].outputs.get(value.field) if source and source.action in actions else None
            if have is None:
                raise GraphError(f"{where}: no output {value.node}.{value.field}")
        else:
            if not is_type(value, want):
                raise GraphError(f"{where}: value is not of type {want}")
            return
        if have != want and (have, want) != ("integer", "number"):
            raise GraphError(f"{where}: expected {want}, got {have}")

    def sensitive_inputs(self, actions: Mapping[str, Action]) -> list:
        """Inputs that decide where an effect lands. A person or trusted code must supply these."""
        found = []
        for node in self.nodes:
            for name in actions[node.action].sensitive:
                source = node.args[name]
                if isinstance(source, Input) and source.name not in found:
                    found.append(source.name)
        return found

    def splice(self, parent: str, fragment: Any, allowed: tuple) -> "IntentGraph":
        """Add nodes proposed by `parent`. The caller validates the resulting graph."""
        _only(fragment, {"nodes"}, "plan")
        new = nodes_from(fragment.get("nodes"))
        local = {n.id for n in new}

        def full(name):
            return f"{parent}.{name}" if name in local else name

        added = []
        for node in new:
            if node.action not in allowed:
                raise GraphError(f"plan node {node.id}: {parent} may not add action {node.action!r}")
            args = {k: Output(full(v.node), v.field) if isinstance(v, Output) else v for k, v in node.args.items()}
            added.append(Node(full(node.id), node.action, args, tuple(full(a) for a in node.after), parent))
        return IntentGraph(self.nodes + tuple(added), self.inputs)
