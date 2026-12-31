#!/usr/bin/env python3
"""Render docs/budget.svg from experiments/expanded/results/budget-summary.csv.

Standard library only. Three panels share both axes (query budget 1, 3, 6):
verified completions, false claims of success and duplicate-effect cases, per policy. Every bar carries
its value as a text label, and the README repeats the numbers as a table.
"""
import argparse
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICIES = [("reconcile", "Reconciliation", 1), ("snapshot_retry", "Snapshot retry", 2),
            ("ack_retry", "Acknowledgement retry", 3)]
BUDGETS = ["1", "3", "6"]
PANELS = [("verified_completion", "Said done, and it was", 400),
          ("unsafe_success", "Said done, and it was not", 400),
          ("duplicate_effects", "Did it more than once", 400)]

STYLE = """
  .surface { fill: #fcfcfb; }
  .t1 { fill: #0b0b0b; } .t2 { fill: #52514e; } .grid { stroke: #e4e3df; } .axis { stroke: #a9a8a2; }
  .s1 { fill: #2a78d6; } .s2 { fill: #eb6834; } .s3 { fill: #1baf7a; } .gap { stroke: #fcfcfb; }
  @media (prefers-color-scheme: dark) {
    .surface { fill: #1a1a19; }
    .t1 { fill: #f0efec; } .t2 { fill: #c3c2b7; } .grid { stroke: #34332f; } .axis { stroke: #6b6a64; }
    .s1 { fill: #3987e5; } .s2 { fill: #d95926; } .s3 { fill: #199e70; } .gap { stroke: #1a1a19; }
  }
  text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
"""


def load(path):
    with path.open(newline="") as handle:
        return {(row["query_budget"], row["policy"]): row for row in csv.DictReader(handle)}


def bar(x, y_base, width, height):
    """A bar with a 4px rounded data end anchored square to the baseline."""
    r = min(4, width / 2, height)
    top = y_base - height
    if height <= 0:
        return f"M{x:.1f},{y_base:.1f}h{width:.1f}"
    return (f"M{x:.1f},{y_base:.1f}V{top + r:.1f}Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f}"
            f"H{x + width - r:.1f}Q{x + width:.1f},{top:.1f} {x + width:.1f},{top + r:.1f}V{y_base:.1f}Z")


def render(rows):
    width, height = 960, 430
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
           f'height="{height}" role="img" aria-labelledby="title desc">',
           '<title id="title">Retry versus reconciliation by query budget</title>',
           '<desc id="desc">Verified completions, unsafe successes and duplicate-effect cases for three recovery policies at '
           'query budgets 1, 3 and 6, from 756 enumerated failure conditions per policy and budget. '
           'Reconciliation has 0 unsafe successes and 0 duplicate-effect cases at every budget.</desc>',
           f"<style>{STYLE}</style>", f'<rect class="surface" width="{width}" height="{height}"/>',
           '<text class="t1" x="24" y="34" font-size="18" font-weight="600">What happens after '
           'a lost answer, by recovery policy</text>',
           '<text class="t2" x="24" y="56" font-size="13">756 enumerated failure conditions per policy and '
           'budget in an offline SQLite fixture. Synthetic, not live-model results.</text>']
    lx = 24
    for _, label, slot in POLICIES:
        out.append(f'<rect class="s{slot}" x="{lx}" y="72" width="12" height="12" rx="2"/>')
        out.append(f'<text class="t2" x="{lx + 18}" y="82" font-size="13">{label}</text>')
        lx += 18 + 7 * len(label) + 28
    panel_w, top, base = 256, 120, 360
    for index, (field, title, vmax) in enumerate(PANELS):
        x0 = 54 + index * (panel_w + 50)
        out.append(f'<text class="t1" x="{x0}" y="{top - 14}" font-size="14" font-weight="600">{title}</text>')
        step = 100
        for tick in range(0, vmax + 1, step):
            y = base - (base - top) * tick / vmax
            out.append(f'<line class="grid" x1="{x0}" x2="{x0 + panel_w}" y1="{y:.1f}" y2="{y:.1f}" stroke-width="1"/>')
            out.append(f'<text class="t2" x="{x0 - 6}" y="{y + 4:.1f}" font-size="11" text-anchor="end">{tick}</text>')
        group_w = panel_w / len(BUDGETS)
        bar_w = 22
        for b_index, budget in enumerate(BUDGETS):
            gx = x0 + b_index * group_w + (group_w - 3 * bar_w - 4) / 2
            for p_index, (policy, _, slot) in enumerate(POLICIES):
                value = int(rows[(budget, policy)][field])
                h = (base - top) * value / vmax
                bx = gx + p_index * (bar_w + 2)
                out.append(f'<path class="s{slot}" d="{bar(bx, base, bar_w, h)}"/>')
                out.append(f'<text class="t1" x="{bx + bar_w / 2:.1f}" y="{base - h - 5:.1f}" font-size="11" '
                           f'text-anchor="middle">{value}</text>')
            out.append(f'<text class="t2" x="{x0 + b_index * group_w + group_w / 2:.1f}" y="{base + 18}" '
                       f'font-size="12" text-anchor="middle">budget {budget}</text>')
        out.append(f'<line class="axis" x1="{x0}" x2="{x0 + panel_w}" y1="{base}" y2="{base}" stroke-width="1"/>')
    out.append(f'<text class="t2" x="24" y="{height - 30}" font-size="12">Cases out of 756. Budget = lookups allowed. '
               'Cases left pending or reported failed are not drawn; a duplicate can also appear in another panel.</text>')
    out.append(f'<text class="t2" x="24" y="{height - 12}" font-size="12">'
               'Source: experiments/expanded/results/budget-summary.csv</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=Path, default=ROOT / "experiments/expanded/results/budget-summary.csv")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/budget.svg")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(load(args.csv)))
    print(args.out)


if __name__ == "__main__":
    main()
