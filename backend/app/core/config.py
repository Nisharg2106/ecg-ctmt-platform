"""
Central application configuration.

Satisfies: §2 (resolved tech stack), §9.5 (secrets never hard-coded — all
values here are read from the environment / a mounted secret store; the
defaults given are safe *only* for local docker-compose dev, never for
production).
"""
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import Field, PostgresDsn, RedisDsn, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.secret_policy import secret_problems


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- General ---
    app_name: str = "ecg-ctmt-platform"
    environment: Literal["dev", "staging", "production"] = "dev"
    api_v1_prefix: str = "/api/v1"
    # Clinical predictions stay OFF until target, labels and models are validated.
    clinical_predictions_enabled: bool = False
    # Interactive docs/OpenAPI are always on in dev, off elsewhere unless explicitly enabled (Phase 7B hardening).
    enable_api_docs: bool = False
    # CORS whitelisted origins (comma-separated or JSON list in the environment). Empty outside dev means "no
    # cross-origin access"; dev falls back to the Vite dev server. Entries are validated again at startup by
    # app.core.http_policy (no wildcards, https required outside dev).
    # NoDecode: pydantic-settings must NOT JSON-decode this env var first, or the documented plain comma-separated form
    # (CORS_ALLOWED_ORIGINS=https://a.example,https://b.example) crashes startup. The validator below accepts both forms.
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return []
            if v.startswith("[") and v.endswith("]"):
                import json
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        if isinstance(v, (list, tuple, set)):
            return [str(item).strip() for item in v if str(item).strip()]
        return []
    # PDF upload limits (enforced in the API before anything is stored)
    pdf_max_bytes: int = 100 * 1024 * 1024
    pdf_max_pages: int = 100
    pdf_max_files: int = 10                       # PDFs per upload request
    pdf_max_total_bytes: int = 200 * 1024 * 1024  # all PDFs of one request together

    # --- Database ---
    database_url: PostgresDsn = Field(
        default="postgresql+asyncpg://ecg_app:ecg_app_dev_password@postgres:5432/ecg_ctmt"
    )

    # --- Redis / Celery ---
    redis_url: RedisDsn = Field(default="redis://redis:6379/0")
    celery_broker_url: str = Field(default="redis://redis:6379/1")
    celery_result_backend: str = Field(default="redis://redis:6379/2")

    # --- Object storage (MinIO in dev; S3-compatible in prod, §2.1) ---
    s3_endpoint_url: str = Field(default="http://minio:9000")
    s3_access_key: str = Field(default="minio_dev_access_key")
    s3_secret_key: str = Field(default="minio_dev_secret_key")
    s3_bucket_uploads: str = Field(default="ecg-ctmt-uploads")
    s3_region: str = Field(default="ap-south-1")
    # Optional per-object server-side encryption ("AES256" or "aws:kms"). Bucket-level default encryption and a
    # deny-unencrypted bucket policy must ALSO be verified in the real deployment (not testable here).
    s3_server_side_encryption: str | None = Field(default=None)
    s3_kms_key_id: str | None = Field(default=None)

    # --- Auth / JWT (§2.5) ---
    jwt_secret_key: str = Field(default="CHANGE_ME_IN_PRODUCTION_ONLY_DEV_DEFAULT")
    jwt_algorithm: str = Field(default="HS256")
    access_token_expire_minutes: int = Field(default=30)
    refresh_token_expire_minutes: int = Field(default=60 * 24 * 7)
    login_rate_limit_max_attempts: int = Field(default=5, ge=1)
    login_rate_limit_window_seconds: int = Field(default=900, ge=1)
    login_rate_limit_fail_closed: bool = Field(default=False)
    trusted_proxy_cidrs: str = Field(default="127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16")
    # Explicit HMAC key for patient_group_token; must be set in staging/production (never hardcoded outside dev).
    patient_token_hmac_key: str | None = Field(default=None)

    # --- Confidence thresholds (§8.2) ---
    field_confidence_review_threshold: float = Field(default=0.85)
    digitization_snr_review_threshold: float = Field(default=10.0)
    classification_uncertain_band_low: float = Field(default=0.4)
    classification_uncertain_band_high: float = Field(default=0.6)

    # --- FHIR (Final Phase, §10) ---
    fhir_base_url: str | None = Field(default=None)
    fhir_client_id: str | None = Field(default=None)
    fhir_client_secret: str | None = Field(default=None)

    # --- MLflow (§2.2) ---
    mlflow_tracking_uri: str = Field(default="http://mlflow:5000")

    # --- ML assets (pretrained weights / research code are NOT part of the Python package or the image) ---
    # Directory that contains `checkpoints/...` (and optionally `training/`). Unset => the repository's `ml/` directory,
    # which only exists in a source checkout. Production images must mount/copy the approved assets and set ML_ROOT.
    ml_root: str | None = Field(default=None)

    # --- Observability ---
    log_level: str = Field(default="INFO")
    otel_exporter_otlp_endpoint: str | None = Field(default=None)


    @model_validator(mode="after")
    def _dev_cors_default(self) -> "Settings":
        if self.environment == "dev" and not self.cors_allowed_origins:
            self.cors_allowed_origins = ["http://localhost:5173"]
        return self

    @model_validator(mode="after")
    def _refuse_insecure_defaults_outside_dev(self) -> "Settings":
        """staging/production must never start with development/template credentials (no values are echoed).
        The checks live in app/core/secret_policy.py so they can be unit-tested without pydantic."""
        if self.environment == "dev":
            return self
        problems = secret_problems(
            environment=self.environment, jwt_secret=self.jwt_secret_key, s3_access_key=self.s3_access_key,
            s3_secret_key=self.s3_secret_key, database_url=str(self.database_url),
            patient_token_hmac_key=self.patient_token_hmac_key or "",
        )
        if self.clinical_predictions_enabled:
            problems.append("CLINICAL_PREDICTIONS_ENABLED must stay false until the target, labels and models are approved")
        if problems:
            raise ValueError(f"Refusing to start with environment={self.environment!r}: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (env read once per process)."""
    return Settings()
