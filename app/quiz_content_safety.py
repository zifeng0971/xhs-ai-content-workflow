from __future__ import annotations

from typing import Any


INTERNAL_PLACEHOLDER_TERMS = (
    "待精修",
    "还需优化",
    "正式发布前",
    "用于预览",
    "预览版",
    "预览",
    "预览结果",
    "内部预览",
    "最终发布前",
    "待补充",
    "占位",
    "TODO",
    "fallback",
    "degraded",
    "preview",
    "Final 模式",
    "Final",
)


RESULT_CONTENT_KEYS = {
    "name",
    "subtitle",
    "tags",
    "result_card_title",
    "one_liner",
    "summary",
    "detailed_description",
    "dimension_analysis",
    "why_you_match",
    "strengths",
    "blind_spots",
    "advice",
    "suitable_scenarios",
    "unsuitable_scenarios",
    "share_text",
    "xhs_share_caption",
    "pet_inner_voice",
    "what_your_pet_wants_to_say",
    "owner_pet_dynamic",
    "cyber_oracle",
    "today_energy",
    "lucky_hint",
    "avoid_hint",
    "workplace_positioning",
    "collaboration_style",
    "energy_drain_source",
    "survival_manual",
    "city_match_type",
    "life_rhythm",
    "ideal_scene",
    "unsuitable_city_traits",
}


def contains_internal_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        lowered = value.lower()
        return any(term.lower() in lowered for term in INTERNAL_PLACEHOLDER_TERMS)
    if isinstance(value, dict):
        return any(contains_internal_placeholder(item) for key, item in value.items() if key != "metadata")
    if isinstance(value, list):
        return any(contains_internal_placeholder(item) for item in value)
    return False


def assert_no_internal_placeholders(value: Any, *, context: str = "result content") -> None:
    if contains_internal_placeholder(value):
        raise ValueError(f"{context} contains internal placeholder copy.")


def sanitize_result_content(value: Any, *, field_name: str = "") -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            if key == "metadata":
                sanitized[key] = item
            else:
                sanitized[key] = sanitize_result_content(item, field_name=str(key))
        return sanitized
    if isinstance(value, list):
        return [sanitize_result_content(item, field_name=field_name) for item in value]
    if isinstance(value, str) and contains_internal_placeholder(value):
        return _natural_replacement(field_name)
    return value


def _natural_replacement(field_name: str) -> str:
    field = field_name.lower()
    if field in {"tags"}:
        return "真实状态"
    if field in {"blind_spots", "unsuitable_scenarios", "avoid_hint"}:
        return "偶尔会想得太多，容易把简单选择变成需要反复权衡的事情。"
    if field in {"strengths", "suitable_scenarios"}:
        return "很适合用来观察自己近期的状态、偏好和关系里的真实反应。"
    if field in {"why_you_match"}:
        return "你的选择反复指向这类反应模式，所以这张结果卡和你当前状态比较贴近。"
    if field in {"advice", "survival_manual"}:
        return "接下来可以先选一个最有共鸣的小动作去尝试，让结果变成更好理解自己的线索。"
    if field in {"share_text", "xhs_share_caption"}:
        return "这张结果卡有点像把我最近的状态截图了，关键词和反应模式都挺有代入感。"
    if field in {"dimension_analysis"}:
        return "这个维度体现了你在当前主题里的稳定倾向，也解释了你为什么会被这个结果匹配到。"
    if field in {"detailed_description", "summary", "one_liner", "subtitle", "result_card_title"}:
        return "你在这个主题里呈现出很清晰的反应模式：既有自己的判断，也会在关系、情绪和现实感之间寻找平衡。"
    return "这部分内容已经整理成适合直接阅读的结果描述。"
