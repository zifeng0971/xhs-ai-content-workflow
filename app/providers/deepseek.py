from __future__ import annotations

import json
from typing import Any, Optional

import requests

from app.config import Settings, get_settings
from app.providers.llm_base import LLMProvider

DEFAULT_TIMEOUT = 60


class DeepSeekProvider(LLMProvider):
    def __init__(self, settings: Optional[Settings] = None, model: Optional[str] = None) -> None:
        self.settings = settings or get_settings()
        self.model = model or self.settings.deepseek_model_fast

    def generate_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.7) -> dict[str, Any]:
        self.settings.require_deepseek()
        payload = {
            "model": self.model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        try:
            response = requests.post(
                f"{self.settings.deepseek_base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=payload,
                timeout=DEFAULT_TIMEOUT,
            )
            response.raise_for_status()
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            raise RuntimeError(f"DeepSeek HTTP error: {status}") from exc
        except requests.RequestException as exc:
            raise RuntimeError(f"DeepSeek request failed: {exc}") from exc

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("DeepSeek response was not valid JSON chat content.") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("DeepSeek JSON response must be an object.")
        return parsed
