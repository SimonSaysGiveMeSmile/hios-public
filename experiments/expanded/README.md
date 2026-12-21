# Expanded recovery study, version 0.2

This is an exploratory Python reference study, separate from the native iOS application and the unchanged version 0.1 pilot. It uses no models, accounts, network services, or physical devices. The full protocol is in `protocol.json`.

## Reproduce

From the repository root (tested on Python 3.14.7, macOS; see the root README for other versions checked):

```sh
python3 -m unittest discover -s experiments/expanded -v
python3 experiments/expanded/recovery.py --out rerun
python3 experiments/expanded/analyze.py --out rerun
python3 experiments/expanded/render.py --results rerun --paper rendered
```

The scripts use the standard library. Python 3.14.7 was used for the reported run. `rendered/` receives two vector TikZ plots and three LaTeX tables; no plotting dependency is needed. Compile them through the accompanying manuscript, which supplies TikZ, tabularx and color definitions.

## Matrix and interpretation

Fourteen write schedules × six query schedules × three idempotency contracts × three restart boundaries give **756 conditions per policy and query budget**. Three policies at query budgets 1, 3 and 6 produce **6,804 traces**. The cases are factorial combinations, and budgets are nested sensitivity settings. They are not independent samples, benchmark tasks, or estimates of deployment frequencies.

The primary setting allows three dispatch reservations and three queries. The acknowledgement policy does not use queries. Snapshot retry checks current state but ignores whether earlier requests can still commit. Reconciliation additionally requires a service-provided settlement guarantee. A backend without this guarantee needs another safe retry contract or must remain pending. This strong fixture assumption is part of the reported limitation.

Service writes are SQLite rows. Each dispatch/query advances a logical tick; the first delayed write commits three ticks after dispatch. An expiring key deduplicates only strictly before two ticks after the last accepted commit. These ticks are not milliseconds or measured latency. Checkpoint reconstruction is not an OS crash or power-loss test. A restart before dispatch uses a reservation without performing a service operation.

The analyzer imports neither runtime nor service code. It checks the complete expected payload and effect multiplicity at executor return and after settling outstanding writes. An unsafe success fails either check. Duplicates count even when detected and reported as failure. Independent code does not mean independently authored or externally reviewed science.

At three queries, reconciliation verifies 174/756 conditions, with zero unsafe successes or duplicates, 474 pending cases and 108 failures. Snapshot retry verifies 166, with no unsafe success but 18 duplicate-effect cases. Acknowledgement retry verifies 234 but declares 360 unsafe successes and creates 120 duplicate-effect cases. Reconciliation spends 828 dispatches and 2,025 queries. At six queries it verifies 348/756 with 4,002 total operations. These numbers expose a safety/completion/observation trade-off, not inference or battery savings.

## Files

- `results/traces.jsonl`: complete event logs and actual service rows before and after settlement.
- `results/outcomes.csv`: one row per case, policy and query budget.
- `results/summary.json` and `budget-summary.csv`: primary and sensitivity outcomes.
- `results/strata.csv`: each write, observation, idempotency and restart stratum at three queries.
- `results/provenance.json`: platform and source/protocol hashes.
- `test_recovery.py`: 15 focused tests, including deliberate oracle-input corruption and expiring-key counterexamples.

All counts, costs and figures come from execution. No confidence intervals or significance tests are assigned to this enumerated domain. Native integration, external agent benchmarks, held-out workflows, real-model token accounting, network timings, energy and thermal measurements remain unexecuted.

Part of the research artifact for technical report v0.7. Licensing is described in the root `LICENSE`; the application-derived Swift MIT notice is retained separately in `../LICENSES/`.
