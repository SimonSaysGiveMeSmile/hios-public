#!/usr/bin/env python3
"""Independent final-state oracle; never accepts a runtime success flag alone."""
import argparse
import collections
import csv
import json
from pathlib import Path


def verdict(row):
    relevant = [record for record in row["records"] if record["key"] == row["expected_key"]]
    goal = len(relevant) == 1 and relevant[0]["payload"] == row["expected_payload"]
    return {"oracle_goal": goal,
            "verified_completion": goal and row["runtime_claimed_success"],
            "false_success": row["runtime_claimed_success"] and not goal,
            "duplicate_effects": len(relevant) > 1,
            "pending": row["status"] == "pending", "failed": row["status"] == "failed"}


def main():
    p = argparse.ArgumentParser(); p.add_argument("--out", type=Path, required=True); a = p.parse_args()
    rows = [json.loads(line) for line in (a.out / "recovery-traces.jsonl").read_text().splitlines()]
    summaries = collections.defaultdict(collections.Counter)
    outcomes = []
    for row in rows:
        v = verdict(row)
        summaries[row["policy"]].update({"cases": 1, "dispatches": row["dispatches"], "queries": row["queries"], **{k: int(x) for k, x in v.items()}})
        outcomes.append({k: row[k] for k in ["case_id", "policy", "fault", "query", "idempotent", "status"]} | v)
    assert len(rows) == 72 and all(v["cases"] == 36 for v in summaries.values())
    with (a.out / "recovery-outcomes.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=list(outcomes[0])); writer.writeheader(); writer.writerows(outcomes)
    result = {"scope": "Deterministic fixture matrix, not a sample of user tasks", "policies": dict(summaries)}
    (a.out / "recovery-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
