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

## Quiz Generation Architecture

```mermaid
flowchart TD
  A["Dashboard generate action"] --> B["Generation job runner"]
  B --> C["Topic decision agent"]
  C --> D["Quiz product generator"]
  D --> E["Question writer"]
  D --> F["Profile writer"]
  D --> G["XHS note writer"]
  D --> H["Quality critic"]
  H --> I{"quality pass?"}
  I -- "repair needed" --> D
  I -- "accepted" --> J["Quiz product service"]
  J --> K{"Supabase available?"}
  K -- "yes" --> L["Supabase tables"]
  K -- "no" --> M["local quiz store JSON"]
  L --> N["Dashboard + quiz page"]
  M --> N
```

Final-mode quiz generation now has two quality gates around the core content generator:

- Pre-generation topic decision chooses a specific, user-facing angle before prompts are written. The goal is to avoid generic or awkward themes and push the model toward social, family, relationship, workplace, interpersonal, pet, and other naturally shareable angles.
- Post-generation quality critic checks topic appeal, question quality, profile coherence, Xiaohongshu tone, and obvious weirdness from the user's point of view. If repair is needed, the generator gets compact revision guidance instead of restarting blindly.

The dashboard job runner reports staged progress and degrades expensive review steps before the entire job times out. Persisted quiz products prefer Supabase, but `local_quiz_store` keeps demo generation usable when Supabase credentials, schema cache, or network access are unavailable.

## Feedback Loop

```mermaid
flowchart TD
  A["metrics insert"] --> B["rate calculation"]
  B --> C["content_score"]
  C --> D["strategy review"]
  D --> E["strategy_memory"]
  D --> F["next_topics"]
  E --> G["strategy context"]
  F --> H["topics ready_to_generate"]
  G --> I["topic/content generation prompts"]
```

`metrics_service` calculates engagement and conversion rates, then stores `content_score`. `strategy_service` reads recent metrics, posts, and content packages, creates structured strategy memory, and writes next topics back to the `topics` table.

Strategy memory types:

- `title_pattern`: high-performing title or hook pattern.
- `avoid_word`: words or framing to avoid; stored with negative score.
- `prompt_update`: compact prompt guidance for future generation.
- `winning_topic`: topic direction supported by performance evidence.
- `losing_topic`: topic direction to treat cautiously; stored with negative score.

Topic and content generation read recent strategy memory through `get_strategy_context()`. The context is intentionally short so prompts stay stable and do not become a long report.

## Dashboard Layer

The dashboard is a local demo layer exposed by FastAPI:

- `GET /dashboard`: simple HTML page.
- `GET /dashboard/summary`: counts, latest content, metrics, strategy memory, ready package counts, and next topic counts.
- `GET /dashboard/strategy-memory`: recent strategy memory rows.
- `GET /dashboard/ready-packages`: human-in-the-loop publishing queue.

This layer is intentionally lightweight. It is for local debugging, demos, and project review, not a public production UI.

## Demo Data Flow

```mermaid
flowchart TD
  A["make demo"] --> B["seed hotspots"]
  B --> C["generate topics/content"]
  C --> D["review + mock assets"]
  D --> E["ready publish packages"]
  E --> F["insert mock metrics"]
  F --> G["feedback loop"]
  G --> H["dashboard"]
```

If LLM credentials are unavailable, `scripts/seed_demo_data.py --skip-llm` still demonstrates metrics, strategy memory, and dashboard wiring.

## Human-In-The-Loop Publishing Queue

The system creates ready publish packages, but does not publish to Xiaohongshu automatically. A human reviews title, caption, hashtags, assets, and compliance notes before any external posting.

## Why Dashboard Before Gemini

The dashboard makes the feedback loop observable before adding a real strategy model. This keeps provider changes measurable: once Gemini is added, the team can compare strategy memory, next topics, and content scores against the existing mock baseline.

## Storage Layer

```mermaid
flowchart LR
  A["image provider"] --> B["PIL template renderer"]
  B --> C["storage provider"]
  C --> D["assets.image_url"]
  D --> E["dashboard"]
  D --> F["publish package"]
```

Storage providers:

- `local`: saves files under `LOCAL_STORAGE_DIR` and returns `/storage/...` paths served by FastAPI.
- `supabase`: uploads files to `SUPABASE_STORAGE_BUCKET` and returns a public object URL.

The storage provider is selected by `STORAGE_PROVIDER`. Local remains the default for development and demo flows.

## Deployment Layer

The Dockerfile runs the same FastAPI app with Python 3.11 and `uvicorn app.main:app --host 0.0.0.0 --port 8000`. `.env`, `.venv`, `.git`, generated storage files, caches, and logs are excluded by `.dockerignore`.

Hosted deployments should prefer Supabase Storage or another persistent object store, because local container files may disappear on restart.
