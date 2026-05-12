from __future__ import annotations

from typing import Any


def success(data: Any = None) -> dict[str, Any]:
    return {"ok": True, "data": data, "error": None}


def failure(error: str) -> dict[str, Any]:
    return {"ok": False, "data": None, "error": error}
