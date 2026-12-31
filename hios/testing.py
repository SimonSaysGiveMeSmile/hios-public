"""Break an adapter on purpose, to find out whether what it promises is true."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Callable

from .adapter import Adapter
from .device import Profile, State
from .graph import Action, Input, IntentGraph, Node
from .journal import Journal
from .runtime import Limits, Runtime

FAULTS = ("none", "lost_before", "lost_after", "false_ack", "crash_before", "crash_after", "late_write")


class Crash(BaseException):
    """Stands in for the process dying. Not an Exception, so nothing in the runtime can catch it."""


class Faulty(Adapter):
    """Wraps an adapter and spoils its first perform()."""

    def __init__(self, inner: Adapter, fault: str):
        self.inner, self.fault, self.calls, self.held = inner, fault, 0, []
        self.action, self.name, self.version = inner.action, inner.name, inner.version
        self.needs, self.evidence, self.idempotent = inner.needs, inner.evidence, inner.idempotent

    @property
    def can_lookup(self):
        return self.inner.can_lookup

    def lookup(self, key, args):
        return self.inner.lookup(key, args)

    def perform(self, key, args):
        self.calls += 1
        if self.calls > 1 or self.fault == "none":
            return self.inner.perform(key, args)
        if self.fault == "crash_before":
            raise Crash
        if self.fault == "lost_before":
            raise TimeoutError("request lost")
        if self.fault == "late_write":
            self.held.append((key, args))
            raise TimeoutError("request still on its way")
        if self.fault == "false_ack":
            from .adapter import Done
            return Done()
        self.inner.perform(key, args)
        if self.fault == "crash_after":
            raise Crash
        raise TimeoutError("answer lost")

    def deliver(self) -> None:
        """Let requests that were still on their way arrive."""
        held, self.held = self.held, []
        for key, args in held:
            try:
                self.inner.perform(key, args)
            except Exception:
                pass  # the service turned the late request away, which is what a fence is for


@dataclass(frozen=True)
class Case:
    fault: str
    status: str
    effects: int
    problem: str = ""


@dataclass(frozen=True)
class Report:
    cases: tuple

    @property
    def ok(self) -> bool:
        return not any(c.problem for c in self.cases)

    def __str__(self) -> str:
        return "\n".join(f"{'BAD ' if c.problem else 'ok  '} {c.fault:13} {c.status:10} effects={c.effects}"
                         + (f"  {c.problem}" if c.problem else "") for c in self.cases)


def check_adapter(build: Callable[[], tuple], args: dict, limits: Limits = Limits()) -> Report:
    """Run one effect through every fault.

    `build()` returns (action, adapter, audit) on a fresh sandbox. `audit()` returns the args of
    every effect that exists, read by some route other than the adapter's own lookup.

    Three things count as problems: more than one effect; a run reported complete without exactly
    the right effect, also after late requests arrive; and a run that fails with no fault at all.
    Ending as pending or handoff is not a problem. It is the honest answer when nobody can know.
    """
    cases = []
    for fault in FAULTS:
        action, inner, audit = build()
        adapter = Faulty(inner, fault)
        cases.append(_case(fault, action, adapter, audit, args, limits))
    return Report(tuple(cases))


def _case(fault: str, action: Action, adapter: Faulty, audit: Callable, args: dict, limits: Limits) -> Case:
    graph = IntentGraph((Node("it", action.name, {k: Input(k) for k in action.inputs}),), dict(action.inputs))
    profile = Profile((adapter.id,), account="sandbox")
    state = State.good(adapter.needs.services, adapter.needs.permissions)
    with tempfile.TemporaryDirectory(prefix="hios-check-") as folder:
        def runtime(journal):
            return Runtime(journal, [action], [adapter], lambda: (profile, state), limits=limits, pause=lambda _: None)
        path = Path(folder) / "journal.sqlite"
        try:
            with Journal(path, durable=False) as journal:
                result = runtime(journal).start(graph, args, account="sandbox", run_id="check")
        except Crash:
            with Journal(path, durable=False) as journal:  # a new process would do exactly this
                result = runtime(journal).resume("check")
    adapter.deliver()
    effects = [dict(e) for e in audit()]
    problem = ""
    if len(effects) > 1:
        problem = "the effect happened more than once"
    elif result.complete and effects != [dict(args)]:
        problem = "reported complete, but the right effect is not there"
    elif fault == "none" and not result.complete:
        problem = f"did not complete with nothing wrong: {result.reason}"
    return Case(fault, result.status, len(effects), problem)
