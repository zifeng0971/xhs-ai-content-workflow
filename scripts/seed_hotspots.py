from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import requests

sys.path.append(str(Path(__file__).resolve().parents[1]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed hotspot keywords through the local API.")
    parser.add_argument("keywords", nargs="+", help="Hotspot keywords to insert.")
    parser.add_argument("--source", default="manual", help="Hotspot source label.")
    parser.add_argument("--api", default=os.getenv("LOCAL_API_URL", "http://127.0.0.1:8000"))
    args = parser.parse_args()

    response = requests.post(
        f"{args.api.rstrip('/')}/hotspots/seed",
        json={"keywords": args.keywords, "source": args.source},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise SystemExit(payload.get("error") or "Seed hotspots failed.")
    print(payload)


if __name__ == "__main__":
    main()
