from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class EmbeddingSettings(BaseSettings):
    """Shared by the worker and embedding tools that need no other service credentials."""

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        case_sensitive=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    embedding_provider: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_proxy: SecretStr | None = None
    embedding_model: str | None = None
    embedding_dimension: str | None = None
    research_model_dir: Path | None = None

    @field_validator(
        "embedding_provider",
        "embedding_base_url",
        "embedding_api_key",
        "embedding_proxy",
        "embedding_model",
        "embedding_dimension",
        "research_model_dir",
        mode="before",
    )
    @classmethod
    def _optional_embedding_value(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


class Settings(EmbeddingSettings):
    # 应用数据库
    database_url: SecretStr
    # 迁移专用数据库；留空时复用应用连接串
    migration_database_url: SecretStr | None = None
    # 数据库连接超时（秒）
    database_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    # Redis
    redis_url: SecretStr
    # 本地账号恢复码的持久密鑰环；不能放在 Redis，API 实例必须共享并纳入备份。
    recovery_key_file: Path = Path(".local/local-auth-recovery.keys.json")
    # 对象存储（MinIO，兼容 S3 协议）地址
    minio_endpoint: str
    # 对象存储凭据
    minio_access_key: SecretStr
    minio_secret_key: SecretStr
    # 对象存储桶
    minio_bucket: str = Field(default="career-lens-local", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    # 用户自带模型密钥（BYOK）的加密主密钥；留空时系统自动生成并持久化，BYOK 默认开启。
    # 仅在需要显式固定密钥时填写（32 字节 URL-safe base64）。
    model_credential_key: SecretStr | None = None
    # 平台默认 Chat 模型服务：服务商、模型与地址
    chat_provider: str = Field(default="qiniu", min_length=1, max_length=32)
    chat_model: str | None = Field(default=None, max_length=200)
    chat_base_url: str | None = Field(default=None, max_length=2048)
    # 平台默认 Chat 模型服务的 API Key
    chat_api_key: SecretStr | None = None
    preparation_model_policy_file: Path | None = None
    # 岗位解析限流
    role_parse_rate_limit: int = Field(default=10, ge=1, le=1000)
    # 限流窗口（秒）
    role_parse_rate_window_seconds: int = Field(default=60, ge=1, le=3600)

    @model_validator(mode="after")
    def _blank_secrets_count_as_unset(self):
        # .env 模板中留空的密钥按“未配置”处理，避免空串被当作有效凭据。
        for name in (
            "migration_database_url",
            "chat_api_key",
            "model_credential_key",
        ):
            value = getattr(self, name)
            if value is not None and not value.get_secret_value().strip():
                setattr(self, name, None)
        return self

    @field_validator("chat_provider", mode="before")
    @classmethod
    def _default_blank_provider(cls, value):
        # Older configuration templates left the provider blank.
        if isinstance(value, str):
            return value.strip() or cls.model_fields["chat_provider"].default
        return value

    @field_validator("chat_model", "chat_base_url", "preparation_model_policy_file", mode="before")
    @classmethod
    def _blank_chat_values_count_as_unset(cls, value):
        if value is None:
            return None
        text = str(value).strip()
        return text or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
