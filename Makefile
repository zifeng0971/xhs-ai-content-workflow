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

seed-metrics:
	. .venv/bin/activate && python scripts/seed_mock_metrics.py

feedback:
	. .venv/bin/activate && python scripts/run_daily_workflow.py --with-feedback

demo:
	. .venv/bin/activate && python scripts/seed_demo_data.py

dashboard:
	@echo "Start API with: make run"
	@echo "Then open: http://localhost:8000/dashboard"

image-mock:
	. .venv/bin/activate && python scripts/test_image_provider.py --provider mock

image-openai-dry:
	. .venv/bin/activate && python scripts/test_image_provider.py --provider openai

storage-local:
	. .venv/bin/activate && python scripts/test_storage_provider.py --provider local

storage-supabase-dry:
	. .venv/bin/activate && python scripts/test_storage_provider.py --provider supabase

hotspots-mock:
	. .venv/bin/activate && python scripts/test_hotspot_provider.py --provider mock

hotspots-mediacrawler-dry:
	. .venv/bin/activate && python scripts/test_hotspot_provider.py --provider mediacrawler_xhs

hotspots-aggregate-mock:
	. .venv/bin/activate && python scripts/test_hotspot_aggregation.py --sources mock --limit 10

hotspots-aggregate-dry:
	. .venv/bin/activate && python scripts/test_hotspot_aggregation.py --sources mock,mediacrawler_xhs --limit 20 --min-score 60

mediacrawler-collect:
	. .venv/bin/activate && python scripts/run_mediacrawler_xhs_collect.py

hotspots-playwright-dry:
	. .venv/bin/activate && python scripts/test_playwright_hotspot_provider.py

hotspots-playwright-example:
	. .venv/bin/activate && PLAYWRIGHT_ALLOWED_DOMAINS_JSON='["example.com"]' python scripts/test_playwright_hotspot_provider.py --url "https://example.com" --yes-fetch-public-page --limit 5

real-readiness:
	. .venv/bin/activate && python scripts/check_real_api_readiness.py

real-e2e:
	. .venv/bin/activate && python scripts/run_real_e2e_trial.py --yes-call-real-api --limit 3

deploy-check:
	. .venv/bin/activate && python scripts/deployment_smoke_test.py --mode local

deploy-check-prod:
	. .venv/bin/activate && python scripts/deployment_smoke_test.py --mode production

check:
	. .venv/bin/activate && python -m py_compile app/*.py scripts/*.py && pytest -q
