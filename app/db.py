from __future__ import annotations

from typing import Any, Optional, Union
from urllib.parse import quote

import requests

from app.config import get_settings

DEFAULT_TIMEOUT = 20


class DatabaseError(RuntimeError):
    pass


def _settings() -> tuple[str, str]:
    settings = get_settings()
    try:
        settings.require_supabase()
    except RuntimeError as exc:
        raise DatabaseError(str(exc)) from exc
    return settings.supabase_url.rstrip("/"), settings.supabase_service_role_key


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
    response = requests.get(_rest_url(table), headers=_headers(), params=params, timeout=DEFAULT_TIMEOUT)
    _raise_for_response(response)
    return response.json()


def insert_rows(table: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    response = requests.post(
        _rest_url(table),
        headers=_headers("return=representation"),
        json=rows,
        timeout=DEFAULT_TIMEOUT,
    )
    _raise_for_response(response)
    return response.json()


def update_row(table: str, row_id: str, values: dict[str, Any]) -> list[dict[str, Any]]:
    response = requests.patch(
        _rest_url(table),
        headers=_headers("return=representation"),
        params={"id": f"eq.{quote(row_id)}"},
        json=values,
        timeout=DEFAULT_TIMEOUT,
    )
    _raise_for_response(response)
    return response.json()
