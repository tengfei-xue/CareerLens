"""Owner-scoped OpenAI-compatible provider settings with encrypted credentials."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy import Engine, text

from cr_core.config import Settings
from cr_core.model_credentials import (
    ModelCredentialError,
    delete_provider_credential,
    load_provider_credential,
    model_api_key_masked,
    save_provider_credential,
    validate_model_api_key,
)
from cr_core.research.model_providers import route_for_provider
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
_MODEL = re.compile(r"^[\x21-\x7e]{1,200}$")


class ModelProviderError(ValueError):
    def __init__(self, code: str, message: str | None = None):
        self.code = code
        self.message = message
        super().__init__(code)


class SaveModelProvider(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, str_strip_whitespace=True
    )
    enabled: bool
    base_url: str | None = Field(default=None, min_length=1, max_length=2048)
    # An empty value is the documented "keep the stored key" sentinel.
    api_key: SecretStr | None = Field(default=None, max_length=512)
    models: list[str] = Field(default_factory=list, max_length=100)
    active_model: str | None = Field(default=None, min_length=1, max_length=200)
    expected_revision: int | None = Field(default=None, ge=0, le=1_000_000_000)

    @field_validator("models")
    @classmethod
    def validate_models(cls, values: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(value.strip() for value in values))
        if any(not _MODEL.fullmatch(value) for value in normalized):
            raise ValueError("model_provider_model_invalid")
        return normalized

    @field_validator("active_model")
    @classmethod
    def validate_active_model(cls, value: str | None) -> str | None:
        if value is not None and not _MODEL.fullmatch(value):
            raise ValueError("model_provider_active_model_invalid")
        return value

    @model_validator(mode="after")
    def require_active_model_in_list(self):
        if self.active_model is not None and self.models and self.active_model not in self.models:
            raise ValueError("model_provider_active_model_not_in_list")
        return self


def _require_provider(provider: str) -> Provider:
    if provider not in PROVIDERS:
        raise ModelProviderError("model_provider_unavailable")
    return provider  # type: ignore[return-value]


def _stored_key(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: Provider,
) -> str | None:
    try:
        return load_provider_credential(engine, identity, settings, provider)
    except ModelCredentialError as exc:
        raise ModelProviderError(exc.code) from None


def _environment_key(settings: Settings, provider: Provider) -> str | None:
    """Platform-side credential for a reviewed route; BYOK keeps its own key."""
    if provider == "custom" or route_for_provider(provider) is None:
        return None
    configured = settings.chat_api_key
    return configured.get_secret_value() if configured is not None else None


def _provider_view(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: Provider,
    row: dict | None,
) -> dict:
    stored_key = _stored_key(engine, identity, settings, provider)
    environment_key = _environment_key(settings, provider)
    credential_source = "user" if stored_key else "environment" if environment_key else "missing"
    masked = model_api_key_masked(stored_key or environment_key)
    default_base_url = PROVIDER_DEFAULTS[provider]["base_url"]
    platform_base_url = getattr(settings, "chat_base_url", None)
    if provider == "platform" and platform_base_url:
        default_base_url = platform_base_url
    base_url = row["base_url"] if row is not None else default_base_url
    models = list(row["models"]) if row is not None else []
    active_model = row["active_model"] if row is not None else None
    return {
        "provider": provider,
        "label": PROVIDER_DEFAULTS[provider]["label"],
        "enabled": bool(row["enabled"]) if row is not None else False,
        "base_url": base_url,
        "models": models,
        "active_model": active_model,
        "has_api_key": credential_source != "missing",
        "api_key_masked": masked,
        "credential_source": credential_source,
        "revision": row["revision"] if row is not None else 0,
        "updated_at": row["updated_at"].isoformat() if row is not None else None,
    }


def get_model_providers(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        rows = {
            row["provider"]: dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT provider,enabled,base_url,models,active_model,revision,updated_at
                    FROM user_model_provider_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
            .mappings()
            .all()
        }
    active = next(
        (provider for provider in PROVIDERS if rows.get(provider, {}).get("enabled")),
        "platform",
    )
    providers = [
        _provider_view(engine, identity, settings, provider, rows.get(provider))
        for provider in PROVIDERS
    ]
    for item in providers:
        if item["provider"] == "platform":
            item["enabled"] = active == "platform"
    return {
        "providers": providers,
        "active_provider": active,
        "fallback_provider": "platform",
    }


def save_model_provider(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    payload: SaveModelProvider,
) -> dict:
    selected = _require_provider(provider)
    if selected == "platform" and payload.api_key is not None:
        raise ModelProviderError("model_platform_key_not_supported")
    from cr_core.model_provider_probe import (
        ModelProviderProbeError,
        ProbeModelProvider,
        list_model_provider_models,
        validate_provider_base_url,
    )

    with workspace_session(engine, identity, read_only=True) as session:
        current = (
            session.execute(
                text(
                    """
                    SELECT provider,enabled,base_url,models,active_model,revision,updated_at
                    FROM user_model_provider_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": selected,
                },
            )
            .mappings()
            .one_or_none()
        )
    revision = current["revision"] if current is not None else 0
    if payload.expected_revision is not None and payload.expected_revision != revision:
        raise ModelProviderError("model_provider_revision_conflict")

    supplied_key = (
        payload.api_key.get_secret_value().strip() if payload.api_key is not None else ""
    )
    if payload.api_key is not None and not supplied_key:
        supplied_key = ""
    if supplied_key:
        try:
            validate_model_api_key(supplied_key)
        except ModelCredentialError:
            raise ModelProviderError("model_api_key_invalid") from None

    existing_key = _stored_key(engine, identity, settings, selected)
    base_url = payload.base_url
    if base_url is None and current is not None:
        base_url = current["base_url"]
    if base_url is None:
        base_url = PROVIDER_DEFAULTS[selected]["base_url"]
    if base_url is not None:
        try:
            base_url = validate_provider_base_url(base_url)
        except ModelProviderProbeError as exc:
            raise ModelProviderError(exc.code) from None
    models = list(payload.models)
    active_model = payload.active_model
    if payload.enabled:
        if selected != "platform" and not base_url:
            raise ModelProviderError("model_provider_base_url_required")
        if selected != "platform" and not (supplied_key or existing_key):
            raise ModelProviderError("model_provider_key_required")
        if selected != "platform" and not active_model:
            if models:
                active_model = models[0]
            else:
                try:
                    models = list_model_provider_models(
                        engine,
                        identity,
                        settings,
                        selected,
                        ProbeModelProvider(
                            base_url=base_url,
                            api_key=SecretStr(supplied_key or existing_key or ""),
                        ),
                    )
                except ModelProviderProbeError as exc:
                    raise ModelProviderError(
                        "model_provider_models_unavailable", exc.message
                    ) from None
                if not models:
                    raise ModelProviderError("model_provider_models_unavailable")
                active_model = models[0]
        if active_model and not models:
            models = [active_model]
        if active_model is None and selected == "platform":
            active_model = None

    if supplied_key:
        save_provider_credential(engine, identity, settings, selected, supplied_key)

    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}:model-provider-settings"},
        )
        latest = (
            session.execute(
                text(
                    """
                    SELECT revision FROM user_model_provider_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": selected,
                },
            )
            .mappings()
            .one_or_none()
        )
        latest_revision = latest["revision"] if latest is not None else 0
        if payload.expected_revision is not None and payload.expected_revision != latest_revision:
            raise ModelProviderError("model_provider_revision_conflict")
        if payload.enabled:
            session.execute(
                text(
                    """
                    UPDATE user_model_provider_settings SET enabled=false,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                      AND provider<>:provider AND enabled
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": selected,
                },
            )
        row = (
            session.execute(
                text(
                    """
                    INSERT INTO user_model_provider_settings(
                        workspace_id,owner_id,provider,enabled,base_url,models,active_model,
                        revision,created_at,updated_at
                    ) VALUES (
                        :workspace,:actor,:provider,:enabled,:base_url,CAST(:models AS jsonb),
                        :active_model,1,now(),now()
                    )
                    ON CONFLICT(workspace_id,owner_id,provider) DO UPDATE SET
                        enabled=EXCLUDED.enabled,
                        base_url=EXCLUDED.base_url,
                        models=EXCLUDED.models,
                        active_model=EXCLUDED.active_model,
                        revision=user_model_provider_settings.revision+1,
                        updated_at=now()
                    RETURNING provider,enabled,base_url,models,active_model,revision,updated_at
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": selected,
                    "enabled": payload.enabled,
                    "base_url": base_url,
                    "models": _json(models),
                    "active_model": active_model,
                },
            )
            .mappings()
            .one()
        )
    return _provider_view(engine, identity, settings, selected, dict(row))


def remove_model_provider_key(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
) -> dict:
    selected = _require_provider(provider)
    if selected == "platform":
        raise ModelProviderError("model_platform_key_not_supported")
    with workspace_session(engine, identity) as session:
        session.execute(
            text(
                """
                UPDATE user_model_provider_settings
                SET enabled=false,revision=revision+1,updated_at=now()
                WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider
                """
            ),
            {
                "workspace": identity.workspace_id,
                "actor": identity.actor_id,
                "provider": selected,
            },
        )
    delete_provider_credential(engine, identity, selected)
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """
                    SELECT provider,enabled,base_url,models,active_model,revision,updated_at
                    FROM user_model_provider_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": selected,
                },
            )
            .mappings()
            .one_or_none()
        )
    return _provider_view(engine, identity, settings, selected, dict(row) if row else None)


def active_model_provider(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
) -> dict | None:
    """Resolve the user's enabled provider for new work; platform remains the fallback."""
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """
                    SELECT provider,base_url,active_model,revision
                    FROM user_model_provider_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor AND enabled
                    """
                ),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None or row["provider"] == "platform":
        return None
    api_key = _stored_key(engine, identity, settings, row["provider"])
    if not row["base_url"] or not row["active_model"] or not api_key:
        return None
    return {
        "provider": row["provider"],
        "base_url": row["base_url"],
        "model": row["active_model"],
        "api_key": api_key,
        "revision": row["revision"],
    }


def _json(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


__all__ = [
    "ModelProviderError",
    "PROVIDERS",
    "PROVIDER_DEFAULTS",
    "SaveModelProvider",
    "active_model_provider",
    "get_model_providers",
    "remove_model_provider_key",
    "save_model_provider",
]
