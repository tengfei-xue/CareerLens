from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr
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
    # S3 地址
    s3_endpoint: str
    # S3 凭据
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    # S3 存储桶
    s3_bucket: str = Field(default="career-lens-local", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    # S3 区域
    s3_region: str = "us-east-1"
    # 运行环境
    environment: Literal["local", "production"] = "local"
    # OIDC issuer
    oidc_issuer: str = ""
    # OIDC client ID
    oidc_client_id: str = ""
    # OIDC client secret
    oidc_client_secret: SecretStr = SecretStr("")
    # OIDC 授权端点
    oidc_authorization_endpoint: str = ""
    # OIDC 令牌端点
    oidc_token_endpoint: str = ""
    # OIDC JWKS 地址
    oidc_jwks_uri: str = ""
    # OIDC 回调地址
    oidc_redirect_uri: str = ""
    # 本地 OIDC 回环 HTTP 例外
    oidc_allow_insecure_loopback: bool = False
    # API 允许的浏览器来源
    web_origin: str = ""
    # OIDC 身份映射
    oidc_memberships: list[tuple[UUID, UUID]] = Field(default_factory=list, max_length=32)
    # 本地账号认证
    local_auth_enabled: bool = False
    # 本地认证签名密钥
    local_auth_secret: SecretStr | None = None
    # 本地认证回环 HTTP 例外
    local_auth_allow_insecure_loopback: bool = False
    # 本地研究 API（仅回环）
    local_research_api_enabled: bool = False
    # 诊断 API
    diagnostic_api_enabled: bool = False
    # 记忆 API
    memory_api_enabled: bool = False
    # 本地研究 workspace UUID
    research_workspace_id: str | None = None
    # 本地研究 actor UUID
    research_actor_id: str | None = None
    # 模型策略文件路径
    preparation_model_policy_file: str | None = None
    # 模型凭据加密密钥
    model_credential_key: SecretStr | None = None
    # Chat 模型服务商
    chat_model_provider: str = Field(default="qiniu", min_length=1, max_length=32)
    # 岗位解析限流
    role_parse_rate_limit: int = Field(default=10, ge=1, le=1000)
    # 限流窗口（秒）
    role_parse_rate_window_seconds: int = Field(default=60, ge=1, le=3600)
    # SMTP 主机（留空停用邮件）
    smtp_host: str = ""
    # SMTP 端口
    smtp_port: int = Field(default=587, ge=1, le=65535)
    # SMTP 用户名
    smtp_username: str = ""
    # SMTP 密码
    smtp_password: SecretStr | None = None
    # SMTP 发件人
    smtp_from: str = ""
    # SMTP STARTTLS
    smtp_starttls: bool = True
    # SMTP SSL（勿与 STARTTLS 同时启用）
    smtp_ssl: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
