from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.config import get_settings


REQUIRED = [
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "DEEPSEEK_API_KEY",
    "APIFY_API_TOKEN",
    "APIFY_ACTOR_ID",
    "APIFY_ACTOR_INPUT_JSON",
]

OPTIONAL = ["APIFY_DATASET_LIMIT", "APIFY_REQUEST_TIMEOUT_SECONDS"]


def check_readiness() -> dict[str, Any]:
    settings = get_settings()
    values = {
        "SUPABASE_URL": settings.supabase_url,
        "SUPABASE_SERVICE_ROLE_KEY": settings.supabase_service_role_key,
        "DEEPSEEK_API_KEY": settings.deepseek_api_key,
        "APIFY_API_TOKEN": settings.apify_api_token,
        "APIFY_ACTOR_ID": settings.apify_actor_id,
        "APIFY_ACTOR_INPUT_JSON": settings.apify_actor_input_json,
        "APIFY_DATASET_LIMIT": settings.apify_dataset_limit,
        "APIFY_REQUEST_TIMEOUT_SECONDS": settings.apify_request_timeout_seconds,
    }
    missing = [name for name in REQUIRED if not values.get(name)]
    warnings: list[str] = []

    try:
        actor_input = json.loads(settings.apify_actor_input_json or "")
        if not isinstance(actor_input, dict):
            missing.append("APIFY_ACTOR_INPUT_JSON")
            warnings.append("APIFY_ACTOR_INPUT_JSON must be a JSON object.")
    except json.JSONDecodeError:
        missing.append("APIFY_ACTOR_INPUT_JSON")
        warnings.append("APIFY_ACTOR_INPUT_JSON must be valid JSON.")

    if settings.image_provider.lower() != "mock":
        warnings.append("IMAGE_PROVIDER should be mock for this real E2E trial.")

    missing = sorted(set(missing))
    ready = not missing and settings.image_provider.lower() == "mock"
    return {
        "ok": not missing,
        "missing": missing,
        "ready_for_real_e2e": ready,
        "optional_checked": OPTIONAL,
        "warnings": warnings,
    }


def main() -> None:
    print(json.dumps(check_readiness(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
