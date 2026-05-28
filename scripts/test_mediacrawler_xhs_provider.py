from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.providers.mediacrawler_xhs import MediaCrawlerXhsProvider, parse_mediacrawler_file


def main() -> int:
    parser = argparse.ArgumentParser(description="Dry-test MediaCrawler XHS provider parsing.")
    parser.add_argument("--file")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    if args.file:
        items = parse_mediacrawler_file(args.file, limit=args.limit)
    else:
        items = MediaCrawlerXhsProvider().collect(limit=args.limit)
    print(json.dumps(items[: args.limit], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
