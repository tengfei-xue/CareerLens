"""Pending suggestions derived from the owner's current saved profile."""

from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import or_, select

from cr_core.memory.tables import facts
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


def list_suggestions(engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        profile = session.scalar(
            select(ProfileVersion)
            .where(
                ProfileVersion.workspace_id == identity.workspace_id,
                ProfileVersion.owner_id == identity.actor_id,
            )
            .order_by(ProfileVersion.revision.desc())
            .limit(1)
        )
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
            known_ids = {row.id for row in existing}
            known_statements = {row.statement for row in existing}
            rows = [
                row
                for row in rows
                if row["id"] not in known_ids and row["statement"] not in known_statements
            ]
        return {"profile_revision": profile.revision, "suggestions": rows}
