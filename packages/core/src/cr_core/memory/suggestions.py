"""Pending suggestions derived from the owner's current saved profile."""

from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from cr_core.memory.service import MemoryError, _insert_fact
from cr_core.memory.tables import dismissals, facts
from cr_core.models import ProfileVersion
from cr_core.profile import PROFILE_SCHEMA
from cr_core.tenancy import WorkspaceContext, workspace_session

MAX_SUGGESTIONS = 8


def _nonblank(value):
    return value.strip() if isinstance(value, str) else ""


def _statements(content):
    basics = content.get("basics")
    target = _nonblank(basics.get("target")) if isinstance(basics, dict) else ""
    if target:
        yield "profile_target", f"求职方向：{target}"
    for key, source, label in (
        ("work", "profile_work", "工作经历"),
        ("projects", "profile_project", "项目经历"),
        ("learning", "profile_learning", "学习经历"),
    ):
        entries = content.get(key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            title = _nonblank(entry.get("title"))
            description = _nonblank(entry.get("description"))
            if title and description:
                yield source, f"{label}：{title}。{description}"


def profile_suggestions(identity: WorkspaceContext, content: dict | None) -> list[dict]:
    if not isinstance(content, dict):
        return []
    rows = []
    seen = set()
    for source, statement in _statements(content):
        if len(statement) > 500 or statement in seen:
            continue
        seen.add(statement)
        identifier = uuid5(
            NAMESPACE_URL,
            f"cr:memory:profile:{identity.workspace_id}:{identity.actor_id}:{statement}",
        )
        rows.append({"id": identifier, "source": source, "statement": statement})
        if len(rows) == MAX_SUGGESTIONS:
            break
    return rows


def _latest_profile(session, identity: WorkspaceContext):
    return session.scalar(
        select(ProfileVersion)
        .where(
            ProfileVersion.workspace_id == identity.workspace_id,
            ProfileVersion.owner_id == identity.actor_id,
        )
        .order_by(ProfileVersion.revision.desc())
        .limit(1)
    )


def _dismissed_ids(session, identity, identifiers):
    return set(
        session.scalars(
            select(dismissals.c.suggestion_id).where(
                dismissals.c.workspace_id == identity.workspace_id,
                dismissals.c.owner_id == identity.actor_id,
                dismissals.c.suggestion_id.in_(identifiers),
            )
        )
    )


def _review_candidate(session, identity, identifier, profile_revision):
    # Serialize review decisions with profile edits and with each other.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{identity.workspace_id}:{identity.actor_id}"},
    )
    profile = _latest_profile(session, identity)
    if (
        profile is not None
        and profile.schema_version == PROFILE_SCHEMA
        and profile.revision == profile_revision
    ):
        for row in profile_suggestions(identity, profile.content_json):
            if row["id"] == identifier:
                return row
    raise MemoryError("memory_suggestion_stale")


def list_suggestions(engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        profile = _latest_profile(session, identity)
        if profile is None:
            return {"profile_revision": 0, "suggestions": []}
        rows = (
            profile_suggestions(identity, profile.content_json)
            if profile.schema_version == PROFILE_SCHEMA
            else []
        )
        if rows:
            existing = session.execute(
                select(facts.c.id, facts.c.statement).where(
                    facts.c.workspace_id == identity.workspace_id,
                    facts.c.owner_id == identity.actor_id,
                    or_(
                        facts.c.id.in_([row["id"] for row in rows]),
                        facts.c.statement.in_([row["statement"] for row in rows]),
                    ),
                )
            ).all()
            known_ids = {row.id for row in existing} | _dismissed_ids(
                session, identity, [row["id"] for row in rows]
            )
            known_statements = {row.statement for row in existing}
            rows = [
                row
                for row in rows
                if row["id"] not in known_ids and row["statement"] not in known_statements
            ]
        return {"profile_revision": profile.revision, "suggestions": rows}


def accept_suggestion(
    engine, identity: WorkspaceContext, identifier: UUID, profile_revision: int
) -> dict:
    try:
        with workspace_session(engine, identity) as session:
            row = _review_candidate(session, identity, identifier, profile_revision)
            if _dismissed_ids(session, identity, [identifier]):
                raise MemoryError("memory_suggestion_stale")
            return _insert_fact(
                session,
                identity,
                identifier,
                {
                    "statement": row["statement"],
                    "excerpt": None,
                    "evidence_status": "self_reported",
                    "expires_at": None,
                },
            )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise MemoryError("memory_duplicate_or_conflict") from None
        raise


def dismiss_suggestion(engine, identity: WorkspaceContext, identifier: UUID, profile_revision: int):
    with workspace_session(engine, identity) as session:
        _review_candidate(session, identity, identifier, profile_revision)
        if (
            session.scalar(
                select(facts.c.id).where(
                    facts.c.id == identifier,
                    facts.c.workspace_id == identity.workspace_id,
                    facts.c.owner_id == identity.actor_id,
                )
            )
            is not None
        ):
            raise MemoryError("memory_suggestion_stale")
        session.execute(
            insert(dismissals)
            .values(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                suggestion_id=identifier,
                profile_revision=profile_revision,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    dismissals.c.workspace_id,
                    dismissals.c.owner_id,
                    dismissals.c.suggestion_id,
                ]
            )
        )
