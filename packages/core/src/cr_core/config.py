from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 本地配置：小写名称、区分大小写
    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        case_sensitive=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    # 应用数据库
    database_url: SecretStr
    # 迁移专用数据库
    migration_database_url: SecretStr | None = None
    # 数据库连接超时（秒）
    database_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    # Redis
    redis_url: SecretStr
    # 对象存储（MinIO，兼容 S3 协议）地址
    minio_endpoint: str
    # 对象存储凭据
    minio_access_key: SecretStr
    minio_secret_key: SecretStr
    # 对象存储桶
    minio_bucket: str = Field(default="career-lens-local", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    # 对象存储区域
    minio_region: str = "us-east-1"
    # 运行环境
    environment: Literal["local", "production"] = "local"
    # API 允许的浏览器来源
    web_origin: str = ""
    # 本地账号认证
    local_auth_enabled: bool = False
    # 本地认证签名密钥
    local_auth_secret: SecretStr | None = None
    # 本地认证回环 HTTP 例外
    local_auth_allow_insecure_loopback: bool = False
    # 本地研究 workspace UUID
    research_workspace_id: str | None = None
    # 本地研究 actor UUID
    research_actor_id: str | None = None
    # 模型凭据加密密钥
    model_credential_key: SecretStr | None = None
    # Chat 模型：平台侧服务商与密钥。服务商必须是模型路由表中已审核的一条，
    # 默认值与 research/model_providers.py 的路由表保持一致。
    chat_provider: str = Field(default="qiniu", min_length=1, max_length=32)
    chat_api_key: SecretStr | None = None
    # 岗位解析限流
    role_parse_rate_limit: int = Field(default=10, ge=1, le=1000)
    # 限流窗口（秒）
    role_parse_rate_window_seconds: int = Field(default=60, ge=1, le=3600)

    @model_validator(mode="after")
    def _blank_secrets_count_as_unset(self):
        # .env 模板中留空的密钥按“未配置”处理，避免空串被当作有效凭据。
        for name in (
            "migration_database_url",
            "local_auth_secret",
            "chat_api_key",
            "model_credential_key",
        ):
            value = getattr(self, name)
            if value is not None and not value.get_secret_value():
                setattr(self, name, None)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
