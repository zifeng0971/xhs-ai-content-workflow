from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.providers.hotspot_factory import get_hotspot_provider
from app.config import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Test hotspot providers without exposing secrets.")
    parser.add_argument("--provider", default=os.getenv("HOTSPOT_PROVIDER", "mock"), choices=["mock", "apify"])
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--yes-call-real-api", action="store_true", help="Allow external Apify API calls.")
    args = parser.parse_args()

    provider = get_hotspot_provider(args.provider)
    if args.provider == "apify" and not args.yes_call_real_api:
        settings = get_settings()
        missing = []
        if not settings.apify_api_token:
            missing.append("APIFY_API_TOKEN")
        if not settings.apify_actor_id:
            missing.append("APIFY_ACTOR_ID")
        try:
            actor_input = json.loads(settings.apify_actor_input_json or "{}")
            actor_input_valid = isinstance(actor_input, dict)
        except json.JSONDecodeError:
            actor_input_valid = False
        print("provider: apify")
        print("status: initialized")
        print(f"ready_for_real_call: {not missing and actor_input_valid}")
        if missing:
            print(f"missing_config: {', '.join(missing)}")
        print(f"actor_input_json_valid: {actor_input_valid}")
        print("dry run only; pass --yes-call-real-api to call the external Apify API.")
        if not actor_input_valid:
            raise SystemExit(1)
        return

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
