from __future__ import annotations

import os
import sys
from typing import Any

import requests


BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/")


MOCK_METRICS = [
    {
        "content_id": "mock-content-relationship-001",
        "time_window": "24h",
        "views": 1200,
        "likes": 72,
        "saves": 110,
        "comments": 24,
        "shares": 9,
        "follows": 8,
        "payment_clicks": 14,
        "orders": 3,
        "revenue": 2.97,
        "source": "mock",
    },
    {
        "content_id": "mock-content-boundary-002",
        "time_window": "24h",
        "views": 860,
        "likes": 31,
        "saves": 44,
        "comments": 9,
        "shares": 4,
        "follows": 2,
        "payment_clicks": 5,
        "orders": 1,
        "revenue": 0.99,
        "source": "mock",
    },
    {
        "content_id": "mock-content-sensitive-003",
        "time_window": "24h",
        "views": 2100,
        "likes": 150,
        "saves": 230,
        "comments": 48,
        "shares": 21,
        "follows": 19,
        "payment_clicks": 31,
        "orders": 6,
        "revenue": 5.94,
        "source": "mock",
    },
]


def insert_metric(payload: dict[str, Any]) -> dict[str, Any]:
    response = requests.post(f"{BASE_URL}/metrics/insert", json=payload, timeout=30)
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(f"API did not return JSON: {response.text}") from exc
    if response.status_code >= 400 or not data.get("ok"):
        raise RuntimeError(data.get("error") or f"HTTP {response.status_code}")
    return data


def main() -> None:
    print(f"target: {BASE_URL}")
    for index, metric in enumerate(MOCK_METRICS, start=1):
        result = insert_metric(metric)
        data = result.get("data") or {}
        print(
            f"[{index}] content_id={metric['content_id']} "
            f"score={data.get('content_score')} created={data.get('created')}"
        )


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException as exc:
        print(f"seed mock metrics failed: {exc}", file=sys.stderr)
        print("suggestion: 请先运行 make run。", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print(f"seed mock metrics failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
