"""Application settings loaded from environment / .env (single source of truth)."""
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Only what Alembic needs, so running migrations never requires app secrets."""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Sync psycopg URL; used by Alembic and by the app engine.
    database_url: str


class Settings(DatabaseSettings):
    app_env: Literal["local", "test", "production"] = "local"
    service_name: str = "voice-assistant-api"
    service_version: str = "0.1.0"
    log_level: str = "INFO"

    # Connection pool sized for a small deployment; revisit with real load numbers.
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_pool_timeout_s: int = 5          # wait for a free connection at most this long
    db_statement_timeout_ms: int = 5000  # server kills any single query slower than this

    # --- auth ---
    # Required, >= 32 chars. Generate: python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret: str = Field(min_length=32)
    jwt_issuer: str = "voice-assistant-api"
    jwt_audience: str = "voice-assistant-clients"
    access_token_ttl_minutes: int = 15          # short-lived: a stolen access token dies quickly
    refresh_token_ttl_days: int = 7             # sliding window, renewed on every rotation
    session_absolute_days: int = 30             # hard cap: a session can never outlive this
    login_max_failures: int = 5                 # per-account lockout threshold
    login_lockout_minutes: int = 15
    auth_rate_limit_per_minute: int = 20        # per-IP, on register/login/refresh

    # Refresh cookie. Secure defaults to True in production; Strict blocks cross-site sends (CSRF).
    cookie_secure: bool | None = None
    cookie_samesite: Literal["strict", "lax", "none"] = "strict"
    cors_origins: list[str] = []                # explicit allowlist, never "*" with credentials

    # --- audio storage (local dev; production should use object storage behind the same interface) ---
    audio_storage_dir: str = "./data/audio"
    audio_max_bytes: int = 12_000_000          # hard cap on an upload, enforced while reading
    audio_max_seconds: int = 60
    audio_min_sample_rate: int = 8000
    audio_max_sample_rate: int = 48000

    # --- ML pipeline ---
    provider_timeout_s: float = 30.0            # any single STT/TTS/LID/reply call
    default_stt_language: str = "ur"            # used when there is no hint and no language-id model
    stt_confidence_threshold: float = Field(default=0.6, ge=0, le=1)
    language_confidence_threshold: float = Field(default=0.6, ge=0, le=1)
    intent_confidence_threshold: float = Field(default=0.5, ge=0, le=1)
    max_consecutive_clarifications: int = 2     # then answer with best effort instead of looping forever
    history_turns: int = 10                     # recent turns given to the reply generator

    # --- background worker ---
    worker_poll_interval_s: float = 1.0
    job_lease_seconds: int = 300                # a running job older than this is presumed crashed
    job_max_attempts: int = 3
    job_backoff_base_s: int = 5                 # retry delay = base * 2^(attempt-1)
    maintenance_interval_s: int = 300
    job_retention_days: int = 30
    worker_metrics_port: int | None = None      # set to expose the worker's own /metrics
    upload_rate_limit_per_minute: int = 30      # per user, audio uploads
    max_pending_jobs_per_user: int = 20         # queued + running; stops one user flooding the queue

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_origin(cls, v: list[str]) -> list[str]:
        if "*" in v:
            raise ValueError("CORS_ORIGINS must be an explicit allowlist, not '*' (credentials are used)")
        return v

    @model_validator(mode="after")
    def _validate_configuration(self):
        if self.app_env == "production":
            if self.jwt_secret.lower().startswith(("change_me", "test-secret")):
                raise ValueError("Replace the default JWT secret before production use")
            if self.cookie_secure is False:
                raise ValueError("Production requires secure refresh cookies")
        if self.cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError("SameSite=None requires HTTPS secure cookies")
        if (self.provider_timeout_s <= 0 or self.job_lease_seconds < 1
                or self.job_max_attempts < 1 or self.worker_poll_interval_s <= 0):
            raise ValueError("Worker timing and attempt settings must be positive")
        return self

    @property
    def refresh_cookie_secure(self) -> bool:
        return self.app_env == "production" if self.cookie_secure is None else self.cookie_secure


@lru_cache
def get_settings() -> Settings:
    return Settings()
