from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CR_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr
    migration_database_url: SecretStr | None = None
    database_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    redis_url: SecretStr
    s3_endpoint: str
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str = Field(default="career-lens-local", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    s3_region: str = "us-east-1"
    environment: Literal["local", "production"] = "local"
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    oidc_authorization_endpoint: str = ""
    oidc_token_endpoint: str = ""
    oidc_jwks_uri: str = ""
    oidc_redirect_uri: str = ""
    oidc_allow_insecure_loopback: bool = False
    web_origin: str = ""
    oidc_memberships: list[tuple[UUID, UUID]] = Field(default_factory=list, max_length=32)
    local_auth_enabled: bool = False
    local_auth_secret: SecretStr | None = None
    local_auth_allow_insecure_loopback: bool = False
    local_research_api_enabled: bool = False
    diagnostic_api_enabled: bool = False
    memory_api_enabled: bool = False
    research_workspace_id: str | None = None
    research_actor_id: str | None = None
    preparation_model_policy_file: str | None = None
    model_credential_key: SecretStr | None = None
    # Only this registry provider may admit new preparation plans; see model_providers.
    chat_model_provider: str = Field(default="qiniu", min_length=1, max_length=32)
    role_parse_rate_limit: int = Field(default=10, ge=1, le=1000)
    role_parse_rate_window_seconds: int = Field(default=60, ge=1, le=3600)
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: SecretStr | None = None
    smtp_from: str = ""
    smtp_starttls: bool = True
    smtp_ssl: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
