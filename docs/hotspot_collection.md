# Hotspot Collection

v1.2 adds a provider-based hotspot collection layer:

```text
Apify / mock / manual
↓
normalize hotspot fields
↓
clean keyword
↓
dedupe by keyword
↓
insert into hotspots
↓
topics generation
↓
content generation
```

`manual` is the default provider and performs no automatic collection. It keeps the existing `/hotspots/seed` workflow available. `mock` is for local tests and demos. `apify` is the optional real collector and is never called unless explicitly selected by config, API query, or the test script's real-call flag.

## Environment Variables

```env
HOTSPOT_PROVIDER=manual
APIFY_API_TOKEN=
APIFY_ACTOR_ID=
APIFY_ACTOR_INPUT_JSON={}
APIFY_DATASET_LIMIT=20
APIFY_REQUEST_TIMEOUT_SECONDS=120
```

Do not commit real Apify tokens. Configure real values in local `.env` or the deployment platform secret/env panel.

Render configuration for the real collector:

```env
HOTSPOT_PROVIDER=apify
APIFY_API_TOKEN=<secret>
APIFY_ACTOR_ID=<actor id>
APIFY_ACTOR_INPUT_JSON=<json string>
APIFY_DATASET_LIMIT=20
APIFY_REQUEST_TIMEOUT_SECONDS=120
```

## API

Mock collection:

```bash
curl -X POST "http://localhost:8000/hotspots/collect?provider=mock&limit=10"
```

Apify collection:

```bash
curl -X POST "http://localhost:8000/hotspots/collect?provider=apify&limit=20"
```

Daily workflow with collection:

```bash
curl -X POST "http://localhost:8000/workflow/run-daily?collect_hotspots=true&hotspot_provider=mock"
```

Use `hotspot_provider=apify` only after Apify config is present.

## Local Provider Checks

Mock provider:

```bash
make hotspots-mock
```

Apify dry run. This initializes the provider but does not call the external API:

```bash
make hotspots-apify-dry
```

Manual real Apify call:

```bash
source .venv/bin/activate
python scripts/test_hotspot_provider.py --provider apify --yes-call-real-api --limit 20
```

Real Apify calls can consume actor run credits and depend on the actor implementation. Keep `--yes-call-real-api` explicit.

## Normalized Fields

Provider output is normalized into:

- `keyword`
- `source`
- `raw_title`
- `raw_text`
- `heat_score`
- `category`
- `emotion_tag`

Items without a usable `keyword` are skipped. Duplicates are skipped by case-insensitive cleaned keyword.

Common Apify field mapping:

- `keyword`: first usable value from `keyword`, `query`, `tag`, `topic`, `title`, `name`, `text`
- `raw_title`: first usable value from `raw_title`, `title`, `caption`, `noteTitle`, `desc`
- `raw_text`: first usable value from `raw_text`, `text`, `description`, `content`, `caption`, `desc`
- `heat_score`: first numeric value from `heat_score`, `heat`, `score`, `likes`, `viewCount`, `views`
- `category`: first usable value from `category`, `type`, `channel`
- `emotion_tag`: first usable value from `emotion_tag`, `emotion`, `sentiment`

## Deduplication

Before insertion, keywords are stripped, hashtag markers are removed, internal whitespace is collapsed, and the value is truncated to 80 characters. The service queries existing `hotspots` rows and skips duplicates by case-insensitive keyword. It also deduplicates within the current provider batch. No schema change or unique constraint is required.

## n8n Integration

Use the optional workflow only when the backend Apify environment variables are configured:

```text
n8n/workflow_daily_with_apify_hotspots.json
```

The workflow calls `/hotspots/collect?provider=apify&limit=20` before `/workflow/run-daily`. The Apify token stays in FastAPI/Render environment variables; it is not stored in n8n workflow JSON.

## Limits

- Apify actor output schemas vary; normalization uses common field names and may need actor-specific tuning.
- This layer only collects hotspots. It does not generate content, publish to Xiaohongshu, call image APIs, or run strategy review by itself.
- n8n should only schedule `/hotspots/collect` and downstream workflow endpoints; business logic stays in FastAPI services.
- Start with public trend lists or public content sources. Avoid complex logged-in scraping targets until compliance, account risk, and actor stability are understood.

## Extending Sources

Add another provider by implementing `HotspotProvider.collect(limit)` and registering it in `app/providers/hotspot_factory.py`. Keep each provider responsible only for external collection and raw normalization. Cross-source dedupe, scoring adjustments, and insertion should remain in `app/services/hotspot_collection_service.py` so the downstream topics/content chain does not care which source produced the hotspot.
