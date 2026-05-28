from __future__ import annotations

import json
from typing import Any

from app.config import get_settings
from app.db import DatabaseError, insert_rows, select_rows
from app.providers.hotspot_factory import get_hotspot_provider
from app.services.hotspot_scoring_service import build_score_breakdown, score_hotspot


def aggregate_hotspots(
    sources: list[str] | None = None,
    limit: int = 20,
    min_score: float | None = None,
    allow_public_fetch: bool = False,
) -> dict[str, Any]:
    source_names = normalize_sources(sources)
    score_floor = get_settings().hotspot_min_score if min_score is None else min_score
    candidates = build_aggregation_candidates(source_names, limit, allow_public_fetch=allow_public_fetch)
    filtered = [item for item in candidates["items"] if item["final_hotspot_score"] >= score_floor]
    filtered_low_score = len(candidates["items"]) - len(filtered)

    existing_keywords = _existing_keywords()
    rows = [_to_hotspot_row(item) for item in filtered if item["dedupe_key"] not in existing_keywords]
    inserted = _insert_hotspot_rows(rows)

    return {
        "sources": source_names,
        "collected": candidates["collected"],
        "deduped": len(candidates["items"]),
        "inserted": len(inserted),
        "filtered_low_score": filtered_low_score,
        "top_hotspots": _top_hotspots(filtered, limit=10),
    }


def build_aggregation_candidates(
    sources: list[str],
    limit: int = 20,
    allow_public_fetch: bool = False,
) -> dict[str, Any]:
    weights = get_source_weights()
    collected = 0
    merged: dict[str, dict[str, Any]] = {}

    for source in sources:
        if source == "playwright_local" and not allow_public_fetch:
            raise RuntimeError(
                "playwright_local aggregation requires explicit public-page fetch. "
                "Use /hotspots/collect-playwright?yes_fetch_public_page=true first, "
                "or call /hotspots/aggregate with yes_fetch_public_page=true."
            )
        provider = get_hotspot_provider(source)
        items = provider.collect(limit=limit)
        collected += len(items)
        for item in items:
            normalized = normalize_hotspot(item, fallback_source=source)
            if not normalized:
                continue
            source_weight = weights.get(source, 1.0)
            scoring = score_hotspot(normalized, source_weight=source_weight)
            normalized.update(scoring)
            normalized["source_weight"] = source_weight
            normalized["source_detail"] = {
                "sources": [source],
                "source_weights": {source: source_weight},
                "merged_duplicates": 0,
            }
            dedupe_key = normalized["dedupe_key"]
            if dedupe_key not in merged:
                merged[dedupe_key] = normalized
                continue
            merged[dedupe_key] = _merge_duplicate(merged[dedupe_key], normalized)

    sorted_items = sorted(
        merged.values(),
        key=lambda item: (float(item.get("final_hotspot_score", 0)), float(item.get("original_heat_score", 0))),
        reverse=True,
    )
    return {"sources": sources, "collected": collected, "items": sorted_items}


def normalize_sources(sources: list[str] | None = None) -> list[str]:
    raw_sources = sources or [get_settings().hotspot_provider]
    normalized: list[str] = []
    for source in raw_sources:
        for part in str(source).split(","):
            name = part.strip().lower()
            if name and name not in normalized:
                normalized.append(name)
    return normalized or ["manual"]


def normalize_hotspot(item: dict[str, Any], fallback_source: str) -> dict[str, Any] | None:
    keyword = _clean_keyword(str(item.get("keyword", "")))
    if not keyword:
        return None
    source = str(item.get("source") or fallback_source).strip().lower() or fallback_source
    heat_score = _number(item.get("heat_score"))
    return {
        "keyword": keyword,
        "dedupe_key": keyword.casefold(),
        "source": source,
        "raw_title": str(item.get("raw_title") or "")[:500],
        "raw_text": str(item.get("raw_text") or "")[:1200],
        "original_heat_score": heat_score,
        "heat_score": heat_score,
        "category": str(item.get("category") or "")[:120],
        "emotion_tag": str(item.get("emotion_tag") or "")[:120],
        "status": "new",
    }


