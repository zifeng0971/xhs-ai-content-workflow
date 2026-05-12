from __future__ import annotations

import argparse
import os
import sys
from typing import Any

import requests


BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def summarize(data: Any) -> str:
    if data is None:
        return "null"
    if isinstance(data, list):
        return f"list(len={len(data)})"
    if isinstance(data, dict):
        return f"dict(keys={list(data.keys())[:8]})"
    return str(data)[:160]


def hint(error: str) -> str:
    lower = error.lower()
    if "connection" in lower or "failed to establish" in lower:
        return "请先运行 make run。"
    if "supabase" in lower or "deepseek" in lower or "api_key" in lower:
        return "完整 demo 需要 Supabase 和 DeepSeek 配置；如只演示 dashboard/metrics，可运行 --skip-llm。"
    return "请检查 FastAPI 日志、数据库 schema 和当前内容状态。"


def call(step: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    url = f"{BASE_URL}{path}"
    try:
        response = requests.request(method, url, timeout=300, **kwargs)
        payload = response.json()
    except requests.RequestException as exc:
        raise RuntimeError(f"{step}: request failed. {hint(str(exc))}") from exc
    except ValueError as exc:
        raise RuntimeError(f"{step}: API did not return JSON.") from exc

    ok = bool(payload.get("ok"))
    print(f"[{step}] status={response.status_code} ok={ok} data={summarize(payload.get('data'))}")
    if response.status_code >= 400 or not ok:
        error = payload.get("error") or f"HTTP {response.status_code}"
        raise RuntimeError(f"{step}: {error}. {hint(error)}")
    return payload


def seed_metrics() -> None:
    metrics = [
        {"content_id": "demo-love-001", "views": 1800, "likes": 120, "saves": 210, "comments": 42, "shares": 18, "follows": 16, "payment_clicks": 28, "orders": 5, "revenue": 4.95, "source": "demo"},
        {"content_id": "demo-boundary-002", "views": 950, "likes": 44, "saves": 71, "comments": 12, "shares": 5, "follows": 4, "payment_clicks": 8, "orders": 1, "revenue": 0.99, "source": "demo"},
        {"content_id": "demo-sensitive-003", "views": 2400, "likes": 180, "saves": 260, "comments": 58, "shares": 25, "follows": 22, "payment_clicks": 35, "orders": 7, "revenue": 6.93, "source": "demo"},
    ]
    for index, metric in enumerate(metrics, start=1):
        call(f"insert mock metric {index}", "POST", "/metrics/insert", json=metric)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed local demo data through FastAPI APIs.")
    parser.add_argument("--mock-only", action="store_true", help="Alias for --skip-llm; does not call LLM-dependent endpoints.")
    parser.add_argument("--skip-llm", action="store_true", help="Skip DeepSeek-dependent generation steps.")
    args = parser.parse_args()
    skip_llm = args.skip_llm or args.mock_only

    print(f"target: {BASE_URL}")
    call("health", "GET", "/health")

    if skip_llm:
        print("[demo] skip LLM mode: skipping hotspots/topics/content/review/assets generation.")
    else:
        call(
            "seed hotspots",
            "POST",
            "/hotspots/seed",
            json={"keywords": ["恋爱脑", "高敏感人格", "边界感"], "source": "demo"},
        )
        call("generate topics", "POST", "/topics/generate-from-hotspots?limit=3")
        call("generate content", "POST", "/content/generate?limit=2")
        call("review content", "POST", "/content/review?limit=5")
        call("generate cover assets", "POST", "/assets/generate-cover?limit=3")
        call("fetch ready packages", "GET", "/publish-packages/ready?limit=5")

    seed_metrics()
    call("run feedback loop", "POST", "/workflow/run-feedback-loop")
    call("dashboard summary", "GET", "/dashboard/summary")
    print("demo data flow completed. Open http://localhost:8000/dashboard")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"seed demo data failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
