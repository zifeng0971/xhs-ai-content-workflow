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
HOTSPOT_SOURCE_WEIGHTS_JSON={"mock":1.0,"apify":1.0,"manual":0.8}
HOTSPOT_MIN_SCORE=0
HOTSPOT_DEDUPE_SIMILARITY_THRESHOLD=0.85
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

Multi-source aggregation with scoring:

```bash
curl -X POST "http://localhost:8000/hotspots/aggregate?sources=mock&limit=10"
curl -X POST "http://localhost:8000/hotspots/aggregate?sources=mock,apify&limit=20&min_score=60"
curl -X POST "http://localhost:8000/workflow/run-daily?aggregate_hotspots=true&hotspot_sources=mock&hotspot_min_score=50"
```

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

Aggregation dry-runs do not write to the database and do not call Apify:

```bash
make hotspots-aggregate-mock
make hotspots-aggregate-dry
```

## Normalized Fields

Provider output is normalized into:

- `keyword`
- `source`
- `raw_title`
- `raw_text`
- `heat_score` as the original provider trend/heat signal
- `final_hotspot_score` as the normalized usefulness score
- `score_breakdown`
- `score_reasons`
- `source_count`
- `source_detail`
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

Aggregation also merges duplicate keywords across sources. The merged row keeps the highest `final_hotspot_score`, combines `source` values such as `mock,apify`, and joins short `raw_text` summaries.

`HOTSPOT_DEDUPE_SIMILARITY_THRESHOLD` is reserved for future fuzzy matching. v1.3 uses exact cleaned keyword matching only.

## Hotspot Scoring

v1.3 adds rule-based scoring in `app/services/hotspot_scoring_service.py`.

Signals:

- `trend_score`: normalizes `heat_score` to 0-100; defaults to 50 when missing.
- `emotion_score`: boosts emotional psychology terms such as 恋爱、焦虑、高敏感、回避型、依恋、原生家庭、内耗、人格、情绪、社交.
- `testability_score`: boosts terms that can become tests, types, levels, tendencies, modes, relationships, MBTI, attachment, and sensitivity.
- `commercial_score`: boosts low-price paid-content terms such as 恋爱、关系、人格、情绪、原生家庭、吸引力、复合、暧昧.

Formula:

```text
final_hotspot_score =
0.35 * trend_score
+ 0.25 * emotion_score
+ 0.25 * testability_score
+ 0.15 * commercial_score
```

The final score is multiplied by `HOTSPOT_SOURCE_WEIGHTS_JSON` and clamped to 0-100. `HOTSPOT_MIN_SCORE` or the `min_score` query parameter filters low-quality candidates before insert.

v1.4 stores scores in dedicated fields:

- `heat_score`: original provider heat/trend signal.
- `final_hotspot_score`: final rule-based usefulness score.
- `score_breakdown`: component score object.
- `score_reasons`: array of scoring reasons.
- `source_count`: number of merged sources.
- `source_detail`: merged source metadata, weights, and duplicate count.

Existing Supabase databases must run:

```text
sql/003_add_hotspot_scoring_fields.sql
```

## Collect vs Aggregate

Use `/hotspots/collect` when validating one source or actor output. Use `/hotspots/aggregate` for production-like workflows because it merges multiple sources, applies source weights, scores candidates, filters weak topics, and inserts the highest quality hotspots first.

Recommended flow:

```text
Apify/mock sources
↓
aggregation and scoring
↓
hotspots
↓
topics
↓
content
```

## n8n Integration

Use the optional workflow only when the backend Apify environment variables are configured:

```text
n8n/workflow_daily_with_apify_hotspots.json
```

The workflow calls `/hotspots/collect?provider=apify&limit=20` before `/workflow/run-daily`. The Apify token stays in FastAPI/Render environment variables; it is not stored in n8n workflow JSON.

Recommended aggregation workflow:

```text
n8n/workflow_daily_with_hotspot_aggregation.json
```

This workflow calls `/hotspots/aggregate?sources=mock,apify&limit=20&min_score=60` before the regular daily workflow. n8n still only schedules API calls.

## Limits

- Apify actor output schemas vary; normalization uses common field names and may need actor-specific tuning.
- This layer only collects hotspots. It does not generate content, publish to Xiaohongshu, call image APIs, or run strategy review by itself.
- n8n should only schedule `/hotspots/collect` and downstream workflow endpoints; business logic stays in FastAPI services.
- Start with public trend lists or public content sources. Avoid complex logged-in scraping targets until compliance, account risk, and actor stability are understood.
- Rule-based scoring is intentionally simple. It cannot understand nuanced cultural context, content safety risk, or semantic novelty as well as an LLM review could.
- Future Gemini/LLM scoring can add deeper semantic scoring, but should keep the current rule-based scorer as a fallback.

## Extending Sources

Add another provider by implementing `HotspotProvider.collect(limit)` and registering it in `app/providers/hotspot_factory.py`. Keep each provider responsible only for external collection and raw normalization. Cross-source dedupe, scoring adjustments, and insertion should remain in `app/services/hotspot_collection_service.py` so the downstream topics/content chain does not care which source produced the hotspot.
