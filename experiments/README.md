# HiOS bounded verification pilot

Part of the research artifact for technical report v0.7. Executed 25 October 2026. This is an exploratory correctness artifact, not a completed agent benchmark. It makes no claim about token, latency, battery, or thermal savings. No model API or real account is needed.

## What ran

- Graph enumeration: all 65,536 four-node directed graphs, including self edges, against an independent elimination oracle. The 543 acyclic graphs also exercise all 16 completion subsets, totaling 8,688 readiness checks.
- Five malformed-input and completion-state probes. Before the focused application patch, 2/5 passed; afterward, 5/5 passed. Two root defects were repaired: duplicate IDs and count-based completion.
- The same Swift experiment ran on macOS 27.0 (26A5353q) and an iPhone 17 Pro simulator using iOS 26.2 (23C54), compiled with Xcode 27.1 (27A9275). This is standalone production graph code, not a full app or Apple Intelligence test.
- Recovery: six first-dispatch conditions × three query modes × two server-idempotency settings × two policies = 72 traces. The fixture uses SQLite effects and file-backed checkpoint reconstruction.
- Eight contract tests for recovery and its independent oracle.

## Reproduce the recovery result

The standard library is sufficient. Reported runs used Python 3.14.7 on macOS; see the root README for other versions checked. From the repository root (or run `make reproduce`):

```sh
python3 -m unittest discover -s experiments -v
python3 experiments/recovery.py --out build/reproduction
python3 experiments/analyze.py --out build/reproduction
```

Expected counts per 36 cases:

| Policy | Verified complete | False success | Duplicate effects | Pending | Failed |
|---|---:|---:|---:|---:|---:|
| Acknowledgement-only diagnostic | 15 | 15 | 3 | 0 | 6 |
| Reconciliation | 16 | 0 | 0 | 10 | 10 |

Duplicate effects overlap with false success and must not be added to the terminal outcome counts. Reconciliation has 44 dispatches and 68 queries, versus 48 dispatches and zero queries in the diagnostic control. Four pending cases contain a correct effect that cannot be verified. These are finite matrix counts, not user-task success rates or evidence of reduced total cost.

The acknowledgement-only policy is a limited diagnostic ablation. It is not a competitive LLM baseline. The fixture guarantees that no delayed write can commit after an authoritative absence response. A real service without that guarantee must not use the fixture's retry rule. A stale empty read is never authoritative. Checkpoint reconstruction does not test OS process termination, power-loss durability, concurrency, request identity attacks, or retention expiry. Subsequent dispatches operate normally, so repeated transport faults are outside this pilot.

## Reproduce graph checks without the private application repository

The exact before/after compiled source snapshots are self-contained in `source-snapshots/`. They contain the three inspected app type files, a Combine import, and the harness. On a Mac with Xcode:

```sh
mkdir -p build/graph-reproduction
xcrun swiftc -O experiments/source-snapshots/graph-after.swift -o build/graph-reproduction/graph-check
build/graph-reproduction/graph-check build/graph-reproduction
```

Use `graph-before.swift` to reproduce the retained failures. For a booted Apple Silicon iOS Simulator, compile with `-sdk` set to the path returned by `xcrun --sdk iphonesimulator --show-sdk-path` and `-target arm64-apple-ios26.0-simulator`; invoke the executable using `xcrun simctl spawn <UDID> <absolute-executable-path> <absolute-output-directory>`.

To check a current app checkout instead of the fixed snapshots:

```sh
python3 experiments/run_graph.py --app /path/to/HiOS --out build/current-graph
```

Add `--simulator <booted-UDID>` for an iOS Simulator run. The runner concatenates the source without algorithm changes. Its provenance files record content hashes and exact local commands. Host and simulator outputs share one byte-identical graph matrix in `results/graph-cases.csv`; the four summaries retain platform and patch state separately.

## Artifact and research limits

`results/` contains the complete matrix, outcomes, trace events, and source provenance. `task-graph-fix.patch` identifies the production change. `artifact-manifest.json` records SHA-256 hashes. The provenance files record the original local build commands; absolute paths were rewritten to paths relative to the original manuscript root (`build/experiments/...`) for this public copy, and the manifest was regenerated for the public tree. The application-derived Swift snapshots retain the existing MIT notice in `LICENSES/HiOS-source-MIT.txt` (copyright 2025 TeamJobHatch). Licensing of the new research code is described in the root `LICENSE`. No private credentials, emails, or live service data are included in the experiment fixtures.

The bounded results support graph-structure and conditional recovery statements only. Next steps are held-out workflow families, real inference, matched per-step/graph/reuse/adaptive baselines, and all-attempt success and resource accounting. External tasks should use independently checked state, such as WebArena-Verified through BrowserGym or a declared iOSWorld subset. Those external benchmarks have not yet been run.

## Expanded recovery study (version 0.2)

The original pilot remains unchanged. See `expanded/README.md` for the 756-condition factorial study, three diagnostic policies, three nested query budgets, 6,804 traces, and generated vector plots.

## Device-contract rule-consistency check (first reported in v0.6, unchanged in v0.7)

See `device_contract/README.md` for the new specialization and preflight reference: four synthetic profiles, 27 selected scenarios, three diagnostic policies, 81 traces, and nine focused tests. The device-contract policy matches all declared outcomes with zero fixture-refused attempts or wrong writes, while retaining 10 pending outcomes. Because the runtime guards restate the fixture's admission rules and the controls omit them, the 0/16/23 contrast holds by construction: it is a rule-consistency check, not independent evidence that the approach prevents violations. This is separate from the native app and from both recovery studies; it does not measure model quality or physical resources.
