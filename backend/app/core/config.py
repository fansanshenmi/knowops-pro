"""Read configuration without exposing database credentials in representations."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url
from sqlalchemy.exc import ArgumentError

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.embedding"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "KnowOps Pro"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr | None = None
    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_user: str = "knowops"
    postgres_password: SecretStr | None = None
    postgres_db: str = "knowops"
    db_schema: str = Field(default="public", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    knowledge_queue: str = "knowledge"
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    db_pool_timeout: int = Field(default=3, ge=1)
    db_connect_timeout: int = Field(default=3, ge=1)
    db_statement_timeout_ms: int = Field(default=3000, ge=1)
    jwt_secret_key: SecretStr | None = None
    jwt_issuer: str = Field(default="knowops-pro", min_length=1, max_length=128)
    jwt_audience: str = Field(default="knowops-pro-api", min_length=1, max_length=128)
    access_token_expire_minutes: int = Field(default=30, ge=1, le=60)

    knowledge_storage_path: Path = PROJECT_ROOT / ".local" / "knowledge_files"
    knowledge_max_file_bytes: int = Field(default=5242880, ge=1, le=5242880)

    celery_broker_url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    knowledge_dispatch_enabled: bool = False
    knowledge_lease_seconds: int = Field(default=90, ge=15, le=600)
    knowledge_max_attempts: int = Field(default=3, ge=1, le=10)
    knowledge_embedding_backend: Literal["disabled", "test", "api"] = "disabled"
    diagnostic_llm_backend: Literal["disabled", "api", "mock"] = "disabled"
    diagnostic_api_key: SecretStr | None = None
    diagnostic_base_url: str | None = None
    diagnostic_model: str = Field(default="qwen-plus", min_length=1, max_length=100)
    diagnostic_queue: str = "diagnostics"
    diagnostic_dispatch_enabled: bool = False
    operation_approval_hours: int = Field(default=24, ge=1, le=168)
    diagnostic_timeout_seconds: int = Field(default=30, ge=1, le=45)
    diagnostic_max_attempts: int = Field(default=3, ge=1, le=5)
    diagnostic_lease_seconds: int = Field(default=360, ge=330, le=600)
    agent_checkpoint_schema: str = Field(default="agent_runtime", pattern=r"^[a-z][a-z0-9_]{0,62}$")

    embedding_api_key: SecretStr | None = None
    embedding_base_url: str | None = None
    embedding_model: Literal["text-embedding-v4"] = "text-embedding-v4"
    embedding_dimension: int = Field(default=1024, ge=1024, le=1024)
    embedding_synthetic_manifest: Path = (
        PROJECT_ROOT / "backend" / "app" / "knowledge" / "synthetic" / "policy.json"
    )

    def require_jwt_secret(self) -> str:
        """Fail at API startup/signing, while database-only CLI commands stay usable."""
        value = self.jwt_secret_key.get_secret_value() if self.jwt_secret_key else ""
        if (
            len(value.encode("utf-8")) < 32
            or len(set(value)) < 8
            or value.lower().startswith(("replace_me", "change_me", "changeme", "your_secret"))
        ):
            raise ValueError("JWT_SECRET_KEY must be configured with at least 32 random bytes")
        return value

    @model_validator(mode="after")
    def validate_database(self) -> "Settings":
        if self.database_url is None:
            if self.postgres_password is None or not self.postgres_password.get_secret_value():
                raise ValueError("Set POSTGRES_PASSWORD or DATABASE_URL in the environment or .env")
        else:
            try:
                url = make_url(self.database_url.get_secret_value())
            except (ArgumentError, ValueError):
                raise ValueError("DATABASE_URL must be a valid PostgreSQL connection URL") from None
            if url.drivername not in {"postgresql", "postgresql+psycopg"}:
                raise ValueError("DATABASE_URL must use postgresql or postgresql+psycopg")
            if not url.host or not url.database:
                raise ValueError("DATABASE_URL must include a host and database name")
        if self.knowledge_embedding_backend == "test" and not (
            self.sqlalchemy_url.database or ""
        ).endswith("_test"):
            raise ValueError("Test embeddings require a dedicated _test database")
        if self.diagnostic_llm_backend == "mock" and not (
            self.sqlalchemy_url.database or ""
        ).endswith("_test"):
            raise ValueError("Mock diagnosis requires an isolated _test database")
        return self

    @property
    def sqlalchemy_url(self) -> URL:
        if self.database_url is not None:
            return make_url(self.database_url.get_secret_value()).set(
                drivername="postgresql+psycopg"
            )
        assert self.postgres_password is not None
        # URL.create handles special characters in passwords without string interpolation.
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )
