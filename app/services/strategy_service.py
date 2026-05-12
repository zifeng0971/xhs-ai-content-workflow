from __future__ import annotations

import json
from typing import Any

from app.config import get_settings
from app.db import insert_rows, select_rows
from app.services.topic_service import insert_next_topics


def mock_strategy_review() -> dict[str, Any]:
    return {
        "summary": "本轮使用 mock 策略复盘：优先延展高互动情绪关系类选题，继续保持轻量自我探索表达。",
        "next_topics": [
            {
                "topic_name": "测测你在亲密关系里最容易隐藏哪种需求",
                "target_user": "关注恋爱关系和自我理解的用户",
                "test_type": "关系模式测试",
                "topic_score": 78,
                "conversion_potential": 72,
            }
        ],
    }


def review_strategy(limit: int = 20) -> dict[str, Any]:
    settings = get_settings()
    metrics = select_rows("metrics", limit=limit, order="created_at.desc")
    packages = select_rows("content_packages", limit=limit, order="created_at.desc")
    posts = select_rows("posts", limit=limit, order="created_at.desc")

    if not settings.gemini_api_key:
        review = mock_strategy_review()
    else:
        review = mock_strategy_review()
        review["summary"] = "GEMINI_API_KEY detected, but Gemini strategy provider is reserved for the next implementation pass."

    created_memory = insert_rows(
        "strategy_memory",
        [
            {
                "strategy_type": "daily_review",
                "content": review["summary"],
                "score": 0,
                "evidence": {"metrics": metrics, "posts": posts, "content_packages": packages},
            }
        ],
    )
    inserted_topics = insert_next_topics(review.get("next_topics", []))
    return {"strategy_memory_created": len(created_memory), "next_topics_created": inserted_topics, "review": review}
