from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator


class TestQuestion(BaseModel):
    question: str
    options: dict[str, str] = Field(..., description="Options keyed by A/B/C/D.")
    scoring: dict[str, str] = Field(..., description="Result type mapping keyed by A/B/C/D.")


class TestResult(BaseModel):
    type: str
    summary: str
    free_version: str
    paid_version: str
    advice: str


class ContentPackage(BaseModel):
    topic: str
    titles: list[str]
    cover_text: dict[str, str]
    questions: list[TestQuestion]
    results: list[TestResult]
    caption: str
    hashtags: list[str]
    cta: str
    compliance_note: str


class TopicCandidate(BaseModel):
    topic_name: str
    target_user: Optional[str] = None
    test_type: Optional[str] = None
    topic_score: float = 0
    conversion_potential: float = 0


class TopicGenerationResult(BaseModel):
    topics: list[TopicCandidate]


class ComplianceResult(BaseModel):
    compliance_score: float = 0
    quality_score: float = 0
    risk_flags: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    approved: bool = False


class SeedHotspotsRequest(BaseModel):
    keywords: list[str]
    source: str = "manual"


class WorkflowResponse(BaseModel):
    processed: int
    created: int = 0
    updated: int = 0
    errors: list[dict[str, Any]] = Field(default_factory=list)


class MetricsInsertRequest(BaseModel):
    content_id: Optional[str] = None
    content_package_id: Optional[str] = None
    post_id: Optional[str] = None
    time_window: str = "24h"
    views: int = 0
    likes: int = 0
    saves: int = 0
    follows: int = 0
    payment_clicks: int = 0
    orders: int = 0
    revenue: float = 0
    collects: int = 0
    comments: int = 0
    shares: int = 0
    conversions: int = 0
    source: str = "manual"

    @model_validator(mode="after")
    def validate_identity(self) -> "MetricsInsertRequest":
        if not self.post_id and not self.content_id and not self.content_package_id:
            raise ValueError("post_id or content_id is required.")
        if self.views < 0:
            raise ValueError("views cannot be negative.")
        return self
