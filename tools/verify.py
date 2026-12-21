#!/usr/bin/env python3
"""Compare regenerated outputs in out/ with the committed results. Never overwrites anything.

- Pilot, expanded study and device-contract outputs must be byte-identical to the
  committed files. The only exception is provenance.json, whose "python" and
  "platform" fields record the machine that ran it; those two fields are reported
  but not required to match.
- The post hoc mutation check has no committed result files (it is not part of the
  v0.7 paper), so its counts are checked against the values stated in
  experiments/device_contract/README.md.
- The headline numbers quoted in README.md are checked against the committed CSV/JSON.

Exit status 0 means everything matched.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"  # replaced by --out
MACHINE_FIELDS = {"python", "platform"}
PAIRS = [
    ("pilot", "experiments/results",
     ["recovery-outcomes.csv", "recovery-summary.json", "recovery-traces.jsonl"]),
    ("expanded", "experiments/expanded/results",
     ["budget-summary.csv", "outcomes.csv", "provenance.json", "strata.csv", "summary.json", "traces.jsonl"]),
    ("device_contract", "experiments/device_contract/results",
     ["outcomes.csv", "provenance.json", "scenarios.json", "summary.json", "traces.jsonl"]),
]
MUTATION_EXPECTED = {
    "mutated_runs": 432,
    "groups": {"reasoning": {"mutations": 8, "detected_by_status": 6, "detected_by_status_or_refusal": 6},
               "send": {"mutations": 8, "detected_by_status": 6, "detected_by_status_or_refusal": 7}},
    "unexercised": {("reasoning", "deadline"), ("reasoning", "model_service"), ("send", "can_send")},
}

failures, notes = [], []


def compare_files():
    for name, committed_dir, files in PAIRS:
        for filename in files:
            new, old = OUT / name / filename, ROOT / committed_dir / filename
            label = f"{committed_dir}/{filename}"
            if not new.exists():
                failures.append(f"missing regenerated file out/{name}/{filename} (run `make reproduce`)")
                continue
            if new.read_bytes() == old.read_bytes():
                print(f"  identical  {label}")
                continue
            if filename == "provenance.json":
                a, b = json.loads(new.read_text()), json.loads(old.read_text())
                differing = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
                if set(differing) <= MACHINE_FIELDS:
                    print(f"  equal      {label} (machine fields differ: "
                          + ", ".join(f"{k}={a.get(k)!r} vs committed {b.get(k)!r}" for k in differing) + ")")
                    notes.append(f"{label}: only {', '.join(differing)} differ")
                    continue
                failures.append(f"{label}: fields differ: {', '.join(differing)}")
                continue
            failures.append(f"{label}: regenerated output differs from committed result")


def check_mutation():
    path = OUT / "mutation" / "summary.json"
    if not path.exists():
        failures.append("missing out/mutation/summary.json (run `make reproduce`)")
        return
    summary = json.loads(path.read_text())
    if summary["mutated_runs"] != MUTATION_EXPECTED["mutated_runs"]:
        failures.append(f"mutation: mutated_runs {summary['mutated_runs']} != 432")
    if summary["groups"] != MUTATION_EXPECTED["groups"]:
        failures.append(f"mutation: group counts {summary['groups']} != {MUTATION_EXPECTED['groups']}")
    unexercised = {(r["guard"], r["clause"]) for r in summary["rows"]
                   if not r["changed_status_cases"] and not r["changed_refusal_cases"]}
    if unexercised != MUTATION_EXPECTED["unexercised"]:
        failures.append(f"mutation: unexercised clauses {sorted(unexercised)} differ from README")
    else:
        print("  matches    mutation counts (432 runs; reasoning 6/8; send 6/8, 7/8 with refusals)")


def check_headlines():
    with (ROOT / "experiments/expanded/results/budget-summary.csv").open(newline="") as handle:
        rows = {(r["query_budget"], r["policy"]): r for r in csv.DictReader(handle)}
    expected = {  # (budget, policy): verified, unsafe, duplicates, pending, failed, operations
        ("1", "reconcile"): (18, 0, 0, 699, 39, 1317),
        ("3", "reconcile"): (174, 0, 0, 474, 108, 2853),
        ("6", "reconcile"): (348, 0, 0, 240, 168, 4002),
        ("1", "snapshot_retry"): (18, 0, 4, 699, 39, 1329),
        ("3", "snapshot_retry"): (166, 0, 18, 468, 122, 2895),
        ("6", "snapshot_retry"): (338, 0, 22, 228, 190, 4038),
        ("1", "ack_retry"): (234, 360, 120, 126, 36, 1332),
        ("3", "ack_retry"): (234, 360, 120, 126, 36, 1332),
        ("6", "ack_retry"): (234, 360, 120, 126, 36, 1332),
    }
    fields = ("verified_completion", "unsafe_success", "duplicate_effects", "pending", "failed", "operations")
    for key, values in expected.items():
        actual = tuple(int(rows[key][f]) for f in fields)
        if actual != values:
            failures.append(f"README headline mismatch for budget {key[0]} {key[1]}: {actual} != {values}")
    if sum(int(r["cases"]) for r in rows.values()) != 6804:
        failures.append("expanded study does not total 6,804 traces")
    device = json.loads((ROOT / "experiments/device_contract/results/summary.json").read_text())
    refused = tuple(device[p]["ineligible_dispatches"] for p in ("device_contract", "bind_once", "portable_replay"))
    if refused != (0, 16, 23) or {device[p]["cases"] for p in device} != {27}:
        failures.append(f"device-contract headline mismatch: {refused}")
    for name in ("graph-after-host", "graph-after-simulator"):
        graph = json.loads((ROOT / f"experiments/results/{name}/graph-summary.json").read_text())
        if graph["graphs"] != 65536 or graph["invalid_orders"] or graph["cycle_classification_mismatches"]:
            failures.append(f"{name}: graph summary does not match README")
    print("  matches    README headline numbers (recovery table, 0/16/23, 65,536 graphs)")


def main():
    global OUT
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "out")
    OUT = parser.parse_args().out.resolve()
    print("Comparing regenerated outputs in out/ with committed results:")
    compare_files()
    check_mutation()
    check_headlines()
    if failures:
        print("\nVERIFY FAILED (committed results were not modified):")
        for failure in failures:
            print("  - " + failure)
        sys.exit(1)
    print("\nVERIFY OK" + (f" ({len(notes)} provenance file(s) differ only in machine fields)" if notes else ""))


if __name__ == "__main__":
    main()
