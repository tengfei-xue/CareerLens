"""Owner-bound task/result indexes; cursor values never carry caller identity."""

import base64
import binascii
import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Engine, text

from cr_core.research.errors import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session


def uses_model_report(input_schema, task_model, run_model, graph_version) -> bool:
    return bool(
        input_schema == "profile-plan-v2"
        or task_model
        or run_model
        or graph_version == "research-model-v2"
    )


TASK_KINDS = {"interview_preparation", "profile_report", "source_research"}
DELIVERABLES = {"gap_report", "skill_recommendations", "interview_checklist"}
STATUSES = {
    "queued",
    "running",
    "waiting_user",
    "paused",
    "retry_wait",
    "reconciling",
    "succeeded",
    "partial",
    "failed",
    "cancelled",
}


def _filter_fingerprint(
    *,
    results_only,
    query,
    status,
    role_id,
    task_kind,
    deliverable,
    date_from,
    date_to,
    timezone_name,
):
    value = {
        "results_only": results_only,
        "query": query.strip().casefold(),
        "status": status,
        "role_id": str(role_id) if role_id is not None else None,
        "task_kind": task_kind,
        "deliverable": deliverable,
        "date_from": date_from.isoformat() if date_from is not None else None,
        "date_to": date_to.isoformat() if date_to is not None else None,
        "timezone": timezone_name,
    }
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _date_bounds(date_from, date_to, timezone_name):
    if (date_from is not None and type(date_from) is not date) or (
        date_to is not None and type(date_to) is not date
    ):
        raise ResearchTaskError("invalid_catalog_date")
    if not isinstance(timezone_name, str) or len(timezone_name) > 64:
        raise ResearchTaskError("invalid_catalog_timezone")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ResearchTaskError("invalid_catalog_timezone") from None
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ResearchTaskError("invalid_catalog_date")
    try:
        lower = (
            datetime.combine(date_from, time.min, zone).astimezone(timezone.utc)
            if date_from is not None
            else None
        )
        upper = (
            datetime.combine(date_to + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
            if date_to is not None
            else None
        )
    except OverflowError:
        raise ResearchTaskError("invalid_catalog_date") from None
    return lower, upper


def _decode_cursor(value: str | None, results_only: bool, filter_digest: str):
    if value is None:
        return None
    try:
        if not isinstance(value, str) or not 1 <= len(value) <= 512:
            raise ValueError
        data = json.loads(base64.b64decode(value, altchars=b"-_", validate=True))
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "at", "id", "results", "filters"}
            or data["version"] != 2
            or data["results"] is not results_only
            or data["filters"] != filter_digest
            or not isinstance(data["at"], str)
            or not isinstance(data["id"], str)
        ):
            raise ValueError
        at = datetime.fromisoformat(data["at"])
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError
        return at, UUID(data["id"])
    except (ValueError, TypeError, KeyError, binascii.Error):
        raise ResearchTaskError("invalid_catalog_cursor") from None


# Both queries use the current run r and its owning task t. A model result
# requires a publication linked to the exact report, even after a retry.
_READABLE_REPORT = """
EXISTS (
    SELECT 1 FROM research_reports report
    WHERE report.workspace_id=t.workspace_id AND report.task_id=t.id
      AND report.run_id=r.id AND (
        NOT (coalesce(r.input_snapshot->>'schema_version','')='profile-plan-v2'
          OR t.model_ledger_required OR r.model_ledger_required
          OR coalesce(r.graph_version,'')='research-model-v2')
        OR EXISTS (
            SELECT 1 FROM model_report_publications pub
            WHERE pub.workspace_id=t.workspace_id AND pub.task_id=t.id
              AND pub.run_id=r.id AND pub.report_id=report.id
        )
    )
)
"""


