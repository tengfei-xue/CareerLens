"""Owner-scoped OpenAI-compatible provider settings with encrypted credentials."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from cr_core import model_provider_probe
from cr_core.config import Settings
from cr_core.model_credentials import (
    ModelCredentialError,
    delete_provider_credential_in_session,
    model_api_key_masked,
    save_provider_credential_in_session,
    validate_model_api_key,
)
from cr_core.model_provider_store import (
    PROVIDER_DEFAULTS,
    PROVIDERS,
    ModelProviderError,
    Provider,
    active_model_provider,
    active_provider_route,
    provider_rows,
    require_provider,
    stored_key,
)
from cr_core.preparation_model_policy import preparation_policy_overview
from cr_core.research.model_providers import route_for_provider
from cr_core.sources.embedding import embedding_summary
from cr_core.tenancy import WorkspaceContext, workspace_session

_MODEL = re.compile(r"^[\x21-\x7e]{1,200}$")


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
    expected_active_provider: Provider | None = None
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


def _provider_view(
    settings: Settings, provider: Provider, row: dict | None, stored_key: str | None
) -> dict:
    if row is not None and row["revision"] is None:
        row = None
    credential_source = "user" if stored_key else "missing"
    masked = model_api_key_masked(stored_key)
    default_base_url = PROVIDER_DEFAULTS[provider]["base_url"]
    base_url = row["base_url"] if row is not None else default_base_url
    models = list(row["models"]) if row is not None else []
    active_model = row["active_model"] if row is not None else None
    if provider == "platform":
        route = route_for_provider(settings.chat_provider)
        if route and settings.chat_api_key:
            credential_source = "environment"
        active_model = settings.chat_model or (route.model if route else None)
        models = [active_model] if active_model else []
        base_url = None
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
    rows = provider_rows(engine, identity, PROVIDERS)
    active = next(
        (provider for provider in PROVIDERS if rows.get(provider, {}).get("enabled")),
        "platform",
    )
    providers = [
        _provider_view(
            settings,
            provider,
            rows.get(provider),
            stored_key(identity, settings, rows.get(provider)),
        )
        for provider in PROVIDERS
    ]
    for item in providers:
        if item["provider"] == "platform":
            item["enabled"] = active == "platform"
    return {
        "providers": providers,
        "active_provider": active,
        "fallback_provider": "platform",
        **preparation_policy_overview(settings, identity, engine),
        "embedding": embedding_summary(settings),
    }


def _lock_provider_settings(session: Session, identity: WorkspaceContext) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{identity.workspace_id}:{identity.actor_id}:model-provider-settings"},
    )


def save_model_provider(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    payload: SaveModelProvider,
) -> dict:
    selected = require_provider(provider)
    if selected == "platform" and payload.api_key is not None:
        raise ModelProviderError("model_platform_key_not_supported")
    current = provider_rows(engine, identity, (selected,)).get(selected)
    revision = (current or {}).get("revision") or 0
    if payload.expected_revision is not None and payload.expected_revision != revision:
        raise ModelProviderError("model_provider_revision_conflict")

    supplied_key = payload.api_key.get_secret_value().strip() if payload.api_key is not None else ""
    if supplied_key:
        try:
            validate_model_api_key(supplied_key)
        except ModelCredentialError:
            raise ModelProviderError("model_api_key_invalid") from None

    existing_key = stored_key(identity, settings, current) if not supplied_key else None
    base_url = payload.base_url
    if base_url is None and current is not None:
        base_url = current["base_url"]
    if base_url is None:
        base_url = PROVIDER_DEFAULTS[selected]["base_url"]
    if selected == "platform":
        base_url = None
    if base_url is not None:
        try:
            base_url = model_provider_probe.validate_provider_base_url(base_url)
        except model_provider_probe.ModelProviderProbeError as exc:
            raise ModelProviderError(exc.code) from None
    models = list(payload.models) if selected != "platform" else []
    active_model = payload.active_model if selected != "platform" else None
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
                    models = model_provider_probe.list_model_provider_models(
                        engine,
                        identity,
                        settings,
                        selected,
                        model_provider_probe.ProbeModelProvider(
                            base_url=base_url,
                            api_key=SecretStr(supplied_key or existing_key or ""),
                        ),
                    )
                except model_provider_probe.ModelProviderProbeError as exc:
                    raise ModelProviderError(
                        "model_provider_models_unavailable", exc.message
                    ) from None
                if not models:
                    raise ModelProviderError("model_provider_models_unavailable")
                active_model = models[0]
        if active_model and not models:
            models = [active_model]

    with workspace_session(engine, identity) as session:
        _lock_provider_settings(session, identity)
        # Two tabs can enable different providers while both edited rows are
        # still at revision zero. Check the active selection under the same lock.
        latest_revision, active = session.execute(
            text("""
                SELECT coalesce(max(revision) FILTER (WHERE provider=:provider), 0),
                       coalesce(max(provider) FILTER (WHERE enabled), 'platform')
                FROM user_model_provider_settings
                WHERE workspace_id=:workspace AND owner_id=:actor
            """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id, "provider": selected},
        ).one()
        if revision != latest_revision or (
            payload.enabled and payload.expected_active_provider not in (None, active)
        ):
            raise ModelProviderError("model_provider_revision_conflict")
        if supplied_key:
            save_provider_credential_in_session(session, identity, settings, selected, supplied_key)
        disabled = None
        if payload.enabled:
            disabled = (
                session.execute(
                    text(
                        """
                    UPDATE user_model_provider_settings SET enabled=false,revision=revision+1,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                      AND provider<>:provider AND enabled
                    RETURNING provider,revision,updated_at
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
    saved = _provider_view(settings, selected, dict(row), supplied_key or existing_key)
    if disabled:
        saved["deactivated"] = {**disabled, "updated_at": disabled["updated_at"].isoformat()}
    return saved


def remove_model_provider_key(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
) -> dict:
    selected = require_provider(provider)
    if selected == "platform":
        raise ModelProviderError("model_platform_key_not_supported")
    with workspace_session(engine, identity) as session:
        _lock_provider_settings(session, identity)
        row = (
            session.execute(
                text("""
                UPDATE user_model_provider_settings
                SET enabled=false,revision=revision+1,updated_at=now()
                WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider
                RETURNING provider,enabled,base_url,models,active_model,revision,updated_at
            """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": selected,
                },
            )
            .mappings()
            .one_or_none()
        )
        delete_provider_credential_in_session(session, identity, selected)
    return _provider_view(settings, selected, dict(row) if row else None, None)


def _json(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


__all__ = [
    "ModelProviderError",
    "PROVIDERS",
    "PROVIDER_DEFAULTS",
    "SaveModelProvider",
    "active_model_provider",
    "active_provider_route",
    "get_model_providers",
    "remove_model_provider_key",
    "save_model_provider",
]
