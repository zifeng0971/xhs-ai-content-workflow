from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.providers.playwright_hotspot import PlaywrightHotspotProvider


def main() -> int:
    parser = argparse.ArgumentParser(description="Test local Playwright public-page hotspot provider.")
    parser.add_argument("--url", action="append", default=[], help="Public URL to fetch. Can be repeated.")
    parser.add_argument("--yes-fetch-public-page", action="store_true", help="Required to launch Playwright and fetch pages.")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    provider = PlaywrightHotspotProvider(get_settings())
    urls = args.url or None
    limit = max(1, min(args.limit, provider.config().max_items))

    if not args.yes_fetch_public_page:
        result = provider.dry_run(urls=urls, limit=limit)
        print("provider: playwright_local")
        print("mode: dry-run")
        print(f"would_fetch: {result['would_fetch']}")
        print(f"invalid_urls: {len(result['invalid_urls'])}")
        print("status: ok")
        return 0

    try:
        records = provider.collect(limit=limit, urls=urls)
    except Exception as exc:
        print("provider: playwright_local")
        print("status: failed")
        print(f"error: {exc}")
        return 1

    normalized = [record for record in records if record.get("keyword")]
    skipped = len(records) - len(normalized)
    print("provider: playwright_local")
    print("mode: fetch-public-page")
    print(f"requested_urls: {len(urls or provider.config().default_urls)}")
    print(f"collected: {len(records)}")
    print(f"normalized: {len(normalized)}")
    print(f"skipped: {skipped}")
    print("status: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
