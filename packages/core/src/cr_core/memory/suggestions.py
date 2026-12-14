"""Pending suggestions derived from the owner's saved profile and submitted answers."""

import re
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
MAX_TASK_BATCHES = 16
_SENSITIVE = re.compile(
    r"-----BEGIN .*PRIVATE KEY|\b(?:password|api_key|secret_key)\s*[:=]|\bsk-[A-Za-z0-9]{20,}",
    re.I,
)
_SCHOOL = re.compile(r"(大学|学院|学校|中学|高中|职业技术|职业学院)")
_CJK_DASH_PAIR = re.compile(r"^(.{2,80}?)\s*[-–—－]\s*(.{1,120})$")


def _nonblank(value):
    return value.strip() if isinstance(value, str) else ""


def _without_repeated_title(title, description):
    """Drop a description's leading repeat of the entry title.

    Older profile versions stored the raw header line (title plus period) at the
    start of the description.  The suggestion already prints the title, so keeping
    that line makes the same school or employer appear twice.
    """
    first, separator, rest = description.partition("\n")
    normalized_first = re.sub(r"\s+", " ", first).strip()
    normalized_title = re.sub(r"\s+", " ", title).strip()
    if not normalized_title or not normalized_first.startswith(normalized_title):
        return description
    remainder = normalized_first[len(normalized_title) :].strip(" -–—|｜·:：")
    if not remainder:
        return rest.strip()
    if re.fullmatch(
        r"(?:19|20)\d{2}[./年-]\d{1,2}(?:月)?\s*(?:至|到|[-–—~～])\s*"
        r"(?:(?:19|20)\d{2}[./年-]\d{1,2}(?:月)?|至今|现在|present|now)",
        remainder,
        re.I,
    ):
        return rest.strip()
    return "\n".join(part for part in (remainder, rest) if part).strip()


def _split_legacy_education(entry):
    """Split an old education title such as "河南科技学院-数据科学与大数据技术"."""
    organization = _nonblank(entry.get("organization"))
    title = _nonblank(entry.get("title"))
    if organization or not title:
        return organization, title
    match = _CJK_DASH_PAIR.match(title)
    if match and _SCHOOL.search(match.group(1)):
        return match.group(1).strip(), match.group(2).strip()
    return organization, title


_DEGREE = re.compile(r"(?:本科|专科|大专|硕士|博士|研究生|学士|高中|中专)")
_YEAR = re.compile(r"(?:19|20)\d{2}(?:[./年-]\d{1,2}(?:月)?)?")


def _without_repeated_learning_header(organization, title, period, description):
    """Drop a description's leading school/major/period line.

    Imported resumes often repeat the education header as the first description
    line (for example "杭州电子科技大学-软件工程 2016.09-2020.06 本科").
    The heading already prints those fields, so keep only the remaining text.
    """
    first, _, rest = description.partition("\n")
    remainder = first
    if organization:
        remainder = remainder.replace(organization, "")
    for part in re.split(r"\s+", _DEGREE.sub("", title)):
        if part:
            remainder = remainder.replace(part, "")
    if period:
        remainder = remainder.replace(period, "")
    remainder = _YEAR.sub("", _DEGREE.sub("", remainder))
    remainder = re.sub(r"[\s\-–—|｜·:：,，./]+", "", remainder)
    if remainder:
        return description
    return rest.strip()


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
            raw_title = _nonblank(entry.get("title"))
            organization, title = (
                _split_legacy_education(entry)
                if key == "learning"
                else (_nonblank(entry.get("organization")), raw_title)
            )
            description = _nonblank(entry.get("description"))
            if title and description:
                if key == "learning":
                    description = _without_repeated_learning_header(
                        organization, title, _nonblank(entry.get("period")), description
                    )
                else:
                    description = _without_repeated_title(raw_title, description)
                heading = (
                    f"{title}（{organization}）" if key == "learning" and organization else title
                )
                yield (
                    source,
                    (
                        f"{label}：{heading}。{description}"
                        if description
                        else f"{label}：{heading}"
                    ),
                )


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


def task_answer_suggestions(identity: WorkspaceContext, batches):
    for batch in batches:
        for answer in batch["answers_json"]:
            if not isinstance(answer, dict) or answer.get("status") != "has_experience":
                continue
            statement = _nonblank(answer.get("detail"))
            question_id = answer.get("question_id")
            if (
                not 1 <= len(statement) <= 500
                or "\x00" in statement
                or _SENSITIVE.search(statement)
                or not isinstance(question_id, str)
                or not re.fullmatch(r"[a-f0-9]{24}", question_id)
            ):
                continue
            identifier = uuid5(
                NAMESPACE_URL,
                f"cr:memory:answer:{identity.workspace_id}:{identity.actor_id}:"
                f"{batch['run_id']}:{batch['batch_no']}:{question_id}",
            )
            yield {
                "id": identifier,
                "source": "task_answer",
                "statement": statement,
                "task_id": batch["task_id"],
                "task_run_id": batch["run_id"],
                "task_batch_no": batch["batch_no"],
            }


def _task_candidates(session, identity):
    batches = session.execute(
        text("""SELECT q.task_id,q.run_id,q.batch_no,q.answers_json
                FROM public.task_user_questions q
                WHERE q.workspace_id=:workspace AND q.owner_id=:actor
                  AND q.submitted_at IS NOT NULL
                ORDER BY q.submitted_at DESC,q.run_id,q.batch_no DESC LIMIT :limit"""),
        {"workspace": identity.workspace_id, "actor": identity.actor_id, "limit": MAX_TASK_BATCHES},
    ).mappings()
    return list(task_answer_suggestions(identity, batches))


def _profile_candidates(identity, profile):
    if profile is None or profile.schema_version != PROFILE_SCHEMA:
        return []
    return profile_suggestions(identity, profile.content_json)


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
    if (profile.revision if profile else 0) == profile_revision:
        for rows in (_profile_candidates(identity, profile), _task_candidates(session, identity)):
            for row in rows:
                if row["id"] == identifier:
                    return row
    raise MemoryError("memory_suggestion_stale")


def list_suggestions(engine, identity: WorkspaceContext, *, include_task_answers=False) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        profile = _latest_profile(session, identity)
        profile_rows = _profile_candidates(identity, profile)
        rows = (
            profile_rows[:4] + _task_candidates(session, identity) + profile_rows[4:]
            if include_task_answers
            else profile_rows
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
        else:
            known_ids, known_statements = set(), set()
        visible = []
        for row in rows:
            if row["id"] in known_ids or row["statement"] in known_statements:
                continue
            known_statements.add(row["statement"])
            visible.append(
                {k: v for k, v in row.items() if k not in {"task_run_id", "task_batch_no"}}
            )
            if len(visible) == MAX_SUGGESTIONS:
                break
        return {"profile_revision": profile.revision if profile else 0, "suggestions": visible}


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
                provenance_kind=row["source"],
            )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise MemoryError("memory_duplicate_or_conflict") from None
        raise


def dismiss_suggestion(engine, identity: WorkspaceContext, identifier: UUID, profile_revision: int):
    with workspace_session(engine, identity) as session:
        row = _review_candidate(session, identity, identifier, profile_revision)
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
                profile_revision=None if row["source"] == "task_answer" else profile_revision,
                task_run_id=row.get("task_run_id"),
                task_batch_no=row.get("task_batch_no"),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    dismissals.c.workspace_id,
                    dismissals.c.owner_id,
                    dismissals.c.suggestion_id,
                ]
            )
        )
