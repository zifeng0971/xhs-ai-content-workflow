from __future__ import annotations

import json
from typing import Any

from app.config import get_settings
from app.db import insert_rows, select_rows


def get_strategy_context(limit: int = 20) -> dict[str, Any]:
    rows = select_rows("strategy_memory", limit=limit, order="created_at.desc")
    context = {
        "title_patterns": [],
        "avoid_words": [],
        "prompt_updates": [],
        "winning_topics": [],
    }
    for row in rows:
        strategy_type = row.get("strategy_type")
        content = row.get("content")
        if not content:
            continue
        if strategy_type == "title_pattern":
            context["title_patterns"].append(content)
        elif strategy_type == "avoid_word":
            context["avoid_words"].append(content)
        elif strategy_type == "prompt_update":
            context["prompt_updates"].append(content)
        elif strategy_type == "winning_topic":
            context["winning_topics"].append(content)
    return context


def format_strategy_context(context: dict[str, Any]) -> str:
    if not any(context.values()):
        return ""
    payload = {
        "high_score_title_patterns": context.get("title_patterns", [])[:5],
        "avoid_words": context.get("avoid_words", [])[:10],
        "prompt_updates": context.get("prompt_updates", [])[:5],
        "winning_topics": context.get("winning_topics", [])[:5],
    }
    return "策略记忆上下文（优先参考，避免过度展开）：\n" + json.dumps(payload, ensure_ascii=False)


def mock_strategy_review(metrics: list[dict[str, Any]], packages: list[dict[str, Any]]) -> dict[str, Any]:
    if not metrics:
        return {
            "winning_topics": [],
            "losing_topics": [],
            "winning_title_patterns": [],
            "avoid_words": [],
            "next_topics": [],
            "prompt_updates": {},
            "missing_context": ["metrics"],
        }

    sorted_metrics = sorted(metrics, key=lambda item: float(item.get("content_score") or 0), reverse=True)
    best = sorted_metrics[0] if sorted_metrics else {}
    worst = sorted_metrics[-1] if len(sorted_metrics) > 1 else {}
    best_package = _find_package(packages, best.get("content_package_id"))
    worst_package = _find_package(packages, worst.get("content_package_id"))
    best_title = best_package.get("title") or "高互动心理测试选题"
    worst_title = worst_package.get("title") or "低互动心理测试选题"

    return {
        "winning_topics": [
            {
                "topic": best_title,
                "reason": "mock review 根据 content_score 识别为当前高表现内容。",
                "evidence": {"content_score": best.get("content_score", 0), "views": best.get("views", 0)},
            }
        ],
        "losing_topics": [
            {
                "topic": worst_title,
                "reason": "mock review 根据 content_score 识别为需要观察或迭代的内容。",
                "evidence": {"content_score": worst.get("content_score", 0), "views": worst.get("views", 0)},
            }
        ]
        if worst
        else [],
        "winning_title_patterns": ["用一个具体关系场景提问，标题保留自我代入感"],
        "avoid_words": ["诊断", "治愈", "人格障碍"],
        "next_topics": [
            {
                "topic_name": "测测你在关系里最容易被哪种细节打动",
                "target_user": "关注亲密关系、自我觉察和情绪价值的用户",
                "test_type": "关系模式测试",
                "topic_score": 82,
                "conversion_potential": 76,
            }
        ],
        "prompt_updates": {
            "title_style": "标题使用轻问题句，强调场景感和分享欲。",
            "result_style": "结果描述先共情，再给轻量建议，避免标签化。",
            "risk_control": "避免医学化、诊断化、治疗承诺和绝对化判断。",
        },
        "missing_context": [],
    }


def _find_package(packages: list[dict[str, Any]], package_id: Any) -> dict[str, Any]:
    for package in packages:
        if package.get("id") == package_id:
            return package
    return {}


def _memory_rows(review: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pattern in review.get("winning_title_patterns", []):
        rows.append({"strategy_type": "title_pattern", "content": str(pattern), "score": 1, "evidence": review})
    for word in review.get("avoid_words", []):
        rows.append({"strategy_type": "avoid_word", "content": str(word), "score": -1, "evidence": review})
    for key, value in (review.get("prompt_updates") or {}).items():
        rows.append({"strategy_type": "prompt_update", "content": f"{key}: {value}", "score": 1, "evidence": review})
    for topic in review.get("winning_topics", []):
        rows.append({"strategy_type": "winning_topic", "content": topic.get("topic", ""), "score": 1, "evidence": topic})
    for topic in review.get("losing_topics", []):
        rows.append({"strategy_type": "losing_topic", "content": topic.get("topic", ""), "score": -1, "evidence": topic})
    return [row for row in rows if row["content"]]


def review_strategy(limit: int = 20) -> dict[str, Any]:
    from app.services.topic_service import insert_next_topics

    settings = get_settings()
    metrics = select_rows("metrics", limit=limit, order="created_at.desc")
    packages = select_rows("content_packages", limit=limit, order="created_at.desc")
    posts = select_rows("posts", limit=limit, order="created_at.desc")

    if not settings.gemini_api_key:
        review = mock_strategy_review(metrics, packages)
    else:
        review = mock_strategy_review(metrics, packages)
        review["provider_note"] = "GEMINI_API_KEY detected, but Gemini strategy provider is reserved for a future provider-layer integration."

    rows = _memory_rows(review)
    created_memory = insert_rows("strategy_memory", rows) if rows else []
    inserted_topics = insert_next_topics(review.get("next_topics", []))
    return {
        "metrics_count": len(metrics),
        "posts_count": len(posts),
        "content_packages_count": len(packages),
        "strategy_memory_created": len(created_memory),
        "next_topics_created": inserted_topics,
        "review": review,
    }
