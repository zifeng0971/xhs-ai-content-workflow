from __future__ import annotations

from app.config import get_settings
from app.providers.apify_hotspot import ApifyHotspotProvider
from app.providers.hotspot_base import HotspotProvider
from app.providers.mock_hotspot import MockHotspotProvider


class ManualHotspotProvider(HotspotProvider):
    def collect(self, limit: int = 20) -> list[dict]:
        return []


def normalize_hotspot_provider_name(provider_name: str | None = None) -> str:
    settings = get_settings()
    return (provider_name or settings.hotspot_provider or "manual").lower().strip()


def get_hotspot_provider(provider_name: str | None = None) -> HotspotProvider:
    normalized = normalize_hotspot_provider_name(provider_name)
    if normalized == "manual":
        return ManualHotspotProvider()
    if normalized == "mock":
        return MockHotspotProvider()
    if normalized == "apify":
        return ApifyHotspotProvider(get_settings())
    raise ValueError(f"Unsupported hotspot provider: {normalized}")
