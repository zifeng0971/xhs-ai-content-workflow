from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.providers.local_storage import LocalStorageProvider
from app.providers.supabase_storage import SupabaseStorageProvider


def build_provider(provider_name: str):
    settings = get_settings()
    if provider_name == "local":
        return LocalStorageProvider(settings)
    if provider_name == "supabase":
        return SupabaseStorageProvider(settings)
    raise ValueError(f"Unsupported provider: {provider_name}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Test storage providers without exposing secrets.")
    parser.add_argument("--provider", default=os.getenv("STORAGE_PROVIDER", "local"), help="local or supabase.")
    parser.add_argument("--yes-upload", action="store_true", help="Allow real Supabase Storage upload.")
    args = parser.parse_args()

    provider_name = args.provider.lower()
    provider = build_provider(provider_name)
    source_path = Path("storage/provider-test/source.txt")
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text("xhs-ai-content-workflow storage provider test\n", encoding="utf-8")

    if provider_name == "supabase" and not args.yes_upload:
        print("provider: supabase")
        print("status: initialized")
        print("dry run only; pass --yes-upload to upload to Supabase Storage.")
        return

    saved_url = provider.save_file(str(source_path), "provider-test/test.txt")
    print(f"provider: {provider_name}")
    print(f"saved: {saved_url}")
    print("status: ok")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"storage provider test failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
