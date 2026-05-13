from __future__ import annotations

from app.config import get_settings
from app.providers.local_storage import LocalStorageProvider
from app.providers.storage_base import StorageProvider
from app.providers.supabase_storage import SupabaseStorageProvider


def get_storage_provider() -> StorageProvider:
    settings = get_settings()
    provider = settings.storage_provider.lower()
    if provider == "local":
        return LocalStorageProvider(settings)
    if provider == "supabase":
        return SupabaseStorageProvider(settings)
    raise RuntimeError(f"Unsupported STORAGE_PROVIDER: {settings.storage_provider}")
