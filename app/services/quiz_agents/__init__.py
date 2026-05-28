from __future__ import annotations

from app.services.quiz_agents.assembler import assemble_quiz_product
from app.services.quiz_agents.product_designer import PRODUCT_DESIGNER_PROMPT
from app.services.quiz_agents.quality_critic import QUALITY_CRITIC_PROMPT
from app.services.quiz_agents.question_writer import QUESTION_WRITER_PROMPT
from app.services.quiz_agents.repair_agent import REPAIR_AGENT_PROMPT
from app.services.quiz_agents.result_profile_writer import COMPACT_RESULT_PROFILE_WRITER_PROMPT, RESULT_PROFILE_WRITER_PROMPT
from app.services.quiz_agents.topic_strategist import TOPIC_STRATEGIST_PROMPT
from app.services.quiz_agents.xhs_promotion_writer import XHS_PROMOTION_WRITER_PROMPT


AGENT_SYSTEM_PROMPTS = {
    "topic_strategist": TOPIC_STRATEGIST_PROMPT,
    "product_designer": PRODUCT_DESIGNER_PROMPT,
    "question_writer": QUESTION_WRITER_PROMPT,
    "result_profile_writer": RESULT_PROFILE_WRITER_PROMPT,
    "compact_result_profile_writer": COMPACT_RESULT_PROFILE_WRITER_PROMPT,
    "xhs_promotion_writer": XHS_PROMOTION_WRITER_PROMPT,
    "quality_critic": QUALITY_CRITIC_PROMPT,
    "repair_agent": REPAIR_AGENT_PROMPT,
}


__all__ = [
    "AGENT_SYSTEM_PROMPTS",
    "assemble_quiz_product",
]
