from __future__ import annotations

from typing import Any

from app.db import DatabaseError, insert_rows, select_rows
from app.providers.hotspot_factory import get_hotspot_provider, normalize_hotspot_provider_name
from app.services.hotspot_scoring_service import build_score_breakdown, score_hotspot


def collect_hotspots_from_provider(provider_name: str | None = None, limit: int = 20) -> dict[str, Any]:
    provider_label = normalize_hotspot_provider_name(provider_name)
    provider = get_hotspot_provider(provider_label)
    raw_items = provider.collect(limit=limit)
    return collect_hotspots_from_items(raw_items, provider_label, limit)


def collect_hotspots_from_items(
    raw_items: list[dict[str, Any]],
    provider_label: str,
    limit: int = 20,
) -> dict[str, Any]:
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
    scored_items: list[dict[str, Any]] = []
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
        heat_score = _number(item.get("heat_score"))
        normalized = {
            "keyword": keyword,
            "source": item.get("source") or provider_label,
            "raw_title": item.get("raw_title") or "",
            "raw_text": item.get("raw_text") or "",
            "heat_score": heat_score,
            "category": item.get("category") or "",
            "emotion_tag": item.get("emotion_tag") or "",
        }
        scoring = score_hotspot(normalized)
        scored = {**normalized, **scoring, "source_weight": 1.0}
        scored_items.append(scored)
        rows.append(
            {
                "keyword": keyword,
                "source": scored["source"],
                "raw_title": scored["raw_title"],
                "raw_text": scored["raw_text"],
                "heat_score": heat_score,
                "final_hotspot_score": scored["final_hotspot_score"] or heat_score,
                "score_breakdown": build_score_breakdown(scored),
                "score_reasons": scored["score_reasons"],
                "source_count": 1,
                "source_detail": {"sources": [scored["source"]], "provider": provider_label},
                "category": scored["category"],
                "emotion_tag": scored["emotion_tag"],
                "status": "new",
            }
        )

    inserted = _insert_hotspot_rows(rows)
    return {
        "provider": provider_label,
        "collected": len(raw_items),
        "inserted": len(inserted),
        "skipped_duplicates": skipped_duplicates,
        "skipped_invalid": skipped_invalid,
        "top_hotspots": _top_hotspots(scored_items, limit=5),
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


def _insert_hotspot_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        return insert_rows("hotspots", rows)
    except DatabaseError as exc:
        if _looks_like_missing_scoring_fields(str(exc)):
            raise RuntimeError(
                "Hotspot scoring fields are missing. Run sql/003_add_hotspot_scoring_fields.sql in Supabase."
            ) from exc
        raise


def _looks_like_missing_scoring_fields(message: str) -> bool:
    return any(
        field in message
        for field in ["final_hotspot_score", "score_breakdown", "score_reasons", "source_count", "source_detail"]
    )


def _top_hotspots(items: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    sorted_items = sorted(items, key=lambda item: float(item.get("final_hotspot_score", 0)), reverse=True)
    return [
        {
            "keyword": item["keyword"],
            "source": item["source"],
            "heat_score": item.get("heat_score", 0),
            "final_hotspot_score": item.get("final_hotspot_score", item.get("heat_score", 0)),
            "score_breakdown": build_score_breakdown(item),
            "score_reasons": item.get("score_reasons", []),
            "source_count": 1,
        }
        for item in sorted_items[:limit]
    ]
