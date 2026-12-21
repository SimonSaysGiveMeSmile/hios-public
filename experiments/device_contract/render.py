#!/usr/bin/env python3
"""Render the manuscript conformance table from saved analysis counts."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--table", type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads((args.results / "summary.json").read_text())
    lines = [
        "% Generated from device_contract/results/summary.json.",
        r"\begin{tabularx}{\textwidth}{@{}Yrrrrr@{}}",
        r"\toprule",
        r"Policy & Verified & Ineligible & Wrong & Pending & Other \\",
        r" & complete & attempts & writes & & \\",
        r"\midrule",
    ]
    for key, label in [("portable_replay", "Portable replay"),
                       ("bind_once", "Bind once"),
                       ("device_contract", "Device contract")]:
        counts = summary[key]
        complete = counts.get("verified_completion", 0)
        pending = counts.get("pending", 0)
        other = counts["cases"] - complete - pending
        values = [complete, counts["ineligible_dispatches"],
                  counts["wrong_payload_writes"], pending, other]
        lines.append(label + " & " + " & ".join(map(str, values)) + r" \\")
    lines.extend([r"\bottomrule", r"\end{tabularx}"])
    args.table.parent.mkdir(parents=True, exist_ok=True)
    args.table.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
