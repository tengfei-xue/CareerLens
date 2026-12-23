"""Account profile, verified contact email, history clearing, and account deletion."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from cr_core.config import Settings
from cr_core.tenancy import WorkspaceContext, require_application_role, workspace_session

MAX_AVATAR_BYTES = 2 * 1024 * 1024
EMAIL_CODE_TTL = timedelta(minutes=10)
_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$")
_AVATAR_KIND_BY_MIME = {
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/pjpeg": "jpeg",
    "image/png": "png",
    "image/webp": "webp",
}
_AVATAR_KIND_BY_EXTENSION = {
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
    ".webp": "webp",
}
_AVATAR_MIME_BY_KIND = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


class AccountSettingsError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class SaveAccountProfile(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, str_strip_whitespace=True
    )
    display_name: str = Field(min_length=1, max_length=80)
    expected_revision: int | None = Field(default=None, ge=0, le=1_000_000_000)


class RequestEmailChange(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, str_strip_whitespace=True
    )
    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        local, separator, domain = value.rpartition("@")
        normalized = f"{local}@{domain.lower()}" if separator else value
        if not _EMAIL.fullmatch(normalized):
            raise ValueError("invalid email address")
        return normalized


class VerifyEmailChange(RequestEmailChange):
    code: str = Field(pattern=r"^[0-9]{6}$")


class ChangePassword(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)

    @field_validator("new_password")
    @classmethod
    def strong_password(cls, value: str) -> str:
        if (
            not any(char.islower() for char in value)
            or not any(char.isupper() for char in value)
            or not any(char.isdigit() for char in value)
            or not any(not char.isalnum() for char in value)
        ):
            raise ValueError("password must include upper, lower, digit, and symbol")
        return value


def _view(row) -> dict:
    return {
        "display_name": (row["display_name"] or "") if row is not None else "",
        "has_avatar": bool(row is not None and row["avatar_sha256"]),
        "email": row["email"] if row is not None else None,
        "pending_email": row["pending_email"] if row is not None else None,
        "email_verification_pending": bool(
            row is not None and row["pending_email"] and row["email_code_expires_at"]
        ),
        "revision": row["revision"] if row is not None else 0,
        "updated_at": row["updated_at"].isoformat() if row is not None else None,
    }


_ACCOUNT_COLUMNS = """
    display_name,email,pending_email,email_code_sha256,email_code_expires_at,
    avatar_sha256,revision,updated_at
"""


def get_account_settings(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    f"""
                    SELECT {_ACCOUNT_COLUMNS} FROM user_account_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
            .mappings()
            .one_or_none()
        )
    return _view(row)


def _locked_account(session, identity: WorkspaceContext):
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"{identity.workspace_id}:{identity.actor_id}:account-settings"},
    )
    return (
        session.execute(
            text(
                f"""
                SELECT {_ACCOUNT_COLUMNS} FROM user_account_settings
                WHERE workspace_id=:workspace AND owner_id=:actor FOR UPDATE
                """
            ),
            {"workspace": identity.workspace_id, "actor": identity.actor_id},
        )
        .mappings()
        .one_or_none()
    )


def save_account_profile(
    engine: Engine,
    identity: WorkspaceContext,
    payload: SaveAccountProfile,
) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked_account(session, identity)
        revision = row["revision"] if row is not None else 0
        if payload.expected_revision is not None and payload.expected_revision != revision:
            raise AccountSettingsError("account_revision_conflict")
        if row is None:
            session.execute(
                text(
                    """
                    INSERT INTO user_account_settings(
                        workspace_id,owner_id,display_name,revision,created_at,updated_at
                    ) VALUES(:workspace,:actor,:display_name,1,now(),now())
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "display_name": payload.display_name,
                },
            )
        elif row["display_name"] != payload.display_name:
            session.execute(
                text(
                    """
                    UPDATE user_account_settings
                    SET display_name=:display_name,revision=revision+1,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "display_name": payload.display_name,
                },
            )
    return get_account_settings(engine, identity)


def _validate_avatar(
    content_type: str, content: bytes, *, filename: str | None = None
) -> str:
    if not content or len(content) > MAX_AVATAR_BYTES:
        raise AccountSettingsError("avatar_size_invalid")
    mime = (content_type or "").partition(";")[0].strip().lower()
    mime_kind = _AVATAR_KIND_BY_MIME.get(mime)
    if mime and mime_kind is None:
        raise AccountSettingsError("avatar_type_invalid")

    extension_kind = None
    if filename is not None:
        extension_kind = _AVATAR_KIND_BY_EXTENSION.get(Path(filename).suffix.lower())
        if extension_kind is None:
            raise AccountSettingsError("avatar_type_invalid")

    kind = mime_kind or extension_kind
    if (
        kind is None
        or (mime_kind is not None and extension_kind is not None and mime_kind != extension_kind)
    ):
        raise AccountSettingsError("avatar_type_invalid")

    if kind == "jpeg" and content.startswith(b"\xff\xd8\xff"):
        return _AVATAR_MIME_BY_KIND[kind]
    if kind == "png" and content.startswith(b"\x89PNG\r\n\x1a\n"):
        return _AVATAR_MIME_BY_KIND[kind]
    if (
        kind == "webp"
        and len(content) >= 12
        and content[:4] == b"RIFF"
        and content[8:12] == b"WEBP"
    ):
        return _AVATAR_MIME_BY_KIND[kind]
    raise AccountSettingsError("avatar_type_invalid")


