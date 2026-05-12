# Architecture

The project follows four rules:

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
- `app/providers/openai_image.py`: real OpenAI image provider.
- `app/providers/nano_banana.py`: generic HTTP image provider hook.
- `app/providers/local_storage.py`: local filesystem storage.

## Image Provider Layer

`ImageProvider.generate_background(prompt, output_path)` is the stable interface used by `asset_service`.

- `mock`: default local provider. It creates a simple local background and never calls external APIs.
- `openai`: real image provider using the OpenAI SDK. It supports responses with either `b64_json` or `url`.
- `nano_banana`: placeholder provider for a generic HTTP image API.

This provider boundary means n8n does not change when switching image providers. n8n still calls `/workflow/run-daily` or `/assets/generate-cover`; FastAPI decides which provider to use from configuration.

PIL/template code remains responsible for Chinese text layout. Image models should generate clean backgrounds without long Chinese text, because template rendering gives repeatable typography, wrapping, positioning, and compliance control.

## Service Boundaries

Routes in `app/main.py` should stay thin. Business behavior belongs in `app/services`.

`/workflow/run-daily` runs generation, review, and asset creation, but never publishes automatically.
