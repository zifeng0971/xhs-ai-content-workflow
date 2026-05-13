from __future__ import annotations

import secrets

from fastapi import Request

from app.config import get_settings


class DashboardAuthError(Exception):
    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


def is_dashboard_auth_enabled() -> bool:
    return get_settings().dashboard_auth_enabled


def _extract_bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        return token.strip()
    return ""


def validate_dashboard_auth(request: Request) -> bool:
    settings = get_settings()
    if not settings.dashboard_auth_enabled:
        return True

    expected_token = settings.dashboard_auth_token
    if not expected_token:
        raise DashboardAuthError("Dashboard auth is enabled but DASHBOARD_AUTH_TOKEN is not configured.", status_code=500)

    provided_token = _extract_bearer_token(request) or request.query_params.get("token", "")
    if provided_token and secrets.compare_digest(provided_token, expected_token):
        return True
    return False


def require_dashboard_auth(request: Request) -> None:
    if not validate_dashboard_auth(request):
        raise DashboardAuthError("Dashboard authentication required.", status_code=401)
