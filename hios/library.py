"""Reusing graphs that worked. Finding one never authorizes running it: every run is checked afresh."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .graph import Action, Input, IntentGraph, Output
from .runtime import Result


class NotReusable(ValueError):
    pass


class Library:
    """Templates in one JSON file. They hold the portable graph only: no inputs, accounts or bindings."""

    def __init__(self, path, actions: Iterable[Action], quarantine_after: int = 2):
        self.path, self.actions, self.quarantine_after = Path(path), {a.name: a for a in actions}, quarantine_after
        self.items = json.loads(self.path.read_text()) if self.path.exists() else {}

    def _signature(self, graph: IntentGraph) -> list:
        return [_listed(self.actions[n].signature()) if n in self.actions else None
                for n in sorted({node.action for node in graph.nodes})]

    def add(self, name: str, graph: IntentGraph, result: Result, constants: Iterable[str] = ()) -> None:
        """Keep a graph whose run completed and whose effects were all looked up afterwards.

        A literal in an effect ("node.argument") may be a leftover from one occasion, so each one
        must be listed in `constants` or turned into an input.
        """
        if not result.complete:
            raise NotReusable(f"the run is {result.status}, not complete")
        graph.validate(self.actions)
        constants = set(constants)
        for node in graph.nodes:
            if not self.actions[node.action].effect:
                continue
            if result.evidence.get(node.id) != "state":
                raise NotReusable(f"{node.id} was never looked up, only {result.evidence.get(node.id)}")
            for arg, value in node.args.items():
                if not isinstance(value, (Input, Output)) and f"{node.id}.{arg}" not in constants:
                    raise NotReusable(f"{node.id}.{arg} is a fixed value; make it an input or list it in constants")
        self.items[name] = {"graph": graph.to_dict(), "actions": self._signature(graph), "failures": 0, "uses": 0}
        self._save()

    def get(self, name: str) -> IntentGraph:
        item = self.items[name]
        if item["failures"] >= self.quarantine_after:
            raise NotReusable(f"{name} is quarantined after {item['failures']} failures in a row")
        graph = IntentGraph.from_dict(item["graph"])
        if item["actions"] != self._signature(graph):
            raise NotReusable(f"{name} was made for different versions of its actions")
        return graph.validate(self.actions)

    def record(self, name: str, result: Result) -> None:
        """Report how a reuse went. Waiting is not a failure."""
        item = self.items[name]
        if result.status in ("complete", "failed"):
            item["uses"] += 1
            item["failures"] = 0 if result.complete else item["failures"] + 1
            self._save()

    def _save(self) -> None:
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(self.items, indent=2, sort_keys=True))
        temp.replace(self.path)


def _listed(value):
    return json.loads(json.dumps(value))
