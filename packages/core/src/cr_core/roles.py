"""Owner-scoped, immutable snapshots of user-selected job roles."""

import hashlib
import json
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from sqlalchemy import select, text

from cr_core.models import RoleVersion
from cr_core.tenancy import WorkspaceContext, workspace_session


class RoleError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class SaveRole(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    role_id: UUID = Field(strict=False)
    expected_revision: StrictInt = Field(ge=0, le=100000)
    title: str = Field(min_length=1, max_length=120)
    company: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    source_kind: str = Field(pattern=r"^(manual|user_url|platform)$")
    source_url: str | None = Field(default=None, max_length=2048)
    archived: bool = False
    description: str = Field(min_length=1, max_length=12000)

    @field_validator("title", "company", "location", "source_url", "description", mode="before")
    @classmethod
    def require_storable_text(cls, value):
        if isinstance(value, str) and any(
            char == "\x00" or 0xD800 <= ord(char) <= 0xDFFF for char in value
        ):
            raise ValueError("text contains unsupported characters")
        return value

    @field_validator("title", "description")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("company", "location")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("source_url must be an HTTP(S) URL without credentials")
        return urlunsplit(parsed)


class SaveUserRole(SaveRole):
    """Public edits cannot claim that a server connector discovered the role."""

    source_kind: Literal["manual", "user_url"]


def _content(request: SaveRole) -> dict:
    return {
        "title": request.title,
        "company": request.company,
        "location": request.location,
        "source_kind": request.source_kind,
        "source_url": request.source_url,
        "description": request.description,
        "archived": request.archived,
    }


def _digest(request: SaveRole) -> str:
    content = _content(request)
    # Preserve hashes and retry identities created before archive support.
    if not content["archived"]:
        del content["archived"]
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _retained_source(request: SaveRole, version: RoleVersion | None) -> SaveRole:
    # Public callers never supply platform provenance. Only the server may
    # retain it for unchanged content, such as archive/restore operations.
    if (
        isinstance(request, SaveUserRole)
        and version is not None
        and version.source_kind == "platform"
    ):
        content = _content(request)
        previous = _content_from_version(version)
        for key in ("archived", "source_kind"):
            content.pop(key)
            previous.pop(key)
        if content == previous:
            return SaveRole.model_validate({**request.model_dump(), "source_kind": "platform"})
    return request


def _view(version: RoleVersion) -> dict:
    return {
        "id": version.role_id,
        "revision": version.revision,
        **_content_from_version(version),
        "content_sha256": version.content_sha256,
        "created_at": version.created_at,
    }


def _content_from_version(version: RoleVersion) -> dict:
    return {
        "title": version.title,
        "company": version.company,
        "location": version.location,
        "source_kind": version.source_kind,
        "source_url": version.source_url,
        "description": version.description,
        "archived": version.archived,
    }


def list_roles(engine, identity: WorkspaceContext, *, archived: bool = False) -> list[dict]:
    with workspace_session(engine, identity, read_only=True) as session:
        versions = session.scalars(
            select(RoleVersion)
            .where(
                RoleVersion.workspace_id == identity.workspace_id,
                RoleVersion.owner_id == identity.actor_id,
            )
            .order_by(RoleVersion.role_id, RoleVersion.revision.desc())
        ).all()
        latest = {}
        for version in versions:
            latest.setdefault(version.role_id, _view(version))
        return sorted(
            [role for role in latest.values() if role["archived"] == archived],
            key=lambda role: (role["created_at"], str(role["id"])),
            reverse=True,
        )


def get_role(engine, identity: WorkspaceContext, role_id: UUID) -> dict | None:
    with workspace_session(engine, identity, read_only=True) as session:
        version = session.scalar(
            select(RoleVersion)
            .where(
                RoleVersion.workspace_id == identity.workspace_id,
                RoleVersion.owner_id == identity.actor_id,
                RoleVersion.role_id == role_id,
            )
            .order_by(RoleVersion.revision.desc())
            .limit(1)
        )
        return _view(version) if version else None


def save_role(engine, identity: WorkspaceContext, request: SaveRole) -> dict:
    with workspace_session(engine, identity) as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        replay = session.scalar(
            select(RoleVersion).where(
                RoleVersion.workspace_id == identity.workspace_id,
                RoleVersion.owner_id == identity.actor_id,
                RoleVersion.request_id == request.request_id,
            )
        )
        if replay is not None:
            digest = _digest(_retained_source(request, replay))
            if replay.role_id != request.role_id or replay.content_sha256 != digest:
                raise RoleError("role_request_id_conflict")
            return _view(replay)

        current = session.scalar(
            select(RoleVersion)
            .where(
                RoleVersion.workspace_id == identity.workspace_id,
                RoleVersion.owner_id == identity.actor_id,
                RoleVersion.role_id == request.role_id,
            )
            .order_by(RoleVersion.revision.desc())
            .limit(1)
        )
        revision = current.revision if current else 0
        if revision != request.expected_revision:
            raise RoleError("role_revision_conflict")
        if revision >= 100000:
            raise RoleError("role_revision_limit")
        if current is None and request.archived:
            raise RoleError("role_not_found")
        request = _retained_source(request, current)
        digest = _digest(request)

        version = RoleVersion(
            id=uuid4(),
            workspace_id=identity.workspace_id,
            owner_id=identity.actor_id,
            role_id=request.role_id,
            revision=revision + 1,
            request_id=request.request_id,
            **_content(request),
            content_sha256=digest,
        )
        session.add(version)
        session.flush()
        return _view(version)