def latest_role_reports(session, identity: WorkspaceContext) -> list[dict]:
    """Project only one readable task identifier per owned preparation role."""
    rows = session.execute(
        text(f"""
        SELECT DISTINCT ON (r.input_snapshot->'preparation'->>'role_id')
               r.input_snapshot->'preparation'->>'role_id' AS role_id, t.id AS task_id
        FROM research_tasks t JOIN research_runs r ON r.workspace_id=t.workspace_id
            AND r.task_id=t.id AND r.id=t.current_run_id
        WHERE t.workspace_id=:workspace AND t.owner_id=:actor AND t.removed_at IS NULL
          AND t.status IN ('succeeded','partial') AND r.status=t.status
          AND r.input_snapshot->'preparation'->>'role_id' IN (
              SELECT role_id::text FROM (
                  SELECT DISTINCT ON (role_id) role_id,archived FROM role_versions
                  WHERE workspace_id=:workspace AND owner_id=:actor
                  ORDER BY role_id,revision DESC
              ) latest WHERE NOT archived
          )
          AND {_READABLE_REPORT}
        ORDER BY r.input_snapshot->'preparation'->>'role_id',
                 coalesce(r.finished_at,t.updated_at) DESC,t.id DESC
    """),
        {"workspace": identity.workspace_id, "actor": identity.actor_id},
    )
    return [dict(row) for row in rows.mappings()]


