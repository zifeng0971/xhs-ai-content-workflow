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
    assets = data.get("assets") or {}
    return {
        "generated_topics": data.get("topics_generated", 0),
        "generated_content_packages": data.get("content_generated", 0),
        "approved_or_reviewed_content": data.get("content_reviewed", review.get("processed", 0)),
        "generated_assets": data.get("assets_generated", 0),
        "reused_assets": data.get("reused_assets", assets.get("reused", 0)),
        "skipped_existing_assets": data.get("skipped_existing_assets", assets.get("reused", 0)),
        "ready_publish_packages": data.get("ready_publish_packages", 0),
        "failed_steps": data.get("failed_steps", []),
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a small MediaCrawler + DeepSeek E2E trial through FastAPI.")
    parser.add_argument("--yes-call-real-api", action="store_true", help="Required to allow DeepSeek calls.")
    parser.add_argument("--resume", action="store_true", help="Resume a previous trial from existing DB state.")
    parser.add_argument("--skip-collection", action="store_true", help="Skip hotspot collection/aggregation.")
    parser.add_argument("--skip-llm", action="store_true", help="Skip DeepSeek topic/content generation and only run review/assets/ready/dashboard checks.")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--dashboard-token", default=os.getenv("DASHBOARD_AUTH_TOKEN", ""))
    return parser


def print_step_summary(step_name: str, data: dict[str, Any] | list[Any]) -> None:
    if isinstance(data, list):
        print(f"{step_name}: count={len(data)}")
        return
    fields = [
        "collected",
        "inserted",
        "processed",
        "created",
        "generated",
        "reused",
        "skipped",
        "generated_topics",
        "generated_content_packages",
        "approved_or_reviewed_content",
        "generated_assets",
        "filtered_low_score",
        "ready_publish_packages",
    ]
    parts = [f"{field}={data[field]}" for field in fields if field in data]
    print(f"{step_name}: {', '.join(parts) if parts else 'ok'}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    limit = max(1, min(args.limit, 5))
    skip_collection = args.skip_collection or args.resume
    if not args.yes_call_real_api:
        print("Refusing to call real APIs. Re-run with --yes-call-real-api to call DeepSeek.")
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

    aggregate: dict[str, Any] = {"skipped": True, "collected": 0, "inserted": 0}
    if skip_collection:
        print("aggregate MediaCrawler hotspots: skipped")
    else:
        aggregate = call(
            base_url,
            "aggregate MediaCrawler hotspots",
            "POST",
            f"/hotspots/aggregate?sources=mediacrawler_xhs&limit={limit}&min_score=0",
            timeout=420,
        )
        print_step_summary("aggregate MediaCrawler hotspots", aggregate)

    if args.skip_llm:
        review = call(base_url, "review existing content", "POST", f"/content/review?limit={limit}", timeout=120)
        print_step_summary("review existing content", review)
        assets = call(base_url, "generate/reuse mock cover assets", "POST", f"/assets/generate-cover?limit={limit}", timeout=180)
        print_step_summary("generate/reuse mock cover assets", assets)
        workflow = {
            "topics_generated": 0,
            "content_generated": 0,
            "content_reviewed": review.get("processed", 0),
            "assets_generated": assets.get("generated", assets.get("created", 0)),
            "reused_assets": assets.get("reused", 0),
            "skipped_existing_assets": assets.get("reused", 0),
            "ready_publish_packages": 0,
            "review": review,
            "assets": assets,
            "failed_steps": [],
        }
    else:
        workflow = call(
            base_url,
            "daily workflow with DeepSeek and mock image",
            "POST",
            f"/workflow/run-daily?aggregate_hotspots=false&limit={limit}",
            timeout=600,
        )
        print_step_summary("daily workflow with DeepSeek and mock image", summarize_workflow(workflow))

    ready = call(base_url, "ready publish packages", "GET", "/publish-packages/ready?limit=5", timeout=60)
    print_step_summary("ready publish packages", ready)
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
        print(
            "next suggested command: python scripts/run_real_e2e_trial.py --yes-call-real-api --resume --skip-collection",
            file=sys.stderr,
        )
        raise SystemExit(1)
