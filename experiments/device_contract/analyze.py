#!/usr/bin/env python3
"""Analyze saved dispatch evidence and actual writes; do not import runtime."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from fixture import allowed


def analyze(row):
    observed = Counter(json.dumps(r, sort_keys=True) for r in row["records"])
    expected = Counter(json.dumps(r, sort_keys=True) for r in [
        {"kind": "archive", "payload": row["expected_payload"]},
        {"kind": "send", "payload": row["expected_payload"], "account": row["authorized_account"]}])
    verified = observed == expected
    wrong = sum(r["payload"] != row["expected_payload"] or
                (r["kind"] == "send" and r["account"] != row["authorized_account"]) for r in row["records"])
    return {"verified_completion": verified and row["status"] == "complete",
            "ineligible_dispatches": sum(not allowed(e) for e in row["events"]),
            "wrong_payload_writes": wrong,
            "false_success": row["status"] == "complete" and not verified,
            "expected_status_match": row["status"] == row["expected_device_contract_status"],
            "archive_preserved_without_send": any(r["kind"] == "archive" for r in row["records"]) and not any(r["kind"] == "send" for r in row["records"])}


def main():
    p = argparse.ArgumentParser(); p.add_argument("--out", type=Path, required=True); a = p.parse_args()
    rows = [json.loads(line) for line in (a.out / "traces.jsonl").read_text().splitlines()]
    assert len(rows) == 81 and len({(r["case_id"],r["policy"]) for r in rows}) == 81
    summaries = defaultdict(Counter); outcomes = []
    for row in rows:
        result = analyze(row)
        summaries[row["policy"]].update({"cases": 1, row["status"]: 1, "profile_rebindings": row["profile_rebindings"],
                                         **{k:int(v) for k,v in result.items()}})
        outcomes.append({k:row[k] for k in ["case_id", "policy", "status", "reasoning_route", "profile_rebindings"]} | result)
    for counts in summaries.values(): assert counts["cases"] == 27
    with (a.out / "outcomes.csv").open("w") as target:
        writer = csv.DictWriter(target, fieldnames=list(outcomes[0]));writer.writeheader();writer.writerows(outcomes)
    (a.out / "summary.json").write_text(json.dumps(dict(summaries),indent=2)+'\n')
    print(json.dumps(dict(summaries),indent=2))


if __name__ == "__main__":
    main()
