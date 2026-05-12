# Architecture

v0.2 follows four rules:

- API-first: FastAPI owns workflow behavior and state transitions.
- Provider-replaceable: LLM, image, and storage integrations sit behind provider classes.
- n8n as scheduler only: n8n triggers API calls and notifies humans.
- Database state driven: rows move through explicit statuses.

## State Transitions

- `hotspots`: `new` -> `processed`
- `topics`: `ready_to_generate` -> `generated`
- `content_packages`: `pending_review` -> `approved_for_asset` -> `asset_created`
- `assets`: `created`
- `posts`: `manual_pending` until a human publishes and records the URL

## Provider Boundaries

- `app/providers/deepseek.py`: primary v0.2 text JSON provider.
- `app/providers/gemini.py`: reserved for later strategy reasoning.
- `app/providers/mock_image.py`: local image provider that never calls external APIs.
- `app/providers/openai_image.py`: real image provider hook.
- `app/providers/nano_banana.py`: generic HTTP image provider hook.
- `app/providers/local_storage.py`: local filesystem storage.

## Service Boundaries

Routes in `app/main.py` should stay thin. Business behavior belongs in `app/services`.

`/workflow/run-daily` runs generation, review, and asset creation, but never publishes automatically.
