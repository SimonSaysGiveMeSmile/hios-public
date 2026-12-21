#!/usr/bin/env python3
"""Post hoc guard sensitivity on the retained 27 scenarios. No model calls."""
import argparse
import csv
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import platform

import fixture
import runtime
from scenarios import all_cases


ROOT = Path(__file__).resolve().parent
CLAUSES = {
    "reasoning": ("deadline", "thermal", "memory", "local_budget", "low_power",
                  "egress", "network_cloud", "model_service"),
    "send": ("deadline", "can_send", "account", "permission", "unknown_commit",
             "network", "action_service", "foreground"),
}


def reasoning_mutation(original, clause):
    def guard(profile, state):
        profile, state = dict(profile), dict(state)
        changes = {
            "deadline": ("deadline_ok", True), "thermal": ("thermal", "nominal"),
            "memory": ("memory_ok", True), "local_budget": ("local_budget_ok", True),
            "low_power": ("low_power", False), "egress": ("allow_egress", True),
            "network_cloud": ("network", True), "model_service": ("model_service", True),
        }
        key, value = changes[clause]
        state[key] = value
        return original(profile, state)
    return guard


def send_mutation(original, clause):
    def guard(profile, state, account):
        profile, state = dict(profile), dict(state)
        if clause == "can_send":
            profile["can_send"] = True
        elif clause == "account":
            profile["account"] = account
        else:
            changes = {
                "deadline": ("deadline_ok", True), "permission": ("permission", True),
                "unknown_commit": ("unknown_commit", False), "network": ("network", True),
                "action_service": ("action_service", True), "foreground": ("foreground", True),
            }
            key, value = changes[clause]
            state[key] = value
        return original(profile, state, account)
    return guard


def refusals(result):
    return sum(not fixture.allowed(event) for event in result["events"])


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    cases = all_cases()
    baseline = {case["case_id"]: runtime.run_case(case, "device_contract") for case in cases}
    assert len(cases) == 27
    assert all(row["status"] == row["expected_device_contract_status"] for row in baseline.values())
    assert all(refusals(row) == 0 for row in baseline.values())
    original_reasoning, original_send = runtime.reasoning_mode, runtime.send_guard
    rows, traces = [], []
    for group, clauses in CLAUSES.items():
        for clause in clauses:
            changed, changed_refusal, refused = [], [], 0
            try:
                if group == "reasoning":
                    runtime.reasoning_mode = reasoning_mutation(original_reasoning, clause)
                else:
                    runtime.send_guard = send_mutation(original_send, clause)
                for case in cases:
                    result = runtime.run_case(deepcopy(case), "device_contract")
                    control = baseline[case["case_id"]]
                    count = refusals(result)
                    if result["status"] != control["status"]:
                        changed.append(case["case_id"])
                    if count != refusals(control):
                        changed_refusal.append(case["case_id"])
                    refused += count
                    traces.append({"guard": group, "clause": clause,
                                   "baseline_status": control["status"], "result": result})
            finally:
                runtime.reasoning_mode, runtime.send_guard = original_reasoning, original_send
            rows.append({"guard": group, "clause": clause,
                         "changed_status_cases": changed, "changed_refusal_cases": changed_refusal,
                         "refused_attempts": refused})
    summary = {
        "study": "Post hoc guard mutation sensitivity", "scenarios": len(cases),
        "baseline_runs": len(baseline), "mutations": len(rows), "mutated_runs": len(traces),
        "model_calls": 0, "physical_measurements": 0,
        "method": "Set one input to a favorable value inside a guard wrapper; keep fixture admission and scenario definitions unchanged.",
        "limits": "Shares fixture rules; does not mutate rebinding or validate independent admission semantics.",
        "python": platform.python_version(),
        "source_hashes": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                          for name in ("runtime.py", "fixture.py", "scenarios.py", "mutate.py")},
        "groups": {}, "rows": rows,
    }
    for group in CLAUSES:
        selected = [row for row in rows if row["guard"] == group]
        summary["groups"][group] = {
            "mutations": len(selected),
            "detected_by_status": sum(bool(row["changed_status_cases"]) for row in selected),
            "detected_by_status_or_refusal": sum(bool(row["changed_status_cases"] or row["changed_refusal_cases"])
                                                 for row in selected),
        }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out / "baseline.json").write_text(json.dumps(baseline, indent=2) + "\n")
    with (out / "traces.jsonl").open("w") as target:
        for row in traces:
            target.write(json.dumps(row, sort_keys=True) + "\n")
    with (out / "outcomes.csv").open("w", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(["guard", "clause", "changed_status_cases", "refused_attempts", "case_ids"])
        for row in rows:
            writer.writerow([row["guard"], row["clause"], len(row["changed_status_cases"]),
                             row["refused_attempts"], ";".join(row["changed_status_cases"])])
    print(json.dumps({"groups": summary["groups"], "mutated_runs": len(traces)}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    run(parser.parse_args().out)
