from __future__ import annotations

from typing import Any
from uuid import UUID

from app.db import insert_rows
from app.models import MetricsInsertRequest


def calculate_rates(metrics: MetricsInsertRequest) -> dict[str, float]:
    denominator = metrics.views if metrics.views > 0 else 1
    saves = metrics.saves or metrics.collects
    orders = metrics.orders or metrics.conversions
    return {
        "like_rate": round(metrics.likes / denominator, 6),
        "save_rate": round(saves / denominator, 6),
        "comment_rate": round(metrics.comments / denominator, 6),
        "order_rate": round(orders / denominator, 6),
        "follow_rate": round(metrics.follows / denominator, 6),
    }


def calculate_content_score(metrics: MetricsInsertRequest) -> float:
    rates = calculate_rates(metrics)
    score = 1000 * (
        0.20 * rates["like_rate"]
        + 0.30 * rates["save_rate"]
        + 0.20 * rates["comment_rate"]
        + 0.20 * rates["order_rate"]
        + 0.10 * rates["follow_rate"]
    )
    return round(score, 2)


def _is_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def insert_metrics(payload: MetricsInsertRequest) -> dict[str, Any]:
    if not payload.post_id and not payload.content_id and not payload.content_package_id:
        raise ValueError("post_id or content_id is required.")

    rates = calculate_rates(payload)
    score = calculate_content_score(payload)
    row = {
        "content_id": payload.content_id,
        "content_package_id": payload.content_package_id,
        "post_id": payload.post_id if _is_uuid(payload.post_id) else None,
        "external_post_id": payload.post_id,
        "time_window": payload.time_window,
        "views": payload.views,
        "likes": payload.likes,
        "saves": payload.saves or payload.collects,
        "follows": payload.follows,
        "payment_clicks": payload.payment_clicks,
        "orders": payload.orders or payload.conversions,
        "revenue": payload.revenue,
        "like_rate": rates["like_rate"],
        "save_rate": rates["save_rate"],
        "comment_rate": rates["comment_rate"],
        "order_rate": rates["order_rate"],
        "follow_rate": rates["follow_rate"],
        "collects": payload.saves or payload.collects,
        "comments": payload.comments,
        "shares": payload.shares,
        "conversions": payload.orders or payload.conversions,
        "content_score": score,
        "source": payload.source,
    }
    row["content_score"] = score
    created = insert_rows("metrics", [row])
    return {"created": len(created), "content_score": score, "rates": rates, "rows": created}
