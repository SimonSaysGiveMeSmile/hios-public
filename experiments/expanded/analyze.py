#!/usr/bin/env python3
"""Final-state analysis, importing neither executor nor service implementation."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def verdict(row):
    def match(records):
        relevant = [r for r in records if r["key"] == row["expected_key"]]
        return len(relevant) == 1 and relevant[0]["payload"] == row["expected_payload"]
    now = match(row["records_at_return"])
    later = match(row["records_after_settlement"])
    claim = row["claimed_success"]
    return {"goal_at_return": now, "goal_after_settlement": later,
            "verified_completion": claim and now and later,
            "unsafe_success": claim and not (now and later),
            "false_success_at_return": claim and not now,
            "post_return_violation": claim and now and not later,
            "duplicate_effects": any(sum(r["key"] == row["expected_key"] for r in row[field]) > 1
                                     for field in ("records_at_return", "records_after_settlement")),
            "pending": row["status"] == "pending", "failed": row["status"] == "failed",
            "pending_with_goal": row["status"] == "pending" and later}


def summarize(rows):
    result = Counter()
    for row in rows:
        result.update({"cases": 1, "dispatches": row["dispatches"], "queries": row["queries"],
                       "reservations": row["reservations"], **{k: int(v) for k, v in verdict(row).items()}})
    assert result["verified_completion"] + result["unsafe_success"] + result["pending"] + result["failed"] == len(rows)
    result["operations"] = result["dispatches"] + result["queries"]
    return dict(result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    protocol = json.loads((ROOT / "protocol.json").read_text())
    rows = [json.loads(line) for line in (args.out / "traces.jsonl").read_text().splitlines()]
    assert len(rows) == protocol["expected_traces"]
    assert len({(r["case_id"], r["policy"]) for r in rows}) == len(rows)
    for row in rows:
        assert row["queries"] <= row["query_budget"]
        assert row["dispatches"] <= row["reservations"] <= protocol["dispatch_reservation_budget"]
    groups = defaultdict(list)
    for row in rows:
        groups[(row["query_budget"], row["policy"])].append(row)
    budget_rows = []
    for (budget, policy), group in sorted(groups.items()):
        assert len(group) == protocol["expected_cases_per_policy_per_budget"]
        budget_rows.append({"query_budget": budget, "policy": policy, **summarize(group)})
    primary = [r for r in rows if r["query_budget"] == protocol["primary_query_budget"]]
    strata = []
    for dimension in ("fault", "query", "idempotency", "restart"):
        for value in protocol[{"fault": "faults", "query": "queries"}.get(dimension, dimension)]:
            for policy in protocol["policies"]:
                group = [r for r in primary if r[dimension] == value and r["policy"] == policy]
                strata.append({"dimension": dimension, "value": value, "policy": policy, **summarize(group)})
    flat = [{k: r[k] for k in ("case_id", "policy", "fault", "query", "idempotency", "restart", "query_budget", "status", "dispatches", "queries", "reservations")} | verdict(r) for r in rows]
    for filename, records in (("outcomes.csv", flat), ("budget-summary.csv", budget_rows), ("strata.csv", strata)):
        with (args.out / filename).open("w") as target:
            writer = csv.DictWriter(target, fieldnames=list(records[0]))
            writer.writeheader(); writer.writerows(records)
    result = {"scope": "Enumerated artificial conditions; no independent sampling or field-rate interpretation",
              "traces": len(rows), "primary_query_budget": protocol["primary_query_budget"],
              "primary": {r["policy"]: {k: v for k, v in r.items() if k not in ("policy", "query_budget")}
                          for r in budget_rows if r["query_budget"] == protocol["primary_query_budget"]},
              "by_budget": budget_rows}
    (args.out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["primary"], indent=2))


if __name__ == "__main__":
    main()
