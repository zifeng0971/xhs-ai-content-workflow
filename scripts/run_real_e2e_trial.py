from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import requests

sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts.check_real_api_readiness import check_readiness


DEFAULT_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def summarize_workflow(data: dict[str, Any]) -> dict[str, Any]:
    review = data.get("review") or {}
    return {
        "generated_topics": data.get("topics_generated", 0),
        "generated_content_packages": data.get("content_generated", 0),
        "approved_or_reviewed_content": data.get("content_reviewed", review.get("processed", 0)),
        "generated_assets": data.get("assets_generated", 0),
        "ready_publish_packages": data.get("ready_publish_packages", 0),
    }


def call(
    base_url: str,
    step_name: str,
    method: str,
    path: str,
    dashboard_token: str = "",
    timeout: int = 360,
) -> dict[str, Any]:
    headers = {}
    if dashboard_token and path.startswith("/dashboard"):
        headers["Authorization"] = f"Bearer {dashboard_token}"
    url = f"{base_url}{path}"
    try:
        response = requests.request(method, url, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        print(f"[FAIL] {step_name}")
        print("status: unavailable")
        print(f"error: {exc}")
        raise RuntimeError(str(exc)) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        print(f"[FAIL] {step_name}")
        print(f"status: {response.status_code}")
        print("error: response was not JSON")
        raise RuntimeError("response was not JSON") from exc

    if response.status_code >= 400 or not payload.get("ok"):
        print(f"[FAIL] {step_name}")
        print(f"status: {response.status_code}")
        print(f"error: {payload.get('error') or 'unknown error'}")
        raise RuntimeError(str(payload.get("error") or f"{method} {path} failed"))

    return payload["data"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a small real Apify + DeepSeek E2E trial through FastAPI.")
    parser.add_argument("--yes-call-real-api", action="store_true", help="Required to allow real Apify and DeepSeek calls.")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--dashboard-token", default=os.getenv("DASHBOARD_AUTH_TOKEN", ""))
    args = parser.parse_args()

    limit = max(1, min(args.limit, 5))
    if not args.yes_call_real_api:
        print("Refusing to call real APIs. Re-run with --yes-call-real-api to call Apify and DeepSeek.")
        raise SystemExit(1)

    readiness = check_readiness()
    if not readiness["ready_for_real_e2e"]:
        print("Readiness check failed.")
        print(f"missing: {', '.join(readiness['missing']) if readiness['missing'] else 'none'}")
        for warning in readiness.get("warnings", []):
            print(f"warning: {warning}")
        raise SystemExit(1)

    base_url = args.base_url.rstrip("/")
    call(base_url, "health", "GET", "/health", dashboard_token=args.dashboard_token, timeout=30)
    call(base_url, "hotspot schema check", "GET", "/hotspots/schema-check", timeout=30)

    aggregate = call(
        base_url,
        "aggregate real Apify hotspots",
        "POST",
        f"/hotspots/aggregate?sources=apify&limit={limit}&min_score=0",
        timeout=420,
    )
    workflow = call(
        base_url,
        "daily workflow with DeepSeek and mock image",
        "POST",
        f"/workflow/run-daily?aggregate_hotspots=false&limit={limit}",
        timeout=600,
    )
    ready = call(base_url, "ready publish packages", "GET", "/publish-packages/ready?limit=5", timeout=60)
    dashboard = call(
        base_url,
        "dashboard summary",
        "GET",
        "/dashboard/summary",
        dashboard_token=args.dashboard_token,
        timeout=60,
    )

    summary = {
        "collected_hotspots": aggregate.get("collected", 0),
        "inserted_hotspots": aggregate.get("inserted", 0),
        **summarize_workflow(workflow),
        "ready_publish_packages_count": len(ready) if isinstance(ready, list) else 0,
        "dashboard_counts": dashboard.get("counts", {}),
        "dashboard_url": f"{base_url}/dashboard",
    }
    print("real_e2e_summary:")
    for key, value in summary.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"real E2E trial stopped: {exc}", file=sys.stderr)
        raise SystemExit(1)
