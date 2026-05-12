from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.providers.mock_image import MockImageProvider
from app.providers.nano_banana import NanoBananaProvider
from app.providers.openai_image import OpenAIImageProvider

DEFAULT_PROMPT = "clean vertical background for a Xiaohongshu personality test cover, no text"


def build_provider(provider_name: str):
    settings = get_settings()
    if provider_name == "mock":
        return MockImageProvider()
    if provider_name == "openai":
        return OpenAIImageProvider(settings)
    if provider_name in {"nano_banana", "nanobanana"}:
        return NanoBananaProvider(settings)
    raise ValueError(f"Unsupported provider: {provider_name}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Test image providers without exposing secrets.")
    parser.add_argument("--provider", default=os.getenv("IMAGE_PROVIDER", "mock"), help="mock, openai, or nano_banana.")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--output", default="storage/test_image_provider.png")
    parser.add_argument("--yes-call-real-api", action="store_true", help="Allow external image API calls.")
    args = parser.parse_args()

    provider_name = args.provider.lower()
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    provider = build_provider(provider_name)

    if provider_name == "openai" and not args.yes_call_real_api:
        print("provider: openai")
        print("status: initialized")
        print("dry run only; pass --yes-call-real-api to call the external image API.")
        return

    if provider_name in {"nano_banana", "nanobanana"} and not args.yes_call_real_api:
        print("provider: nano_banana")
        print("status: initialized")
        print("dry run only; pass --yes-call-real-api to call the external image API.")
        return

    result_path = provider.generate_background(args.prompt, str(output_path))
    print(f"provider: {provider_name}")
    print(f"output: {result_path}")
    print("status: ok")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"image provider test failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
