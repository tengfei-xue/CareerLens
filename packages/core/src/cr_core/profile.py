"""Versioned, workspace-scoped personal profile snapshots."""

import hashlib
import json
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select, text

from cr_core.models import ProfileVersion, SourceVersion
from cr_core.profile_entry import normalize_profile_content
from cr_core.tenancy import WorkspaceContext, workspace_session

PROFILE_SCHEMA = "interview-profile-v1"


class ProfileError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ReplaceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    expected_revision: StrictInt = Field(ge=0, le=100000)
    content: dict = Field(min_length=1)
    source_version_id: UUID | None = Field(default=None, strict=False)


def _digest(content: dict) -> str:
    encoded = json.dumps(
        content, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _view(version: ProfileVersion) -> dict:
    return {
        "id": version.id,
        "revision": version.revision,
        "schema_version": version.schema_version,
        "content": normalize_profile_content(version.content_json, strict=False),
        "content_sha256": version.content_sha256,
        "source_version_id": version.source_version_id,
        "created_at": version.created_at,
    }


def get_profile(engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        version = session.scalar(
            select(ProfileVersion)
            .where(
                ProfileVersion.workspace_id == identity.workspace_id,
                ProfileVersion.owner_id == identity.actor_id,
            )
            .order_by(ProfileVersion.revision.desc())
            .limit(1)
        )
        return _view(version) if version else {"revision": 0, "content": None}


def list_profile_changes(engine, identity: WorkspaceContext, *, limit: int = 8) -> list[dict]:
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    with workspace_session(engine, identity, read_only=True) as session:
        versions = session.scalars(
            select(ProfileVersion)
            .where(
                ProfileVersion.workspace_id == identity.workspace_id,
                ProfileVersion.owner_id == identity.actor_id,
            )
            .order_by(ProfileVersion.revision.desc())
            .limit(limit + 1)
        ).all()
        changes = []
        for index, version in enumerate(versions[:limit]):
            previous = versions[index + 1].content_json if index + 1 < len(versions) else {}
            content = version.content_json
            changed = []
            if content.get("basics") != previous.get("basics"):
                changed.append("基本信息")
            for key, label in (
                ("work", "工作经历"),
                ("projects", "项目经历"),
                ("learning", "学习经历"),
            ):
                if content.get(key, []) != previous.get(key, []):
                    changed.append(label)
            changes.append(
                {
                    "revision": version.revision,
                    "created_at": version.created_at,
                    "changed_sections": changed,
                }
            )
        return changes


def replace_profile(engine, identity: WorkspaceContext, request: ReplaceProfile) -> dict:
    content = normalize_profile_content(request.content)
    digest = _digest(content)
    with workspace_session(engine, identity) as session:
        # Serialize writes per workspace so first-save and revision checks are atomic.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{identity.workspace_id}:{identity.actor_id}"},
        )
        if (
            request.source_version_id is not None
            and session.scalar(
                select(SourceVersion.id).where(
                    SourceVersion.workspace_id == identity.workspace_id,
                    SourceVersion.id == request.source_version_id,
                )
            )
            is None
        ):
            raise ProfileError("profile_source_not_found")
        existing = session.scalar(
            select(ProfileVersion).where(
                ProfileVersion.workspace_id == identity.workspace_id,
                ProfileVersion.owner_id == identity.actor_id,
                ProfileVersion.request_id == request.request_id,
            )
        )
        if existing is not None:
            if (
                existing.content_sha256 != digest
                or existing.source_version_id != request.source_version_id
            ):
                raise ProfileError("profile_request_id_conflict")
            return _view(existing)

        current = session.scalar(
            select(ProfileVersion)
            .where(
                ProfileVersion.workspace_id == identity.workspace_id,
                ProfileVersion.owner_id == identity.actor_id,
            )
            .order_by(ProfileVersion.revision.desc())
            .limit(1)
        )
        revision = current.revision if current else 0
        if revision != request.expected_revision:
            raise ProfileError("profile_revision_conflict")

        version = ProfileVersion(
            id=uuid4(),
            workspace_id=identity.workspace_id,
            owner_id=identity.actor_id,
            revision=revision + 1,
            schema_version=PROFILE_SCHEMA,
            content_json=content,
            content_sha256=digest,
            request_id=request.request_id,
            source_version_id=request.source_version_id,
        )
        session.add(version)
        session.flush()
        return _view(version)
