.PHONY: setup demo eval test dashboard serve fixtures clean

VENV := .venv
BIN := $(VENV)/bin

setup:            ## create venv and install everything
	python3 -m venv $(VENV)
	$(BIN)/pip install -q -e ".[dev,server,tracing]"
	@test -f .env || cp .env.example .env
	@echo "✔ setup done — put your free GEMINI_API_KEY into .env (https://aistudio.google.com/apikey)"

demo:             ## analyze all 7 seeded PRs and build the dashboard
	$(BIN)/release-assistant demo

eval:             ## run the golden-set accuracy evaluation (regression gate)
	$(BIN)/release-assistant eval

test:             ## run unit/e2e tests (offline, fake LLM — no key needed)
	$(BIN)/python -m pytest tests/ -q

dashboard:        ## regenerate dashboard from saved reports
	$(BIN)/release-assistant dashboard

serve:            ## run the webhook server on :8000
	$(BIN)/release-assistant serve

fixtures:         ## regenerate fixture diffs after editing demo/repo or after/ trees
	python3 demo/build_fixtures.py

clean:
	rm -rf reports dashboard/index.html .pytest_cache
