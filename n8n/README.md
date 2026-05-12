# n8n Integration

n8n should only schedule and notify. Keep business logic inside FastAPI services.

Recommended workflow:

- `n8n/workflow_daily_content_pipeline.json`
- `n8n/workflow_daily_content_pipeline.md`

Recommended minimal workflow:

```text
Schedule Trigger
↓
HTTP Request GET /health
↓
HTTP Request POST /workflow/run-daily
↓
HTTP Request GET /publish-packages/ready
↓
Notify human reviewer
```

FastAPI URL:

- Local n8n install: `http://localhost:8000`
- n8n Docker: `http://host.docker.internal:8000`
- Remote server: your public or private API address

Set `APP_BASE_URL` in the n8n environment when possible. If your n8n version does not resolve `{{ $env.APP_BASE_URL }}` as expected, edit the imported HTTP Request node URLs manually.

Do not implement topic generation, compliance rules, asset logic, metrics scoring, or strategy logic inside n8n. n8n should call the API and route results to a human review channel.

FastAPI owns:

- topic generation
- content generation
- compliance review
- asset generation
- metrics scoring
- strategy memory updates

n8n owns:

- schedule trigger
- HTTP calls
- retry/notification routing
- human review notification
