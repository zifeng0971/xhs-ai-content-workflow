from __future__ import annotations

from pathlib import Path
from typing import Any

from app.db import insert_rows, select_rows, update_row
from app.models import ContentPackage
from app.providers.llm_base import LLMProvider
from app.scoring import estimate_content_quality
from app.services.strategy_service import format_strategy_context, get_strategy_context

PROMPT_DIR = Path(__file__).resolve().parents[2] / "prompts"


def generate_content_packages(llm: LLMProvider, limit: int = 3) -> dict[str, Any]:
    system_prompt = (PROMPT_DIR / "content_generation.md").read_text(encoding="utf-8")
    strategy_text = format_strategy_context(get_strategy_context(limit=20))
    strategy_context_used = bool(strategy_text)
    topics = select_rows("topics", filters={"status": "eq.ready_to_generate"}, limit=limit)
    errors: list[dict[str, Any]] = []
    created_count = 0
    processed_count = 0

    for topic in topics:
        user_prompt = (
            f"选题名称：{topic.get('topic_name')}\n"
            f"目标用户：{topic.get('target_user') or ''}\n"
            f"测试类型：{topic.get('test_type') or ''}\n"
            f"{strategy_text}"
        )
        try:
            package = ContentPackage.model_validate(llm.generate_json(system_prompt, user_prompt, 0.75))
            first_result = package.results[0] if package.results else None
            row = {
                "topic_id": topic["id"],
                "title": package.titles[0] if package.titles else package.topic,
                "titles": package.titles,
                "cover_text": package.cover_text,
                "caption": package.caption,
                "questions": [question.model_dump() for question in package.questions],
                "results": [result.model_dump() for result in package.results],
                "free_result": first_result.free_version if first_result else "",
                "paid_result": first_result.paid_version if first_result else "",
                "hashtags": package.hashtags,
                "cta": package.cta,
                "compliance_note": package.compliance_note,
                "quality_score": estimate_content_quality(package),
                "status": "pending_review",
            }
            created_count += len(insert_rows("content_packages", [row]))
            update_row("topics", topic["id"], {"status": "generated"})
            processed_count += 1
        except Exception as exc:
            errors.append({"topic_id": topic.get("id"), "error": str(exc)})

    return {
        "processed": processed_count,
        "created": created_count,
        "strategy_context_used": strategy_context_used,
        "errors": errors,
    }
