"""How one device performs one action, and what it can honestly say about the result."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .device import Needs


@dataclass(frozen=True)
class Done:
    """The service answered. For an effect this is a claim, not proof."""
    output: Mapping[str, Any] = field(default_factory=dict)
    usage: Mapping[str, float] = field(default_factory=dict)  # for example {"input_tokens": 812}


@dataclass(frozen=True)
class Rejected:
    """The service definitely refused and nothing was written."""
    reason: str = "rejected"


class NotSent(Exception):
    """Raise from perform() when the request certainly never left this device."""


@dataclass(frozen=True)
class Record:
    """One effect found at the destination, translated back to the action's own arguments."""
    args: Mapping[str, Any]
    output: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Seen:
    """What a lookup found for one key.

    records  None if the answer is not authoritative: a stale cache, an error, a partial page.
             An empty tuple means the destination really holds nothing for this key now.
    settled  True only if no earlier request for this key can still take effect. "I looked and it
             is not there" does not establish this, because a request can still be on its way. It
             takes something like an expiry on the request, a cancellation or a fencing token.
    """
    records: Optional[tuple] = None
    settled: bool = False


class Adapter:
    """Subclass this once per (action, surface, version).

    idempotent  True only if the service drops repeats of the same key for as long as a repeat
                could arrive. Then sending the same key again is safe even while unsure.
    evidence    What this adapter can offer for an effect; "state" requires lookup().
    """
    action = ""
    name = ""
    version = "1"
    needs = Needs()
    evidence = "state"
    idempotent = False

    @property
    def id(self) -> str:
        return f"{self.name}@{self.version}"

    @property
    def can_lookup(self) -> bool:
        return type(self).lookup is not Adapter.lookup

    def perform(self, key: str, args: dict):
        """Do it. Return Done or Rejected. Any exception except NotSent means "outcome unknown"."""
        raise NotImplementedError

    def lookup(self, key: str, args: dict) -> Seen:
        """Report what the destination holds for `key`. Must not change anything."""
        raise NotImplementedError


def judge(seen: Seen, args: dict, idempotent: bool) -> tuple:
    """The reconciliation rule. Returns (verdict, detail).

    committed  exactly one matching effect exists and no other can appear
    failed     something wrong or repeated is there
    absent     nothing is there, and trying again is safe
    wait       cannot tell yet
    """
    if seen.records is None:
        return "wait", "the lookup was not authoritative"
    if len(seen.records) > 1:
        return "failed", f"{len(seen.records)} effects exist for one action"
    if seen.records and dict(seen.records[0].args) != args:
        return "failed", "the effect that landed does not match what was asked"
    if not (seen.settled or idempotent):
        return "wait", "an earlier request could still take effect"
    return ("committed", seen.records[0]) if seen.records else ("absent", "nothing there")
