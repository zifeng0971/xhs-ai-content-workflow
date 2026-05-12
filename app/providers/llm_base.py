from __future__ import annotations

from typing import Any


class LLMProvider:
    def generate_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.7) -> dict[str, Any]:
        raise NotImplementedError
