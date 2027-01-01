"""Owner-scoped role diagnostic history stored with preferences."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from sqlalchemy import Engine, func

from cr_core.models import UserPreference
from cr_core.preferences import PreferenceConflict, _locked_preferences
from cr_core.tenancy import WorkspaceContext, workspace_session

SNAPSHOT_LIMIT = 50


class RecordSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    score: StrictInt | None = Field(default=None, ge=0, le=100)
    roles: StrictInt = Field(ge=0, le=10000)
    hits: StrictInt = Field(ge=0, le=1_000_000)
    gaps: StrictInt = Field(ge=0, le=1_000_000)
    scope: str = Field(min_length=1, max_length=40)

    @field_validator("scope")
    @classmethod
    def clean_scope(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("scope must not be blank")
        return cleaned


def _matches(item: dict, payload: RecordSnapshot) -> bool:
    return all(
        item.get(key) == value
        for key, value in (
            ("score", payload.score),
            ("roles", payload.roles),
            ("hits", payload.hits),
            ("gaps", payload.gaps),
            ("scope", payload.scope),
        )
    )


def _view(items: list, revision: int, *, created: bool | None = None) -> dict:
    ordered = sorted(items, key=lambda item: str(item.get("at", "")), reverse=True)[:SNAPSHOT_LIMIT]
    result = {"items": ordered, "revision": revision, "limit": SNAPSHOT_LIMIT}
    if created is not None:
        result["created"] = created
    return result


def list_snapshots(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.get(UserPreference, (identity.workspace_id, identity.actor_id))
        return _view(list(row.diagnostic_snapshots) if row else [], row.revision if row else 0)


def record_snapshot(
    engine: Engine, identity: WorkspaceContext, payload: RecordSnapshot, *, now=None
) -> dict:
    now = now or datetime.now(timezone.utc)
    with workspace_session(engine, identity) as session:
        row = _locked_preferences(session, identity)
        items = list(row.diagnostic_snapshots) if row else []
        latest = next((item for item in items if item.get("scope") == payload.scope), None)
        if latest is not None and _matches(latest, payload):
            return _view(items, row.revision if row else 0, created=False)
        entry = {
            "id": str(uuid4()),
            "at": now.isoformat(),
            "score": payload.score,
            "roles": payload.roles,
            "hits": payload.hits,
            "gaps": payload.gaps,
            "scope": payload.scope,
        }
        items = sorted([entry, *items], key=lambda item: str(item.get("at", "")), reverse=True)
        items = items[:SNAPSHOT_LIMIT]
        if row is None:
            row = UserPreference(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                revision=1,
                time_budget_seconds=600,
                timezone="Asia/Shanghai",
            )
            session.add(row)
        else:
            if row.revision >= 100001:
                raise PreferenceConflict("preferences_revision_conflict")
            row.revision += 1
            row.updated_at = func.now()
        row.diagnostic_snapshots = items
        session.flush()
        return _view(items, row.revision, created=True)