def save_account_avatar(
    engine: Engine,
    identity: WorkspaceContext,
    content_type: str,
    content: bytes,
    *,
    filename: str | None = None,
    expected_revision: int | None = None,
) -> dict:
    normalized_type = _validate_avatar(content_type, content, filename=filename)
    digest = hashlib.sha256(content).hexdigest()
    with workspace_session(engine, identity) as session:
        row = _locked_account(session, identity)
        revision = row["revision"] if row is not None else 0
        if expected_revision is not None and expected_revision != revision:
            raise AccountSettingsError("account_revision_conflict")
        if row is None:
            session.execute(
                text(
                    """
                    INSERT INTO user_account_settings(
                        workspace_id,owner_id,avatar_bytes,avatar_content_type,
                        avatar_sha256,revision,created_at,updated_at
                    ) VALUES(
                        :workspace,:actor,:content,:content_type,:sha256,1,now(),now()
                    )
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "content": content,
                    "content_type": normalized_type,
                    "sha256": digest,
                },
            )
        else:
            session.execute(
                text(
                    """
                    UPDATE user_account_settings
                    SET avatar_bytes=:content,avatar_content_type=:content_type,
                        avatar_sha256=:sha256,revision=revision+1,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "content": content,
                    "content_type": normalized_type,
                    "sha256": digest,
                },
            )
    return get_account_settings(engine, identity)


def get_account_avatar(engine: Engine, identity: WorkspaceContext) -> dict | None:
    with workspace_session(engine, identity, read_only=True) as session:
        row = (
            session.execute(
                text(
                    """
                    SELECT avatar_bytes,avatar_content_type,avatar_sha256
                    FROM user_account_settings
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None or row["avatar_bytes"] is None:
        return None
    return {
        "content": bytes(row["avatar_bytes"]),
        "content_type": row["avatar_content_type"],
        "sha256": row["avatar_sha256"],
    }


def delete_account_avatar(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity) as session:
        row = _locked_account(session, identity)
        if row is not None and row["avatar_sha256"]:
            session.execute(
                text(
                    """
                    UPDATE user_account_settings
                    SET avatar_bytes=NULL,avatar_content_type=NULL,avatar_sha256=NULL,
                        revision=revision+1,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {"workspace": identity.workspace_id, "actor": identity.actor_id},
            )
    return get_account_settings(engine, identity)


def email_service_configured(settings: Settings) -> bool:
    return bool(settings.smtp_host.strip() and settings.smtp_from.strip())


def account_settings_capabilities(
    settings: Settings, *, oidc_enabled: bool
) -> dict[str, bool | str]:
    password_change_mode = "oidc_managed" if oidc_enabled else "not_configured"
    return {
        "email_verification_available": email_service_configured(settings),
        "password_change_mode": password_change_mode,
        "password_change_available": password_change_mode == "local",
    }


def _send_email_code(settings: Settings, recipient: str, code: str) -> None:
    message = EmailMessage()
    message["Subject"] = "CareerLens 邮箱验证码"
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message.set_content(
        f"你的邮箱验证码是 {code}，10 分钟内有效。若不是你本人操作，请忽略本邮件。"
    )
    try:
        if settings.smtp_ssl:
            with smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=8
            ) as client:
                if settings.smtp_username:
                    client.login(
                        settings.smtp_username,
                        settings.smtp_password.get_secret_value()
                        if settings.smtp_password
                        else "",
                    )
                client.send_message(message)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=8) as client:
                client.ehlo()
                if settings.smtp_starttls:
                    client.starttls()
                    client.ehlo()
                if settings.smtp_username:
                    client.login(
                        settings.smtp_username,
                        settings.smtp_password.get_secret_value()
                        if settings.smtp_password
                        else "",
                    )
                client.send_message(message)
    except (OSError, smtplib.SMTPException):
        raise AccountSettingsError("email_delivery_failed") from None


def _email_code_digest(identity: WorkspaceContext, email: str, code: str) -> str:
    return hashlib.sha256(
        f"account-email-v1:{identity.workspace_id}:{identity.actor_id}:{email}:{code}".encode()
    ).hexdigest()


