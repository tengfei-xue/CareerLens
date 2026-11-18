from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CR_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr
    migration_database_url: SecretStr | None = None
    redis_url: SecretStr
    s3_endpoint: str
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str = Field(default="cr-local-example", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    s3_region: str = "us-east-1"
    environment: Literal["local", "production"] = "local"
    local_research_api_enabled: bool = False
    memory_api_enabled: bool = False
    research_workspace_id: str | None = None
    research_actor_id: str | None = None
    preparation_model_policy_file: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
