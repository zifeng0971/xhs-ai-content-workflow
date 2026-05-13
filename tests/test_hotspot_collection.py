from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.providers.apify_hotspot import ApifyHotspotProvider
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


def test_apify_normalize_skips_items_without_keyword() -> None:
    assert ApifyHotspotProvider.normalize_item({"raw_text": ""}) is None


def test_apify_normalize_maps_common_fields() -> None:
    record = ApifyHotspotProvider.normalize_item(
        {
            "title": " #高敏感人格 ",
            "description": "公开内容摘要",
            "views": "1,234",
            "channel": "psychology",
            "sentiment": "curiosity",
        }
    )

    assert record == {
        "keyword": "高敏感人格",
        "source": "apify",
        "raw_title": "#高敏感人格",
        "raw_text": "公开内容摘要",
        "heat_score": 1234.0,
        "category": "psychology",
        "emotion_tag": "curiosity",
    }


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