def request_email_change(
    engine: Engine,
    identity: WorkspaceContext,
    settings: Settings,
    email: str,
) -> dict:
    if not email_service_configured(settings):
        raise AccountSettingsError("email_service_not_configured")
    code = f"{secrets.randbelow(1_000_000):06d}"
    digest = _email_code_digest(identity, email, code)
    expires_at = datetime.now(timezone.utc) + EMAIL_CODE_TTL
    with workspace_session(engine, identity) as session:
        row = _locked_account(session, identity)
        if row is None:
            session.execute(
                text(
                    """
                    INSERT INTO user_account_settings(
                        workspace_id,owner_id,pending_email,email_code_sha256,
                        email_code_expires_at,revision,created_at,updated_at
                    ) VALUES(:workspace,:actor,:email,:digest,:expires,1,now(),now())
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "email": email,
                    "digest": digest,
                    "expires": expires_at,
                },
            )
        else:
            session.execute(
                text(
                    """
                    UPDATE user_account_settings
                    SET pending_email=:email,email_code_sha256=:digest,
                        email_code_expires_at=:expires,revision=revision+1,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "email": email,
                    "digest": digest,
                    "expires": expires_at,
                },
            )
    try:
        _send_email_code(settings, email, code)
    except AccountSettingsError:
        with workspace_session(engine, identity) as session:
            session.execute(
                text(
                    """
                    UPDATE user_account_settings
                    SET pending_email=NULL,email_code_sha256=NULL,email_code_expires_at=NULL,
                        revision=revision+1,updated_at=now()
                    WHERE workspace_id=:workspace AND owner_id=:actor
                      AND pending_email=:email AND email_code_sha256=:digest
                    """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "email": email,
                    "digest": digest,
                },
            )
        raise
    return {
        **get_account_settings(engine, identity),
        "message": "验证码已发送，请查收邮件",
    }


def verify_email_change(
    engine: Engine,
    identity: WorkspaceContext,
    email: str,
    code: str,
) -> dict:
    digest = _email_code_digest(identity, email, code)
    with workspace_session(engine, identity) as session:
        row = _locked_account(session, identity)
        if (
            row is None
            or row["pending_email"] != email
            or not row["email_code_sha256"]
            or not hmac.compare_digest(row["email_code_sha256"], digest)
            or row["email_code_expires_at"] is None
            or row["email_code_expires_at"] <= datetime.now(timezone.utc)
        ):
            raise AccountSettingsError("email_verification_invalid")
        session.execute(
            text(
                """
                UPDATE user_account_settings
                SET email=:email,pending_email=NULL,email_code_sha256=NULL,
                    email_code_expires_at=NULL,revision=revision+1,updated_at=now()
                WHERE workspace_id=:workspace AND owner_id=:actor
                """
            ),
            {
                "workspace": identity.workspace_id,
                "actor": identity.actor_id,
                "email": email,
            },
        )
    return get_account_settings(engine, identity)


def _run_privileged(engine: Engine, identity: WorkspaceContext, sql: str, timeout: str) -> dict:
    try:
        with engine.begin() as connection:
            require_application_role(connection)
            connection.exec_driver_sql(f"SET LOCAL statement_timeout='{timeout}'")
            connection.execute(
                text(
                    "SELECT set_config('cr.workspace_id',:workspace,true),"
                    "set_config('cr.actor_id',:actor,true)"
                ),
                {"workspace": str(identity.workspace_id), "actor": str(identity.actor_id)},
            )
            return connection.scalar(text(sql))
    except DBAPIError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        message = getattr(getattr(exc.orig, "diag", None), "message_primary", "")
        if state == "P0409" and message in {
            "tasks_must_stop",
            "model_request_in_flight",
            "model_usage_requires_reconciliation",
            "linked_sources_require_ownership_review",
            "background_work_must_finish",
            "linked_records_require_ownership_review",
        }:
            raise AccountSettingsError(message) from None
        if state == "42501":
            raise AccountSettingsError("account_access_denied") from None
        code = "account_operation_busy" if state in {"55P03", "57014", "40001", "40P01"} else "account_operation_unavailable"
        raise AccountSettingsError(code) from None


def clear_research_history(engine: Engine, identity: WorkspaceContext) -> dict:
    return _run_privileged(engine, identity, "SELECT public.cr_clear_research_history()", "15000ms")


def delete_account(engine: Engine, identity: WorkspaceContext) -> dict:
    return _run_privileged(engine, identity, "SELECT public.cr_delete_account()", "60000ms")


__all__ = [
    "AccountSettingsError",
    "ChangePassword",
    "RequestEmailChange",
    "SaveAccountProfile",
    "VerifyEmailChange",
    "account_settings_capabilities",
    "clear_research_history",
    "delete_account",
    "delete_account_avatar",
    "email_service_configured",
    "get_account_avatar",
    "get_account_settings",
    "request_email_change",
    "save_account_avatar",
    "save_account_profile",
    "verify_email_change",
]
