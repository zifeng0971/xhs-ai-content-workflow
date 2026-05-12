from __future__ import annotations

from typing import Any

from app.db import insert_rows
from app.models import MetricsInsertRequest


def calculate_content_score(metrics: MetricsInsertRequest) -> float:
    engagement = metrics.likes * 1.0 + metrics.collects * 2.0 + metrics.comments * 2.5 + metrics.shares * 3.0
    conversion = metrics.conversions * 8.0
    view_score = min(metrics.views / 1000, 20)
    return round(view_score + engagement / 100 + conversion, 2)


def insert_metrics(payload: MetricsInsertRequest) -> dict[str, Any]:
    score = calculate_content_score(payload)
    row = payload.model_dump()
    row["content_score"] = score
    created = insert_rows("metrics", [row])
    return {"created": len(created), "content_score": score, "rows": created}
