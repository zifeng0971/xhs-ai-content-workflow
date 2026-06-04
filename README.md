# AI Content Workflow

Turn trend signals into interactive quiz products with a staged AI workflow.

This project demonstrates an end-to-end Xiaohongshu-style content workflow: hotspot intake, quiz product generation, quality review, access-code fulfillment, quiz sessions, result pages, and organic note copy. It is built as a local product/engineering demo, with provider boundaries for real services when needed.

## Product Preview

The current demo focuses on AI-generated personality and social quizzes. The dashboard is the operator view; the quiz result page is the user-facing output.

### Dashboard

![Dashboard demo](docs/images/dashboard-demo.png)

### Quiz Result

![Quiz result demo](docs/images/quiz-demo.png)

## Demo Flow

```text
Hotspots -> Topic decision -> Quiz generation -> Quality review -> Access code -> Session result
```

The local dashboard supports the full walkthrough:

- Hotspots: trending topics collected from mock/manual/MediaCrawler sources
- Topic decision agent: selects a specific social, family, relationship, workplace, or interpersonal angle
- Quiz Products: generated tests with questions, dimensions, profiles, and XHS notes
- Generation Jobs: model, mode, elapsed time, progress, success, failure, or timeout state
- Sessions: user attempts and latest result links
- Access Codes: simple fulfillment flow for protected quizzes
- Supabase/local store status: real database first, local JSON fallback for demos

## What It Does

1. Collect or seed trending topics.
2. Score and filter topics for quiz-product potential.
3. Use a pre-generation decision agent to choose a more clickable, user-facing angle.
4. Generate a complete quiz product: title, questions, scoring dimensions, profiles, result copy, and XHS notes.
5. Run a post-generation quality critic and repair pass when the output is awkward or too generic.
6. Persist the product in Supabase, or fall back to local JSON storage when Supabase is unavailable.
7. Let users take the quiz and view a mobile result page.
8. Track products, jobs, sessions, and access codes in the dashboard.

## Architecture

```mermaid
flowchart LR
  A["Hotspot Sources<br/>mock / manual / MediaCrawler"] --> B["Hotspot Scoring"]
  B --> C["Topic Decision Agent"]
  C --> D["AI Quiz Generation"]
  D --> E["Quality Critic + Repair"]
  E --> F["Quiz Product<br/>questions + profiles + dimensions"]
  F --> G["Supabase or Local Store"]
  G --> H["Access Code Fulfillment"]
  H --> I["User Quiz Session"]
  I --> J["Result Page"]
  F --> K["XHS Note Copy"]
  G --> L["Dashboard"]
```

## Key Features

- **Staged quiz generation**: topic decision, content generation, quality critique, repair, and persistence.
- **Result-page experience**: mobile-oriented quiz result cards, radar chart, profile interpretation, and usage guide.
- **Demo dashboard**: lightweight operator dashboard for project demos and GitHub screenshots.
- **Access-code flow**: protected quiz entry with generated access codes.
- **Interactive quiz pages**: landing, question flow, progress bar, and result pages.
- **XHS note generation**: organic Xiaohongshu note drafts with low-key product hints instead of hard-sell CTAs.
- **Provider-based design**: local defaults, with optional DeepSeek, Supabase, OpenAI image provider, and MediaCrawler integration.
- **Supabase fallback**: local JSON store keeps demos usable when Supabase is missing or slow.
- **Test coverage**: pytest suite covering workflow logic, dashboard rendering, quiz engine, config validation, and providers.

## Tech Stack

- Python 3.11
- FastAPI
- Supabase REST API
- DeepSeek-compatible chat completion API
- Local/mock storage and image providers
- Server-rendered HTML/CSS/JS dashboard
- pytest
- Optional n8n workflow files for scheduled orchestration

## Repository Structure

```text
app/
  main.py                         FastAPI routes
  services/
    dashboard_service.py          local demo dashboard
    quiz_generation_runner.py     async generation jobs
    quiz_product_generator.py     quiz product generation pipeline
    quiz_product_service.py       product/session/access-code helpers
    local_quiz_store.py           local JSON fallback for demo products
    quiz_agents/                  prompt-driven generation agents
scripts/
  dev_server.py                   local dashboard server
  seed_demo_data.py               seed dashboard demo data
  seed_demo_quiz.py               seed stable demo quiz
  seed_three_demo_quizzes.py      generate multiple demo quiz products
sql/
  001_init_schema.sql             Supabase schema
docs/
  architecture.md
  demo_walkthrough.md
  deployment.md
  local_setup.md
n8n/
  workflow_daily_content_pipeline.json
tests/
  pytest test suite
```

