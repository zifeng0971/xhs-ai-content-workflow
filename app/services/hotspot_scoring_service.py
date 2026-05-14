from __future__ import annotations

from typing import Any


EMOTION_KEYWORDS = [
    "恋爱",
    "暧昧",
    "分手",
    "焦虑",
    "高敏感",
    "回避型",
    "依恋",
    "原生家庭",
    "自卑",
    "内耗",
    "人格",
    "MBTI",
    "测试",
    "情绪",
    "社交",
    "亲密关系",
]

TESTABILITY_KEYWORDS = [
    "人格",
    "类型",
    "测试",
    "等级",
    "倾向",
    "模式",
    "关系",
    "情绪",
    "恋爱",
    "MBTI",
    "依恋",
    "高敏感",
]

COMMERCIAL_KEYWORDS = [
    "恋爱",
    "关系",
    "人格",
    "情绪",
    "原生家庭",
    "内耗",
    "吸引力",
    "复合",
    "暧昧",
    "社交",
]


def score_hotspot(hotspot: dict[str, Any], source_weight: float = 1.0) -> dict[str, Any]:
    text = _combined_text(hotspot)
    trend_score, trend_reason = _trend_score(hotspot.get("heat_score"))
    emotion_score, emotion_hits = _keyword_score(text, EMOTION_KEYWORDS, base=35, per_hit=12)
    testability_score, testability_hits = _keyword_score(text, TESTABILITY_KEYWORDS, base=30, per_hit=14)
    commercial_score, commercial_hits = _keyword_score(text, COMMERCIAL_KEYWORDS, base=25, per_hit=13)

    raw_final = (
        0.35 * trend_score
        + 0.25 * emotion_score
        + 0.25 * testability_score
        + 0.15 * commercial_score
    )
    final_score = _clamp(raw_final * source_weight)
    reasons: list[str] = [trend_reason]
    reasons.extend(_reason("emotion", emotion_hits))
    reasons.extend(_reason("testability", testability_hits))
    reasons.extend(_reason("commercial", commercial_hits))
    if source_weight != 1.0:
        reasons.append(f"source_weight={source_weight:g}")

    return {
        "trend_score": round(trend_score, 2),
        "emotion_score": round(emotion_score, 2),
        "testability_score": round(testability_score, 2),
        "commercial_score": round(commercial_score, 2),
        "final_hotspot_score": round(final_score, 2),
        "score_reasons": reasons,
    }


def build_score_breakdown(scored_hotspot: dict[str, Any]) -> dict[str, Any]:
    return {
        "trend_score": scored_hotspot.get("trend_score", 0),
        "emotion_score": scored_hotspot.get("emotion_score", 0),
        "testability_score": scored_hotspot.get("testability_score", 0),
        "commercial_score": scored_hotspot.get("commercial_score", 0),
        "source_weight": scored_hotspot.get("source_weight", 1.0),
    }


def _combined_text(hotspot: dict[str, Any]) -> str:
    return " ".join(
        str(hotspot.get(field) or "")
        for field in ["keyword", "raw_title", "raw_text", "category", "emotion_tag"]
    ).upper()


def _trend_score(value: Any) -> tuple[float, str]:
    number = _number(value)
    if number is None:
        return 50.0, "trend: default 50"
    if number <= 0:
        return 0.0, "trend: heat_score <= 0"
    if number <= 100:
        return _clamp(number), "trend: heat_score normalized 0-100"
    if number <= 1000:
        return _clamp(number / 10), "trend: heat_score scaled by /10"
    return _clamp(number / 100), "trend: heat_score scaled by /100"


def _keyword_score(text: str, keywords: list[str], base: float, per_hit: float) -> tuple[float, list[str]]:
    hits = [keyword for keyword in keywords if keyword.upper() in text]
    return _clamp(base + per_hit * len(hits)), hits


def _reason(label: str, hits: list[str]) -> list[str]:
    if not hits:
        return [f"{label}: no keyword hit"]
    return [f"{label}: {', '.join(hits[:5])}"]


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            return None
    return None


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, float(value)))
