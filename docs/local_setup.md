# Local Setup

Recommended Python version: 3.11.

This repo includes:

```text
.python-version -> 3.11.9
```

If your machine does not have Python 3.11 or 3.12, install it first. Do not use a `/tmp` temporary virtual environment to hide a broken local Python setup.

## Verify Python

```bash
python3 --version
```

Expected:

```text
Python 3.11.x
```

or:

```text
Python 3.12.x
```

## Create Project Virtual Environment

```bash
cd xhs-ai-content-workflow
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Configure Environment

```bash
cp .env.example .env
```

For local asset generation, keep:

```env
IMAGE_PROVIDER=mock
```

For real topic/content generation, configure Supabase and DeepSeek values in `.env`.

## Run API

```bash
uvicorn app.main:app --reload --port 8000
```

## Verify Health

```bash
curl http://localhost:8000/health
```

Expected shape:

```json
{"ok": true, "data": {"status": "ok"}, "error": null}
```
