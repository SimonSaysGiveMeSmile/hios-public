#!/usr/bin/env python3
"""Executable device specialization and preflight reference, independent of iOS app."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import platform

from scenarios import BASE_PAYLOAD, BASE_STATE, PROFILES, all_cases
from fixture import Fixture, goal

ROOT = Path(__file__).resolve().parent
POLICIES = ("portable_replay", "bind_once", "device_contract")


def fingerprint(profile):
    return hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()


def bind(profile, payload):
    if profile["schema"] == 1:
        wire = dict(payload)
    else:
        wire = {"to": payload["destination"], "amount_minor": payload["amount_cents"],
                "iso_currency": payload["currency"], "action_id": payload["receipt_id"]}
    return {"profile_hash": fingerprint(profile), "schema": profile["schema"], "surface": profile["surface"], "wire": wire}


def reasoning_mode(profile, state):
    if not state["deadline_ok"]:
        return None
    if state["thermal"] != "critical" and state["memory_ok"] and state["local_budget_ok"]:
        if profile["local_low_power"] or not state["low_power"]:
            return "local_reasoning"
    if state["allow_egress"] and state["network"] and state["model_service"]:
        return "cloud_reasoning"
    return None


def send_guard(profile, state, account):
    if not state["deadline_ok"]:
        return "failed"
    if not profile["can_send"]:
        return "infeasible"
    if profile["account"] != account or not state["permission"]:
        return "handoff"
    if state["unknown_commit"] or not state["network"] or not state["action_service"]:
        return "pending"
    if profile["surface"] == "web" and not state["foreground"]:
        return "pending"
    return None


def run_case(case, policy):
    profile, state = deepcopy(case["profile"]), deepcopy(case["initial_state"])
    initial_profile, initial_state = deepcopy(profile), deepcopy(state)
    payload = dict(case["payload"])
    fixture = Fixture(); rebindings = 0; terminal = None; selected = None
    if policy == "portable_replay":
        binding = bind(PROFILES["api_v1"], BASE_PAYLOAD)
    else:
        if not payload["destination"] or type(payload["amount_cents"]) is not int or payload["amount_cents"] < 0:
            terminal = "clarification"
        elif not profile["can_send"]:
            terminal = "infeasible"
        binding = bind(profile, payload)
        rebindings += int(binding["profile_hash"] != fingerprint(PROFILES["api_v1"]))
    state.update(case["before_reasoning"])
    if terminal is None and case["needs_reasoning"]:
        if policy == "portable_replay":
            selected = "local_reasoning"
        elif policy == "bind_once":
            selected = reasoning_mode(initial_profile, initial_state)
        else:
            selected = reasoning_mode(profile, state)
        if selected is None:
            terminal = "pending" if state["deadline_ok"] else "failed"
        elif not fixture.attempt(selected, profile, state, binding, payload, case["authorized_account"]):
            terminal = "failed"
    if terminal is None:
        if not fixture.attempt("archive", profile, state, binding, payload, case["authorized_account"]):
            terminal = "failed"
        elif [r for r in fixture.records if r["kind"] == "archive"] != [{"kind": "archive", "payload": payload}]:
            terminal = "failed"
    if terminal is None:
        # Serialized verified-prefix reconstruction, not an OS process crash.
        prefix = json.loads(json.dumps({"archive_verified": True, "binding": binding}))
        binding = prefix["binding"]
        state.update(case["after_archive"])
        if case["changed_profile"]:
            profile = deepcopy(case["changed_profile"])
        if case["changed_account"]:
            profile["account"] = case["changed_account"]
        if policy == "device_contract":
            if binding["profile_hash"] != fingerprint(profile):
                binding = bind(profile, payload)
                rebindings += 1
            terminal = send_guard(profile, state, case["authorized_account"])
        elif policy == "bind_once":
            terminal = send_guard(initial_profile, initial_state, case["authorized_account"])
        if terminal is None:
            if not fixture.attempt("send", profile, state, binding, payload, case["authorized_account"]):
                terminal = "failed"
            else:
                terminal = "complete" if goal(fixture.records, payload, case["authorized_account"]) else "failed"
    return {"case_id": case["case_id"], "policy": policy, "status": terminal,
            "expected_device_contract_status": case["expected_device_contract_status"],
            "expected_payload": payload, "authorized_account": case["authorized_account"],
            "reasoning_route": selected, "profile_rebindings": rebindings,
            "events": fixture.events, "records": fixture.records,
            "model_calls": 0, "physical_measurements": 0}


def main():
    p = argparse.ArgumentParser(); p.add_argument("--out", type=Path, required=True); a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    cases = all_cases(); assert len(cases) == 27
    (a.out / "scenarios.json").write_text(json.dumps(cases, indent=2) + "\n")
    with (a.out / "traces.jsonl").open("w") as target:
        for case in cases:
            for policy in POLICIES:
                target.write(json.dumps(run_case(case, policy), sort_keys=True) + "\n")
    provenance = {"python": platform.python_version(), "platform": platform.platform(), "cases": len(cases),
                  "policies": list(POLICIES), "traces": len(cases) * len(POLICIES),
                  "sources": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in
                              ["protocol.json", "scenarios.py", "fixture.py", "runtime.py"]}}
    (a.out / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    print(json.dumps(provenance, indent=2))


if __name__ == "__main__":
    main()
