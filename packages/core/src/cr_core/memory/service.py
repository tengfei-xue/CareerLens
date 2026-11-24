"""Explicitly confirmed owner-scoped facts, never called by research execution."""

import json
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from cr_core.memory.tables import facts
from cr_core.models import UserPreference
from cr_core.research.planning import ProfileFact
from cr_core.tenancy import workspace_session


class MemoryError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class FactContent(ProfileFact):
    confirmed: Literal[True]
    expires_at: Annotated[datetime, Field(strict=False)] | None = None

    @field_validator("expires_at")
    @classmethod
    def future_expiry(cls, value):
        if value is not None and (value.tzinfo is None or value <= datetime.now(UTC)):
            raise ValueError("Expiry must be an aware future timestamp")
        return value


class CreateFact(FactContent):
    id: UUID = Field(strict=False)


class CorrectFact(FactContent):
    expected_revision: StrictInt = Field(ge=1)


class FactDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_revision: StrictInt = Field(ge=1)


class FactReference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    id: UUID = Field(strict=False)
    revision: StrictInt = Field(ge=1)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    facts: Annotated[list[FactReference], Field(min_length=1, max_length=5)]


def _one(session, identifier, *, lock=False):
    statement = select(facts).where(facts.c.id == identifier)
    if lock:
        statement = statement.with_for_update()
    row = session.execute(statement).mappings().one_or_none()
    if row is None:
        raise MemoryError("memory_not_found")
    return dict(row)


def _view(row):
    if row["status"] == "deleted":
        return {"id": row["id"], "revision": row["revision"], "status": "deleted"}
    return {
        key: row[key]
        for key in (
            "id",
            "statement",
            "excerpt",
            "provenance_kind",
            "evidence_status",
            "confirmed_at",
            "revision",
            "status",
            "expires_at",
            "created_at",
            "updated_at",
        )
    }


def _content(request):
    return {
        "statement": request.statement,
        "excerpt": request.excerpt,
        "evidence_status": request.evidence_status,
        "expires_at": request.expires_at,
    }


def _insert_fact(session, identity, identifier, values, *, provenance_kind="user_entered"):
    session.execute(
        insert(facts)
        .values(
            id=identifier,
            workspace_id=identity.workspace_id,
            owner_id=identity.actor_id,
            provenance_kind=provenance_kind,
            confirmed_by=identity.actor_id,
            confirmed_at=text("now()"),
            **values,
        )
        .on_conflict_do_nothing(index_elements=[facts.c.id])
    )
    # The next READ COMMITTED statement sees the winner of a concurrent insert.
    existing = _one(session, identifier)
    if (
        existing["revision"] != 1
        or existing["status"] != "active"
        or any(existing[key] != value for key, value in values.items())
    ):
        raise MemoryError("memory_id_conflict")
    return _view(existing)


def create_fact(engine, identity, request: CreateFact):
    values = _content(request)
    try:
        with workspace_session(engine, identity) as session:
            return _insert_fact(session, identity, request.id, values)
    except IntegrityError as exc:
        if exc.orig.sqlstate == "23505":
            # A concurrent identical insert can race on either the primary key
            # or the active-content unique index. The failed transaction is now
            # rolled back; resolve only an identical owner-visible ID in a new one.
            with workspace_session(engine, identity, read_only=True) as session:
                row = (
                    session.execute(select(facts).where(facts.c.id == request.id))
                    .mappings()
                    .one_or_none()
                )
                if row is not None:
                    if (
                        row["revision"] == 1
                        and row["status"] == "active"
                        and all(row[key] == value for key, value in values.items())
                    ):
                        return _view(row)
                    raise MemoryError("memory_id_conflict") from None
            raise MemoryError("memory_duplicate_or_conflict") from None
        raise


