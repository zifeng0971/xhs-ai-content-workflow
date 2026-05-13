from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Optional

import requests

from app.config import Settings, get_settings
from app.providers.storage_base import StorageProvider

DEFAULT_TIMEOUT = 60


class SupabaseStorageProvider(StorageProvider):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def save_file(self, local_path: str, key: str) -> str:
        self.settings.require_supabase_storage()
        path = Path(local_path)
        if not path.exists():
            raise RuntimeError(f"Local file does not exist: {local_path}")

        safe_key = key.lstrip("/")
        if ".." in Path(safe_key).parts:
            raise RuntimeError("Storage key cannot contain parent directory traversal.")

        base_url = self.settings.supabase_url.rstrip("/")
        bucket = self.settings.supabase_storage_bucket
        upload_url = f"{base_url}/storage/v1/object/{bucket}/{safe_key}"
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = {
            "apikey": self.settings.supabase_service_role_key,
            "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
            "Content-Type": content_type,
            "x-upsert": "true",
        }

        try:
            response = requests.post(upload_url, headers=headers, data=path.read_bytes(), timeout=DEFAULT_TIMEOUT)
        except requests.RequestException as exc:
            raise RuntimeError("Supabase Storage upload request failed.") from exc
        if response.status_code == 404:
            raise RuntimeError(f"Supabase Storage bucket not found: {bucket}")
        if not response.ok:
            raise RuntimeError(f"Supabase Storage upload failed with HTTP {response.status_code}.")

        return f"{base_url}/storage/v1/object/public/{bucket}/{safe_key}"
