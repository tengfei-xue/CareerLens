from functools import lru_cache
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 从本地 .env 读取小写配置，并忽略无关环境变量。
    model_config = SettingsConfigDict(
        # 按配置字段名称读取环境变量，并加载本地开发配置文件。
        env_prefix="",
        env_file=".env",
        case_sensitive=True,
        # 忽略无关进程变量，并在校验错误中隐藏输入值。
        extra="ignore",
        hide_input_in_errors=True,
    )

    # 主应用数据库必需的 PostgreSQL 连接地址。
    database_url: SecretStr
    # 可选的高权限数据库地址，仅用于结构和角色迁移。
    migration_database_url: SecretStr | None = None
    # PostgreSQL 建立连接的最长等待秒数。
    database_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    # 应用和 Worker 进程必需的 Redis 连接地址。
    redis_url: SecretStr
    # S3 兼容对象存储服务地址。
    s3_endpoint: str
    # 已配置存储桶的访问凭据。
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    # 应用存储桶名称，并按 S3 命名规则校验。
    s3_bucket: str = Field(default="career-lens-local", pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    # S3 请求签名使用的区域名称。
    s3_region: str = "us-east-1"
    # 选择本地或生产环境的安全行为。
    environment: Literal["local", "production"] = "local"
    # OIDC 身份提供方签发者地址。
    oidc_issuer: str = ""
    # OIDC 客户端 ID。
    oidc_client_id: str = ""
    # OIDC 客户端密钥，属于敏感配置。
    oidc_client_secret: SecretStr = SecretStr("")
    # OIDC 授权端点地址。
    oidc_authorization_endpoint: str = ""
    # OIDC 令牌端点地址。
    oidc_token_endpoint: str = ""
    # OIDC 公钥集合 JWKS 地址。
    oidc_jwks_uri: str = ""
    # 在 OIDC 身份提供方登记的 API 回调地址。
    oidc_redirect_uri: str = ""
    # 仅供本地测试 OIDC 回调用的 HTTP 例外，生产环境会拒绝。
    oidc_allow_insecure_loopback: bool = False
    # 认证 API 请求允许的浏览器来源地址。
    web_origin: str = ""
    # 可选的 OIDC workspace 和 actor 身份映射列表。
    oidc_memberships: list[tuple[UUID, UUID]] = Field(default_factory=list, max_length=32)
    # 需显式启用的本地账号认证模式。
    local_auth_enabled: bool = False
    # 启用本地账号认证时必需的签名密钥。
    local_auth_secret: SecretStr | None = None
    # 仅供本地认证使用的 HTTP 例外，生产环境会拒绝。
    local_auth_allow_insecure_loopback: bool = False
    # 需显式启用的本地开发研究路由，仅允许 loopback 访问。
    local_research_api_enabled: bool = False
    # 需显式启用的诊断 API 路由。
    diagnostic_api_enabled: bool = False
    # 需显式启用的记忆 API 路由，使用已配置的数据库连接。
    memory_api_enabled: bool = False
    # 本地研究模式使用的 workspace UUID。
    research_workspace_id: str | None = None
    # 本地研究模式使用的 actor UUID。
    research_actor_id: str | None = None
    # 已配置时，受保护模型策略 JSON 文件在容器中的路径。
    preparation_model_policy_file: str | None = None
    # 加密保存用户 Chat 模型 API 凭据所用的密钥。
    model_credential_key: SecretStr | None = None
    # 只有该注册服务商可以接收新的准备计划请求，详见 model_providers。
    chat_model_provider: str = Field(default="qiniu", min_length=1, max_length=32)
    # 每个 workspace 和 actor 在一个滑动窗口内允许的岗位解析请求上限。
    role_parse_rate_limit: int = Field(default=10, ge=1, le=1000)
    # 岗位解析请求限流滑动窗口时长，单位为秒。
    role_parse_rate_window_seconds: int = Field(default=60, ge=1, le=3600)
    # 发送已验证联系邮箱变更通知的 SMTP 服务器主机名。
    smtp_host: str = ""
    # SMTP 服务器端口。
    smtp_port: int = Field(default=587, ge=1, le=65535)
    # 可选的 SMTP 登录用户名。
    smtp_username: str = ""
    # 可选的 SMTP 登录密码，属于敏感配置。
    smtp_password: SecretStr | None = None
    # 提交给 SMTP 服务的发件人地址。
    smtp_from: str = ""
    # 使用 STARTTLS 升级 SMTP 连接。
    smtp_starttls: bool = True
    # 从建立连接开始即使用隐式 TLS。
    smtp_ssl: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
