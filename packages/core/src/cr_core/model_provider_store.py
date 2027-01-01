"""Read owner-scoped model settings and credentials from a single database snapshot."""

from typing import Literal

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from cr_core.config import Settings
from cr_core.model_credentials import ModelCredentialError, decrypt_provider_credential
from cr_core.tenancy import WorkspaceContext, workspace_session

Provider = Literal["platform", "deepseek", "openai", "qwen", "zhipu", "custom"]
PROVIDERS: tuple[Provider, ...] = (
    "platform",
    "deepseek",
    "openai",
    "qwen",
    "zhipu",
    "custom",
)
PROVIDER_DEFAULTS: dict[Provider, dict[str, str | None]] = {
    "platform": {"label": "平台默认", "base_url": None},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1"},
    "qwen": {"label": "通义千问", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    "zhipu": {"label": "智谱", "base_url": "https://open.bigmodel.cn/api/paas/v4"},
    "custom": {"label": "自定义服务", "base_url": None},
}


class ModelProviderError(ValueError):
    def __init__(self, code: str, message: str | None = None):
        self.code = code
        self.message = message
        super().__init__(code)


def require_provider(provider: str) -> Provider:
    if provider not in PROVIDERS:
        raise ModelProviderError("model_provider_unavailable")
    return provider  # type: ignore[return-value]


def provider_rows(
    engine: Engine, identity: WorkspaceContext, providers: tuple[Provider, ...]
) -> dict[str, dict]:
    # The legacy credentials API can store a key before the first settings row.
    # Read both sides in one statement so a rotation cannot mix a new key and old URL.
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                text("""
                SELECT provider, s.enabled, s.base_url, s.models, s.active_model, s.revision,
                       s.updated_at, c.ciphertext
                FROM user_model_provider_settings s FULL JOIN user_model_credentials c
                  USING (workspace_id,owner_id,provider)
                WHERE workspace_id=:workspace AND owner_id=:actor AND provider=ANY(:providers)
            """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "providers": list(providers),
                },
            )
            .mappings()
            .all()
        )
        return {row["provider"]: dict(row) for row in rows}


def stored_key(identity: WorkspaceContext, settings: Settings, row: dict | None) -> str | None:
    if not row or not row["ciphertext"]:
        return None
    try:
        return decrypt_provider_credential(settings, identity, row["provider"], row["ciphertext"])
    except ModelCredentialError as exc:
        raise ModelProviderError(exc.code) from None


def active_provider_route(session: Session, identity: WorkspaceContext) -> dict | None:
    """Read only the non-secret destination for plan review."""
    row = (
        session.execute(
            text("""
            SELECT provider,base_url,active_model AS model,revision
            FROM user_model_provider_settings
            WHERE workspace_id=:workspace AND owner_id=:actor AND enabled
        """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["provider"] == "platform" or not row["base_url"] or not row["model"]:
        return None
    return dict(row)


def active_model_provider(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
) -> dict | None:
    """Resolve the user's enabled provider for new work; platform remains the fallback."""
    rows = provider_rows(engine, identity, PROVIDERS)
    row = next((item for item in rows.values() if item["enabled"]), None)
    if not row or row["provider"] == "platform" or not row["base_url"] or not row["active_model"]:
        return None
    api_key = stored_key(identity, settings, row)
    if not api_key:
        return None
    return {
        "provider": row["provider"],
        "base_url": row["base_url"],
        "model": row["active_model"],
        "revision": row["revision"],
        "api_key": api_key,
    }
