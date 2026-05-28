from __future__ import annotations

from typing import Any


def assemble_quiz_product(
    design: dict[str, Any],
    questions_payload: dict[str, Any],
    profiles_payload: dict[str, Any],
    promotion: dict[str, Any],
) -> dict[str, Any]:
    title = str(design.get("title") or design.get("quiz_title") or "你的阶段状态说明书")
    return {
        "title": title,
        "subtitle": str(design.get("subtitle") or "用一组轻场景，看见你最近的默认反应。"),
        "product_title": str(design.get("product_title") or f"{title}专属报告"),
        "product_description": str(design.get("product_description") or "包含完整结果卡、维度分析、长文解读、行动建议和分享文案。"),
        "quiz_domain": str(design.get("quiz_domain") or "custom"),
        "quiz_tone": str(design.get("quiz_tone") or "gentle_insight"),
        "dimensions": list(design.get("dimensions") or []),
        "questions": list(questions_payload.get("questions") or questions_payload.get("items") or []),
        "result_profiles": list(profiles_payload.get("result_profiles") or profiles_payload.get("profiles") or []),
        "xhs_promotion_package": promotion.get("xhs_promotion_package") or promotion,
    }
