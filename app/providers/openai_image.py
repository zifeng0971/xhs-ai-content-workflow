from __future__ import annotations

import base64
from pathlib import Path
from typing import Optional

from openai import OpenAI

from app.config import Settings, get_settings
from app.providers.image_base import ImageProvider


class OpenAIImageProvider(ImageProvider):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def generate_background(self, prompt: str, output_path: str) -> str:
        self.settings.require_openai_image()
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        client = OpenAI(api_key=self.settings.openai_api_key, timeout=90)
        result = client.images.generate(
            model=self.settings.openai_image_model,
            prompt=prompt,
            size="1024x1536",
            n=1,
        )
        encoded = result.data[0].b64_json
        if not encoded:
            raise RuntimeError("OpenAI image response did not include b64_json.")
        path.write_bytes(base64.b64decode(encoded))
        return str(path)
