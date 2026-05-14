from __future__ import annotations

import pytest

from app.db import DatabaseError
from app.services.hotspot_aggregation_service import aggregate_hotspots, build_aggregation_candidates
from app.services.hotspot_collection_service import collect_hotspots_from_provider


def test_aggregation_payload_includes_v14_schema_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    inserted_rows: list[dict] = []

    class MockProvider:
        def collect(self, limit: int = 20) -> list[dict]:
            return [{"keyword": "高敏感人格", "source": "mock", "raw_text": "人格测试", "heat_score": 77}]

    monkeypatch.setattr("app.services.hotspot_aggregation_service.get_hotspot_provider", lambda source: MockProvider())
    monkeypatch.setattr("app.services.hotspot_aggregation_service.select_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "app.services.hotspot_aggregation_service.insert_rows",
        lambda table, rows: inserted_rows.extend(rows) or rows,
    )

    result = aggregate_hotspots(["mock"], limit=10, min_score=0)

    assert result["top_hotspots"][0].keys() >= {
        "keyword",
        "source",
        "heat_score",
        "final_hotspot_score",
        "score_breakdown",
        "score_reasons",
        "source_count",
    }
    assert inserted_rows[0]["heat_score"] == 77
    assert inserted_rows[0]["final_hotspot_score"] != inserted_rows[0]["heat_score"]
    assert inserted_rows[0]["source_count"] == 1


def test_aggregation_source_count_for_merged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    class SourceProvider:
        def __init__(self, source: str) -> None:
            self.source = source

        def collect(self, limit: int = 20) -> list[dict]:
            return [{"keyword": "恋爱人格", "source": self.source, "raw_text": self.source, "heat_score": 80}]

    monkeypatch.setattr(
        "app.services.hotspot_aggregation_service.get_hotspot_provider",
        lambda source: SourceProvider(source),
    )

    result = build_aggregation_candidates(["mock", "manual"], limit=10)

    assert len(result["items"]) == 1
    assert result["items"][0]["source"] == "manual,mock"
    assert result["items"][0]["source_detail"]["merged_duplicates"] == 1


def test_collect_missing_schema_error_mentions_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    class MockProvider:
        def collect(self, limit: int = 20) -> list[dict]:
            return [{"keyword": "人格测试", "source": "mock", "heat_score": 50}]

    monkeypatch.setattr("app.services.hotspot_collection_service.get_hotspot_provider", lambda source: MockProvider())
    monkeypatch.setattr("app.services.hotspot_collection_service.select_rows", lambda *args, **kwargs: [])

    def fail_insert(table: str, rows: list[dict]) -> list[dict]:
        raise DatabaseError("Could not find the 'final_hotspot_score' column")

    monkeypatch.setattr("app.services.hotspot_collection_service.insert_rows", fail_insert)

    with pytest.raises(RuntimeError, match="sql/003_add_hotspot_scoring_fields.sql"):
        collect_hotspots_from_provider("mock", limit=10)
