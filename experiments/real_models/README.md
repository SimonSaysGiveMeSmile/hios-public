# Live-model pilot harness (harness only, never run live, no results)

**Status: this is a harness only. It has never been run against a live model, and there are no results from it.** Nothing in this directory is evidence about model capability, token usage, cost or latency. The v0.7 technical report contains no results from it.

The harness is meant to connect model APIs to resettable, in-process synthetic action services. It is a separate reference experiment and is not part of the HiOS app; the app does not implement this framework.

## What exists

- A runner (`run.py`), three constructed workflow families (`tasks.py`), seven conditions and four matched policy variants (`runtime.py`), API adapters (`providers.py`), local credential configuration (`configure.py`), trace accounting, and a separate final-state analyzer (`analyze.py`).
- 23 unit tests (`test_pilot.py`).
- An offline mode (`--dry-run`) that drives all 84 policy/scenario combinations with a scripted stub that returns known answers. This only checks the plumbing. Its report shows zero real generation calls and zero measured tokens, and it must never be described as model performance.

## Run the offline checks

Standard library only, no network, no keys. From the repository root:

```sh
python3 -m unittest discover -s experiments/real_models -v
python3 experiments/real_models/run.py --dry-run --out out/model-harness-check
```

`make test` runs the unit tests. The dry run is not part of `make reproduce`.

## Policies compared (design only)

- `per_step`: request one action from the model at each unresolved execution boundary.
- `fresh_graph`: request a new task graph, execute its verified dependencies, and replan after a profile change or unresolved error.
- `static_reuse`: bind the request to a frozen parameterized graph; request fresh planning when the device binding becomes incompatible.
- `device_reuse`: use the same frozen graph and semantic binding, applying registered adapter transformations when the profile changes.

These are mechanism ablations, not reproductions of ReAct, HybridFlow or commercial agent products. Every arm is designed to receive the same tools, observations, preflight and postcondition checks. `analyze.py` does not import the policy drivers; it checks recorded effects against explicit expected task states and flags wrong values, wrong destinations, duplicate effects and false success.

## Live mode (not exercised)

`run.py --live` exists but has not been used. Anyone who runs it needs their own API access, configured locally with `configure.py`, which stores credentials outside the repository and never in traces or prompts. No credentials, endpoints or keys are part of this repository. The model names and list prices in `models.json` were recorded on 2026-10-25 and are unverified placeholders; check them before any use.

## Limits even if it were run

One repeat over three constructed workflow families would not establish general agent performance. Remote API latency is not on-device latency. Injected low-power, foreground or network flags do not measure phone energy, temperature or battery. A provider-reported model name does not independently verify the underlying weights.
