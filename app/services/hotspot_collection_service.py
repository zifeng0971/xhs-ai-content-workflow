from __future__ import annotations

from typing import Any

from app.db import insert_rows, select_rows
from app.providers.hotspot_factory import get_hotspot_provider, normalize_hotspot_provider_name


def collect_hotspots_from_provider(provider_name: str | None = None, limit: int = 20) -> dict[str, Any]:
    provider_label = normalize_hotspot_provider_name(provider_name)
    provider = get_hotspot_provider(provider_label)
    raw_items = provider.collect(limit=limit)
    if not raw_items:
        return {
            "provider": provider_label,
            "collected": 0,
            "inserted": 0,
            "skipped_duplicates": 0,
            "skipped_invalid": 0,
        }

    existing_keywords = _existing_keywords()
    seen_keywords: set[str] = set()
    rows: list[dict[str, Any]] = []
    skipped_invalid = 0
    skipped_duplicates = 0

    for item in raw_items:
        keyword = _clean_keyword(str(item.get("keyword", "")))
        if not keyword:
            skipped_invalid += 1
            continue
        dedupe_key = keyword.casefold()
        if dedupe_key in existing_keywords or dedupe_key in seen_keywords:
            skipped_duplicates += 1
            continue
        seen_keywords.add(dedupe_key)
        rows.append(
            {
                "keyword": keyword,
                "source": item.get("source") or provider_label,
                "raw_title": item.get("raw_title") or "",
                "raw_text": item.get("raw_text") or "",
                "heat_score": _number(item.get("heat_score")),
                "category": item.get("category") or "",
                "emotion_tag": item.get("emotion_tag") or "",
                "status": "new",
            }
        )

    inserted = insert_rows("hotspots", rows)
    return {
        "provider": provider_label,
        "collected": len(raw_items),
        "inserted": len(inserted),
        "skipped_duplicates": skipped_duplicates,
        "skipped_invalid": skipped_invalid,
    }


def _existing_keywords() -> set[str]:
    rows = select_rows("hotspots", limit=1000, order="created_at.desc")
    return {_clean_keyword(str(row.get("keyword", ""))).casefold() for row in rows if row.get("keyword")}


def _clean_keyword(value: str) -> str:
    return " ".join(value.replace("#", " ").split()).strip()[:80]


def _number(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            return 0
    return 0
