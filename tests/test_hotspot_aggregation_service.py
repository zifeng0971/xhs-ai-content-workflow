from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.services.hotspot_aggregation_service import aggregate_hotspots, build_aggregation_candidates
from app.services.hotspot_scoring_service import score_hotspot


def test_score_hotspot_uses_rule_based_signals() -> None:
    result = score_hotspot(
        {
            "keyword": "高敏感人格恋爱测试",
            "raw_text": "关系里的焦虑、依恋和情绪模式",
            "heat_score": 90,
        }
    )

    assert result["trend_score"] == 90
    assert result["emotion_score"] > 50
    assert result["testability_score"] > 50
    assert result["commercial_score"] > 50
    assert 0 <= result["final_hotspot_score"] <= 100
    assert result["score_reasons"]


def test_build_aggregation_candidates_merges_duplicate_keywords(monkeypatch) -> None:
    class DuplicateProvider:
        def collect(self, limit: int = 20) -> list[dict]:
            return [
                {"keyword": "高敏感人格", "source": "mock", "raw_text": "人格测试", "heat_score": 80},
                {"keyword": " 高敏感人格 ", "source": "mock", "raw_text": "情绪关系", "heat_score": 90},
            ]

    monkeypatch.setattr("app.services.hotspot_aggregation_service.get_hotspot_provider", lambda source: DuplicateProvider())

    result = build_aggregation_candidates(["mock"], limit=10)

    assert result["collected"] == 2
    assert len(result["items"]) == 1
    assert result["items"][0]["keyword"] == "高敏感人格"
    assert "人格测试" in result["items"][0]["raw_text"]
    assert "情绪关系" in result["items"][0]["raw_text"]


def test_aggregate_hotspots_writes_schema_score_fields(monkeypatch) -> None:
    inserted_rows: list[dict] = []

    class MockProvider:
        def collect(self, limit: int = 20) -> list[dict]:
            return [{"keyword": "恋爱关系人格测试", "source": "mock", "raw_text": "情绪模式", "heat_score": 88}]

    monkeypatch.setattr("app.services.hotspot_aggregation_service.get_hotspot_provider", lambda source: MockProvider())
    monkeypatch.setattr("app.services.hotspot_aggregation_service.select_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "app.services.hotspot_aggregation_service.insert_rows",
        lambda table, rows: inserted_rows.extend(rows) or rows,
    )

    result = aggregate_hotspots(["mock"], limit=10, min_score=50)

    assert result["inserted"] == 1
    assert inserted_rows[0]["heat_score"] == 88
    assert inserted_rows[0]["final_hotspot_score"] == result["top_hotspots"][0]["final_hotspot_score"]
    assert inserted_rows[0]["score_breakdown"]["trend_score"] == 88
    assert isinstance(inserted_rows[0]["score_reasons"], list)
    assert inserted_rows[0]["source_count"] == 1
    assert inserted_rows[0]["source_detail"]["sources"] == ["mock"]
    assert inserted_rows[0]["status"] == "new"


def test_hotspot_aggregate_api_uses_unified_response(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.main.aggregate_hotspots_fn",
        lambda sources, limit, min_score, allow_public_fetch=False: {
            "sources": sources,
            "collected": 0,
            "deduped": 0,
            "inserted": 0,
            "filtered_low_score": 0,
            "top_hotspots": [],
        },
    )

    response = TestClient(app).post("/hotspots/aggregate?sources=mock&limit=10&min_score=60")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["data"]["sources"] == ["mock"]
