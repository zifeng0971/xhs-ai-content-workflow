install:
	python3.11 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt

run:
	. .venv/bin/activate && uvicorn app.main:app --reload --port 8000

test:
	. .venv/bin/activate && pytest -q

smoke:
	. .venv/bin/activate && python scripts/run_local_smoke_test.py

workflow:
	. .venv/bin/activate && python scripts/run_daily_workflow.py

check:
	. .venv/bin/activate && python -m py_compile app/*.py scripts/*.py && pytest -q
