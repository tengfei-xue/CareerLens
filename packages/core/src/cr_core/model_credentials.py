"""Owner-scoped, encrypted chat-model credentials; secret values never leave the server."""

from __future__ import annotations

import base64
import os
import re
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from cr_core.config import Settings
from cr_core.research.model_providers import active_route, route_for_provider
from cr_core.tenancy import WorkspaceContext, workspace_session

SCHEMA_VERSION = "model-credential-v1"
_AAD_PREFIX = "careerlens-model-credential-v1:"
_KEY_PATTERN = re.compile(r"^[\x21-\x7e]{8,512}$")


class ModelCredentialError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _provider(settings: Settings, requested: str | None = None) -> str:
    try:
        provider = active_route(settings.chat_provider).provider
    except ValueError:
        raise ModelCredentialError("model_provider_unavailable") from None
    if requested is not None and requested != provider:
        raise ModelCredentialError("model_provider_mismatch")
    return provider


def _master_key(settings: Settings) -> bytes:
    configured = settings.model_credential_key
    # An explicit operator key always wins. When none is configured, BYOK stays
    # enabled: a master key is loaded from (or generated into) a local,
    # gitignored file so API and Worker share it across restarts with no setup.
    if configured is not None and configured.get_secret_value():
        return _decode_master_key(configured.get_secret_value())
    return _auto_master_key()


def _key_file_path() -> Path:
    return Path.cwd() / ".local" / "model-credential.key"


def _decode_master_key(encoded: str) -> bytes:
    try:
        raw = encoded.encode("ascii")
        raw += b"=" * (-len(raw) % 4)
        key = base64.b64decode(raw, altchars=b"-_", validate=True)
    except (ValueError, UnicodeEncodeError):
        raise ModelCredentialError("model_credential_key_invalid") from None
    if len(key) != 32:
        raise ModelCredentialError("model_credential_key_invalid")
    return key


def _auto_master_key() -> bytes:
    """Load the auto-managed master key, generating and persisting it on first use."""
    path = _key_file_path()
    if path.exists():
        try:
            encoded = path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            raise ModelCredentialError("model_credential_key_invalid") from None
        return _decode_master_key(encoded)
    encoded = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="ascii") as handle:
            handle.write(encoded)
        path.chmod(0o600)
    except FileExistsError:
        # Another instance created the file first; use the key already on disk.
        with open(path, encoding="ascii") as handle:
            encoded = handle.read().strip()
    return _decode_master_key(encoded)


def _aad(identity: WorkspaceContext, provider: str) -> bytes:
    return f"{_AAD_PREFIX}{identity.workspace_id}:{identity.actor_id}:{provider}".encode()


def validate_model_api_key(value: str) -> str:
    if not isinstance(value, str) or not _KEY_PATTERN.fullmatch(value):
        raise ModelCredentialError("model_api_key_invalid")
    return value


def _encrypt(settings: Settings, identity: WorkspaceContext, provider: str, api_key: str) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(_master_key(settings)).encrypt(
        nonce, api_key.encode("utf-8"), _aad(identity, provider)
    )
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_provider_credential(
    settings: Settings, identity: WorkspaceContext, provider: str, token: str
) -> str:
    key = _master_key(settings)
    try:
        raw = base64.b64decode(token.encode("ascii"), altchars=b"-_", validate=True)
        if len(raw) < 29:
            raise ValueError
        return AESGCM(key).decrypt(raw[:12], raw[12:], _aad(identity, provider)).decode("utf-8")
    except (ValueError, UnicodeError, InvalidTag):
        raise ModelCredentialError("model_credential_unreadable") from None


def _status(
    provider: str,
    *,
    source: str,
    updated_at: datetime | None = None,
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "provider": provider,
        "configured": source != "missing",
        "source": source,
        "updated_at": updated_at,
    }


