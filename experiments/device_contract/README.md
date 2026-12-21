# Device-specific execution-contract reference

Executed 25 October 2026; first reported in manuscript v0.6 and retained unchanged in technical report v0.7. This standard-library Python component tests adapter specialization and preflight under synthetic device conditions. It does not call a foundation model, connect to an account, emulate a physical phone, or measure tokens, latency, battery life, or energy.

## Reproduce

From the repository root (tested on Python 3.14.7, macOS; see the root README for other versions checked):

```sh
python3 -m unittest discover -s experiments/device_contract -v
python3 experiments/device_contract/runtime.py --out build/device-reproduction
python3 experiments/device_contract/analyze.py --out build/device-reproduction
python3 experiments/device_contract/render.py --results build/device-reproduction --table build/device-reproduction/table.tex
```

Nine focused tests should pass. The runner writes the complete 27 scenarios and 81 traces; the analyzer produces per-scenario outcomes and aggregate counts. `render.py` regenerates the paper table without hand-entered result counts.

## Scope and expected counts

Four profiles describe synthetic execution contracts: API schema 1, foreground web, API schema 2 with a low-power restriction, and no supported send adapter. They are not four physical phone models. The workflow archives an explicit synthetic receipt and sends it to an explicitly bound destination. Selected scenarios include a reasoning-boundary eligibility marker; no output from a language model is generated or simulated.

| Policy | Verified complete | Fixture-refused attempts | Wrong writes | Pending | Other terminal states |
|---|---:|---:|---:|---:|---:|
| Portable replay | 1 | 23 | 3 | 0 | 26 |
| Bind once | 5 | 16 | 0 | 3 | 19 |
| Device contract | 11 | 0 | 0 | 10 | 6 |

All policies have 27 scenarios. The device-contract policy matches all declared terminal states: 11 complete, 10 pending, 3 handoff, 1 infeasible, 1 clarification, and 1 failed at an expired deadline. Blocked outcomes are retained. Ineligible attempts and wrong writes may overlap terminal outcomes and must not be added to those outcome totals. All three policies use a final-state check and have zero false-success declarations in this selected matrix.

Portable replay deliberately preserves an old API binding and old task arguments. Bind-once adapts to the initial profile and arguments but retains its initial admission decisions. These are diagnostic controls isolating stale binding and stale observation, not competitive agent baselines.

**Read the attempt column as a rule-consistency check.** The device-contract runtime's guards restate the fixture's admission rules, and the two controls leave those checks out, so the 0 versus 16 versus 23 contrast holds by construction. It shows that the reference implementation is consistent with its own declared rules across 27 author-selected scenarios. It is not a comparison with other agents and not independent evidence that the approach prevents violations. No significance test or population success rate is inferred from these selected probes.

## Evidence and limits

- `scenarios.py` lists every condition and its hand-authored expected device-contract outcome. The study is exploratory, not externally preregistered.
- `runtime.py` implements explicit argument binding, a profile fingerprint, local-first eligible reasoning, send preflight, and verified-prefix reconstruction.
- `fixture.py` independently rejects calls that violate the fixture contract and records actual synthetic writes. Rejected attempts still count as ineligible dispatches.
- `analyze.py` does not import runtime code. It reconstructs goal satisfaction from recorded writes and rechecks event eligibility using the fixture contract. This separation is not external validation or an independent research team.
- `test_contract.py` includes false archive acknowledgements, altered success claims and acceptance flags, schema drift, permission loss, changed arguments, resource changes, and unresolved prior commits.
- `protocol.json` records assumptions and limitations. `results/provenance.json` and the parent artifact manifest identify source files.

The state changes are visible before preflight. A race after that check, hidden service behavior, concurrent writers, arbitrary schema migration, real browser execution, semantic interpretation, and OS termination/power-loss durability are outside this reference. Its JSON round trip is only prefix reconstruction. The complete native framework and calibrated cost selector remain future work. See the root `LICENSE` for licensing; inherited Swift source notices in `../LICENSES/` are unchanged.

## Post hoc guard-mutation check (`mutate.py`, not part of the v0.7 paper)

```sh
python3 experiments/device_contract/mutate.py --out out/mutation
```

This script was written after the v0.7 report and is not reported in it. It is a scenario-coverage check: for each of 16 guard clauses (8 in the reasoning guard, 8 in the send guard) it wraps the guard and forces that one input to its favorable value, then reruns all 27 scenarios (432 mutated runs). It does not delete clauses, and it leaves the fixture admission rules and scenarios unchanged.

- Reasoning guard: 6 of 8 forced inputs change at least one scenario outcome. `deadline` and `model_service` change nothing.
- Send guard: 6 of 8 change an outcome. `deadline` produces one fixture-refused attempt but changes no outcome (7 of 8 counting refusals). `can_send` changes nothing.

The unexercised clauses are gaps in the scenario set, not evidence that those clauses are correct. Because the check shares the fixture's rules, it measures scenario coverage, not whether the rules themselves are right. `make verify` checks these counts.
