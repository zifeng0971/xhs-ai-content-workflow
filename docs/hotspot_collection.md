# Hotspot Collection

MediaCrawler is the XHS upstream collector. The local flow is:

```text
MediaCrawler XHS output
↓
raw_hotspots
↓
rule-based normalize/dedupe/score
↓
hotspots
↓
topics
↓
content_packages
↓
dashboard
```

## Environment

```env
HOTSPOT_PROVIDER=manual
MEDIACRAWLER_ENABLED=true
MEDIACRAWLER_PROJECT_DIR=external/MediaCrawler
MEDIACRAWLER_OUTPUT_DIR=data/mediacrawler/xhs
MEDIACRAWLER_PLATFORM=xhs
MEDIACRAWLER_CRAWL_TYPE=search
MEDIACRAWLER_LOGIN_TYPE=qrcode
MEDIACRAWLER_SAVE_OPTION=json
MEDIACRAWLER_MAX_ITEMS=30
MEDIACRAWLER_INGEST_API_TOKEN=
HOTSPOT_SOURCE_WEIGHTS_JSON={"mock":1.0,"manual":0.8,"playwright_local":1.0,"mediacrawler_xhs":1.0}
```

Run these migrations in Supabase:

```text
sql/003_add_hotspot_scoring_fields.sql
sql/004_create_raw_hotspots.sql
```

## MediaCrawler Setup

```bash
git clone https://github.com/NanmiCoder/MediaCrawler.git external/MediaCrawler
cd external/MediaCrawler
uv sync
uv run playwright install
```

Use QR login and do not automate posting, liking, commenting, following, or saving:

```bash
source .venv/bin/activate
python scripts/run_mediacrawler_xhs_collect.py --keywords "恋爱测试,MBTI,原生家庭,职场人格,宠物人格,两性关系"
```

If QR login, captcha, slider verification, or a risk-control page appears, complete it manually in the browser.

## Import

Dry-run parses the first records and does not write to the database:

```bash
python scripts/import_mediacrawler_xhs_output.py \
  --file data/mediacrawler/xhs/xhs_search_恋爱测试.json \
  --dry-run \
  --limit 20
```

Push writes to `raw_hotspots`, creates scored `hotspots`, and skips duplicate `dedupe_key` values:

```bash
python scripts/import_mediacrawler_xhs_output.py \
  --file data/mediacrawler/xhs/xhs_search_恋爱测试.json \
  --push \
  --api-base-url http://localhost:8000 \
  --token "$MEDIACRAWLER_INGEST_API_TOKEN"
```

## Dashboard

Open `http://localhost:8000/dashboard` and check:

- `Latest Raw Hotspots`
- `provider=mediacrawler_xhs`
- title, author, source URL, score, collected time, and raw payload preview
- related scored hotspot status
