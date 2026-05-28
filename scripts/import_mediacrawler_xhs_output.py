from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.providers.mediacrawler_xhs import PROVIDER, SOURCE_PLATFORM, parse_mediacrawler_file


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import MediaCrawler XHS output into raw_hotspots.")
    parser.add_argument("--file", required=True, help="MediaCrawler json/jsonl/csv output file.")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true", help="Print parsed items without writing.")
    parser.add_argument("--push", action="store_true", help="Push parsed items to FastAPI.")
    parser.add_argument("--api-base-url", default=os.getenv("APP_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--token", default=os.getenv("MEDIACRAWLER_INGEST_API_TOKEN", ""))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    items = parse_mediacrawler_file(Path(args.file), limit=args.limit)
    run_id = f"mediacrawler-xhs-{datetime.now().strftime('%Y%m%d%H%M%S')}"

    if args.dry_run:
        print(json.dumps({"file": args.file, "parsed_count": len(items), "preview": items[:5]}, ensure_ascii=False, indent=2))
        return 0

    if not args.push:
        print("Nothing to do. Pass --dry-run or --push.")
        return 2

    if not args.token:
        print("Missing token. Set MEDIACRAWLER_INGEST_API_TOKEN or pass --token.")
        return 2

    payload: dict[str, Any] = {
        "provider": PROVIDER,
        "source_platform": SOURCE_PLATFORM,
        "run_id": run_id,
        "items": items,
    }
    response = requests.post(
        f"{args.api_base_url.rstrip('/')}/api/hotspots/raw/ingest",
        headers={"Authorization": f"Bearer {args.token}"},
        json=payload,
        timeout=60,
    )
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text
    print(json.dumps(body, ensure_ascii=False, indent=2) if not isinstance(body, str) else body)
    return 0 if response.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
