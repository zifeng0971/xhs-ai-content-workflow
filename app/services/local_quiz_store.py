from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


STORE_PATH = Path(__file__).resolve().parents[2] / ".local" / "quiz_store.json"
STORE_LOCK = threading.Lock()


def save_quiz_product(product: dict[str, Any], questions: list[dict[str, Any]]) -> dict[str, Any]:
    with STORE_LOCK:
        store = _load_store()
        product = _with_timestamp(dict(product))
        rows = [dict(row) for row in questions]
        store["quiz_products"] = _upsert(store.get("quiz_products") or [], product)
        for row in rows:
            store["quiz_questions"] = _upsert(store.get("quiz_questions") or [], _with_timestamp(row))
        _write_store(store)
        return product


def save_access_code(code: dict[str, Any]) -> dict[str, Any]:
    with STORE_LOCK:
        store = _load_store()
        row = _with_timestamp(dict(code))
        store["quiz_access_codes"] = _upsert(store.get("quiz_access_codes") or [], row)
        _write_store(store)
        return row


def list_products() -> list[dict[str, Any]]:
    return _load_store().get("quiz_products") or []


def list_questions() -> list[dict[str, Any]]:
    return _load_store().get("quiz_questions") or []


def list_access_codes() -> list[dict[str, Any]]:
    return _load_store().get("quiz_access_codes") or []


def list_sessions() -> list[dict[str, Any]]:
    return _load_store().get("quiz_sessions") or []


def get_product_by_slug(slug: str) -> dict[str, Any] | None:
    return next((row for row in list_products() if str(row.get("slug") or "") == slug), None)


def get_product_by_id(product_id: str) -> dict[str, Any] | None:
    return next((row for row in list_products() if str(row.get("id") or "") == product_id), None)


def get_questions(product_id: str) -> list[dict[str, Any]]:
    rows = [row for row in list_questions() if str(row.get("quiz_product_id") or "") == product_id]
    return sorted(rows, key=lambda item: int(item.get("question_order") or 0))


def _load_store() -> dict[str, Any]:
    if not STORE_PATH.exists():
        return _empty_store()
    try:
        data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_store()
    if not isinstance(data, dict):
        return _empty_store()
    store = _empty_store()
    for key in store:
        value = data.get(key)
        store[key] = value if isinstance(value, list) else []
    return store


def _write_store(store: dict[str, Any]) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STORE_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")


def _empty_store() -> dict[str, list[dict[str, Any]]]:
    return {
        "quiz_products": [],
        "quiz_questions": [],
        "quiz_access_codes": [],
        "quiz_sessions": [],
    }


def _upsert(rows: list[dict[str, Any]], row: dict[str, Any]) -> list[dict[str, Any]]:
    row_id = str(row.get("id") or "")
    if row_id:
        return [row if str(item.get("id") or "") == row_id else item for item in rows if isinstance(item, dict) and str(item.get("id") or "") != row_id] + [row]
    return rows + [row]


def _with_timestamp(row: dict[str, Any]) -> dict[str, Any]:
    row.setdefault("created_at", datetime.now(UTC).isoformat())
    return row
