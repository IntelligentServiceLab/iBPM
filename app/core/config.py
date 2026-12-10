"""Typed environment configuration for the HTTP service."""

import os
from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_QWEN_MODEL = "qwen-plus"
DEFAULT_QWEN_ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and ``.env``."""

    model_config = SettingsConfigDict(env_file=os.getenv('FLOWSEEK_ENV_FILE', '.env'), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "iBPM: Large Model-Assisted Intelligent Business Process Modeling"
    app_version: str = "0.1.0"
    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    auth_mode: str = Field(default="session", pattern="^(session|legacy_local)$")
    auth_cookie_secure: bool = False
    auth_allowed_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    auth_session_seconds: int = Field(default=604800, ge=60, le=2592000)
    public_baseline_manifest_sha256: str = ""

    flowseek_recommendation_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "FLOWSEEK_RECOMMENDATION_ENABLED",
            "MODEL2TEXT_ENABLED",
        ),
    )
    flowseek_recommendation_provider: str = "model2text"
    # Isolated demos only; production public + private retrieval remains the default.
    flowseek_library_only: bool = False
    flowseek_generation_enabled: bool = False
    flowseek_review_ui_enabled: bool = False
    flowseek_recommendation_judge: str = Field(default="presence", pattern="^(presence|deepseek)$")
    flowseek_recommendation_pool_size: int = Field(default=5, ge=2, le=20)
    flowseek_dataset_dir: str = Field(
        default="./datasets/gv",
        validation_alias=AliasChoices("FLOWSEEK_DATASET_DIR", "MODEL2TEXT_DATASET_DIR"),
    )
    flowseek_cache_dir: str = Field(
        default="./cache",
        validation_alias=AliasChoices("FLOWSEEK_CACHE_DIR", "MODEL2TEXT_CACHE_DIR"),
    )
    flowseek_rerank_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "FLOWSEEK_RERANK_ENABLED",
            "MODEL2TEXT_RERANK_ENABLED",
        ),
    )
    flowseek_model_detail_max_bytes: int = Field(default=2_000_000, ge=1, le=10_000_000)
    process_library_upload_enabled: bool = False
    process_library_db_path: str = "./cache/process_library.sqlite3"
    process_library_upload_token: str | None = None
    process_library_import_enabled: bool = False
    process_library_import_max_zip_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    process_library_import_max_files: int = Field(default=2000, ge=1, le=10000)
    process_library_import_max_file_bytes: int = Field(default=2_000_000, ge=1, le=2_000_000)
    process_library_import_max_total_bytes: int = Field(default=256 * 1024 * 1024, ge=1024)
    process_library_import_max_ratio: float = Field(default=200, ge=1)
    process_library_import_max_active_jobs: int = Field(default=4, ge=1, le=20)
    process_library_import_uploads_per_minute: int = Field(default=5, ge=1, le=100)
    process_library_import_storage_bytes: int = Field(default=1024 * 1024 * 1024, ge=1024)
    process_library_import_receive_seconds: int = Field(default=300, ge=10, le=3600)
    process_library_import_lease_seconds: int = Field(default=60, ge=5, le=3600)
    process_library_import_conversion_seconds: int = Field(default=30, ge=1, le=300)
    process_library_import_max_attempts: int = Field(default=3, ge=1, le=5)

    # P3 is opt-in; legacy directory caches remain immutable and separate.
    process_library_index_enabled: bool = False
    # Explicit read-only access to a verified directory baseline, independent of uploads.
    process_library_baseline_browse_enabled: bool = False

    # Generation providers share the same ProcessGraph validation boundary.
    qwen_structure_recovery_enabled: bool = False
    qwen_plan_experimental_enabled: bool = False
    generation_provider: str | None = None
    generation_mock_scenario: str = "sequential"
    generation_model: str = DEFAULT_QWEN_MODEL
    generation_endpoint: str = DEFAULT_QWEN_ENDPOINT
    generation_timeout_seconds: float = Field(default=120.0, gt=0.0, le=300.0)
    generation_max_retries: int = Field(default=3, ge=0, le=3)
    generation_max_output_tokens: int = Field(default=8192, ge=256, le=32768)
    generation_api_key: str | None = None
    llama_plan_experimental_enabled: bool = False
    llama_plan_endpoint: str = 'http://127.0.0.1:8011'
    llama_plan_timeout_seconds: float | None = Field(default=None, gt=0, le=300)
    llama_plan_api_key: str | None = None
    llama_plan_identity_file: str | None = None
    llama_plan_max_output_tokens: int = Field(default=1536, ge=256, le=32768)
    llama_plan_audit_dir: str = 'output/llama-workbench/provider'
    llama_plan_debug_content: bool = False
    llama_plan_debug_retention_days: int = Field(default=7, ge=1, le=365)
    llama_plan_json_closer_repair_enabled: bool = False
    llama_plan_explicit_lane_repair_enabled: bool = False

    @field_validator('llama_plan_timeout_seconds', mode='before')
    @classmethod
    def optional_llama_timeout(cls, value):
        return None if value == '' else value

    @field_validator('llama_plan_endpoint')
    @classmethod
    def llama_endpoint_is_base_url(cls, value: str) -> str:
        value = value.strip().rstrip('/')
        try:
            url = urlsplit(value)
            valid = (url.scheme in {'http', 'https'} and url.hostname and url.port != 0
                     and not url.username and not url.password and not url.query and not url.fragment
                     and not url.path.endswith(('/v1/generation-plans', '/health')))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('Llama endpoint must be an HTTP(S) base URL without credentials, query or API route')
        return value

    @field_validator("generation_model", "generation_endpoint", mode="before")
    @classmethod
    def default_empty_qwen_settings(cls, value: object, info: object) -> object:
        if isinstance(value, str) and not value.strip():
            return DEFAULT_QWEN_MODEL if info.field_name == "generation_model" else DEFAULT_QWEN_ENDPOINT
        return value

    openai_api_key: str | None = None
    openai_base_url: str | None = None
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com/v1"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide immutable-in-practice settings object."""

    return Settings()
