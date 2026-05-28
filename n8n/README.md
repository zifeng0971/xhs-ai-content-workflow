# n8n Integration

n8n should only schedule and notify. Keep business logic inside FastAPI services.

Recommended workflow:

- `n8n/workflow_daily_content_pipeline.json`
- `n8n/workflow_daily_content_pipeline.md`
- Optional MediaCrawler hotspot workflow: `n8n/workflow_daily_with_hotspot_aggregation.json`
- Optional hotspot aggregation workflow: `n8n/workflow_daily_with_hotspot_aggregation.json`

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

## Optional MediaCrawler Hotspot Source

MediaCrawler can be used as an optional upstream hotspot collector. Keep the scraping configuration and API token in the FastAPI deployment environment, not inside n8n.

Optional workflow:

```text
Schedule Trigger
↓
HTTP Request POST /hotspots/collect?provider=mediacrawler_xhs&limit=20
↓
HTTP Request POST /workflow/run-daily
↓
HTTP Request GET /publish-packages/ready
↓
Notify human reviewer
```

n8n still does not clean, dedupe, score, generate, review, or publish content. It only schedules API calls.

## Optional Hotspot Aggregation

`/hotspots/collect` is for single-source collection. `/hotspots/aggregate` is for multi-source collection, dedupe, rule-based scoring, score filtering, and hotspot insertion.

Recommended production workflow:

```text
Schedule Trigger
↓
HTTP Request POST /hotspots/aggregate?sources=mock,mediacrawler_xhs&limit=20&min_score=60
↓
HTTP Request POST /workflow/run-daily
↓
HTTP Request GET /publish-packages/ready
↓
Notify human reviewer
```

Use `n8n/workflow_daily_with_hotspot_aggregation.json` when the backend environment is ready. MediaCrawler tokens remain backend environment variables; n8n still only schedules API calls and routes the human review notification.
