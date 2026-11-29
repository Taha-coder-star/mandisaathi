PYTHON ?= python

# Gate G3 (task 13.4): `make results` regenerates every results CSV identically from the commit.
# Each recipe is one python command, so Windows without make can run the same line directly.
.PHONY: results
results:
	$(PYTHON) -m scripts.score_e2 --out results
	$(PYTHON) -m scripts.score_e3 --out results
	$(PYTHON) -m scripts.score_f3_baselines --out results
	$(PYTHON) -m scripts.score_e5 --out results
	$(PYTHON) -m scripts.score_e4_power --out results
	$(PYTHON) -m scripts.score_e4 --out results
