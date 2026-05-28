from __future__ import annotations

import math
from typing import Any


def score_quiz(
    dimensions: list[str],
    questions: list[dict[str, Any]],
    answers: list[dict[str, Any]],
    result_profiles: list[dict[str, Any]],
) -> dict[str, Any]:
    dimension_scores = {dimension: 0.0 for dimension in dimensions}
    question_by_order = {int(q.get("question_order") or 0): q for q in questions}

    for answer in answers:
        order = int(answer.get("question_order") or 0)
        label = str(answer.get("label") or "").strip()
        question = question_by_order.get(order)
        if not question:
            continue
        option = _find_option(question.get("options_json") or [], label)
        if not option:
            continue
        for dimension, value in (option.get("scores") or {}).items():
            if dimension in dimension_scores:
                dimension_scores[dimension] += float(value or 0)

    normalized_scores = _normalize_scores(dimension_scores)
    ranked_profiles = _rank_profiles(normalized_scores, result_profiles)
    profile = ranked_profiles[0][0] if ranked_profiles else {}
    similarity = ranked_profiles[0][1] if ranked_profiles else 0.0
    second_profile = ranked_profiles[1][0] if len(ranked_profiles) > 1 else {}
    second_similarity = ranked_profiles[1][1] if len(ranked_profiles) > 1 else 0.0
    confidence = _match_confidence(similarity, second_similarity)
    result_payload = {
        "user_dimension_scores": normalized_scores,
        "matched_profile": profile,
        "similarity_score": similarity,
        "second_best_profile": second_profile,
        "match_confidence": confidence,
        "dimension_scores": normalized_scores,
        "raw_dimension_scores": dimension_scores,
        "result_profile": profile,
        "similarity": similarity,
        "disclaimer": "本测试仅供娱乐和自我探索参考，不构成心理诊断或专业咨询建议。",
    }
    return {
        "dimension_scores": normalized_scores,
        "result_profile_key": profile.get("key") if profile else None,
        "result_payload": result_payload,
    }


def _find_option(options: list[dict[str, Any]], label: str) -> dict[str, Any] | None:
    for option in options:
        if str(option.get("label") or "").strip() == label:
            return option
    return None


def _normalize_scores(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    values = list(scores.values())
    low = min(values)
    high = max(values)
    if math.isclose(low, high):
        return {key: 50.0 for key in scores}
    return {key: round((value - low) / (high - low) * 100, 2) for key, value in scores.items()}


def _rank_profiles(scores: dict[str, float], profiles: list[dict[str, Any]]) -> list[tuple[dict[str, Any], float]]:
    ranked = []
    for profile in profiles:
        vector = {key: float(value or 0) for key, value in (profile.get("dimension_vector") or {}).items()}
        similarity = _cosine_similarity(scores, vector)
        ranked.append((profile, round(similarity, 4)))
    return sorted(ranked, key=lambda item: item[1], reverse=True)


def _match_confidence(best: float, second: float) -> str:
    margin = best - second
    if best >= 0.98 and margin >= 0.03:
        return "high"
    if best >= 0.9 and margin >= 0.015:
        return "medium"
    return "exploratory"


def _cosine_similarity(left: dict[str, float], right: dict[str, float]) -> float:
    keys = set(left) | set(right)
    if not keys:
        return 0.0
    dot = sum(float(left.get(key, 0)) * float(right.get(key, 0)) for key in keys)
    left_norm = math.sqrt(sum(float(left.get(key, 0)) ** 2 for key in keys))
    right_norm = math.sqrt(sum(float(right.get(key, 0)) ** 2 for key in keys))
    if math.isclose(left_norm, 0) or math.isclose(right_norm, 0):
        return 0.0
    return dot / (left_norm * right_norm)
