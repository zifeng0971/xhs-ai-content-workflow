from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.providers.image_base import ImageProvider


class MockImageProvider(ImageProvider):
    def generate_background(self, prompt: str, output_path: str) -> str:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        width, height = 1024, 1536
        image = Image.new("RGB", (width, height))
        pixels = image.load()
        for y in range(height):
            ratio = y / max(height - 1, 1)
            r = int(248 - ratio * 24)
            g = int(218 - ratio * 36)
            b = int(210 + ratio * 30)
            for x in range(width):
                pixels[x, y] = (r, g, b)
        image.save(path)
        return str(path)
