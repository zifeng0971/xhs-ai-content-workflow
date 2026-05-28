from __future__ import annotations

from typing import Any


class LLMProvider:
    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stage: str | None = None,
        agent: str | None = None,
        batch_index: int | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError
