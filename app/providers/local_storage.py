from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

from app.config import Settings, get_settings
from app.providers.storage_base import StorageProvider


class LocalStorageProvider(StorageProvider):
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def save_file(self, local_path: str, key: str) -> str:
        root = Path(self.settings.local_storage_dir)
        safe_key = key.lstrip("/")
        destination = root / safe_key
        if ".." in Path(safe_key).parts:
            raise RuntimeError("Storage key cannot contain parent directory traversal.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if Path(local_path).resolve() != destination.resolve():
            shutil.copyfile(local_path, destination)
        return f"/storage/{safe_key}"
