from __future__ import annotations

from app.models import ComplianceResult, ContentPackage


def estimate_content_quality(package: ContentPackage) -> float:
    score = 70.0
    if 8 <= len(package.questions) <= 12:
        score += 10
    if len(package.results) == 4:
        score += 10
    if len(package.titles) >= 3:
        score += 5
    if package.caption and package.cta:
        score += 5
    return min(score, 100.0)


def local_compliance_result(risk_flags: list[str], quality_score: float) -> ComplianceResult:
    compliance_score = max(0.0, 100.0 - len(risk_flags) * 15)
    return ComplianceResult(
        compliance_score=compliance_score,
        quality_score=quality_score,
        risk_flags=risk_flags,
        suggestions=["移除医学化或承诺性表达，改为娱乐和自我探索语气。"] if risk_flags else [],
        approved=compliance_score >= 85 and not risk_flags,
    )
