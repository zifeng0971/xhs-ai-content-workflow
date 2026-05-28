from __future__ import annotations

from typing import Any, Optional

from app.config import Settings, get_settings
from app.providers.llm_base import LLMProvider


class GeminiProvider(LLMProvider):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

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
        if not self.settings.gemini_api_key:
            raise RuntimeError("Missing GEMINI_API_KEY. Strategy review will use mock mode unless this is configured.")
        raise NotImplementedError("GeminiProvider is reserved for v0.3 strategy reasoning.")