def model_credential_status(engine: Engine, identity: WorkspaceContext, settings: Settings) -> dict:
    provider = _provider(settings)
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """SELECT ciphertext,updated_at FROM user_model_credentials
                    WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider"""
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": provider,
                },
            )
            .mappings()
            .one_or_none()
        )
    if row is not None:
        decrypt_provider_credential(settings, identity, provider, row["ciphertext"])
        return _status(provider, source="user", updated_at=row["updated_at"])
    if route_for_provider(provider) is None:
        return _status(provider, source="missing")
    configured = settings.chat_api_key
    if configured is not None and configured.get_secret_value():
        return _status(provider, source="environment")
    return _status(provider, source="missing")


def save_model_credential(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    api_key: str,
) -> dict:
    provider = _provider(settings)
    return save_provider_credential(engine, identity, settings, provider, api_key)


def save_provider_credential(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    api_key: str,
) -> dict:
    with workspace_session(engine, identity) as session:
        return save_provider_credential_in_session(session, identity, settings, provider, api_key)


def save_provider_credential_in_session(
    session: Session,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
    api_key: str,
) -> dict:
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", provider):
        raise ModelCredentialError("model_provider_unavailable")
    validated = validate_model_api_key(api_key)
    ciphertext = _encrypt(settings, identity, provider, validated)
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{identity.workspace_id}:{identity.actor_id}:model-credential:{provider}"},
    )
    row = (
        session.execute(
            text(
                """
                INSERT INTO user_model_credentials(
                    workspace_id,owner_id,provider,ciphertext,created_at,updated_at
                ) VALUES (:workspace,:actor,:provider,:ciphertext,now(),now())
                ON CONFLICT(workspace_id,owner_id,provider) DO UPDATE
                SET ciphertext=EXCLUDED.ciphertext,updated_at=now()
                RETURNING updated_at
                """
            ),
            {
                "workspace": identity.workspace_id,
                "actor": identity.actor_id,
                "provider": provider,
                "ciphertext": ciphertext,
            },
        )
        .mappings()
        .one()
    )
    return _status(provider, source="user", updated_at=row["updated_at"])


def delete_model_credential(engine: Engine, identity: WorkspaceContext, settings: Settings) -> dict:
    provider = _provider(settings)
    delete_provider_credential(engine, identity, provider)
    return model_credential_status(engine, identity, settings)


def delete_provider_credential(
    engine: Engine,
    identity: WorkspaceContext,
    provider: str,
) -> None:
    with workspace_session(engine, identity) as session:
        delete_provider_credential_in_session(session, identity, provider)


def delete_provider_credential_in_session(
    session: Session,
    identity: WorkspaceContext,
    provider: str,
) -> None:
    session.execute(
        text(
            """DELETE FROM user_model_credentials
            WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider"""
        ),
        {
            "workspace": identity.workspace_id,
            "actor": identity.actor_id,
            "provider": provider,
        },
    )


def load_model_credential(
    engine: Engine, identity: WorkspaceContext, settings: Settings, provider: str
) -> str | None:
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """SELECT ciphertext FROM user_model_credentials
                    WHERE workspace_id=:workspace AND owner_id=:actor AND provider=:provider"""
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "provider": provider,
                },
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return decrypt_provider_credential(settings, identity, provider, row["ciphertext"])


def load_provider_credential(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    provider: str,
) -> str | None:
    return load_model_credential(engine, identity, settings, provider)


def model_api_key_masked(api_key: str | None) -> str | None:
    if not api_key:
        return None
    if len(api_key) >= 12:
        return f"{api_key[:3]}••••{api_key[-4:]}"
    return "••••••••"


__all__ = [
    "ModelCredentialError",
    "decrypt_provider_credential",
    "delete_model_credential",
    "delete_provider_credential",
    "delete_provider_credential_in_session",
    "load_model_credential",
    "load_provider_credential",
    "model_api_key_masked",
    "model_credential_status",
    "save_model_credential",
    "save_provider_credential",
    "save_provider_credential_in_session",
    "validate_model_api_key",
]
