# Standard-library Python only. No network, no keys, no Swift/Xcode needed for these targets.
PYTHON ?= python3
OUT ?= out
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: all test framework demo reproduce verify figure paper clean

all: test framework verify

## test: run the four unit-test suites (8 pilot, 15 expanded, 9 device-contract, 23 harness)
test:
	$(PYTHON) -m unittest discover -s experiments -v
	$(PYTHON) -m unittest discover -s experiments/expanded -v
	$(PYTHON) -m unittest discover -s experiments/device_contract -v
	$(PYTHON) -m unittest discover -s experiments/real_models -v

## framework: test the hios package, including against the committed results of all three studies (~20 s)
framework:
	$(PYTHON) -m unittest discover -s tests -t . -v

## demo: offline, crash and recovery with the hios package (a few seconds)
demo:
	$(PYTHON) -m hios demo

## reproduce: regenerate pilot, expanded study, device contract and mutation check into out/ (~20-30 s)
reproduce:
	rm -rf $(OUT)
	$(PYTHON) experiments/recovery.py --out $(OUT)/pilot
	$(PYTHON) experiments/analyze.py --out $(OUT)/pilot
	$(PYTHON) experiments/expanded/recovery.py --out $(OUT)/expanded
	$(PYTHON) experiments/expanded/analyze.py --out $(OUT)/expanded
	$(PYTHON) experiments/device_contract/runtime.py --out $(OUT)/device_contract
	$(PYTHON) experiments/device_contract/analyze.py --out $(OUT)/device_contract
	$(PYTHON) experiments/device_contract/mutate.py --out $(OUT)/mutation

## verify: regenerate everything, then diff against the committed results (never overwrites them)
verify: reproduce
	$(PYTHON) tools/verify.py --out $(OUT)

## figure: redraw docs/budget.svg from the committed budget-summary.csv
figure:
	$(PYTHON) tools/plot_budget.py

## paper: build the PDF from paper/ with latexmk into out/paper (needs a TeX installation)
paper:
	mkdir -p $(OUT)/paper
	cd paper && latexmk -pdf -interaction=nonstopmode -halt-on-error -outdir=../$(OUT)/paper main.tex

## clean: remove generated outputs, caches and LaTeX byproducts
clean:
	rm -rf $(OUT)
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
	find . -name '*.pyc' -delete
	cd paper && rm -f *.aux *.bbl *.blg *.log *.out *.toc *.fls *.fdb_latexmk *.synctex.gz
