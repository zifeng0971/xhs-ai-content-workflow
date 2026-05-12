from __future__ import annotations

import json
from typing import Any

from app.compliance import check_forbidden_words
from app.db import select_rows, update_row
from app.models import ComplianceResult
from app.scoring import local_compliance_result


def _package_to_text(row: dict[str, Any]) -> str:
    fields = {
        "title": row.get("title"),
        "titles": row.get("titles"),
        "cover_text": row.get("cover_text"),
        "caption": row.get("caption"),
        "questions": row.get("questions"),
        "results": row.get("results"),
        "free_result": row.get("free_result"),
        "paid_result": row.get("paid_result"),
        "hashtags": row.get("hashtags"),
        "cta": row.get("cta"),
        "compliance_note": row.get("compliance_note"),
    }
    return json.dumps(fields, ensure_ascii=False)


def review_content_packages(limit: int = 5) -> dict[str, Any]:
    packages = select_rows("content_packages", filters={"status": "eq.pending_review"}, limit=limit)
    errors: list[dict[str, Any]] = []
    processed_count = 0
    updated_count = 0

    for row in packages:
        try:
            forbidden = check_forbidden_words(_package_to_text(row))
            review: ComplianceResult = local_compliance_result(forbidden, row.get("quality_score") or 0)
            status = "approved_for_asset" if review.approved else "needs_edit"
            update_row(
                "content_packages",
                row["id"],
                {
                    "quality_score": review.quality_score,
                    "compliance_score": review.compliance_score,
                    "status": status,
                    "compliance_note": json.dumps(
                        {"risk_flags": review.risk_flags, "suggestions": review.suggestions},
                        ensure_ascii=False,
                    ),
                },
            )
            processed_count += 1
            updated_count += 1
        except Exception as exc:
            errors.append({"content_package_id": row.get("id"), "error": str(exc)})

    return {"processed": processed_count, "updated": updated_count, "errors": errors}
