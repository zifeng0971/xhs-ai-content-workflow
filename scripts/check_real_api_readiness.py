from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.config import get_settings


REQUIRED = [
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "DEEPSEEK_API_KEY",
    "MEDIACRAWLER_INGEST_API_TOKEN",
]

OPTIONAL = ["MEDIACRAWLER_PROJECT_DIR", "MEDIACRAWLER_OUTPUT_DIR", "MEDIACRAWLER_MAX_ITEMS"]


def check_readiness() -> dict[str, Any]:
    settings = get_settings()
    values = {
        "SUPABASE_URL": settings.supabase_url,
        "SUPABASE_SERVICE_ROLE_KEY": settings.supabase_service_role_key,
        "DEEPSEEK_API_KEY": settings.deepseek_api_key,
        "MEDIACRAWLER_INGEST_API_TOKEN": settings.mediacrawler_ingest_api_token,
        "MEDIACRAWLER_PROJECT_DIR": settings.mediacrawler_project_dir,
        "MEDIACRAWLER_OUTPUT_DIR": settings.mediacrawler_output_dir,
        "MEDIACRAWLER_MAX_ITEMS": str(settings.mediacrawler_max_items),
    }
    missing = [name for name in REQUIRED if not values.get(name)]
    warnings: list[str] = []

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
