# Deployment

## Local Docker Build

```bash
docker build -t xhs-ai-content-workflow .
```

## Local Docker Run

```bash
docker run --rm -p 8000:8000 \
  -e APP_ENV=production \
  -e APP_BASE_URL=http://localhost:8000 \
  -e IMAGE_PROVIDER=mock \
  -e STORAGE_PROVIDER=local \
  xhs-ai-content-workflow
```

Do not bake `.env` into the image. Pass environment variables through your hosting platform.

You can also test the container shape with the example production template:

```bash
docker run --rm --env-file .env.production.example -p 8000:8000 xhs-ai-content-workflow
```

`.env.production.example` contains placeholders only. It is useful for checking required variable names, not for connecting to real services. Configure real values as platform secrets.

## Environment Variables

Required for full workflow:

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `DEEPSEEK_API_KEY`

Optional providers:

- `IMAGE_PROVIDER=mock|openai|nano_banana`
- `STORAGE_PROVIDER=local|supabase`
- `SUPABASE_STORAGE_BUCKET`
- `OPENAI_API_KEY`
- `OPENAI_IMAGE_MODEL`
- `LOCAL_STORAGE_DIR`
- `FONT_PATH`

## Supabase

Run `sql/001_init_schema.sql` in Supabase SQL Editor before using the workflow. `sql/002_seed_dev_data.sql` is optional development seed data.

If the database already existed before v1.4 hotspot scoring fields, run:

```text
sql/003_add_hotspot_scoring_fields.sql
```

Recommended order:

1. Create a Supabase project.
2. Open SQL Editor.
3. Run `sql/001_init_schema.sql`.
4. For existing projects upgraded from older versions, run `sql/003_add_hotspot_scoring_fields.sql`.
5. Optionally run `sql/002_seed_dev_data.sql` for development data.
6. Set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` as deployment secrets.

## Storage Provider

Local:

```text
STORAGE_PROVIDER=local
LOCAL_STORAGE_DIR=storage
```

Supabase Storage:

```text
STORAGE_PROVIDER=supabase
SUPABASE_STORAGE_BUCKET=your-bucket-name
```

The app does not create buckets automatically. Create the bucket in Supabase first and decide whether it is public. The provider returns a public object URL.

Bucket preparation:

1. Create a bucket in Supabase Storage.
2. Set `SUPABASE_STORAGE_BUCKET` to that bucket name.
3. Use `STORAGE_PROVIDER=supabase` for deployed environments.
4. If the bucket is private, adapt the provider to return signed URLs before exposing assets publicly.

## Railway / Render / Fly.io

General steps:

1. Connect the Git repository or upload the Docker image.
2. Use Python 3.11 or the provided Dockerfile.
3. Set env vars in the platform dashboard; do not upload `.env`.
4. Run the Supabase schema before starting workflow endpoints.
5. Mount persistent storage only if using `STORAGE_PROVIDER=local`.
6. Prefer `STORAGE_PROVIDER=supabase` for hosted deployments so generated assets survive container restarts.
7. Configure health checks against `/health`.
8. After deploy, run `APP_BASE_URL=https://your-app.example.com make deploy-check-prod`.

## Dashboard Exposure

`/dashboard` is a local demo dashboard. Do not expose it publicly without authentication, rate limits, and access controls.

Use `/config/check?mode=production` to verify deployment configuration without returning secret values. It reports missing variable names and warnings such as local storage or mock image provider in production.

For hosted demo deployments, set these in Render or the hosting platform secret/env panel:

```env
DASHBOARD_AUTH_ENABLED=true
DASHBOARD_AUTH_TOKEN=<set in platform secret env>
```

Protected dashboard routes:

- `GET /dashboard`
- `GET /dashboard/summary`
- `GET /dashboard/strategy-memory`
- `GET /dashboard/ready-packages`

Access with either:

```bash
curl -H "Authorization: Bearer your_token" https://your-app.example.com/dashboard/summary
curl "https://your-app.example.com/dashboard?token=your_token"
```

This is demo auth, not a full user system. If the token leaks, rotate `DASHBOARD_AUTH_TOKEN` in the platform environment variables and rebuild.

## n8n Remote Calls

Set n8n `APP_BASE_URL` to the deployed API URL, for example:

```text
APP_BASE_URL=https://your-api.example.com
```

For Docker n8n calling a local host service, use:

```text
APP_BASE_URL=http://host.docker.internal:8000
```

## Health Check

```bash
curl https://your-api.example.com/health
```

Expected:

```json
{"ok": true, "data": {"status": "ok"}, "error": null}
```

## Deployment Smoke Test

The deployment smoke test is read-only. It does not generate content, call LLMs, call image APIs, upload files, or write database rows.

Local:

```bash
make deploy-check
```

Remote production target:

```bash
APP_BASE_URL=https://your-app.example.com make deploy-check-prod
```

If dashboard auth is enabled:

```bash
DASHBOARD_AUTH_TOKEN=your_token APP_BASE_URL=https://your-app.example.com make deploy-check-prod
```

It calls:

- `GET /health`
- `GET /config/check?mode=local|production`
- `GET /dashboard/summary`
- `GET /publish-packages/ready?limit=1`

## Verified Render Deployment

v1.0 deployment was verified on Render with:

- Service URL: `https://xhs-ai-content-workflow.onrender.com`
- Runtime: Dockerfile web service
- Instance: Render Free
- Storage provider: `supabase`
- Image provider: `mock`
- Supabase Storage bucket: `content-assets`

Validated endpoints:

```bash
curl https://xhs-ai-content-workflow.onrender.com/health
curl "https://xhs-ai-content-workflow.onrender.com/config/check?mode=production"
curl https://xhs-ai-content-workflow.onrender.com/dashboard/summary
curl "https://xhs-ai-content-workflow.onrender.com/publish-packages/ready?limit=1"
```

Validated smoke test:

```bash
APP_BASE_URL=https://xhs-ai-content-workflow.onrender.com make deploy-check-prod
```

The production demo intentionally keeps `IMAGE_PROVIDER=mock`, so deploy checks do not call OpenAI Image, Gemini, Nano Banana, DeepSeek, or any content-generation endpoint. Keep dashboard access private or add auth before long-term public exposure.

After enabling Dashboard Auth, use:

```bash
DASHBOARD_AUTH_TOKEN=your_token APP_BASE_URL=https://xhs-ai-content-workflow.onrender.com make deploy-check-prod
```

## Troubleshooting

- Missing Supabase config: verify `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY`.
- Missing bucket: create `SUPABASE_STORAGE_BUCKET` in Supabase Storage.
- Assets disappear after restart: use Supabase Storage or a persistent volume.
- n8n cannot reach API: verify `APP_BASE_URL`, firewall, and Docker networking.
- Image generation fails: use `IMAGE_PROVIDER=mock` to isolate provider issues.
- Dashboard returns 401: pass `DASHBOARD_AUTH_TOKEN` locally or use `--dashboard-token`.
