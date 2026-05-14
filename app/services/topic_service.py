from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from app.db import DatabaseError, insert_rows, select_rows, update_row
from app.models import TopicGenerationResult
from app.providers.llm_base import LLMProvider
from app.services.strategy_service import format_strategy_context, get_strategy_context

PROMPT_DIR = Path(__file__).resolve().parents[2] / "prompts"


def generate_topics_from_hotspots(llm: LLMProvider, limit: int = 5) -> dict[str, Any]:
    system_prompt = (PROMPT_DIR / "topic_generation.md").read_text(encoding="utf-8")
    strategy_text = format_strategy_context(get_strategy_context(limit=20))
    strategy_context_used = bool(strategy_text)
    hotspots = _select_new_hotspots(limit)
    errors: list[dict[str, Any]] = []
    created_count = 0
    processed_count = 0

    for hotspot in hotspots:
        user_prompt = (
            f"热点关键词：{hotspot.get('keyword')}\n"
            f"来源：{hotspot.get('source') or 'unknown'}\n"
            f"原始标题：{hotspot.get('raw_title') or ''}\n"
            f"原始文本：{hotspot.get('raw_text') or ''}\n"
            f"{strategy_text}"
        )
        try:
            result = TopicGenerationResult.model_validate(llm.generate_json(system_prompt, user_prompt, 0.65))
            rows = [
                {
                    "hotspot_id": hotspot["id"],
                    "topic_name": topic.topic_name,
                    "target_user": topic.target_user,
                    "test_type": topic.test_type,
                    "topic_score": topic.topic_score,
                    "conversion_potential": topic.conversion_potential,
                    "status": "ready_to_generate",
                }
                for topic in result.topics
            ]
            created_count += len(insert_rows("topics", rows))
            update_row("hotspots", hotspot["id"], {"status": "processed"})
            processed_count += 1
        except Exception as exc:
            errors.append({"hotspot_id": hotspot.get("id"), "error": str(exc)})

    return {
        "processed": processed_count,
        "created": created_count,
        "strategy_context_used": strategy_context_used,
        "errors": errors,
    }


def insert_next_topics(topics: list[dict[str, Any]], hotspot_id: Optional[str] = None) -> int:
    rows = [
        {
            "hotspot_id": hotspot_id,
            "topic_name": topic.get("topic_name") or topic.get("name") or str(topic),
            "target_user": topic.get("target_user"),
            "test_type": topic.get("test_type", "strategy_generated"),
            "topic_score": topic.get("topic_score", 0),
            "conversion_potential": topic.get("conversion_potential", 0),
            "status": "ready_to_generate",
        }
        for topic in topics
    ]
    return len(insert_rows("topics", rows)) if rows else 0


def _select_new_hotspots(limit: int) -> list[dict[str, Any]]:
    try:
        return select_rows("hotspots", filters={"status": "eq.new"}, limit=limit, order="final_hotspot_score.desc")
    except DatabaseError as exc:
        if "final_hotspot_score" not in str(exc):
            raise
        return select_rows("hotspots", filters={"status": "eq.new"}, limit=limit, order="heat_score.desc")
