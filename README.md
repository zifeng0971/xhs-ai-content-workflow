# AI Content Workflow

Generate interactive quiz products from trending topics with an AI workflow.

This is a demo project that turns Xiaohongshu-style trend signals into complete quiz products: topic selection, AI quiz generation, access-code fulfillment, quiz sessions, result pages, and share-ready note copy. The goal is to show an end-to-end AI content production workflow, not a production enterprise dashboard.

## Demo

```text
Hotspots -> Quiz generation -> Access code -> Session result
```

The local dashboard is designed for README screenshots and project walkthroughs:

- Hotspots: trending topics collected from mock/manual/MediaCrawler sources
- Quiz Products: AI-generated interactive quiz products
- Generation Jobs: current generation status and model progress
- Sessions: user quiz attempts
- Access Codes: simple fulfillment flow for protected quizzes

## Screenshots

### Dashboard

![Dashboard demo](docs/images/dashboard-demo.png)

### Quiz Product

![Quiz product demo](docs/images/quiz-demo.png)

## What It Does

1. Collects or seeds trending topics.
2. Scores and filters topics for quiz-product potential.
3. Generates a complete quiz product with questions, dimensions, and result profiles.
4. Creates access codes and fulfillment copy.
5. Lets users take the quiz and see a generated result page.
6. Produces Xiaohongshu-style note copy for organic sharing.
7. Tracks sessions and product metadata in a local dashboard.

## Architecture

```mermaid
flowchart LR
  A["Hotspot Sources<br/>mock / manual / MediaCrawler"] --> B["Hotspot Scoring"]
  B --> C["AI Quiz Generation"]
  C --> D["Quiz Product<br/>questions + profiles + dimensions"]
  D --> E["Access Code Fulfillment"]
  E --> F["User Quiz Session"]
  F --> G["Result Page"]
  D --> H["XHS Note Copy"]
  G --> I["Dashboard Metrics"]
```

## Key Features

- **AI quiz product generation**: generates titles, questions, scoring dimensions, result profiles, and share copy.
- **Demo dashboard**: lightweight dashboard for project demos and GitHub screenshots.
- **Access-code flow**: protected quiz entry with generated access codes.
- **Interactive quiz pages**: landing, question flow, progress bar, and result pages.
- **XHS note copy generation**: outputs normal Xiaohongshu-style note content with a low-key link hint.
- **Provider-based design**: mock/local defaults, with optional DeepSeek, Supabase, OpenAI image provider, and MediaCrawler integration.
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

## Run The Demo Dashboard

```bash
python scripts/dev_server.py --kill-existing
```

Open:

```text
http://127.0.0.1:8001/dashboard
```

Seed demo data:

```bash
source .venv/bin/activate
python scripts/seed_demo_data.py --skip-llm
python scripts/seed_demo_quiz.py --base-url http://127.0.0.1:8001
```

Generate a new quiz product from the dashboard:

1. Open `/dashboard`.
2. Click **Generate Next Quiz**.
3. Wait for the job to finish.
4. The dashboard refreshes to the latest generated quiz product.

## Run Tests

```bash
source .venv/bin/activate
pytest -q
```

Current local verification:

```text
153 passed, 2 warnings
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
