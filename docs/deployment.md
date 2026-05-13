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

## Railway / Render / Fly.io

- Use Python 3.11 or the provided Dockerfile.
- Set env vars in the platform dashboard.
- Mount persistent storage only if using `STORAGE_PROVIDER=local`.
- Prefer `STORAGE_PROVIDER=supabase` for hosted deployments so generated assets survive container restarts.
- Configure health checks against `/health`.

## Dashboard Exposure

`/dashboard` is a local demo dashboard. Do not expose it publicly without authentication, rate limits, and access controls.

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

## Troubleshooting

- Missing Supabase config: verify `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY`.
- Missing bucket: create `SUPABASE_STORAGE_BUCKET` in Supabase Storage.
- Assets disappear after restart: use Supabase Storage or a persistent volume.
- n8n cannot reach API: verify `APP_BASE_URL`, firewall, and Docker networking.
- Image generation fails: use `IMAGE_PROVIDER=mock` to isolate provider issues.