def list_facts(engine, identity, *, page=0):
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                select(facts)
                .where(facts.c.status != "deleted")
                .order_by(facts.c.updated_at.desc(), facts.c.id)
                .limit(20)
                .offset(page * 20)
            )
            .mappings()
            .all()
        )
        usage = {}
        if rows:
            usage = {
                row["fact_id"]: row
                for row in session.execute(
                    text("""
                    SELECT DISTINCT ON (entry->>'id') entry->>'id' AS fact_id,
                           r.started_at AS last_used_at,t.id AS last_used_task_id
                    FROM research_tasks t
                    JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.task_id=t.id
                    JOIN interview_preparation_plans p ON p.workspace_id=t.workspace_id
                      AND p.owner_id=t.owner_id
                      AND CAST(p.id AS text)=r.input_snapshot #>> '{preparation,draft_id}'
                      AND p.snapshot_sha256=r.input_snapshot #>> '{preparation,draft_digest}'
                    CROSS JOIN LATERAL jsonb_array_elements(
                        coalesce(p.snapshot_json->'memory_selection','[]'::jsonb)
                    ) entry
                    WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                      AND r.started_at IS NOT NULL
                      AND r.input_snapshot #>> '{plan,status}' = 'confirmed'
                      AND CAST(:ids AS jsonb) ? (entry->>'id')
                    ORDER BY entry->>'id',r.started_at DESC,r.id DESC
                    """),
                    {
                        "workspace": identity.workspace_id,
                        "actor": identity.actor_id,
                        "ids": json.dumps([str(row["id"]) for row in rows]),
                    },
                ).mappings()
            }
        return {
            "facts": [
                {
                    **_view(row),
                    "last_used_at": usage.get(str(row["id"]), {}).get("last_used_at"),
                    "last_used_task_id": usage.get(str(row["id"]), {}).get("last_used_task_id"),
                }
                for row in rows
            ],
            "page": page,
        }


def correct_fact(engine, identity, identifier, request: CorrectFact):
    values = _content(request)
    try:
        with workspace_session(engine, identity) as session:
            row = _one(session, identifier, lock=True)
            if row["status"] == "deleted":
                raise MemoryError("memory_not_found")
            if row["revision"] != request.expected_revision:
                if (
                    row["revision"] == request.expected_revision + 1
                    and row["status"] == "active"
                    and all(row[key] == value for key, value in values.items())
                ):
                    return _view(row)
                raise MemoryError("memory_revision_conflict")
            session.execute(
                facts.update()
                .where(facts.c.id == identifier)
                .values(
                    **values,
                    status="active",
                    revision=row["revision"] + 1,
                    confirmed_by=identity.actor_id,
                    confirmed_at=text("now()"),
                )
            )
            return _view(_one(session, identifier))
    except IntegrityError as exc:
        if exc.orig.sqlstate == "23505":
            raise MemoryError("memory_duplicate_or_conflict") from None
        raise


def decide_fact(engine, identity, identifier, request: FactDecision, *, delete=False):
    status = "deleted" if delete else "invalidated"
    with workspace_session(engine, identity) as session:
        row = _one(session, identifier, lock=True)
        if row["status"] == status and row["revision"] == request.expected_revision + 1:
            return _view(row)
        if row["status"] == "deleted":
            raise MemoryError("memory_not_found")
        if row["revision"] != request.expected_revision:
            raise MemoryError("memory_revision_conflict")
        values = {"status": status, "revision": row["revision"] + 1}
        if delete:
            values.update(
                {
                    key: None
                    for key in (
                        "statement",
                        "excerpt",
                        "provenance_kind",
                        "evidence_status",
                        "confirmed_by",
                        "confirmed_at",
                        "expires_at",
                    )
                }
            )
            values["deleted_at"] = text("now()")
        session.execute(facts.update().where(facts.c.id == identifier).values(**values))
        return _view(_one(session, identifier))


def select_facts(engine, identity, request: Selection):
    with workspace_session(engine, identity, read_only=True) as session:
        return {"profile": select_fact_copies(session, identity, request.facts)}


def select_fact_copies(
    session, identity, references: list[FactReference], *, lock=False
) -> list[dict]:
    identifiers = [reference.id for reference in references]
    if len(set(identifiers)) != len(identifiers):
        raise MemoryError("memory_invalid_selection")
    preference = select(UserPreference.memory_reuse_enabled).where(
        UserPreference.workspace_id == identity.workspace_id,
        UserPreference.owner_id == identity.actor_id,
    )
    if not session.scalar(preference.with_for_update(read=True) if lock else preference):
        raise MemoryError("memory_reuse_disabled")
    query = (
        select(facts)
        .where(
            facts.c.workspace_id == identity.workspace_id,
            facts.c.owner_id == identity.actor_id,
            facts.c.id.in_(identifiers),
        )
        .order_by(facts.c.id)
    )
    rows = {
        row["id"]: row
        for row in session.execute(query.with_for_update(read=True) if lock else query).mappings()
    }
    now = datetime.now(UTC)
    selected = []
    for reference in references:
        row = rows.get(reference.id)
        if (
            row is None
            or row["status"] != "active"
            or row["revision"] != reference.revision
            or (row["expires_at"] is not None and row["expires_at"] <= now)
        ):
            raise MemoryError("memory_selection_stale")
        selected.append({key: row[key] for key in ("statement", "excerpt", "evidence_status")})
    if (
        sum(len(item["statement"]) for item in selected) > 2000
        or sum(len(item["statement"]) + len(item["excerpt"] or "") for item in selected) > 6000
    ):
        raise MemoryError("memory_selection_budget")
    return selected
