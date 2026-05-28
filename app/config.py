from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEEPSEEK_MODEL_ALIASES = {
    "v4pro": "deepseek-v4-pro",
    "v4-pro": "deepseek-v4-pro",
    "deepseek-v4pro": "deepseek-v4-pro",
    "v4flash": "deepseek-v4-flash",
    "v4-flash": "deepseek-v4-flash",
    "deepseek-v4flash": "deepseek-v4-flash",
}


def normalize_deepseek_model_name(model: str | None) -> str:
    value = (model or "").strip()
    return DEEPSEEK_MODEL_ALIASES.get(value.lower(), value)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = Field(default="local", alias="APP_ENV")
    app_base_url: str = Field(default="http://127.0.0.1:8000", alias="APP_BASE_URL")
    dashboard_auth_enabled: bool = Field(default=False, alias="DASHBOARD_AUTH_ENABLED")
    dashboard_auth_token: str = Field(default="", alias="DASHBOARD_AUTH_TOKEN")

    supabase_url: str = Field(default="", alias="SUPABASE_URL")
    supabase_service_role_key: str = Field(default="", alias="SUPABASE_SERVICE_ROLE_KEY")
    supabase_storage_bucket: str = Field(default="", alias="SUPABASE_STORAGE_BUCKET")
    supabase_request_timeout_seconds: float = Field(default=20.0, alias="SUPABASE_REQUEST_TIMEOUT_SECONDS")
    supabase_request_retry_count: int = Field(default=1, alias="SUPABASE_REQUEST_RETRY_COUNT")

    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(default="https://api.deepseek.com", alias="DEEPSEEK_BASE_URL")
    deepseek_model_fast: str = Field(default="deepseek-v4-flash", alias="DEEPSEEK_MODEL_FAST")
    deepseek_model_reasoning: str = Field(default="deepseek-reasoner", alias="DEEPSEEK_MODEL_REASONING")
    deepseek_request_timeout_seconds: int = Field(default=180, alias="DEEPSEEK_REQUEST_TIMEOUT_SECONDS")
    deepseek_request_retry_count: int = Field(default=2, alias="DEEPSEEK_REQUEST_RETRY_COUNT")
    deepseek_use_streaming: bool = Field(default=False, alias="DEEPSEEK_USE_STREAMING")
    deepseek_use_response_format: bool = Field(default=True, alias="DEEPSEEK_USE_RESPONSE_FORMAT")
    deepseek_thinking_enabled: bool = Field(default=True, alias="DEEPSEEK_THINKING_ENABLED")
    deepseek_reasoning_effort: str = Field(default="max", alias="DEEPSEEK_REASONING_EFFORT")
    quiz_generation_default_mode: str = Field(default="preview", alias="QUIZ_GENERATION_DEFAULT_MODE")
    quiz_generation_model: str = Field(default="deepseek-v4-flash", alias="QUIZ_GENERATION_MODEL")
    quiz_preview_model: str = Field(default="deepseek-v4-flash", alias="QUIZ_PREVIEW_MODEL")
    quiz_final_model: str = Field(default="deepseek-v4-pro", alias="QUIZ_FINAL_MODEL")
    quiz_generation_max_tokens: int | None = Field(default=16000, alias="QUIZ_GENERATION_MAX_TOKENS")
    quiz_generation_job_timeout_seconds: int = Field(default=600, alias="QUIZ_GENERATION_JOB_TIMEOUT_SECONDS")
    quiz_preview_job_timeout_seconds: int = Field(default=300, alias="QUIZ_PREVIEW_JOB_TIMEOUT_SECONDS")
    quiz_final_job_timeout_seconds: int = Field(default=1200, alias="QUIZ_FINAL_JOB_TIMEOUT_SECONDS")
    llm_stage_timeout_seconds: int = Field(default=90, alias="LLM_STAGE_TIMEOUT_SECONDS")
    llm_stage_max_retries: int = Field(default=1, alias="LLM_STAGE_MAX_RETRIES")
    result_profile_timeout_seconds: int = Field(default=90, alias="RESULT_PROFILE_TIMEOUT_SECONDS")
    result_profile_max_retries: int = Field(default=1, alias="RESULT_PROFILE_MAX_RETRIES")
    strict_preview: bool = Field(default=False, alias="STRICT_PREVIEW")

    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model_strategy: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL_STRATEGY")

    image_provider: str = Field(default="mock", alias="IMAGE_PROVIDER")
    nano_banana_api_key: str = Field(default="", alias="NANO_BANANA_API_KEY")
    nano_banana_base_url: str = Field(default="", alias="NANO_BANANA_BASE_URL")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_image_model: str = Field(default="gpt-image-2", alias="OPENAI_IMAGE_MODEL")

    font_path: str = Field(default="", alias="FONT_PATH")
    storage_provider: str = Field(default="local", alias="STORAGE_PROVIDER")
    local_storage_dir: str = Field(default="storage", alias="LOCAL_STORAGE_DIR")

    hotspot_provider: str = Field(default="manual", alias="HOTSPOT_PROVIDER")
    playwright_headless: bool = Field(default=True, alias="PLAYWRIGHT_HEADLESS")
    playwright_timeout_seconds: int = Field(default=30, alias="PLAYWRIGHT_TIMEOUT_SECONDS")
    playwright_max_items: int = Field(default=20, alias="PLAYWRIGHT_MAX_ITEMS")
    playwright_allowed_domains_json: str = Field(default="[]", alias="PLAYWRIGHT_ALLOWED_DOMAINS_JSON")
    playwright_default_urls_json: str = Field(default="[]", alias="PLAYWRIGHT_DEFAULT_URLS_JSON")
    mediacrawler_enabled: bool = Field(default=True, alias="MEDIACRAWLER_ENABLED")
    mediacrawler_project_dir: str = Field(default="external/MediaCrawler", alias="MEDIACRAWLER_PROJECT_DIR")
    mediacrawler_output_dir: str = Field(default="data/mediacrawler/xhs", alias="MEDIACRAWLER_OUTPUT_DIR")
    mediacrawler_platform: str = Field(default="xhs", alias="MEDIACRAWLER_PLATFORM")
    mediacrawler_crawl_type: str = Field(default="search", alias="MEDIACRAWLER_CRAWL_TYPE")
    mediacrawler_login_type: str = Field(default="qrcode", alias="MEDIACRAWLER_LOGIN_TYPE")
    mediacrawler_save_option: str = Field(default="json", alias="MEDIACRAWLER_SAVE_OPTION")
    mediacrawler_max_items: int = Field(default=30, alias="MEDIACRAWLER_MAX_ITEMS")
    mediacrawler_ingest_api_token: str = Field(default="", alias="MEDIACRAWLER_INGEST_API_TOKEN")
    hotspot_source_weights_json: str = Field(
        default='{"mock":1.0,"manual":0.8,"playwright_local":1.0,"mediacrawler_xhs":1.0}',
        alias="HOTSPOT_SOURCE_WEIGHTS_JSON",
    )
    hotspot_min_score: float = Field(default=0, alias="HOTSPOT_MIN_SCORE")
    hotspot_dedupe_similarity_threshold: float = Field(default=0.85, alias="HOTSPOT_DEDUPE_SIMILARITY_THRESHOLD")

    def require_supabase(self) -> None:
        missing = []
        if not self.supabase_url:
            missing.append("SUPABASE_URL")
        if not self.supabase_service_role_key:
            missing.append("SUPABASE_SERVICE_ROLE_KEY")
        if missing:
            raise RuntimeError(f"Missing required Supabase config: {', '.join(missing)}")

    def require_deepseek(self) -> None:
        if not self.deepseek_api_key:
            raise RuntimeError("Missing DEEPSEEK_API_KEY. Configure .env before calling text-generation workflows.")

    @field_validator("quiz_generation_max_tokens", mode="before")
    @classmethod
    def normalize_quiz_generation_max_tokens(cls, value: object) -> int | None:
        if value in (None, "", 0, "0"):
            return None
        return int(value)

    def require_openai_image(self) -> None:
        if not self.openai_api_key:
            raise RuntimeError("Missing OPENAI_API_KEY. Use IMAGE_PROVIDER=mock locally or configure the key.")

    def require_supabase_storage(self) -> None:
        missing = []
        if not self.supabase_url:
            missing.append("SUPABASE_URL")
        if not self.supabase_service_role_key:
            missing.append("SUPABASE_SERVICE_ROLE_KEY")
        if not self.supabase_storage_bucket:
            missing.append("SUPABASE_STORAGE_BUCKET")
        if missing:
            raise RuntimeError(f"Missing required Supabase Storage config: {', '.join(missing)}")

    def require_nano_banana(self) -> None:
        missing = []
        if not self.nano_banana_api_key:
            missing.append("NANO_BANANA_API_KEY")
        if not self.nano_banana_base_url:
            missing.append("NANO_BANANA_BASE_URL")
        if missing:
            raise RuntimeError(f"Missing Nano Banana config: {', '.join(missing)}")

    def require_mediacrawler_ingest_token(self) -> None:
        missing = []
        if not self.mediacrawler_ingest_api_token:
            missing.append("MEDIACRAWLER_INGEST_API_TOKEN")
        if missing:
            raise RuntimeError(f"Missing MediaCrawler ingest config: {', '.join(missing)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
