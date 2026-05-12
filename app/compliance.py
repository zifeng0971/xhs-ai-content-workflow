from __future__ import annotations

FORBIDDEN_WORDS = ["诊断", "治疗", "治愈", "抑郁症", "人格障碍", "创伤治疗", "药物", "临床"]
REQUIRED_DISCLAIMER = "本测试仅供娱乐和自我探索参考，不构成心理诊断或专业咨询建议。"


def check_forbidden_words(text: str) -> list[str]:
    normalized = text.replace(REQUIRED_DISCLAIMER, "")
    return [word for word in FORBIDDEN_WORDS if word in normalized]
