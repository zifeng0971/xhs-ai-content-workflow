from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import Request

from app.config import get_settings
from app.db import DatabaseError, insert_rows, select_rows, upsert_rows
from app.models import RawHotspotsIngestRequest
from app.providers.mediacrawler_xhs import build_dedupe_key, estimate_heat_score, infer_category
from app.services.hotspot_scoring_service import build_score_breakdown, score_hotspot


class RawHotspotAuthError(Exception):
    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


def require_raw_hotspot_ingest_auth(request: Request) -> None:
    settings = get_settings()
    settings.require_mediacrawler_ingest_token()
    expected = settings.mediacrawler_ingest_api_token
    provided = _extract_bearer_token(request) or request.query_params.get("token", "")
    if not provided or not secrets.compare_digest(provided, expected):
        raise RawHotspotAuthError("MediaCrawler ingest authentication required.", status_code=401)


def ingest_raw_hotspots(payload: RawHotspotsIngestRequest) -> dict[str, Any]:
    _ensure_raw_hotspots_table()
    now = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for item_model in payload.items:
        item = item_model.model_dump()
        item["provider"] = payload.provider
        item["source_platform"] = payload.source_platform
        item["run_id"] = payload.run_id
        item["dedupe_key"] = item.get("dedupe_key") or build_dedupe_key(item)
        item["collected_at"] = now
        rows.append(item)

    raw_inserted = upsert_rows("raw_hotspots", rows, on_conflict="dedupe_key", ignore_duplicates=True)
    inserted_count = len(raw_inserted)
    skipped_count = max(0, len(rows) - inserted_count)
    error_count = 0

    created_hotspots = _insert_hotspot_rows(_to_hotspot_rows(raw_inserted))
    return {
        "run_id": payload.run_id,
        "inserted_count": inserted_count,
        "skipped_count": skipped_count,
        "error_count": error_count,
        "hotspots_created": len(created_hotspots),
    }


def _ensure_raw_hotspots_table() -> None:
    try:
        select_rows("raw_hotspots", limit=1, order="created_at.desc")
    except DatabaseError as exc:
        if "raw_hotspots" in str(exc) or "PGRST205" in str(exc):
            raise RuntimeError("raw_hotspots table is missing. Run sql/004_create_raw_hotspots.sql in Supabase.") from exc
        raise


def _to_hotspot_rows(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for raw in raw_rows:
        title = raw.get("raw_title") or ""
        text = raw.get("raw_text") or ""
        keyword = _clean_keyword(raw.get("source_keyword") or title or text[:80] or raw.get("source_id") or "")
        if not keyword:
            continue
        heat_score = estimate_heat_score(raw)
        normalized = {
            "keyword": keyword,
            "source": raw.get("provider") or "mediacrawler_xhs",
            "raw_title": title,
            "raw_text": text,
            "heat_score": heat_score,
            "category": infer_category(" ".join([keyword, title, text])),
            "emotion_tag": "",
        }
        scoring = score_hotspot(normalized)
        scored = {**normalized, **scoring, "source_weight": 1.0}
        rows.append(
            {
                "keyword": keyword,
                "source": scored["source"],
                "raw_title": scored["raw_title"],
                "raw_text": scored["raw_text"],
                "heat_score": heat_score,
                "final_hotspot_score": scored["final_hotspot_score"],
                "score_breakdown": build_score_breakdown(scored),
                "score_reasons": scored["score_reasons"],
                "source_count": 1,
                "source_detail": {
                    "sources": [scored["source"]],
                    "provider": raw.get("provider"),
                    "source_platform": raw.get("source_platform"),
                    "raw_hotspot_id": raw.get("id"),
                    "source_id": raw.get("source_id"),
                    "source_url": raw.get("source_url"),
                },
                "category": scored["category"],
                "emotion_tag": scored["emotion_tag"],
                "status": "new",
            }
        )
    return rows


def _insert_hotspot_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    try:
        return insert_rows("hotspots", rows)
    except DatabaseError:
        return []


def _extract_bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        return token.strip()
    return ""


def _clean_keyword(value: Any) -> str:
    return " ".join(str(value or "").replace("#", " ").split()).strip()[:80]
