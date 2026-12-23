# make demo     open the console with throwaway synthetic data
# make test     every test (browser tests are skipped if no browser is installed)
# make eval     rerun the offline rules evaluation and print the comparison
# make bench    time the approval gate on this machine
# make record   re-record the screenshot, video and static replay
PY := .venv/bin/python

.PHONY: demo test eval bench record
demo: .venv/ready
	$(PY) -m console --demo

test: .venv/dev
	$(PY) -m pytest -q

eval: .venv/ready
	$(PY) -m evals.run_eval --classifier rules
	$(PY) -m evals.summary

bench: .venv/ready
	$(PY) -m evals.bench_gate

record: .venv/dev
	$(PY) -m scripts.record_demo

.venv/ready: requirements.txt
	python3 -m venv .venv
	$(PY) -m pip install -q -r requirements.txt
	touch $@

.venv/dev: .venv/ready requirements-dev.txt
	$(PY) -m pip install -q -r requirements-dev.txt
	touch $@
