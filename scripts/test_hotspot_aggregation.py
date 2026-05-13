from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.services.hotspot_aggregation_service import build_aggregation_candidates, normalize_sources


def main() -> None:
    parser = argparse.ArgumentParser(description="Dry-run hotspot aggregation without external API calls.")
    parser.add_argument("--sources", default="mock")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--min-score", type=float, default=0)
    args = parser.parse_args()

    requested_sources = normalize_sources(args.sources.split(","))
    dry_sources = [source for source in requested_sources if source != "apify"]
    skipped_sources = [source for source in requested_sources if source == "apify"]
    if not dry_sources:
        dry_sources = ["manual"]

    candidates = build_aggregation_candidates(dry_sources, limit=args.limit)
    filtered = [item for item in candidates["items"] if item["final_hotspot_score"] >= args.min_score]
    top_hotspots = [
        {
            "keyword": item["keyword"],
            "source": item["source"],
            "final_hotspot_score": item["final_hotspot_score"],
        }
        for item in filtered[:5]
    ]

    print(f"requested_sources: {','.join(requested_sources)}")
    print(f"dry_run_sources: {','.join(dry_sources)}")
    if skipped_sources:
        print(f"skipped_external_sources: {','.join(skipped_sources)}")
        print("apify dry run only; this script does not call external Apify APIs.")
    print(f"collected: {candidates['collected']}")
    print(f"deduped: {len(candidates['items'])}")
    print(f"filtered_low_score: {len(candidates['items']) - len(filtered)}")
    print("top_hotspots:")
    print(json.dumps(top_hotspots, ensure_ascii=False, indent=2))
    print("status: ok")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"hotspot aggregation test failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
