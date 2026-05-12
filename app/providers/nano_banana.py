from __future__ import annotations

from pathlib import Path
from typing import Optional

import requests

from app.config import Settings, get_settings
from app.providers.image_base import ImageProvider

DEFAULT_TIMEOUT = 90


class NanoBananaProvider(ImageProvider):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def generate_background(self, prompt: str, output_path: str) -> str:
        self.settings.require_nano_banana()
        response = requests.post(
            self.settings.nano_banana_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {self.settings.nano_banana_api_key}"},
            json={"prompt": prompt, "size": "1024x1536"},
            timeout=DEFAULT_TIMEOUT,
        )
        response.raise_for_status()
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
        return str(path)
