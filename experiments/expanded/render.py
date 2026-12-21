#!/usr/bin/env python3
"""Generate manuscript vector plots and tables directly from analyzed counts."""
import argparse
import csv
import json
from pathlib import Path

NAMES = {"ack_retry": "Ack. retry", "snapshot_retry": "Snapshot retry", "reconcile": "Reconciliation"}
ORDER = list(NAMES)
COLORS = {"ack_retry": "ink", "snapshot_retry": "orange!80!black", "reconcile": "teal"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--results", required=True, type=Path)
    p.add_argument("--paper", required=True, type=Path)
    a = p.parse_args()
    summary = json.loads((a.results / "summary.json").read_text())
    primary = summary["primary"]
    figs, tables = a.paper / "figures", a.paper / "tables"
    figs.mkdir(parents=True, exist_ok=True); tables.mkdir(parents=True, exist_ok=True)

    lines = [r"% Generated from expanded/results/summary.json; do not hand-edit.",
             r"\begin{tabularx}{\textwidth}{@{}Yrrrrr@{}}", r"\toprule",
             r"Policy & Verified & Unsafe & Duplicate & Pending & Failed \\",
             r" & completion & success & effects & & \\", r"\midrule"]
    for policy in ORDER:
        r = primary[policy]
        vals = [f"{r[k]} ({100*r[k]/r['cases']:.1f}\\%)" for k in ("verified_completion", "unsafe_success", "duplicate_effects")]
        lines.append(NAMES[policy] + " & " + " & ".join(vals + [str(r["pending"]), str(r["failed"])]) + r" \\")
    lines += [r"\bottomrule", r"\end{tabularx}"]
    (tables / "expanded-outcomes.tex").write_text("\n".join(lines) + "\n")

    lines = [r"% Generated from expanded/results/summary.json.",
             r"\begin{tabularx}{\textwidth}{@{}Yrrrrr@{}}", r"\toprule",
             r"Policy & Dispatches & Queries & Total & Per case & Per verified \\",
             r" & & & operations & & completion \\", r"\midrule"]
    for policy in ORDER:
        r = primary[policy]
        lines.append(f"{NAMES[policy]} & {r['dispatches']:,} & {r['queries']:,} & {r['operations']:,} & {r['operations']/r['cases']:.2f} & {r['operations']/r['verified_completion']:.2f}" + r" \\")
    lines += [r"\bottomrule", r"\end{tabularx}"]
    (tables / "expanded-costs.tex").write_text("\n".join(lines) + "\n")

    strata = list(csv.DictReader((a.results / "strata.csv").open()))
    faults = list(dict.fromkeys(r["value"] for r in strata if r["dimension"] == "fault"))
    labels = ["Normal", "Drop before, once", "Drop before, twice", "Drop before, persistent",
              "Drop after, once", "Drop after, persistent", "Ack. without write, once", "Ack. without write, persistent",
              "Wrong amount", "Wrong destination", "Wrong currency", "Explicit rejection", "Delayed commit", "Ack. before commit"]
    lines = [r"% Generated from expanded/results/strata.csv.", r"\begin{tabularx}{\textwidth}{@{}Yrrrrr@{}}", r"\toprule",
             r"Write condition & \multicolumn{3}{c}{Reconciliation} & Snapshot & Ack. retry \\",
             r" & Verified & Pending & Failed & duplicates & unsafe \\", r"\midrule"]
    for fault, label in zip(faults, labels):
        group = {r["policy"]: r for r in strata if r["dimension"] == "fault" and r["value"] == fault}
        r = group["reconcile"]
        lines.append(label + " & " + " & ".join([r["verified_completion"], r["pending"], r["failed"],
                     group["snapshot_retry"]["duplicate_effects"], group["ack_retry"]["unsafe_success"]]) + r" \\")
    lines += [r"\bottomrule", r"\end{tabularx}"]
    (tables / "expanded-faults.tex").write_text("\n".join(lines) + "\n")

    lines = [r"% Generated from executed counts; axis encodes percent of 756 cases.",
             r"\begin{tikzpicture}[x=0.095cm,y=0.76cm,font=\small]",
             r"\definecolor{resultred}{HTML}{A54844}", r"\definecolor{resultamber}{HTML}{C7932D}"]
    categories = [("verified_completion", "teal", "Verified"), ("unsafe_success", "resultred", "Unsafe success"),
                  ("pending", "resultamber!65", "Pending"), ("failed", "black!24", "Failed")]
    for y, policy in zip([3, 2, 1], ORDER):
        r = primary[policy]; start = 0
        lines.append(f"\\node[anchor=east] at (-2,{y}) {{{NAMES[policy]}}};")
        for key, color, _ in categories:
            percent = 100 * r[key] / r["cases"]
            if percent:
                lines.append(f"\\fill[{color}] ({start:.5f},{y-.29}) rectangle ({start+percent:.5f},{y+.29});")
                if percent >= 8:
                    textcolor = "white" if key in ("verified_completion", "unsafe_success") else "black"
                    lines.append(f"\\node[text={textcolor},font=\\footnotesize] at ({start+percent/2:.5f},{y}) {{{percent:.1f}\\%}};")
            start += percent
    lines.append(r"\draw[black!50] (0,0.45) -- (100,0.45);")
    for tick in range(0, 101, 25):
        lines.append(f"\\draw[black!50] ({tick},0.45)--({tick},0.35) node[below,font=\\footnotesize]{{{tick}\\%}};")
    for x, (_, color, label) in zip([-17, 14, 53, 80], categories):
        lines += [f"\\fill[{color}] ({x},-0.65) rectangle ({x+2.5},-0.42);",
                  f"\\node[anchor=west,font=\\footnotesize] at ({x+3},-0.54) {{{label}}};"]
    lines.append(r"\end{tikzpicture}")
    (figs / "recovery-outcomes.tex").write_text("\n".join(lines) + "\n")

    lines = [r"% Generated from nested budget runs; lines connect descriptive matrix rates.",
             r"\begin{tikzpicture}[x=1cm,y=1cm,font=\small]"]
    for offset, metric, title, maximum in [(0, "completion", "Verified completion (\\%)", 60),
                                          (7, "operations", "Operations per assigned case", 6)]:
        lines += [f"\\begin{{scope}}[xshift={offset}cm]", f"\\node[anchor=west,font=\\small\\bfseries] at (0,4.15) {{{title}}};",
                  r"\draw[->] (0,0)--(5.7,0);", r"\draw[->] (0,0)--(0,3.8);"]
        for value in [0, maximum/3, maximum*2/3, maximum]:
            y = value / maximum * 3.5
            lines.append(f"\\draw[black!12] (0,{y:.4f}) -- (5.4,{y:.4f});")
            lines.append(f"\\node[anchor=east,font=\\footnotesize] at (-.08,{y:.4f}) {{{value:g}}};")
        for budget in (1, 3, 6):
            x = budget * .85
            lines.append(f"\\draw ({x},0)--({x},-.08) node[below,font=\\footnotesize]{{{budget}}};")
        lines.append(r"\node at (2.7,-.65) {Query budget};")
        for policy in ORDER:
            records = sorted([r for r in summary["by_budget"] if r["policy"] == policy], key=lambda r:r["query_budget"])
            pts = []
            for r in records:
                value = 100*r["verified_completion"]/r["cases"] if metric == "completion" else r["operations"]/r["cases"]
                pts.append((r["query_budget"]*.85, value/maximum*3.5))
            style = {"ack_retry": "dashed", "snapshot_retry": "dotted", "reconcile": "solid"}[policy]
            lines.append(f"\\draw[{COLORS[policy]},thick,{style}] " + " -- ".join(f"({x:.5f},{y:.5f})" for x,y in pts) + ";")
            for x, y in pts:
                lines.append(f"\\fill[{COLORS[policy]}] ({x:.5f},{y:.5f}) circle (1.8pt);")
        lines.append(r"\end{scope}")
    for x, policy in zip([.3, 4.2, 8.7], ORDER):
        style = {"ack_retry": "dashed", "snapshot_retry": "dotted", "reconcile": "solid"}[policy]
        lines.append(f"\\draw[{COLORS[policy]},thick,{style}] ({x},-1.2)--({x+.45},-1.2);")
        lines.append(f"\\node[anchor=west,font=\\footnotesize] at ({x+.5},-1.2) {{{NAMES[policy]}}};")
    lines.append(r"\end{tikzpicture}")
    (figs / "recovery-budget.tex").write_text("\n".join(lines) + "\n")
    print("Generated two vector plots and three tables from analyzed results.")


if __name__ == "__main__":
    main()
