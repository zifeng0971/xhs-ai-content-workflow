from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.providers.mediacrawler_xhs import to_raw_hotspot_item
from app.providers.hotspot_factory import get_hotspot_provider
from app.providers.mock_hotspot import MockHotspotProvider


def test_mock_hotspot_provider_returns_normalized_records() -> None:
    items = MockHotspotProvider().collect(limit=10)

    assert 5 <= len(items) <= 10
    assert {"keyword", "source", "raw_title", "raw_text", "heat_score", "category", "emotion_tag"} <= set(items[0])


def test_manual_hotspot_provider_is_noop(monkeypatch) -> None:
    monkeypatch.setenv("HOTSPOT_PROVIDER", "manual")
    get_settings.cache_clear()

    try:
        assert get_hotspot_provider().collect(limit=20) == []
    finally:
        get_settings.cache_clear()


def test_mediacrawler_normalize_builds_dedupe_key_without_keyword() -> None:
    record = to_raw_hotspot_item({"raw_text": ""})

    assert record["provider"] == "mediacrawler_xhs"
    assert record["dedupe_key"]


def test_mediacrawler_normalize_maps_common_fields() -> None:
    record = to_raw_hotspot_item(
        {
            "note_id": "note-1",
            "title": " #高敏感人格 ",
            "desc": "公开内容摘要",
            "liked_count": "1,234",
            "collected_count": "10",
            "nickname": "作者",
        }
    )

    assert record["source_id"] == "note-1"
    assert record["raw_title"] == " #高敏感人格 "
    assert record["raw_text"] == "公开内容摘要"
    assert record["raw_author_name"] == "作者"
    assert record["raw_like_count"] == 1234.0
    assert record["raw_collect_count"] == 10.0


def test_collect_hotspots_default_manual_uses_unified_response(monkeypatch) -> None:
    monkeypatch.setenv("HOTSPOT_PROVIDER", "manual")
    get_settings.cache_clear()

    try:
        response = TestClient(app).post("/hotspots/collect")
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "data": {
            "provider": "manual",
            "collected": 0,
            "inserted": 0,
            "skipped_duplicates": 0,
            "skipped_invalid": 0,
        },
        "error": None,
    }
