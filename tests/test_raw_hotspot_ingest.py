from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.models import RawHotspotsIngestRequest
from app.services.raw_hotspot_service import ingest_raw_hotspots


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _payload() -> dict:
    return {
        "provider": "mediacrawler_xhs",
        "source_platform": "xhs",
        "run_id": "run-test",
        "items": [
            {
                "source_id": "note-1",
                "source_url": "https://www.xiaohongshu.com/explore/note-1",
                "source_keyword": "MBTI",
                "raw_title": "MBTI测试",
                "raw_text": "人格测试",
                "raw_author_name": "作者",
                "raw_like_count": 100,
                "raw_comment_count": 2,
                "raw_collect_count": 3,
                "raw_share_count": 4,
                "raw_publish_time": "2026-01-01T00:00:00+00:00",
                "raw_payload_json": {"note_id": "note-1"},
            }
        ],
    }


def test_ingest_endpoint_requires_bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIACRAWLER_INGEST_API_TOKEN", "secret-token")
    get_settings.cache_clear()
    client = TestClient(app)

    response = client.post("/api/hotspots/raw/ingest", json=_payload())

    assert response.status_code == 401
    assert response.json()["error"] == "MediaCrawler ingest authentication required."


def test_ingest_endpoint_accepts_valid_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIACRAWLER_INGEST_API_TOKEN", "secret-token")
    get_settings.cache_clear()
    monkeypatch.setattr(
        "app.main.ingest_raw_hotspots",
        lambda payload: {"run_id": payload.run_id, "inserted_count": 1, "skipped_count": 0, "error_count": 0},
    )
    client = TestClient(app)

    response = client.post(
        "/api/hotspots/raw/ingest",
        json=_payload(),
        headers={"Authorization": "Bearer secret-token"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["inserted_count"] == 1


def test_duplicate_import_counts_skipped_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = RawHotspotsIngestRequest.model_validate(_payload())
    calls = {"upsert": 0}

    monkeypatch.setattr("app.services.raw_hotspot_service._ensure_raw_hotspots_table", lambda: None)

    def fake_upsert_rows(table: str, rows: list[dict], on_conflict: str, ignore_duplicates: bool = True) -> list[dict]:
        calls["upsert"] += 1
        assert table == "raw_hotspots"
        assert on_conflict == "dedupe_key"
        assert ignore_duplicates is True
        return rows if calls["upsert"] == 1 else []

    monkeypatch.setattr("app.services.raw_hotspot_service.upsert_rows", fake_upsert_rows)
    monkeypatch.setattr("app.services.raw_hotspot_service.insert_rows", lambda table, rows: rows)

    first = ingest_raw_hotspots(payload)
    second = ingest_raw_hotspots(payload)

    assert first["inserted_count"] == 1
    assert first["skipped_count"] == 0
    assert first["hotspots_created"] == 1
    assert second["inserted_count"] == 0
    assert second["skipped_count"] == 1
    assert second["hotspots_created"] == 0
