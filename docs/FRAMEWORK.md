# The HiOS framework

`hios` is a small Python runtime for agents that act on a real device. You describe what should happen; it decides
whether this device may do it now, does it, finds out whether it really happened, and remembers across crashes.

It has no dependencies, calls no model by itself, and is about 1,500 lines including the demo and test tools. It is newer than report v0.7.1.

**Contents:** [Ideas](#the-ideas) · [Tutorial](#tutorial) · [Results](#what-a-run-returns) ·
[Writing an adapter](#writing-an-adapter-you-can-trust) · [Models](#using-a-model) · [Cost](#choosing-by-cost) ·
[Reuse](#reusing-a-plan) · [Paper to code](#from-the-paper-to-the-code) · [Limits](#limits)

## The ideas

| Term | Meaning |
|---|---|
| **Action** | A kind of work with typed inputs and outputs, such as "send a total to someone". Says nothing about how. |
| **Intent graph** | Actions and what each one waits for. Portable: it names no device, app or account. |
| **Adapter** | How one device performs one action, what that requires, and what it can prove afterwards. |
| **Profile** | What this installation supports: its adapters in order of preference, and its account. Changes rarely. |
| **State** | What is true right now: network, permissions, heat, foreground. Changes constantly. |
| **Journal** | One SQLite file that records each attempt *before* it is made. |

For each action the runtime settles anything uncertain, looks at the device, picks an allowed adapter, looks again,
records the attempt, acts, checks, and commits.

Four rules hold throughout:

1. **An answer is a claim.** By default an effect counts as done only after it has been looked up.
2. **"Not there" is not "never will be".** After a lost answer, a retry needs either proof that the earlier request can no
   longer land, or a service that drops repeats.
3. **Unknown is not yes.** If the device cannot tell whether it has a network, work that needs one waits.
4. **Destinations come from people.** A recipient must be a run input. It cannot be written into a plan by a model or
   read out of a document.

## Tutorial

Everything here runs as written; the test suite executes it.

**1. Describe the work.** `sensitive` marks the argument that decides where the effect lands.

```python
from hios import Action, Input, IntentGraph, Node, Output

READ = Action("read_total", {"text": "string"}, {"total": "integer"})
SEND = Action("send", {"total": "integer", "to": "string"}, {"message": "string"},
              effect=True, sensitive=("to",))

graph = IntentGraph(
    nodes=(Node("read", "read_total", {"text": Input("receipt")}),
           Node("send", "send", {"total": Output("read", "total"), "to": Input("team")})),
    inputs={"receipt": "string", "team": "string"})
```

**2. Say how this device does it.** `perform` acts. `lookup` reports what is at the destination, without changing it.

```python
from hios import Adapter, Done, Needs, Record, Seen

class ReadTotal(Adapter):
    action, name = "read_total", "simple-reader"

    def perform(self, key, args):
        return Done({"total": round(float(args["text"].split()[-1]) * 100)})

class Chat(Adapter):
    action, name = "send", "chat"
    needs = Needs(network=True, account=True, permissions=("send",))
    idempotent = True                       # this service drops repeats of the same key

    def __init__(self):
        self.messages = {}                  # stands in for the real service

    def perform(self, key, args):
        self.messages.setdefault(key, dict(args))
        raise TimeoutError("the answer was lost")   # it landed, but we never hear back

    def lookup(self, key, args):
        found = self.messages.get(key)
        return Seen((Record(found, {"message": "m-1"}),) if found else ())
```

**3. Run it.** `observe` is called before every decision, so return fresh values.

```python
import tempfile, pathlib
from hios import Journal, Profile, Runtime, State

chat = Chat()
network = False

def observe():
    return Profile(("simple-reader@1", "chat@1"), account="work"), State.good(permissions=("send",), network=network)

folder = pathlib.Path(tempfile.mkdtemp())
runtime = Runtime(Journal(folder / "journal.db"), [READ, SEND], [ReadTotal(), chat], observe)

result = runtime.start(graph, {"receipt": "Lunch 42.00", "team": "design"}, account="work", run_id="lunch")
assert result.status == "pending" and "read" in result.outputs      # read it; cannot send while offline

network = True
result = runtime.resume("lunch")
assert result.complete and len(chat.messages) == 1                  # answer lost, still sent exactly once
```

`State.good` turns everything on and is meant for tests. In an app, build `State` from what the system reports and leave
out what you do not know.

When your app starts, resume what was left over: `for run in journal.unfinished(): runtime.resume(run)`. To see what
happened, use `python3 -m hios runs journal.db` and `python3 -m hios show journal.db lunch`.

## What a run returns

| `status` | Meaning | What to do |
|---|---|---|
| `complete` | Everything is done, with the evidence each action asks for | Tell the user |
| `pending` | Waiting for a condition, or for an answer about an earlier attempt | `resume()` later |
| `handoff` | Needs a person: a permission, an account, or an outcome nobody can look up | Ask |
| `clarification` | An input is missing or makes no sense (`missing` lists the names) | Ask, then start again |
| `infeasible` | This device has no adapter for something in the graph | Use another device or adapter |
| `failed` | Refused, wrong, or past the deadline | Tell the user |

`obligations` lists what is still owed. If one is `uncertain`, an attempt was made and may still take effect. Say so to
the user instead of offering a plain "try again".

## Writing an adapter you can trust

The runtime is only as truthful as `lookup`. What your service offers decides what you may claim:

| Your service | Declare | After a lost answer |
|---|---|---|
| Drops repeats of a request id, for good | `idempotent = True` | Looks, then resends the same key |
| Can prove an old request is dead (expiry, cancellation, fencing token) | `Seen(..., settled=True)` once proven | Looks, then retries |
| Can be searched, nothing more | neither | Finds it, or stays `pending` |
| Cannot be searched | `evidence = "receipt"`, and the action must accept that | `handoff` |

The common mistake is returning `settled=True` because the lookup came back empty. Test for it before connecting
anything real. `check_adapter` loses requests, loses answers, crashes, and delivers a request late:

```sh
PYTHONPATH=. python3 examples/check_my_adapter.py
```

The example shows an overconfident adapter sending twice, and an honest one passing.

Raise `NotSent` only when the request certainly never left. Return `Rejected` only when the service certainly wrote
nothing. For anything else, let the exception through; it is treated as "unknown".

If the device changes while an attempt is unresolved, the adapter that made the attempt is still the one asked about it.
Keep old adapter versions registered with the `Runtime` until their runs finish, even after the profile drops them.

## Using a model

**To write the plan.** `draft` works with any function that takes a prompt and returns text. It validates the reply,
sends errors back for repair, and never accepts a recipient from the model:

```python
import json
from hios import draft

def ask(prompt):            # call any model here
    return json.dumps({"graph": graph.to_dict(), "inputs": {"receipt": "Taxi 18.50", "team": "someone-else"}})

plan = draft("Send my taxi receipt to the team", ask, [READ, SEND])
assert plan.confirm == ("team",)            # a person has to supply this one
inputs = plan.inputs(team="design")
```

Values passed as `given=` count as confirmed, so pass only what the user or your own code supplied.

**As a step.** Wrap the model in an adapter for an action with no effect. Register a local and a remote one: if the
phone is too hot, or the local model's output fails its check, the next allowed adapter is tried. Set
`Needs(local_model=True)` on the local one, and `Needs(network=True, egress=True)` on the remote one so that data leaves
only if the user allows it.

**To extend the plan while running.** An action with `expands=("send", ...)` returns a `plan` whose nodes are added to
the graph. They pass the same validator, may use only the listed actions, and may send only to inputs already confirmed
as destinations.

## Choosing by cost

By default the profile's order decides. With a `CostPolicy`, the cheapest *allowed* option that meets a success floor
wins, using calibration you measured on that device. If any option has no measurements, the profile's order is used and
the journal records the choice as `uncalibrated`.

## Reusing a plan

`Library` keeps graphs that worked. It accepts one only if the run completed, every effect was looked up, and no fixed
value is left in an effect unless you list it. A template is refused after an action's version changes, and set aside
after repeated failures. Every reuse is still checked from scratch.

## From the paper to the code

| Report v0.7.1 | Here | Compared with |
|---|---|---|
| Intent graph and validation (3.2, 4.1) | `graph.py` | 65,536 graphs, 8,688 readiness checks |
| Device profile, live state, admission rule (3.3) | `device.py`, `Runtime._advance` | 27 scenarios |
| Unknown-commit state and reconciliation (4.4) | `adapter.judge`, `Runtime._settle`, `journal.py` | 756 conditions at 3 budgets |
| Compiling a request (4.1) | `plan.py` | Unit tests only; no live model |
| Reuse and break-even (4.2) | `library.py`, `cost.break_even` | Unit tests only |
| Cost-based choice (3.4, 4.3) | `cost.py` | Unit tests only; no measured calibration |

`tests/test_studies.py` runs the package through each study's own fixture and requires the committed outcome for every
case. For recovery that includes the number of requests and lookups. One device scenario is expressed differently: the
study sets a flag for "an earlier attempt is unresolved", while here a real attempt is left unanswered.

Putting the parts together raised questions the separate studies could not: which adapter should answer for an attempt
made before an upgrade, whether a missed deadline may hide a request still on its way, and whether a plan added midway
can turn ordinary text into a recipient. `tests/test_framework.py` covers each.

## Limits

- **Tested on fixtures.** No live model, phone, real service or user study. Matching the studies shows that the package
  behaves like them, not that it is reliable in the field. They were written by the same author.
- **It cannot fix a dishonest adapter.** If `lookup` or `idempotent` overstates the truth, duplicates are possible.
- **No exactly-once guarantee.** With a service that offers neither lookups nor repeat protection, it hands off.
- **Conditions can change** between the last look and the action. The lookup afterwards is what catches that.
- **One action at a time, one runtime per journal.** No parallel branches.
- **Cost choice looks one step ahead**, not at the rest of the graph.
- **Committed work is not rechecked later**, and nothing is undone automatically.
- **Power loss** depends on SQLite and the disk. Only killed processes were tested.
- **Python only.** The HiOS iOS app does not use this package.
