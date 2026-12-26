from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Read CR_-prefixed values from the local .env; silently ignore unrelated environment keys.
    model_config = SettingsConfigDict(
        # Map fields to CR_* variables and load the local development file.
        env_prefix="CR_",
        env_file=".env",
        # Ignore unrelated process variables and hide submitted values in validation errors.
        extra="ignore",
        hide_input_in_errors=True,
    )

    # Required PostgreSQL URL for the main application database.
    database_url: SecretStr
    # Optional elevated URL used only for schema and role migrations.
    migration_database_url: SecretStr | None = None
    # Bound PostgreSQL connection establishment time in seconds.
    database_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    # Required Redis URL used by application and worker processes.
    redis_url: SecretStr
    # S3-compatible storage service endpoint.
    s3_endpoint: str
    # Access credentials for the configured storage bucket.
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    # Application bucket name, validated against S3 naming constraints.
    s3_bucket: str = Field(default="career-lens-local", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    # S3 signing region.
    s3_region: str = "us-east-1"
    # Selects local or production security behavior.
    environment: Literal["local", "production"] = "local"
    # OIDC provider issuer, client and discovery endpoint values.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    oidc_authorization_endpoint: str = ""
    oidc_token_endpoint: str = ""
    oidc_jwks_uri: str = ""
    # Exact API callback registered with the OIDC provider.
    oidc_redirect_uri: str = ""
    # Local-only HTTP exception for OIDC callback testing. Rejected in production.
    oidc_allow_insecure_loopback: bool = False
    # Browser origin allowed for authenticated API requests.
    web_origin: str = ""
    # Optional list of provisioned workspace UUID and actor UUID pairs.
    oidc_memberships: list[tuple[UUID, UUID]] = Field(default_factory=list, max_length=32)
    # Opt-in local account authentication mode.
    local_auth_enabled: bool = False
    # Signing secret required when local account authentication is enabled.
    local_auth_secret: SecretStr | None = None
    # Local-only HTTP exception for local authentication. Rejected in production.
    local_auth_allow_insecure_loopback: bool = False
    # Opt-in loopback-only research routes for development.
    local_research_api_enabled: bool = False
    # Opt-in diagnostic API routes.
    diagnostic_api_enabled: bool = False
    # Opt-in memory API routes; they use the configured database connection.
    memory_api_enabled: bool = False
    # Workspace/actor identity used only by the local research mode.
    research_workspace_id: str | None = None
    research_actor_id: str | None = None
    # Container path of a protected model-policy JSON file, when configured.
    preparation_model_policy_file: str | None = None
    # Encryption key for stored per-user chat-model API credentials.
    model_credential_key: SecretStr | None = None
    # Only this registry provider may admit new preparation plans; see model_providers.
    chat_model_provider: str = Field(default="qiniu", min_length=1, max_length=32)
    # Maximum role-parse requests per sliding window for each workspace and actor.
    role_parse_rate_limit: int = Field(default=10, ge=1, le=1000)
    # Duration of the role-parse sliding window in seconds.
    role_parse_rate_window_seconds: int = Field(default=60, ge=1, le=3600)
    # SMTP server hostname for verified contact-email change messages.
    smtp_host: str = ""
    # SMTP server port.
    smtp_port: int = Field(default=587, ge=1, le=65535)
    # Optional SMTP login name.
    smtp_username: str = ""
    # Optional SMTP login password.
    smtp_password: SecretStr | None = None
    # Sender address supplied to the SMTP service.
    smtp_from: str = ""
    # Upgrade SMTP connections using STARTTLS.
    smtp_starttls: bool = True
    # Use implicit TLS from connection start.
    smtp_ssl: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
