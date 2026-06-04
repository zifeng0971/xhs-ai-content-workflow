from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Any, Optional, Union
from urllib.parse import quote

import requests

from app.config import get_settings

DEFAULT_TIMEOUT = float(os.getenv("SUPABASE_REQUEST_TIMEOUT_SECONDS", "20"))
DEFAULT_RETRY_COUNT = int(os.getenv("SUPABASE_REQUEST_RETRY_COUNT", "1"))


class DatabaseError(RuntimeError):
    pass


def _settings() -> tuple[str, str]:
    settings = get_settings()
    try:
        settings.require_supabase()
    except RuntimeError as exc:
        raise DatabaseError(str(exc)) from exc
    return settings.supabase_url.rstrip("/"), settings.supabase_service_role_key


def _request_timeout_seconds() -> float:
    try:
        return float(get_settings().supabase_request_timeout_seconds)
    except Exception:
        return DEFAULT_TIMEOUT


def _request_retry_count() -> int:
    try:
        return max(0, int(get_settings().supabase_request_retry_count))
    except Exception:
        return max(0, DEFAULT_RETRY_COUNT)


def _headers(prefer: Optional[str] = None) -> dict[str, str]:
    _, key = _settings()
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def _rest_url(table: str) -> str:
    url, _ = _settings()
    return f"{url}/rest/v1/{table}"


def _raise_for_response(response: requests.Response) -> None:
    if response.ok:
        return
    try:
        detail: Any = response.json()
    except ValueError:
        detail = response.text
    raise DatabaseError(f"Supabase request failed ({response.status_code}): {detail}")


def _send_with_retries(
    request_fn: Callable[..., requests.Response],
    *,
    context: str,
    timeout: float | None = None,
    retry_count: int | None = None,
    **kwargs: Any,
) -> requests.Response:
    timeout_seconds = _request_timeout_seconds() if timeout is None else timeout
    attempts = (_request_retry_count() if retry_count is None else max(0, retry_count)) + 1
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            return request_fn(**kwargs, timeout=timeout_seconds)
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
            if attempt + 1 >= attempts:
                break
    raise DatabaseError(
        f"Supabase {context} timed out after {timeout_seconds:.1f}s "
        f"and {attempts} attempt{'s' if attempts != 1 else ''}: {last_error}"
    )


def _schema_cache_missing_column(response: requests.Response) -> str:
    if response.status_code != 400:
        return ""
    try:
        detail: Any = response.json()
    except ValueError:
        return ""
    if not isinstance(detail, dict) or detail.get("code") != "PGRST204":
        return ""
    message = str(detail.get("message") or "")
    match = re.search(r"Could not find the '([^']+)' column", message)
    return match.group(1) if match else ""


def select_rows(
    table: str,
    filters: Optional[dict[str, str]] = None,
    limit: Optional[int] = None,
    order: str = "created_at.asc",
) -> list[dict[str, Any]]:
    params: dict[str, Union[str, int]] = {"select": "*", "order": order}
    if filters:
        params.update(filters)
    if limit is not None:
        params["limit"] = limit
    response = _send_with_retries(
        requests.get,
        context=f"select {table}",
        url=_rest_url(table),
        headers=_headers(),
        params=params,
    )
    _raise_for_response(response)
    return response.json()


def insert_rows(
    table: str,
    rows: list[dict[str, Any]],
    *,
    retry_count: int = 0,
    idempotent: bool = False,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    prefer = "return=representation"
    params: dict[str, str] | None = None
    if idempotent:
        if not all(row.get("id") for row in rows):
            raise DatabaseError(f"Supabase idempotent insert {table} requires every row to include id")
        prefer = "resolution=merge-duplicates,return=representation"
        params = {"on_conflict": "id"}
    retry_rows = rows
    response = _send_with_retries(
        requests.post,
        context=f"insert {table}",
        retry_count=retry_count,
        url=_rest_url(table),
        headers=_headers(prefer),
        params=params,
        json=retry_rows,
    )
    while table == "quiz_products":
        missing_column = _schema_cache_missing_column(response)
        if not missing_column or all(missing_column not in row for row in retry_rows):
            break
        retry_rows = [{key: value for key, value in row.items() if key != missing_column} for row in retry_rows]
        response = _send_with_retries(
            requests.post,
            context=f"insert {table} without {missing_column}",
            retry_count=retry_count,
            url=_rest_url(table),
            headers=_headers(prefer),
            params=params,
            json=retry_rows,
        )
    _raise_for_response(response)
    return response.json()


def upsert_rows(
    table: str,
    rows: list[dict[str, Any]],
    on_conflict: str,
    ignore_duplicates: bool = True,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    resolution = "ignore-duplicates" if ignore_duplicates else "merge-duplicates"
    response = _send_with_retries(
        requests.post,
        context=f"upsert {table}",
        url=_rest_url(table),
        headers=_headers(f"resolution={resolution},return=representation"),
        params={"on_conflict": on_conflict},
        json=rows,
    )
    _raise_for_response(response)
    return response.json()


def update_row(table: str, row_id: str, values: dict[str, Any]) -> list[dict[str, Any]]:
    response = _send_with_retries(
        requests.patch,
        context=f"update {table}",
        url=_rest_url(table),
        headers=_headers("return=representation"),
        params={"id": f"eq.{quote(row_id)}"},
        json=values,
    )
    _raise_for_response(response)
    return response.json()