def get_source_weights() -> dict[str, float]:
    settings = get_settings()
    try:
        parsed = json.loads(settings.hotspot_source_weights_json or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError("HOTSPOT_SOURCE_WEIGHTS_JSON must be valid JSON.") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("HOTSPOT_SOURCE_WEIGHTS_JSON must be a JSON object.")
    weights: dict[str, float] = {}
    for source, value in parsed.items():
        try:
            weights[str(source).lower()] = float(value)
        except (TypeError, ValueError):
            raise RuntimeError(f"HOTSPOT_SOURCE_WEIGHTS_JSON has invalid weight for source: {source}") from None
    return weights


def _merge_duplicate(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    existing_sources = {part.strip() for part in str(existing.get("source", "")).split(",") if part.strip()}
    incoming_sources = {part.strip() for part in str(incoming.get("source", "")).split(",") if part.strip()}
    sources = sorted(existing_sources | incoming_sources)
    best = incoming if incoming["final_hotspot_score"] > existing["final_hotspot_score"] else existing
    merged = dict(best)
    merged["source"] = ",".join(sources)
    merged["raw_text"] = _merge_text(existing.get("raw_text", ""), incoming.get("raw_text", ""))
    merged["score_reasons"] = sorted(
        set(existing.get("score_reasons", [])) | set(incoming.get("score_reasons", []))
    )[:10]
    existing_detail = existing.get("source_detail") or {}
    incoming_detail = incoming.get("source_detail") or {}
    merged["source_detail"] = {
        "sources": sources,
        "source_weights": {
            **(existing_detail.get("source_weights") or {}),
            **(incoming_detail.get("source_weights") or {}),
        },
        "merged_duplicates": int(existing_detail.get("merged_duplicates") or 0)
        + int(incoming_detail.get("merged_duplicates") or 0)
        + 1,
    }
    return merged


def _to_hotspot_row(item: dict[str, Any]) -> dict[str, Any]:
    sources = [part.strip() for part in str(item.get("source", "")).split(",") if part.strip()]
    return {
        "keyword": item["keyword"],
        "source": item["source"],
        "raw_title": item.get("raw_title") or "",
        "raw_text": (item.get("raw_text") or "")[:1500],
        "heat_score": round(float(item.get("original_heat_score", item.get("heat_score", 0))), 2),
        "final_hotspot_score": round(float(item.get("final_hotspot_score", 0)), 2),
        "score_breakdown": build_score_breakdown(item),
        "score_reasons": item.get("score_reasons", []),
        "source_count": len(sources) or 1,
        "source_detail": item.get("source_detail") or {"sources": sources},
        "category": item.get("category") or "",
        "emotion_tag": item.get("emotion_tag") or "",
        "status": "new",
    }


def _top_hotspots(items: list[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    return [
        {
            "keyword": item["keyword"],
            "source": item["source"],
            "final_hotspot_score": item["final_hotspot_score"],
            "heat_score": item.get("original_heat_score", 0),
            "score_breakdown": build_score_breakdown(item),
            "score_reasons": item.get("score_reasons", [])[:5],
            "source_count": len([part for part in str(item.get("source", "")).split(",") if part.strip()]) or 1,
        }
        for item in items[:limit]
    ]


def _existing_keywords() -> set[str]:
    rows = select_rows("hotspots", limit=1000, order="created_at.desc")
    return {_clean_keyword(str(row.get("keyword", ""))).casefold() for row in rows if row.get("keyword")}


def _merge_text(first: Any, second: Any) -> str:
    snippets = []
    for value in [str(first or "").strip(), str(second or "").strip()]:
        if value and value not in snippets:
            snippets.append(value)
    return "\n".join(snippets)[:1200]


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
