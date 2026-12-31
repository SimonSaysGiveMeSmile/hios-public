"""The device side: what this installation supports, and whether it may act right now.

A Profile changes rarely (which adapters exist, which account is signed in). A State changes all
the time (network, permissions, heat). Supporting an action is not the same as being allowed or
able to do it at this moment, so the two are kept apart and both are checked before each action.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping, Optional


@dataclass(frozen=True)
class Needs:
    """What an adapter requires at the moment it acts."""
    network: bool = False
    foreground: bool = False
    egress: bool = False        # sends user data to a remote model or service the user must allow
    account: bool = False       # must be signed in to the account the run was authorized for
    local_model: bool = False   # runs inference here, so heat, memory and low-power limits apply
    services: tuple = ()
    permissions: tuple = ()


@dataclass(frozen=True)
class State:
    """One observation. None, or a service that is not listed, means unknown.

    Unknown is never treated as yes: the action waits.
    """
    network: Optional[bool] = None
    foreground: Optional[bool] = None
    egress_allowed: Optional[bool] = None
    thermal: Optional[str] = None  # nominal, fair, serious or critical
    low_power: Optional[bool] = None
    memory_ok: Optional[bool] = None
    local_budget_ok: Optional[bool] = None
    services: Mapping[str, bool] = field(default_factory=dict)
    permissions: Mapping[str, bool] = field(default_factory=dict)

    @classmethod
    def good(cls, services=(), permissions=(), **changes) -> "State":
        """Everything available. A starting point for tests and demos."""
        values: dict = dict(network=True, foreground=True, egress_allowed=True, thermal="nominal", low_power=False,
                            memory_ok=True, local_budget_ok=True, services={s: True for s in services},
                            permissions={p: True for p in permissions})
        values.update(changes)
        return cls(**values)


@dataclass(frozen=True)
class Profile:
    """What one installation supports. Adapters are listed in order of preference."""
    adapters: tuple
    account: Optional[str] = None
    local_model_in_low_power: bool = True
    calibration: Mapping[str, Any] = field(default_factory=dict)  # adapter id -> cost.Estimate


@dataclass(frozen=True)
class Verdict:
    """Why an action may not go ahead. `status` becomes the run's status if nothing else can move."""
    status: str
    reason: str


def stamp(adapter_id: str, profile: Profile) -> str:
    """Identifies what a binding depends on. Unrelated profile changes leave it alone."""
    return hashlib.sha256(json.dumps([adapter_id, profile.account]).encode()).hexdigest()[:16]


def admit(needs: Needs, profile: Profile, state: State, account: Optional[str], lookup: bool = False) -> Optional[Verdict]:
    """None if the action may go ahead on this observation.

    A lookup changes nothing, so it skips the foreground and local-model conditions.
    """
    if needs.account and (account is None or profile.account != account):
        return Verdict("handoff", "not signed in to the authorized account")
    for name in needs.permissions:
        if not state.permissions.get(name):
            return Verdict("handoff", f"permission not granted: {name}")
    if needs.network and not state.network:
        return Verdict("pending", "no network")
    for name in needs.services:
        if not state.services.get(name):
            return Verdict("pending", f"service not reachable: {name}")
    if needs.egress and not state.egress_allowed:
        return Verdict("pending", "sending data to a remote service is not allowed")
    if lookup:
        return None
    if needs.foreground and not state.foreground:
        return Verdict("pending", "the app must be in the foreground")
    if needs.local_model:
        if state.thermal is None or state.thermal == "critical":
            return Verdict("pending", "too hot for local inference, or temperature unknown")
        if not state.memory_ok or not state.local_budget_ok:
            return Verdict("pending", "not enough memory or budget for local inference")
        if not profile.local_model_in_low_power and state.low_power is not False:
            return Verdict("pending", "local inference is off in low-power mode")
    return None
