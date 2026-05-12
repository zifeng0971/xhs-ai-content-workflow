from __future__ import annotations

import base64
from pathlib import Path
from typing import Optional

import requests
from openai import APIError, APITimeoutError, OpenAI

from app.config import Settings, get_settings
from app.providers.image_base import ImageProvider

DEFAULT_TIMEOUT = 90


class OpenAIImageProvider(ImageProvider):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def generate_background(self, prompt: str, output_path: str) -> str:
        self.settings.require_openai_image()
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)

        try:
            client = OpenAI(api_key=self.settings.openai_api_key, timeout=DEFAULT_TIMEOUT)
            result = client.images.generate(
                model=self.settings.openai_image_model,
                prompt=prompt,
                size="1024x1536",
                n=1,
            )
        except APITimeoutError as exc:
            raise RuntimeError("OpenAI image request timed out.") from exc
        except APIError as exc:
            raise RuntimeError(f"OpenAI image API error: {exc.__class__.__name__}") from exc
        except Exception as exc:
            raise RuntimeError(f"OpenAI image request failed: {exc.__class__.__name__}") from exc

        if not result.data:
            raise RuntimeError("OpenAI image response did not include image data.")

        image_data = result.data[0]
        encoded = getattr(image_data, "b64_json", None)
        image_url = getattr(image_data, "url", None)

        if encoded:
            try:
                path.write_bytes(base64.b64decode(encoded))
            except Exception as exc:
                raise RuntimeError("OpenAI image response included invalid base64 data.") from exc
            return str(path)

        if image_url:
            try:
                response = requests.get(image_url, timeout=DEFAULT_TIMEOUT)
                response.raise_for_status()
            except requests.RequestException as exc:
                raise RuntimeError("Failed to download OpenAI image URL.") from exc
            path.write_bytes(response.content)
            return str(path)

        raise RuntimeError("OpenAI image response did not include b64_json or url.")
