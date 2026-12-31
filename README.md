# HiOS: A Device-Specific Agent Framework for Intent Graph Execution

[![reproduce](https://github.com/SimonSaysGiveMeSmile/hios-public/actions/workflows/reproduce.yml/badge.svg)](https://github.com/SimonSaysGiveMeSmile/hios-public/actions/workflows/reproduce.yml)
[![Paper](https://img.shields.io/badge/paper-PDF-b31b1b)](paper/HiOS-v0.7.1.pdf)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B%2C%20no%20dependencies-blue)
[![License](https://img.shields.io/badge/license-MIT%20%2F%20CC%20BY%204.0-green)](#license)

**An AI agent sends a message for you. The answer never comes back. Should it send again?**

Send again and the team may get it twice. Trust it and it may never have arrived. Even checking first is not safe: the
first request can still be on its way, and land just after the check.

HiOS is a study of that problem and a small framework built on the result. The rule that worked: **retry only with proof
that the earlier request can no longer take effect.** Otherwise, say that you do not know.

![Three recovery policies compared at lookup budgets 1, 3 and 6. Reconciliation never makes a false claim of success and never repeats an effect.](docs/budget.svg)

[Paper](paper/HiOS-v0.7.1.pdf) · [Project page](https://hios.app/research/intent-graph-runtime/) · [Framework guide](docs/FRAMEWORK.md) · [Experiments](experiments/README.md) · [Cite](#cite)

## Results

Three ways of recovering were run through the same 756 failure conditions: lost requests, lost answers, late writes,
stale reads and restarts. With three lookups allowed:

| Policy | Said done, and it was | Said done, and it was **not** | Did it twice or more | Left pending | Reported failed |
|---|---:|---:|---:|---:|---:|
| **Reconciliation** (retry only with proof) | 174 | **0** | **0** | 474 | 108 |
| Snapshot retry (look, then retry) | 166 | 0 | 18 | 468 | 122 |
| Acknowledgement retry (trust the answer) | 234 | 360 | 120 | 126 | 36 |

Safety has a price: at this budget reconciliation leaves 474 cases pending. More lookups help, from 18 confirmed cases
with one lookup to 348 with six, still with no duplicates. Duplicates overlap the other columns.

Two supporting studies:

- **Graph checks.** The app's graph code was tested on all 65,536 four-node graphs. It classified and ordered every one
  correctly; separate malformed-input probes exposed two bugs, now fixed (2 of 5 probes passed before, 5 of 5 after).
- **Device rules.** In 27 scenarios such as a lost permission, an overheated phone or a changed app version, the reference
  made no attempt the test device refused. Its rules mirror the test's own, so this shows consistency, not proof.

**How far this goes.** These are constructed cases in an offline simulation, not field rates. No live model, phone or real
service was tested. The zero depends on the service being able to prove that an old request is dead, and many cannot.

## The framework

The report studied the parts separately. The `hios` package joins them into one runtime:

```mermaid
flowchart LR
    G["Intent graph<br/>what should happen"] --> O["Look at the device<br/>allowed right now?"]
    O -->|yes| J["Write down<br/>the attempt"] --> A["Act"] --> L["Look: did it<br/>really happen?"]
    O -->|not now| P["Keep it<br/>for later"]
    L -->|once, and correct| C["Done"]
    L -->|provably not| O
    L -->|cannot tell| P
```

See it survive a dead network and a killed process:

```sh
git clone https://github.com/SimonSaysGiveMeSmile/hios-public && cd hios-public
python3 -m hios demo
```

```
2. Back online. The message lands, then the process is killed before it hears back.
   process exit code: 9

3. A new process picks the run up. It looks before it acts, finds the message, and does not resend.
   status: complete
   done:   extract, save, send

Messages the team received: 1
```

- **Bring your own model, app or service.** You write one small adapter for each action; the runtime handles the rest.
- **Models cannot choose recipients.** A plan from a model is validated, and destinations must come from a person.
- **It moves with the device.** Work waits when offline, and moves to another model when the phone is too hot.
- **It tests your promises.** `check_adapter` breaks your adapter on purpose and reports duplicates and false successes.

The package gives the committed result for every reconciliation case, all 27 device scenarios and all 65,536 graphs
([test](tests/test_studies.py)). It is newer than the report, and the HiOS app does not use it.
[Read the guide](docs/FRAMEWORK.md) for a ten-minute tutorial.

## Reproduce

No installation, network or API keys. Python only.

| Command | What it does | Time |
|---|---|---|
| `make test` | 55 unit tests for the paper's experiments | seconds |
| `make verify` | Reruns the Python studies and compares every file with the committed results | about 30 s |
| `make framework` | Tests the `hios` package, including against all three studies | about 20 s |
| `make figure`, `make paper` | Redraws the figure; builds the PDF (needs LaTeX) | |

Results are byte-identical on Python 3.14 and macOS. Elsewhere only the recorded Python version and platform differ. The
Swift graph check needs Xcode; see [`experiments/README.md`](experiments/README.md).

## Find your way around

| Path | Contents |
|---|---|
| [`paper/`](paper) | The report (PDF and LaTeX) |
| [`experiments/expanded/`](experiments/expanded) | Main recovery study: 756 conditions, 6,804 recorded runs |
| [`experiments/device_contract/`](experiments/device_contract) | 27 device scenarios |
| [`experiments/`](experiments) | First pilot, graph check, and their results |
| [`experiments/real_models/`](experiments/real_models) | Harness for a live-model study. **Never run; no results** |
| [`hios/`](hios), [`examples/`](examples), [`tests/`](tests) | The framework |

## What this does not show

- Better success rates for a real agent, or savings in tokens, time or battery. None were measured.
- That the HiOS app is more reliable. It does not implement this framework.
- Independent confirmation. One author wrote the experiments, their checkers and the framework, and the report is not
  peer reviewed.

Next: a live-model comparison, adapters for real services, and native iOS integration.

## Cite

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

## About

By **Jiahe Tian**, HiOS Labs Inc. ([ORCID](https://orcid.org/0009-0007-8750-287X)), the company behind the HiOS app.
Also by the author: [GFly](https://github.com/SimonSaysGiveMeSmile/gfly-learning-platform), reward-learning experiments on
a fly's brain wiring that run in the browser.

Found a case this gets wrong? [Open an issue](https://github.com/SimonSaysGiveMeSmile/hios-public/issues); see
[CONTRIBUTING](CONTRIBUTING.md).

## License

Code: [MIT](LICENSE). Paper: [CC BY 4.0](paper/LICENSE). Swift snapshots from the app keep
[their own MIT notice](experiments/LICENSES/HiOS-source-MIT.txt).
