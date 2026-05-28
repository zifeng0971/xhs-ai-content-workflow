from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.providers.hotspot_factory import get_hotspot_provider


def main() -> None:
    parser = argparse.ArgumentParser(description="Test hotspot providers without exposing secrets.")
    parser.add_argument("--provider", default=os.getenv("HOTSPOT_PROVIDER", "mock"), choices=["mock", "mediacrawler_xhs"])
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    provider = get_hotspot_provider(args.provider)
    items = provider.collect(limit=args.limit)
    preview = [
        {
            "keyword": item.get("keyword"),
            "source": item.get("source"),
            "heat_score": item.get("heat_score", 0),
        }
        for item in items[:5]
    ]
    print(f"provider: {args.provider}")
    print(f"collected: {len(items)}")
    print("preview:")
    print(json.dumps(preview, ensure_ascii=False, indent=2))
    print("status: ok")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"hotspot provider test failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
