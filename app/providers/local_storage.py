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
        destination = root / key
        destination.parent.mkdir(parents=True, exist_ok=True)
        if Path(local_path).resolve() != destination.resolve():
            shutil.copyfile(local_path, destination)
        return str(destination)
