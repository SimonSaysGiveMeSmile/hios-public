# Contributing

Bug reports, failed reproductions and counterexamples are all welcome as [issues](https://github.com/SimonSaysGiveMeSmile/hios-public/issues).
The most useful report is a service behaviour the framework handles wrongly: a sequence of request, answer and lookup
that ends in a duplicate or a false "complete".

- `make test verify` checks the paper's results. `make framework` checks the `hios` package. Both need only Python.
- Files under `experiments/` and `paper/` belong to report v0.7.1. Please do not change them. New studies go in a new folder.
- The package has no dependencies and supports Python 3.9 and later.
- A change to recovery or admission needs a test that fails without it.
- State what a result does not show next to the result.
