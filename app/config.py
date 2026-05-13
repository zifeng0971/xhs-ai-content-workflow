from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = Field(default="local", alias="APP_ENV")
    app_base_url: str = Field(default="http://127.0.0.1:8000", alias="APP_BASE_URL")
    dashboard_auth_enabled: bool = Field(default=False, alias="DASHBOARD_AUTH_ENABLED")
    dashboard_auth_token: str = Field(default="", alias="DASHBOARD_AUTH_TOKEN")

    supabase_url: str = Field(default="", alias="SUPABASE_URL")
    supabase_service_role_key: str = Field(default="", alias="SUPABASE_SERVICE_ROLE_KEY")
    supabase_storage_bucket: str = Field(default="", alias="SUPABASE_STORAGE_BUCKET")

    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(default="https://api.deepseek.com", alias="DEEPSEEK_BASE_URL")
    deepseek_model_fast: str = Field(default="deepseek-v4-flash", alias="DEEPSEEK_MODEL_FAST")
    deepseek_model_reasoning: str = Field(default="deepseek-reasoner", alias="DEEPSEEK_MODEL_REASONING")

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
    apify_api_token: str = Field(default="", alias="APIFY_API_TOKEN")
    apify_actor_id: str = Field(default="", alias="APIFY_ACTOR_ID")
    apify_actor_input_json: str = Field(default="{}", alias="APIFY_ACTOR_INPUT_JSON")
    apify_dataset_limit: int = Field(default=20, alias="APIFY_DATASET_LIMIT")
    apify_request_timeout_seconds: int = Field(default=120, alias="APIFY_REQUEST_TIMEOUT_SECONDS")
    hotspot_source_weights_json: str = Field(
        default='{"mock":1.0,"apify":1.0,"manual":0.8}', alias="HOTSPOT_SOURCE_WEIGHTS_JSON"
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

    def require_apify(self) -> None:
        missing = []
        if not self.apify_api_token:
            missing.append("APIFY_API_TOKEN")
        if not self.apify_actor_id:
            missing.append("APIFY_ACTOR_ID")
        if missing:
            raise RuntimeError(f"Missing Apify config: {', '.join(missing)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