def task_overview(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        rows = session.execute(
            text(f"""
                WITH owned_tasks AS NOT MATERIALIZED (
                    SELECT t.id AS task_id, t.goal, t.status, t.updated_at, r.finished_at, r.status AS run_status,
                           CASE WHEN t.status='waiting_user' THEN
                               CASE WHEN EXISTS (
                                   SELECT 1 FROM task_user_questions q
                                   WHERE q.workspace_id=t.workspace_id AND q.owner_id=t.owner_id
                                     AND q.task_id=t.id AND q.run_id=r.id AND q.submitted_at IS NULL
                               ) THEN CASE
                                   WHEN r.input_snapshot->'plan'->>'status'='pending_confirmation'
                                       THEN 'review_questions'
                                   ELSE 'questions'
                               END
                               WHEN r.input_snapshot->'plan'->>'status'='pending_confirmation'
                                   THEN 'confirmation'
                               END
                           END AS pending_action,
                           {_READABLE_REPORT} AS report_available
                           , EXISTS (
                               SELECT 1 FROM research_tasks newer
                               WHERE newer.workspace_id=t.workspace_id
                                 AND newer.owner_id=t.owner_id
                                 AND newer.goal=t.goal AND newer.id<>t.id
                                 AND newer.status IN ('succeeded','partial')
                                 AND newer.updated_at > t.updated_at
                           ) AS superseded
                    FROM research_tasks t
                    LEFT JOIN research_runs r ON r.workspace_id=t.workspace_id
                      AND r.task_id=t.id AND r.id=t.current_run_id
                    WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                      AND t.removed_at IS NULL
                )
                (SELECT 'current' AS section, task_id, goal, status, updated_at, pending_action,
                        report_available, updated_at AS section_at, NULL::bigint AS report_count
                 FROM owned_tasks
                 ORDER BY (status IN ('waiting_user','queued','running','retry_wait','paused')
                           AND NOT superseded) DESC,
                          updated_at DESC, task_id DESC
                 LIMIT 1)
                UNION ALL
                (SELECT 'waiting', task_id, goal, status, updated_at, pending_action, report_available, updated_at, NULL
                 FROM owned_tasks WHERE pending_action IS NOT NULL
                 ORDER BY updated_at DESC, task_id DESC LIMIT 8)
                UNION ALL
                (SELECT 'results', task_id, goal, status, updated_at, pending_action, report_available, finished_at, count(*) OVER ()
                 FROM owned_tasks
                 WHERE status IN ('succeeded','partial') AND run_status=status AND report_available
                 ORDER BY finished_at DESC NULLS LAST, task_id DESC LIMIT 3)
                UNION ALL
                (SELECT 'blocked', task_id, goal, status, updated_at, pending_action, report_available, updated_at, NULL
                 FROM owned_tasks
                 WHERE status IN ('reconciling','retry_wait') AND NOT superseded
                 ORDER BY updated_at DESC, task_id DESC LIMIT 5)
                ORDER BY section, section_at DESC NULLS LAST, task_id DESC
                """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id},
        ).mappings()
        overview = {"current": None, "waiting": [], "results": [], "blocked": [], "report_count": 0}
        for result in rows:
            item = dict(result)
            section = item.pop("section")
            item.pop("section_at")
            count = item.pop("report_count")
            if section == "results":
                overview["report_count"] = count
            if section == "current":
                overview[section] = item
            else:
                overview[section].append(item)
        return overview


def list_task_catalog(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    results_only: bool = False,
    limit: int = 20,
    page: int = 1,
    page_size: int = 20,
    cursor: str | None = None,
    query: str = "",
    status: str | None = None,
    role_id: UUID | None = None,
    task_kind: str | None = None,
    deliverable: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_catalog_limit")
    if type(page) is not int or not 1 <= page <= 10000:
        raise ResearchTaskError("invalid_catalog_page")
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ResearchTaskError("invalid_catalog_page_size")
    if not isinstance(query, str) or len(query) > 200:
        raise ResearchTaskError("invalid_catalog_query")
    if status not in {None, *STATUSES}:
        raise ResearchTaskError("invalid_catalog_status")
    if role_id is not None and not isinstance(role_id, UUID):
        raise ResearchTaskError("invalid_catalog_role")
    if task_kind not in {None, *TASK_KINDS}:
        raise ResearchTaskError("invalid_catalog_kind")
    if deliverable not in {None, *DELIVERABLES}:
        raise ResearchTaskError("invalid_catalog_deliverable")
    lower, upper = _date_bounds(date_from, date_to, timezone_name)
    filter_digest = _filter_fingerprint(
        results_only=results_only,
        query=query,
        status=status,
        role_id=role_id,
        task_kind=task_kind,
        deliverable=deliverable,
        date_from=date_from,
        date_to=date_to,
        timezone_name=timezone_name,
    )
    position = _decode_cursor(cursor, results_only, filter_digest)
    # The only interpolated SQL fragments below are fixed application constants.
    sort = "coalesce(r.finished_at,t.updated_at)" if results_only else "t.updated_at"
    task_kind_sql = """CASE
        WHEN jsonb_typeof(r.input_snapshot->'preparation')='object' THEN 'interview_preparation'
        WHEN r.input_snapshot->>'schema_version'='profile-plan-v2' THEN 'profile_report'
        ELSE 'source_research'
    END"""
    completed = (
        "AND t.status IN ('succeeded','partial') AND r.status=t.status" if results_only else ""
    )
    boundary = f"AND ({sort},t.id)<(:at,:last_id)" if position else ""
    filters_where = f"""
            WHERE t.workspace_id=:workspace AND t.owner_id=:actor
              AND t.removed_at IS NULL
              AND (:query='' OR strpos(lower(t.goal),lower(:query))>0
                   OR strpos(CAST(t.id AS text),:query)>0)
              AND (CAST(:status AS text) IS NULL OR t.status=:status)
              AND (CAST(:role_id AS text) IS NULL
                   OR r.input_snapshot->'preparation'->>'role_id'=CAST(:role_id AS text))
              AND (CAST(:task_kind AS text) IS NULL OR ({task_kind_sql})=CAST(:task_kind AS text))
              AND (CAST(:deliverable AS text) IS NULL OR
                   coalesce(r.input_snapshot->'preparation'->'deliverables','[]'::jsonb)
                     @> jsonb_build_array(CAST(:deliverable AS text)))
              AND (CAST(:date_from AS timestamptz) IS NULL OR {sort}>=:date_from)
              AND (CAST(:date_to AS timestamptz) IS NULL OR {sort}<:date_to)
              {completed}
    """
    from_sql = """
            FROM research_tasks t LEFT JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id AND r.task_id=t.id
            LEFT JOIN role_versions rv ON rv.workspace_id=t.workspace_id AND rv.owner_id=t.owner_id
              AND rv.role_id::text=r.input_snapshot->'preparation'->>'role_id'
              AND rv.revision::text=r.input_snapshot->'preparation'->>'role_revision'
            LEFT JOIN research_reports report ON report.workspace_id=t.workspace_id
              AND report.task_id=t.id AND report.run_id=t.current_run_id
    """
    params = {
        "workspace": identity.workspace_id,
        "actor": identity.actor_id,
        "query": query.strip(),
        "status": status,
        "role_id": str(role_id) if role_id is not None else None,
        "task_kind": task_kind,
        "deliverable": deliverable,
        "date_from": lower,
        "date_to": upper,
    }
    page_mode = position is None and page_size != 20
    if page_mode:
        size = page_size
        offset = (page - 1) * page_size
    else:
        size = limit
        offset = 0
    params["limit"] = size + 1
    params["offset"] = offset
    if position:
        params.update(at=position[0], last_id=position[1])
    with workspace_session(engine, identity, read_only=True) as session:
        total = session.scalar(text(f"SELECT count(*) AS total {from_sql} {filters_where}"), params)
        rows = (
            session.execute(
                text(f"""
            SELECT t.id AS task_id,t.goal,t.status,t.current_run_id,t.created_at,t.updated_at,
                   r.finished_at AS completed_at,{sort} AS cursor_at,
                   {task_kind_sql} AS task_kind,
                   r.input_snapshot->'preparation'->>'role_id' AS role_id,
                   rv.title AS role_title,rv.company AS role_company,
                   coalesce(r.input_snapshot->'preparation'->'deliverables','[]'::jsonb) AS deliverables,
                   r.generation AS generation,report.revision AS report_revision,
                   r.input_snapshot->>'schema_version' AS input_schema,
                   t.model_ledger_required AS task_model,r.model_ledger_required AS run_model,
                   r.graph_version,
                   EXISTS (SELECT 1 FROM research_reports report
                     WHERE report.workspace_id=t.workspace_id AND report.task_id=t.id
                       AND report.run_id=t.current_run_id) AS legacy_report,
                   EXISTS (SELECT 1 FROM model_report_publications pub
                     JOIN research_reports report ON report.workspace_id=pub.workspace_id
                       AND report.id=pub.report_id
                     WHERE pub.workspace_id=t.workspace_id AND pub.task_id=t.id
                       AND pub.run_id=t.current_run_id) AS published_report
            {from_sql} {filters_where} {boundary}
            ORDER BY {sort} DESC,t.id DESC LIMIT :limit OFFSET :offset
            """),
                params,
            )
            .mappings()
            .all()
        )
    items = []
    for row in rows[:size]:
        model = uses_model_report(
            row.input_schema, row.task_model, row.run_model, row.graph_version
        )
        item = {
            key: row[key]
            for key in (
                "task_id",
                "goal",
                "status",
                "current_run_id",
                "created_at",
                "updated_at",
                "completed_at",
            )
        }
        item["task_kind"] = row.task_kind
        item["role_id"] = row.role_id
        item["role_title"] = row.role_title
        item["role_company"] = row.role_company
        item["deliverables"] = row.deliverables or []
        item["generation"] = row.generation
        item["report_available"] = bool(row.published_report if model else row.legacy_report)
        item["report_revision"] = row.report_revision if item["report_available"] else None
        if results_only and item["completed_at"] is None:
            item["completed_at"] = item["updated_at"]
        items.append(item)
    next_cursor = None
    if not page_mode and len(rows) > size:
        last = rows[size - 1]
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "version": 2,
                    "at": last.cursor_at.isoformat(),
                    "id": str(last.task_id),
                    "results": results_only,
                    "filters": filter_digest,
                },
                separators=(",", ":"),
            ).encode()
        ).decode()
    return {
        "items": items,
        "next_cursor": next_cursor,
        "page": page if page_mode else 1,
        "page_size": size,
        "total": total,
        "total_pages": (total + size - 1) // size if size else 0,
    }
