"""Settings from environment variables (prefix ERP_). Fails fast on unsafe config."""
from __future__ import annotations

import hashlib
from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ERP_", env_file=".env", extra="ignore")

    env: str = "development"                      # development | test | production
    database_url: str = "postgresql+asyncpg://erp_app_login:erp_app_dev_password@127.0.0.1:5432/erp_dev"
    db_pool_size: int = 10
    db_nullpool: bool = False                     # tests: avoid sharing connections across event loops
    jwt_secret: str = Field(..., min_length=32)   # REQUIRED; refuse to start without it
    jwt_issuer: str = "erp"
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    encryption_key: str | None = None             # for *_enc columns; derived from jwt_secret if absent
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    public_base_url: str = "http://localhost:5173"
    storage_dir: str = "./var/storage"
    import_max_bytes: int = 10 * 1024 * 1024
    import_sync_row_limit: int = 1000
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "erp@localhost"
    smtp_starttls: bool = True
    worker_poll_seconds: float = 2.0
    # Rate limits (requests per minute; 0 disables). In-process buckets: per replica (see core/ratelimit.py).
    rate_limit_login_per_min: int = 30          # per client IP + tenant + username (login, refresh per IP)
    rate_limit_ip_auth_per_min: int = 300       # per client IP across /auth/login and /auth/refresh
    rate_limit_user_per_min: int = 1200         # per authenticated user (Bearer)
    # API keys use api.client.rate_limit_per_min
    max_body_bytes: int = 2 * 1024 * 1024       # JSON bodies; /imports uploads allow import_max_bytes + 1 MB
    webhook_allow_private_targets: bool = False  # dev only: allow webhooks to private / loopback addresses
    log_level: str = "INFO"

    @field_validator("jwt_secret")
    @classmethod
    def _secret_strength(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("ERP_JWT_SECRET must be at least 32 characters")
        return v

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_cors(cls, v: str) -> str:
        if any(o.strip() == "*" for o in v.split(",")):
            raise ValueError("ERP_CORS_ORIGINS must list explicit origins, not '*'")
        return v

    @model_validator(mode="after")
    def _production_guards(self):
        if self.env.lower() == "production":
            if "erp_app_dev_password" in self.database_url or ":change-me@" in self.database_url:
                raise ValueError("ERP_DATABASE_URL uses a development default password in production")
            if self.webhook_allow_private_targets:
                raise ValueError("ERP_WEBHOOK_ALLOW_PRIVATE_TARGETS must be false in production")
        return self

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def data_key(self) -> bytes:
        """32-byte key for AES-GCM of *_enc columns and for signing QR URLs."""
        src = self.encryption_key or ("derived:" + self.jwt_secret)
        return hashlib.sha256(src.encode()).digest()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # raises ValidationError if ERP_JWT_SECRET missing/short
