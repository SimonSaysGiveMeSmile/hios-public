"""Choosing between options that are all allowed. Feasibility is decided first, elsewhere."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

UNITS = ("energy", "latency", "tokens", "dollars")


@dataclass(frozen=True)
class Estimate:
    """Measured cost of one adapter on one device, including its checking and likely repair."""
    energy: float = 0.0
    latency: float = 0.0
    tokens: float = 0.0
    dollars: float = 0.0
    success: float = 0.0  # lower confidence bound on completion, from calibration data


@dataclass(frozen=True)
class CostPolicy:
    """Lowest weighted cost among options that meet a success floor.

    `reference` makes the units comparable. If any option has no calibration, the profile's own
    order is used and the choice is recorded as uncalibrated. No number is invented.
    """
    weights: Mapping[str, float]
    reference: Mapping[str, float] = field(default_factory=dict)
    min_success: float = 0.0

    def __post_init__(self):
        for name in (*self.weights, *self.reference):
            if name not in UNITS:
                raise ValueError(f"unknown cost {name!r}")
        if any(w < 0 for w in self.weights.values()) or any(r <= 0 for r in self.reference.values()):
            raise ValueError("weights must be at least 0 and references above 0")

    def cost(self, estimate: Estimate) -> float:
        return sum(w * getattr(estimate, name) / self.reference.get(name, 1.0) for name, w in self.weights.items())

    def rank(self, ids: list, calibration: Mapping[str, Estimate]) -> tuple:
        if any(i not in calibration for i in ids):
            return list(ids), "uncalibrated"
        able = [i for i in ids if calibration[i].success >= self.min_success]
        return sorted(able, key=lambda i: self.cost(calibration[i])), "calibrated"


def break_even(build: float, fresh: float, reuse: float) -> float:
    """Runs after which building a reusable template pays off: build / (fresh - reuse)."""
    return build / (fresh - reuse) if fresh > reuse else float("inf")
