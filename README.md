# HiOS: A Device-Specific Agent Framework for Intent Graph Execution

![Python](https://img.shields.io/badge/python-stdlib%20only-blue) ![Network](https://img.shields.io/badge/network-none-green) ![Keys](https://img.shields.io/badge/API%20keys-none-green) ![Status](https://img.shields.io/badge/technical%20report-not%20peer%20reviewed-lightgrey)

**Should an LLM agent retry a write after a lost acknowledgement?** Across 756 enumerated failure conditions in an offline fixture, reconciliation (retry only after an authoritative "not there" answer) had **0 unsafe successes and 0 duplicate effects** at every query budget. Snapshot retry (check state, then retry) had up to **22 duplicate-effect cases**. Acknowledgement-only retry had **360 unsafe successes**. The price of safety is pending outcomes and extra queries, and the result depends on a settlement guarantee that many real services do not give.

Research artifact for the technical report by **Jiahe Tian** (HiOS Labs Inc., [ORCID 0009-0007-8750-287X](https://orcid.org/0009-0007-8750-287X)), version 0.7.1, not peer reviewed: [`paper/HiOS-v0.7.1.pdf`](paper/HiOS-v0.7.1.pdf). Version 0.7.1 adds a version line and the license statement; the evidence and text are otherwise unchanged from v0.7. Landing page: <https://hios.app/research/intent-graph-runtime/>.

> Disclosure: the author works at HiOS Labs Inc., the company behind the HiOS app. This repository is a research fixture, not the product, and the app does not implement this framework.

![Verified completions and duplicate-effect cases by policy at query budgets 1, 3 and 6](docs/budget.svg)

## The problem

An agent acting on a phone or desktop sends a write: a message, a calendar event, a form, a payment. The acknowledgement times out, comes back malformed, or arrives after the process restarted. Did the write happen? The agent can trust whatever acknowledgement it got, retry, or look first and retry if the effect seems absent. All three look reasonable. They are not equally safe: an earlier request that is still in flight can land *after* the agent looked, so "check, then retry" can still send the message twice.

The paper frames this inside a larger design, HiOS, which separates a portable intent graph from a plan bound to one device's tools, model interfaces, adapter schemas, authorized scope and verification contracts, and rechecks eligibility before inference, action and resumption. This README leads with the recovery study because it is the most informative executed result.

## Quickstart (one command, about 30 seconds)

```sh
git clone https://github.com/SimonSaysGiveMeSmile/hios-public && cd hios-public
make test verify
```

`make test` runs 55 unit tests. `make verify` regenerates every Python study into `out/` and diffs the output against the committed results; it prints `VERIFY OK` when they match. Python standard library only: no `pip install`, no network, no API keys.

| Target | What it does |
|---|---|
| `make test` | Unit tests: 8 pilot, 15 expanded study, 9 device contract, 23 live-model harness |
| `make reproduce` | Recovery pilot, expanded recovery study, device-contract fixture and guard-mutation check, written to `out/` |
| `make verify` | `reproduce`, then compare with committed results (never overwrites them) |
| `make figure` | Redraw `docs/budget.svg` from the committed CSV |
| `make paper` | Build the PDF from `paper/` with latexmk (needs TeX) |
| `make clean` | Remove `out/`, caches and LaTeX byproducts |

Reported runs used Python 3.14.7 on macOS, where all outputs are byte-identical to the committed results. `make test verify` was also run on macOS with Python 3.9, 3.10 and 3.12; only the Python version and platform fields in two `provenance.json` files differed. Linux is covered only by the CI workflow in `.github/workflows/reproduce.yml`, which had not yet run when this repository was created. The Swift graph check needs Xcode and is not part of `make` (see [`experiments/README.md`](experiments/README.md)).

## Main result: reconciliation vs retry

Expanded study: 14 write schedules x 6 query schedules x 3 idempotency contracts x 3 restart points = **756 conditions** per policy and query budget; 3 policies x 3 budgets = **6,804 traces**. Each trace is checked twice by a separate analyzer: when the executor returns and after every outstanding write has settled.

**Query budget 3**

| Policy | Verified | Unsafe successes | Duplicate-effect cases | Pending | Failed | Operations |
|---|---:|---:|---:|---:|---:|---:|
| Reconciliation | 174 / 756 | **0** | **0** | 474 | 108 | 2,853 |
| Snapshot retry | 166 / 756 | 0 | 18 | 468 | 122 | 2,895 |
| Acknowledgement retry | 234 / 756 | 360 | 120 | 126 | 36 | 1,332 |

**Across budgets**

| Query budget | Reconciliation verified / pending / failed | Reconciliation unsafe, duplicates | Snapshot retry verified, duplicates |
|---:|---|---|---|
| 1 | 18 / 699 / 39 | 0, 0 | 18, 4 |
| 3 | 174 / 474 / 108 | 0, 0 | 166, 18 |
| 6 | 348 / 240 / 168 | 0, 0 | 338, 22 |

Acknowledgement retry makes no queries, so its row is the same at every budget. Duplicate-effect cases overlap the other columns: they count even when the policy noticed the duplicate and reported failure, so do not add them to the row total. Source: [`experiments/expanded/results/budget-summary.csv`](experiments/expanded/results/budget-summary.csv); `make verify` checks every number above against it.

The smaller recovery pilot (36 cases per policy) shows the same pattern: acknowledgement-only retry claimed success 30 times, of which 15 were verified and 15 were false (3 of those also left duplicates); reconciliation verified 16 with 0 false successes and 0 duplicates, leaving 10 pending and 10 failed.

**How to read it.** Reconciliation does not win on completion. It buys one thing: when it says *done*, the effect exists exactly once in this fixture. The cost is pending outcomes and extra observation. These are enumerated synthetic conditions, not samples, benchmark tasks or user success rates, so there are no confidence intervals. Time is logical ticks, not measured latency. Reconciliation relies on one fixture guarantee: no delayed write commits after an authoritative absence response. A real service without that guarantee cannot use this retry rule, and a stale empty read is never authoritative.

## Questions this repository answers

**Is "check state, then retry" safe for agent writes?** Not in this fixture. Snapshot retry made no false success claims but left 4, 18 and 22 duplicate-effect cases at budgets 1, 3 and 6, because an earlier in-flight write can land after the check.

**What does reconciliation cost?** Pending outcomes (699, 474 and 240 at budgets 1, 3 and 6) and more failures as the budget rises (39, 108 and 168). At budget 3 it used slightly fewer operations than snapshot retry (2,853 vs 2,895).

**Does the device-contract result show HiOS prevents violations?** No. See below: it holds by construction.

**Does this show the HiOS app is more reliable?** No. The app does not implement the framework, and there are no live-model results.

## Other executed checks

- **Graph code, exhaustively.** Extracted native Swift graph code was run on all **65,536** four-node directed graphs (including self edges) against an independent elimination oracle, on a macOS host and an iOS Simulator. Before a focused patch, 2 of 5 malformed-input probes passed; after it, 5 of 5. Needs Xcode; results committed under `experiments/results/graph-*`.
- **Device-contract rule-consistency check.** Across 27 author-selected scenarios, the Python reference makes 0 fixture-refused attempts, against 16 (bind once) and 23 (portable replay) for two controls.

## What this repository does not show

- **No live-model results.** `experiments/real_models/` is a harness only. It has 23 unit tests and an offline stub mode with known answers, and it has never been run against a live model.
- **The device-contract 0 / 16 / 23 contrast is not independent evidence.** The runtime guards restate the fixture's admission rules and the controls leave those checks out, so the contrast holds by construction. It is a rule-consistency check, not a comparison with other agents.
- **No native integration.** The HiOS app does not implement this framework. Native evidence is limited to the standalone graph-code check, which is not a full app test.
- **No resource savings.** No token, latency, battery, energy or thermal measurements. Checkpoint reconstruction is not a crash or power-loss test.
- **Not independent review.** The analyzers are separate code from the executors, but the same author wrote both. The report is not peer reviewed.
- **The post hoc guard-mutation check is not in the report (v0.7 or v0.7.1).** It measures scenario coverage and names three clauses no scenario exercises (see [`experiments/device_contract/README.md`](experiments/device_contract/README.md)).

## Repository map

```
experiments/
  recovery.py, analyze.py, test_recovery.py, protocol.json   recovery pilot (72 traces)
  results/                       pilot traces and outcomes; graph-check matrix and summaries
  expanded/                      expanded recovery study (756 conditions, 6,804 traces) + results/
  device_contract/               27-scenario rule-consistency fixture (81 traces) + results/, mutate.py
  graph_harness.swift, run_graph.py, source-snapshots/, task-graph-fix.patch
                                 exhaustive 4-node graph check of extracted Swift code (needs Xcode)
  real_models/                   live-model pilot harness: never run live, no results
  LICENSES/HiOS-source-MIT.txt   notice for the app-derived Swift snapshots
  artifact-manifest.json         SHA-256 of every file under experiments/
paper/
  HiOS-v0.7.1.pdf                    the technical report (SHA-256 ab4612f2...c1fb)
  main.tex, sections/, figures/, tables/, references.bib, ...   LaTeX sources for that PDF
tools/verify.py, tools/plot_budget.py
docs/budget.svg
CITATION.cff, .zenodo.json, codemeta.json, llms.txt
```

## Citation

```bibtex
@techreport{tian2026hios,
  author      = {Tian, Jiahe},
  title       = {HiOS: A Device-Specific Agent Framework for Intent Graph Execution},
  institution = {HiOS Labs Inc.},
  type        = {Technical report, version 0.7.1, not peer reviewed},
  year        = {2026},
  month       = nov,
  url         = {https://hios.app/research/intent-graph-runtime/}
}
```

GitHub's "Cite this repository" button reads [`CITATION.cff`](CITATION.cff). No DOI has been minted yet.

## License

Research code: MIT ([`LICENSE`](LICENSE)). Paper and its sources: CC BY 4.0 ([`paper/LICENSE`](paper/LICENSE)). App-derived Swift snapshots: their original MIT notice in [`experiments/LICENSES/HiOS-source-MIT.txt`](experiments/LICENSES/HiOS-source-MIT.txt).

Keywords: LLM agents, mobile agents, on-device agents, tool calling, agent reliability, idempotency, duplicate side effects, retry, reconciliation, failure recovery, ambiguous acknowledgement, duplicate effects, intent graphs, device capability contracts, reproducible research.
