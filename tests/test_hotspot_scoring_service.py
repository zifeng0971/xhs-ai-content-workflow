from __future__ import annotations

from app.services.hotspot_scoring_service import build_score_breakdown, score_hotspot


def test_build_score_breakdown_format() -> None:
    scored = score_hotspot({"keyword": "恋爱人格测试", "heat_score": 80}, source_weight=0.8)
    scored["source_weight"] = 0.8

    breakdown = build_score_breakdown(scored)
    assert breakdown["trend_score"] == scored["trend_score"]
    assert breakdown["heat_score"] == scored["heat_score"]
    assert breakdown["controversy_score"] == scored["controversy_score"]
    assert breakdown["testability_score"] == scored["testability_score"]
    assert breakdown["commercial_fit_score"] == scored["commercial_fit_score"]
    assert breakdown["risk_score"] == scored["risk_score"]
    assert breakdown["source_weight"] == 0.8


def test_final_hotspot_score_can_differ_from_heat_score() -> None:
    scored = score_hotspot({"keyword": "恋爱人格测试", "raw_text": "情绪关系", "heat_score": 20})

    assert scored["trend_score"] == 20
    assert scored["final_hotspot_score"] != 20
    assert scored["final_hotspot_score"] > scored["trend_score"]
