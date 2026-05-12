from __future__ import annotations


class ImageProvider:
    def generate_background(self, prompt: str, output_path: str) -> str:
        raise NotImplementedError
