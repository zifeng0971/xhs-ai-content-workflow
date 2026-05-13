from __future__ import annotations

from app.providers.hotspot_base import HotspotProvider, HotspotRecord


class MockHotspotProvider(HotspotProvider):
    def collect(self, limit: int = 20) -> list[HotspotRecord]:
        samples: list[HotspotRecord] = [
            {
                "keyword": "回避型依恋",
                "source": "mock",
                "raw_title": "你是真的独立，还是回避型依恋？",
                "raw_text": "关系里越靠近越想逃的人，常常有这些表现。",
                "heat_score": 92,
                "category": "relationship",
                "emotion_tag": "anxiety",
            },
            {
                "keyword": "高敏感人格",
                "source": "mock",
                "raw_title": "高敏感不是玻璃心",
                "raw_text": "测测你是哪一种高敏感能量类型。",
                "heat_score": 88,
                "category": "self_exploration",
                "emotion_tag": "resonance",
            },
            {
                "keyword": "恋爱脑",
                "source": "mock",
                "raw_title": "恋爱脑自救测试",
                "raw_text": "你在关系里容易把自己放到第几位？",
                "heat_score": 84,
                "category": "relationship",
                "emotion_tag": "curiosity",
            },
            {
                "keyword": "边界感",
                "source": "mock",
                "raw_title": "你的边界感健康吗？",
                "raw_text": "从聊天、拒绝、亲密关系里看边界模式。",
                "heat_score": 81,
                "category": "relationship",
                "emotion_tag": "reflection",
            },
            {
                "keyword": "讨好型人格",
                "source": "mock",
                "raw_title": "你是在体贴，还是在讨好？",
                "raw_text": "测测你的人际关系消耗点在哪里。",
                "heat_score": 79,
                "category": "social",
                "emotion_tag": "fatigue",
            },
            {
                "keyword": "内耗",
                "source": "mock",
                "raw_title": "你是哪种内耗型选手？",
                "raw_text": "把想太多拆成可理解的行为模式。",
                "heat_score": 76,
                "category": "self_exploration",
                "emotion_tag": "stress",
            },
            {
                "keyword": "松弛感",
                "source": "mock",
                "raw_title": "你的松弛感来自哪里？",
                "raw_text": "不是摆烂，而是找到自己的节奏。",
                "heat_score": 72,
                "category": "lifestyle",
                "emotion_tag": "healing",
            },
        ]
        return samples[: max(0, min(limit, len(samples)))]
