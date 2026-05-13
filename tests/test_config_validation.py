from __future__ import annotations

from app.config import get_settings
from app.config_validation import validate_runtime_config


def test_config_validation_does_not_return_secret_values(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "secret-openai-value")
    get_settings.cache_clear()
    result = validate_runtime_config("image-openai")
    get_settings.cache_clear()

    assert result["ok"] is True
    assert result["missing"] == []
    assert "secret-openai-value" not in str(result)
    assert result["enabled_providers"]["image"]
