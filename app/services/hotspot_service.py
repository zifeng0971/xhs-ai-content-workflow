from __future__ import annotations

from app.db import insert_rows


def seed_hotspots(keywords: list[str], source: str = "manual") -> dict[str, int]:
    rows = [
        {"keyword": keyword.strip(), "source": source, "status": "new"}
        for keyword in keywords
        if keyword.strip()
    ]
    if not rows:
        raise ValueError("keywords must contain at least one non-empty value.")
    created = insert_rows("hotspots", rows)
    return {"processed": len(rows), "created": len(created)}
