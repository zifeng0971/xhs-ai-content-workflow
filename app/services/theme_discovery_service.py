from __future__ import annotations

from typing import Any

from app.config import get_settings
from app.providers.deepseek import DeepSeekProvider
from app.services.quiz_generation_runner import QUIZ_DOMAINS


THEME_IDEA_FIELDS = [
    "theme_title",
    "domain",
    "quiz_tone",
    "target_user",
    "why_it_may_work",
    "xhs_angle",
    "result_style",
    "risk_notes",
    "estimated_shareability",
]


def generate_theme_ideas(
    *,
    domain: str | None = None,
    count: int = 8,
    source: str = "mixed",
    keyword: str | None = None,
    llm: Any | None = None,
) -> list[dict[str, Any]]:
    normalized_domain = domain if domain in QUIZ_DOMAINS else "custom"
    count = max(1, min(10, int(count or 8)))
    if llm is None:
        llm = DeepSeekProvider(settings=get_settings(), model=get_settings().quiz_generation_model)
    prompt = (
        "你是 Theme Discovery Agent，负责为小红书互动测试商品提出高传播潜力主题。"
        "只输出 JSON object：{\"ideas\":[...]}。每个 idea 必须包含 theme_title,domain,quiz_tone,"
        "target_user,why_it_may_work,xhs_angle,result_style,risk_notes,estimated_shareability。"
    )
    user_prompt = (
        f"domain={normalized_domain}\nsource={source}\nkeyword={keyword or ''}\ncount={count}\n"
        "主题可覆盖职场、宠物、赛博算命、原生家庭、亲密关系、城市生活、消费人格、情绪状态、社交风格、生活方式。"
    )
    payload = llm.generate_json(prompt, user_prompt, temperature=0.72)
    ideas = payload.get("ideas") if isinstance(payload, dict) else []
    if not isinstance(ideas, list):
        return []
    return [_normalize_idea(item, normalized_domain) for item in ideas[:count] if isinstance(item, dict)]


def deterministic_theme_ideas(domain: str | None = None, keyword: str | None = None, count: int = 8) -> list[dict[str, Any]]:
    normalized_domain = domain if domain in QUIZ_DOMAINS else "custom"
    base_keyword = keyword or _domain_label(normalized_domain)
    templates = [
        ("你在关系里的默认反应，可能很早就写好了", "family_origin", "gentle_insight"),
        ("如果狗狗会写日记，它会怎么描述你", "pet", "cute_pet"),
        ("给你的精神状态抽一张赛博签", "cyber_fortune", "cyber_fortune"),
        ("你在团队里的隐藏使用说明书", "workplace", "meme_profile"),
        ("你真正适合的城市生活节奏", "city_lifestyle", "lifestyle_editorial"),
        ("你的消费人格在替你守护什么", "consumption", "meme_profile"),
        ("你的社交电量到底花在哪里", "social_style", "meme_profile"),
        ("最近的情绪天气预报", "emotion_state", "meme_profile"),
    ]
    if normalized_domain != "custom":
        templates = [item for item in templates if item[1] == normalized_domain] or templates
    ideas = []
    for title, item_domain, tone in templates[: max(1, min(10, count))]:
        ideas.append(
            _normalize_idea(
                {
                    "theme_title": title if not keyword else f"{base_keyword}：{title}",
                    "domain": item_domain,
                    "quiz_tone": tone,
                    "target_user": "喜欢截图分享、轻量自我观察和朋友间讨论的小红书用户",
                    "why_it_may_work": "主题有明确生活场景和情绪钩子，适合评论区讨论和结果卡传播。",
                    "xhs_angle": "从真实吐槽或日常观察切入，自然引到测试入口。",
                    "result_style": "结果名有记忆点，结果卡适合截图。",
                    "risk_notes": "避免医疗诊断化、硬广和攻击性标签。",
                    "estimated_shareability": 86,
                },
                item_domain,
            )
        )
    return ideas


def _normalize_idea(item: dict[str, Any], default_domain: str) -> dict[str, Any]:
    domain = str(item.get("domain") or default_domain or "custom")
    if domain not in QUIZ_DOMAINS:
        domain = "custom"
    normalized = {
        "theme_title": str(item.get("theme_title") or "新的互动测试主题"),
        "domain": domain,
        "quiz_tone": str(item.get("quiz_tone") or "gentle_insight"),
        "target_user": str(item.get("target_user") or ""),
        "why_it_may_work": str(item.get("why_it_may_work") or ""),
        "xhs_angle": str(item.get("xhs_angle") or ""),
        "result_style": str(item.get("result_style") or ""),
        "risk_notes": str(item.get("risk_notes") or ""),
        "estimated_shareability": int(item.get("estimated_shareability") or 0),
    }
    return normalized


def _domain_label(domain: str) -> str:
    return {
        "family_origin": "原生家庭",
        "relationship": "亲密关系",
        "workplace": "职场",
        "pet": "宠物",
        "cyber_fortune": "赛博算命",
        "city_lifestyle": "城市生活",
        "consumption": "消费人格",
        "emotion_state": "情绪状态",
        "social_style": "社交风格",
        "lifestyle": "生活方式",
    }.get(domain, "自定义")
