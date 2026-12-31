"""Turning a request into a graph with a model of your choice, without trusting the model."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Callable, Iterable, Mapping, Optional

from .graph import Action, GraphError, IntentGraph, is_type


@dataclass(frozen=True)
class Draft:
    """A valid graph plus the inputs a model suggested. `confirm` lists the ones a person must supply."""
    graph: IntentGraph
    suggested: Mapping[str, Any]
    confirm: tuple

    def inputs(self, **confirmed: Any) -> dict:
        """Merge. A sensitive input is only ever taken from `confirmed`, never from the model."""
        missing = [name for name in self.confirm if name not in confirmed]
        if missing:
            raise GraphError("needs confirmation: " + ", ".join(missing))
        return {**self.suggested, **confirmed}


def prompt(request: str, actions: Iterable[Action], given: Mapping[str, Any]) -> str:
    listing = [{"action": a.name, "args": dict(a.inputs), "outputs": dict(a.outputs),
                "must_use_input": list(a.sensitive)} for a in actions]
    return ("Write a plan as JSON and nothing else.\n"
            'Shape: {"graph": {"inputs": {name: type}, "nodes": [{"id": str, "action": str, "args": {name: arg}, '
            '"after": [id]}]}, "inputs": {name: value}}\n'
            'Each arg is one of {"input": name}, {"output": "node.field"} or {"value": literal}.\n'
            "Arguments listed in must_use_input have to be an input. Leave an input's value out if the request does "
            "not state it. Do not guess a recipient.\n"
            f"Actions: {json.dumps(listing)}\nKnown inputs: {json.dumps(dict(given))}\nRequest: {request}")


def _json(text: str) -> dict:
    start = text.find("{")
    if start < 0:
        raise GraphError("the reply has no JSON object")
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except json.JSONDecodeError as error:
        raise GraphError(f"the reply is not valid JSON: {error}") from error


def draft(request: str, ask: Callable[[str], str], actions: Iterable[Action],
          given: Optional[Mapping[str, Any]] = None, tries: int = 3) -> Draft:
    """`ask` sends a prompt to any model and returns its text. Errors are fed back, `tries` times in all."""
    actions, given = list(actions), dict(given or {})
    by_name, base, problem = {a.name: a for a in actions}, prompt(request, actions, given), "no tries allowed"
    for attempt in range(tries):
        text = ask(base if attempt == 0 else f"{base}\nYour last reply was refused: {problem}")
        try:
            data = _json(text)
            if set(data) - {"graph", "inputs"}:
                raise GraphError("the reply has keys other than graph and inputs")
            graph = IntentGraph.from_dict(data.get("graph")).validate(by_name)
            values = data.get("inputs", {})
            if not isinstance(values, dict):
                raise GraphError("inputs must be an object")
            sensitive = graph.sensitive_inputs(by_name)
            values = {k: v for k, v in values.items() if k in graph.inputs and k not in sensitive}
            for name, value in values.items():
                if not is_type(value, graph.inputs[name]):
                    raise GraphError(f"input {name} is not of type {graph.inputs[name]}")
        except GraphError as error:
            problem = str(error)
            continue
        values.update({k: v for k, v in given.items() if k in graph.inputs})
        return Draft(graph, values, tuple(n for n in sensitive if n not in given))
    raise GraphError(f"no valid plan after {tries} tries: {problem}")
