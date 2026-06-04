from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator

from app.quiz_content_safety import RESULT_CONTENT_KEYS, assert_no_internal_placeholders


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


class RawHotspotIngestItem(BaseModel):
    source_id: Optional[str] = None
    source_url: Optional[str] = None
    source_keyword: Optional[str] = None
    raw_title: Optional[str] = None
    raw_text: Optional[str] = None
    raw_author_name: Optional[str] = None
    raw_like_count: Optional[float] = None
    raw_comment_count: Optional[float] = None
    raw_collect_count: Optional[float] = None
    raw_share_count: Optional[float] = None
    raw_publish_time: Optional[str] = None
    raw_payload_json: dict[str, Any] = Field(default_factory=dict)
    dedupe_key: Optional[str] = None


class RawHotspotsIngestRequest(BaseModel):
    provider: str
    source_platform: str
    run_id: str
    items: list[RawHotspotIngestItem]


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


class QuizOption(BaseModel):
    label: str
    text: str
    emoji: Optional[str] = None
    scores: dict[str, float]


class QuizQuestionSpec(BaseModel):
    question_text: str
    options: list[QuizOption]
    metadata: dict[str, Any] = Field(default_factory=dict)


class QuizResultProfile(BaseModel):
    key: str
    name: str
    subtitle: str = ""
    tags: list[str] = Field(default_factory=list)
    dimension_vector: dict[str, float]
    result_card_title: str = ""
    one_liner: str = ""
    summary: str
    detailed_description: str
    dimension_analysis: dict[str, str] = Field(default_factory=dict)
    why_you_match: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    blind_spots: list[str] = Field(default_factory=list)
    advice: str
    suitable_scenarios: list[str] = Field(default_factory=list)
    unsuitable_scenarios: list[str] = Field(default_factory=list)
    share_text: str = ""
    xhs_share_caption: str = ""
    illustration_hint: Optional[str] = None
    pet_inner_voice: Optional[str] = None
    what_your_pet_wants_to_say: Optional[str] = None
    owner_pet_dynamic: Optional[str] = None
    cyber_oracle: Optional[str] = None
    today_energy: Optional[str] = None
    lucky_hint: Optional[str] = None
    avoid_hint: Optional[str] = None
    workplace_positioning: Optional[str] = None
    collaboration_style: Optional[str] = None
    energy_drain_source: Optional[str] = None
    survival_manual: Optional[str] = None
    city_match_type: Optional[str] = None
    life_rhythm: Optional[str] = None
    ideal_scene: Optional[str] = None
    unsuitable_city_traits: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class XHSPromotionPackage(BaseModel):
    title: str = ""
    body_main: str = ""
    link_hint: str = ""
    hashtags: list[str] = Field(default_factory=list)
    style: str = ""
    variants: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_promotion_fields(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if value.get("title") or value.get("body_main") or value.get("link_hint"):
            return value
        titles = value.get("note_title_candidates") or []
        title = titles[0] if isinstance(titles, list) and titles else value.get("product_card_title") or ""
        body_parts = [
            str(value.get("note_opening") or "").strip(),
            str(value.get("note_body") or "").strip(),
        ]
        return {
            "title": str(title),
            "body_main": "\n\n".join(part for part in body_parts if part),
            "link_hint": str(value.get("link_hint") or "我把那个小测试放最后了，感兴趣可以自取。"),
            "hashtags": value.get("hashtags") or [],
            "style": str(value.get("style") or "生活观察"),
            "variants": value.get("variants") or value.get("note_variants") or [],
        }

    @property
    def note_title_candidates(self) -> list[str]:
        return [self.title] if self.title else []

    @property
    def note_body(self) -> str:
        return self.body_main

    @property
    def note_opening(self) -> str:
        return ""

    @property
    def soft_product_hook(self) -> str:
        return self.link_hint


class QuizProductSpec(BaseModel):
    title: str
    subtitle: str
    product_title: str
    product_description: str
    quiz_domain: str = "custom"
    quiz_tone: str = "gentle_insight"
    dimensions: list[str] = Field(min_length=5, max_length=6)
    result_profiles: list[QuizResultProfile] = Field(min_length=6, max_length=10)
    questions: list[QuizQuestionSpec] = Field(min_length=15, max_length=20)
    xhs_promotion_package: XHSPromotionPackage = Field(default_factory=XHSPromotionPackage)

    @model_validator(mode="after")
    def validate_quiz_shape(self) -> "QuizProductSpec":
        dimensions = set(self.dimensions)
        for question in self.questions:
            if self.title and self.title in question.question_text:
                raise ValueError("Question text must not repeat the full quiz title.")
            if not 3 <= len(question.options) <= 5:
                raise ValueError("Each quiz question must have 3-5 options.")
            for option in question.options:
                if not 2 <= len(option.scores) <= 3:
                    raise ValueError("Each option must affect 2-3 dimensions.")
                if not set(option.scores).issubset(dimensions):
                    raise ValueError("Option score dimensions must be declared in dimensions.")
        for profile in self.result_profiles:
            if not set(profile.dimension_vector).issubset(dimensions):
                raise ValueError("Profile vector dimensions must be declared in dimensions.")
            if len(profile.detailed_description) < 80:
                raise ValueError("Profile detailed_description must be at least 80 characters.")
            if len(profile.advice) < 30:
                raise ValueError("Profile advice must be at least 30 characters.")
            if set(profile.dimension_analysis) != dimensions:
                raise ValueError("Profile dimension_analysis must cover all dimensions.")
            if len(profile.why_you_match) < 3:
                raise ValueError("Profile why_you_match must contain at least 3 items.")
            if len(profile.strengths) < 3:
                raise ValueError("Profile strengths must contain at least 3 items.")
            if len(profile.blind_spots) < 2:
                raise ValueError("Profile blind_spots must contain at least 2 items.")
            visible_profile = {key: getattr(profile, key) for key in RESULT_CONTENT_KEYS if hasattr(profile, key)}
            assert_no_internal_placeholders(visible_profile, context=f"result profile {profile.key}")
        banned = ["快来测测", "巨准"]
        promo_text = " ".join(
            [
                *self.xhs_promotion_package.note_title_candidates,
                self.xhs_promotion_package.note_opening,
                self.xhs_promotion_package.note_body,
                self.xhs_promotion_package.soft_product_hook,
            ]
        )
        if any(term in promo_text for term in banned):
            raise ValueError("XHS promotion copy contains banned hard-sell terms.")
        return self


class QuizGenerateRequest(BaseModel):
    hotspot_id: str


class DashboardQuizGenerationRequest(BaseModel):
    title: str = ""
    keyword: str = ""
    quiz_domain: str = "pet"
    quiz_tone: str = ""
    generation_mode: str = Field(default="preview", pattern="^(preview|final)$")
    source_mode: str = Field(default="manual", pattern="^(manual|hotspot)$")
    hotspot_id: Optional[str] = None
    resume_from_job_id: Optional[str] = None
    use_llm: bool = True
    force_regenerate: bool = True
    local_hotspot: bool = True
    allow_fallback: bool = False


class ThemeIdeasRequest(BaseModel):
    domain: Optional[str] = None
    count: int = Field(default=8, ge=1, le=10)
    source: str = "mixed"
    keyword: Optional[str] = None


class QuizAccessCodeRequest(BaseModel):
    max_uses: int = Field(default=9999, ge=1, le=999999)


class QuizVerifyRequest(BaseModel):
    access_code: str


class QuizSubmitRequest(BaseModel):
    session_id: str
    answers: list[dict[str, Any]]
