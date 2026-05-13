from __future__ import annotations

from typing import Any


HotspotRecord = dict[str, Any]


class HotspotProvider:
    def collect(self, limit: int = 20) -> list[HotspotRecord]:
        raise NotImplementedError
