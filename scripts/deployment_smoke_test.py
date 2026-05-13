from __future__ import annotations

import argparse
import os
import sys
from typing import Any

import requests


def summarize_data(data: Any) -> str:
    if data is None:
        return "null"
    if isinstance(data, list):
        return f"list(len={len(data)})"
    if isinstance(data, dict):
        keys = ", ".join(list(data.keys())[:8])
        return f"dict(keys=[{keys}])"
    return str(data)[:160]


def call(base_url: str, step_name: str, path: str, dashboard_token: str = "") -> dict[str, Any]:
    url = f"{base_url}{path}"
    headers = {}
    if dashboard_token and path.startswith("/dashboard"):
        headers["Authorization"] = f"Bearer {dashboard_token}"
    try:
        response = requests.get(url, headers=headers, timeout=30)
    except requests.RequestException as exc:
        print(f"\n[FAIL] {step_name}")
        print("status_code: unavailable")
        print("ok: false")
        print(f"error: {exc}")
        print("suggestion: confirm the API is running and APP_BASE_URL points to it.")
        raise RuntimeError(str(exc)) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        error = f"GET {path} did not return JSON"
        print(f"\n[FAIL] {step_name}")
        print(f"status_code: {response.status_code}")
        print("ok: false")
        print(f"error: {error}")
        print("suggestion: confirm the deployment is serving the FastAPI app.")
        raise RuntimeError(error) from exc

    ok = bool(payload.get("ok"))
    print(f"\n[STEP] {step_name}")
    print(f"request: GET {path}")
    print(f"status_code: {response.status_code}")
    print(f"ok: {ok}")
    print(f"data: {summarize_data(payload.get('data'))}")

    if response.status_code >= 400 or not ok:
        error = payload.get("error") or f"GET {path} failed with {response.status_code}"
        print(f"error: {error}")
        if response.status_code == 401 and path.startswith("/dashboard"):
            print("suggestion: If dashboard auth is enabled, pass DASHBOARD_AUTH_TOKEN locally or --dashboard-token.")
        else:
            print("suggestion: check deployment logs, config, and database connectivity.")
        raise RuntimeError(error)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only deployment smoke test.")
    parser.add_argument("--base-url", default=os.getenv("APP_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--mode", choices=["local", "production"], default="local")
    parser.add_argument("--dashboard-token", default=os.getenv("DASHBOARD_AUTH_TOKEN", ""))
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    steps = [
        ("health", "/health"),
        ("config check", f"/config/check?mode={args.mode}"),
        ("dashboard summary", "/dashboard/summary"),
        ("ready publish packages", "/publish-packages/ready?limit=1"),
    ]
    for step_name, path in steps:
        call(base_url, step_name, path, args.dashboard_token)
    print("\nDeployment smoke test completed.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nDeployment smoke test stopped: {exc}", file=sys.stderr)
        raise SystemExit(1)
