from __future__ import annotations

import os
import sys
import argparse
from typing import Any

import requests


BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def summarize_data(data: Any) -> str:
    if data is None:
        return "null"
    if isinstance(data, list):
        return f"list(len={len(data)})"
    if isinstance(data, dict):
        keys = ", ".join(list(data.keys())[:8])
        return f"dict(keys=[{keys}])"
    return str(data)[:160]


def suggestion_for_error(error: str) -> str:
    lower_error = error.lower()
    if "connection" in lower_error or "failed to establish" in lower_error:
        return "请确认 FastAPI 已启动：make run"
    if "supabase" in lower_error or "deepseek" in lower_error or "api_key" in lower_error:
        return "完整 workflow 需要配置 Supabase 和 DeepSeek；若只想验证本机 API，请运行 /health 和 pytest。"
    return "请检查 FastAPI 日志、数据库状态和服务配置。"


def call(step_name: str, method: str, path: str) -> dict[str, Any]:
    url = f"{BASE_URL}{path}"
    try:
        response = requests.request(method, url, timeout=300)
    except requests.RequestException as exc:
        error = str(exc)
        print(f"\n[FAIL] {step_name}")
        print("status_code: unavailable")
        print(f"ok: false")
        print(f"error: {error}")
        print(f"suggestion: {suggestion_for_error(error)}")
        raise RuntimeError(error) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        error = f"{method} {path} did not return JSON"
        print(f"\n[FAIL] {step_name}")
        print(f"status_code: {response.status_code}")
        print("ok: false")
        print(f"error: {error}")
        print("suggestion: 请检查 API 是否返回统一 JSON 响应。")
        raise RuntimeError(error) from exc

    ok = bool(payload.get("ok"))
    print(f"\n[STEP] {step_name}")
    print(f"request: {method} {path}")
    print(f"status_code: {response.status_code}")
    print(f"ok: {ok}")
    print(f"data: {summarize_data(payload.get('data'))}")

    if response.status_code >= 400 or not ok:
        error = payload.get("error") or f"{method} {path} failed with {response.status_code}"
        print(f"error: {error}")
        print(f"suggestion: {suggestion_for_error(error)}")
        raise RuntimeError(error)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate the n8n daily workflow contract.")
    parser.add_argument("--with-feedback", action="store_true", help="Also run the metrics strategy feedback loop.")
    args = parser.parse_args()

    steps = [
        ("health", "GET", "/health"),
        ("daily workflow", "POST", "/workflow/run-daily"),
        ("ready publish packages", "GET", "/publish-packages/ready?limit=5"),
    ]
    if args.with_feedback:
        steps.append(("feedback loop", "POST", "/workflow/run-feedback-loop"))
    for step_name, method, path in steps:
        call(step_name, method, path)
    print("\nDaily workflow contract completed.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nDaily workflow stopped: {exc}", file=sys.stderr)
        raise SystemExit(1)
