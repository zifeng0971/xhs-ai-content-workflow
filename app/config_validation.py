from __future__ import annotations

from typing import Any

from app.config import get_settings


SUPPORTED_MODES = {"local", "production", "storage-supabase", "image-openai"}


def _missing_for(values: dict[str, str]) -> list[str]:
    return [name for name, value in values.items() if not value]


def validate_runtime_config(mode: str = "local") -> dict[str, Any]:
    normalized_mode = mode.lower()
    if normalized_mode not in SUPPORTED_MODES:
        raise RuntimeError(f"Unsupported config check mode: {mode}")

    settings = get_settings()
    required: dict[str, str] = {}

    if normalized_mode == "production":
        required = {
            "APP_ENV": settings.app_env,
            "APP_BASE_URL": settings.app_base_url,
            "SUPABASE_URL": settings.supabase_url,
            "SUPABASE_SERVICE_ROLE_KEY": settings.supabase_service_role_key,
            "STORAGE_PROVIDER": settings.storage_provider,
            "IMAGE_PROVIDER": settings.image_provider,
        }
        if settings.dashboard_auth_enabled:
            required["DASHBOARD_AUTH_TOKEN"] = settings.dashboard_auth_token
    elif normalized_mode == "storage-supabase":
        required = {
            "SUPABASE_URL": settings.supabase_url,
            "SUPABASE_SERVICE_ROLE_KEY": settings.supabase_service_role_key,
            "SUPABASE_STORAGE_BUCKET": settings.supabase_storage_bucket,
        }
    elif normalized_mode == "image-openai":
        required = {
            "OPENAI_API_KEY": settings.openai_api_key,
            "OPENAI_IMAGE_MODEL": settings.openai_image_model,
        }

    warnings: list[str] = []
    production_like = normalized_mode == "production" or settings.app_env == "production"
    if settings.app_env == "production" and not settings.dashboard_auth_enabled:
        warnings.append("APP_ENV=production but dashboard auth is disabled; do not expose /dashboard publicly.")
    if settings.dashboard_auth_enabled and not settings.dashboard_auth_token:
        warnings.append("DASHBOARD_AUTH_ENABLED=true but DASHBOARD_AUTH_TOKEN is missing.")
    if normalized_mode == "production":
        if settings.app_env != "production":
            warnings.append("APP_ENV is not production.")
        if "localhost" in settings.app_base_url or "127.0.0.1" in settings.app_base_url:
            warnings.append("APP_BASE_URL points to localhost; use the deployed API URL in production.")
    if production_like:
        if settings.storage_provider == "local":
            warnings.append("STORAGE_PROVIDER=local in production; generated files may be lost on container restart.")
        if settings.image_provider == "mock":
            warnings.append("IMAGE_PROVIDER=mock in production; image generation will use placeholder assets.")

    missing = _missing_for(required)
    return {
        "mode": normalized_mode,
        "ok": not missing,
        "missing": missing,
        "warnings": warnings,
        "enabled_providers": {
            "storage": settings.storage_provider,
            "image": settings.image_provider,
            "hotspot": settings.hotspot_provider,
        },
        "security": {
            "dashboard_auth_enabled": settings.dashboard_auth_enabled,
        },
        "app_env": settings.app_env,
    }