## Local Setup

```bash
git clone git@github.com:zifeng0971/xhs-ai-content-workflow.git
cd xhs-ai-content-workflow

python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create local environment config:

```bash
cp .env.example .env
```

Recommended local demo defaults:

```env
APP_ENV=local
APP_BASE_URL=http://127.0.0.1:8000
IMAGE_PROVIDER=mock
STORAGE_PROVIDER=local
LOCAL_STORAGE_DIR=storage
HOTSPOT_PROVIDER=manual
```

Real LLM/database workflows require Supabase and DeepSeek-compatible API configuration. Do not commit `.env`.

## Run The Dashboard

```bash
python scripts/dev_server.py --kill-existing
```

Open:

```text
http://127.0.0.1:8001/dashboard
```

Optional seed commands:

```bash
source .venv/bin/activate
python scripts/seed_demo_data.py --skip-llm
python scripts/seed_demo_quiz.py --base-url http://127.0.0.1:8001
```

Generate a new quiz product from the dashboard:

1. Open `/dashboard`.
2. Choose **Preview** for faster generation or **Final** for higher-quality generation.
3. Click **Generate Next Quiz**.
4. Wait for the generation job to finish.
5. Open the latest quiz product or preview the latest result page.

## Generation Modes

```text
Preview: faster, lower cost, useful for dashboard demos and prompt iteration
Final: slower, stronger model path, includes stricter quality review and repair
```

The job card shows model, elapsed time, progress, and mode. If Supabase is unavailable, generated products can still be stored locally and displayed in the dashboard.

## Run Tests

```bash
source .venv/bin/activate
pytest -q
```

Current local verification:

```text
177 passed, 2 warnings
```

The warnings are pytest collection warnings for Pydantic model classes named `TestQuestion` and `TestResult`; they do not indicate failing tests.

## Useful Commands

```bash
make install          # create .venv and install dependencies
make run              # run FastAPI on port 8000
make dashboard        # start local dashboard helper
make test             # run pytest
make check            # py_compile + pytest
make demo             # seed demo workflow data
make smoke            # local API smoke test
```

## API Highlights

```text
GET  /health
GET  /dashboard
GET  /dashboard/summary
POST /dashboard/api/quiz-generation/start
GET  /dashboard/api/quiz-generation/{job_id}
POST /dashboard/quiz-products/{quiz_product_id}/access-code
GET  /quiz/{slug}
POST /quiz/{slug}/start
GET  /quiz/{slug}/take
POST /quiz/{slug}/submit
GET  /quiz/result/{session_id}
```

Interactive API docs are available locally at:

```text
http://127.0.0.1:8001/docs
```

## Environment Notes

The project supports mock/local providers so the demo can run without paid APIs:

- `IMAGE_PROVIDER=mock`
- `STORAGE_PROVIDER=local`
- `HOTSPOT_PROVIDER=manual`

Optional real integrations:

- Supabase database and storage
- DeepSeek-compatible LLM generation
- OpenAI image provider
- MediaCrawler Xiaohongshu hotspot collection
- n8n scheduled workflow

Never commit API keys, dashboard tokens, Supabase service keys, or `.env` files.

## Docs

- [Architecture](docs/architecture.md)
- [Demo Walkthrough](docs/demo_walkthrough.md)
- [Local Setup](docs/local_setup.md)
- [Deployment](docs/deployment.md)
- [Hotspot Collection](docs/hotspot_collection.md)
- [n8n Workflow](n8n/README.md)

## Project Status

This is a personal AI workflow demo project. It is built to demonstrate:

- AI-assisted product/content generation
- agent-like staged workflow design
- API-first backend engineering
- provider abstraction for local and real services
- dashboard and interactive product UX
- testable workflow logic

It is not intended to automatically publish to Xiaohongshu. Publishing remains a manual review step for platform compliance and content quality.
