"""Owner-bound task/result indexes; cursor values never carry caller identity."""

import base64
import binascii
import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import WorkspaceContext, workspace_session


def uses_model_report(input_schema, task_model, run_model, graph_version) -> bool:
    return bool(
        input_schema == "profile-plan-v2"
        or task_model
        or run_model
        or graph_version == "research-model-v2"
    )


def _decode_cursor(value: str | None, results_only: bool):
    if value is None:
        return None
    try:
        if not isinstance(value, str) or not 1 <= len(value) <= 512:
            raise ValueError
        data = json.loads(base64.b64decode(value, altchars=b"-_", validate=True))
        if (
            not isinstance(data, dict)
            or set(data) != {"at", "id", "results"}
            or data["results"] is not results_only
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


def list_task_catalog(
    engine: Engine,
    identity: WorkspaceContext,
    *,
    results_only: bool = False,
    limit: int = 20,
    cursor: str | None = None,
    query: str = "",
    status: str | None = None,
) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ResearchTaskError("invalid_catalog_limit")
    if not isinstance(query, str) or len(query) > 200:
        raise ResearchTaskError("invalid_catalog_query")
    if status not in {
        None,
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
    }:
        raise ResearchTaskError("invalid_catalog_status")
    position = _decode_cursor(cursor, results_only)
    # The only interpolated SQL fragments below are fixed application constants.
    sort = "t.updated_at" if results_only else "t.created_at"
    completed = (
        "AND t.status IN ('succeeded','partial') AND r.status=t.status" if results_only else ""
    )
    boundary = f"AND ({sort},t.id)<(:at,:last_id)" if position else ""
    params = {
        "workspace": identity.workspace_id,
        "actor": identity.actor_id,
        "limit": limit + 1,
        "query": query.strip(),
        "status": status,
    }
    if position:
        params.update(at=position[0], last_id=position[1])
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                text(f"""
            SELECT t.id AS task_id,t.goal,t.status,t.current_run_id,t.created_at,t.updated_at,
                   r.finished_at AS completed_at,{sort} AS cursor_at,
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
            FROM research_tasks t LEFT JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id AND r.task_id=t.id
            WHERE t.workspace_id=:workspace AND t.owner_id=:actor
              AND (:query='' OR strpos(lower(t.goal),lower(:query))>0
                   OR strpos(CAST(t.id AS text),:query)>0)
              AND (CAST(:status AS text) IS NULL OR t.status=:status)
              {completed} {boundary}
            ORDER BY {sort} DESC,t.id DESC LIMIT :limit
            """),
                params,
            )
            .mappings()
            .all()
        )
    items = []
    for row in rows[:limit]:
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
        item["report_available"] = bool(row.published_report if model else row.legacy_report)
        items.append(item)
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "at": last.cursor_at.isoformat(),
                    "id": str(last.task_id),
                    "results": results_only,
                },
                separators=(",", ":"),
            ).encode()
        ).decode()
    return {"items": items, "next_cursor": next_cursor}
