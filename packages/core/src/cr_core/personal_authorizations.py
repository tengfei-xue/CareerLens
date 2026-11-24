"""Account view of confirmed model processing authorizations."""

from sqlalchemy import Engine, text

from cr_core.tenancy import WorkspaceContext, workspace_session


def list_model_authorizations(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20, offset: int = 0
) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                text("""
                SELECT c.run_id,c.task_id,c.confirmed_at,c.expires_at,
                       c.consent_json #>> '{processing,provider}' AS provider,
                       c.consent_json #>> '{processing,model}' AS model,
                       c.consent_json ->> 'purpose' AS purpose,
                       c.consent_json -> 'data_categories' AS data_categories,
                       CASE
                         WHEN o.status='SUCCEEDED' THEN 'processed'
                         WHEN o.status IN ('STARTED','FAILED','UNKNOWN') THEN 'possibly_sent'
                         WHEN r.status IN ('succeeded','partial','failed','cancelled')
                           OR t.current_run_id IS DISTINCT FROM r.id
                           OR t.cancel_requested THEN 'closed'
                         WHEN c.expires_at <= now() THEN 'expired'
                         ELSE 'active'
                       END AS status
                FROM model_run_consents c
                JOIN research_tasks t ON t.workspace_id=c.workspace_id AND t.id=c.task_id
                JOIN research_runs r ON r.workspace_id=c.workspace_id AND r.id=c.run_id
                LEFT JOIN LATERAL (
                    SELECT op.status FROM tool_operations op
                    WHERE op.workspace_id=c.workspace_id AND op.run_id=c.run_id
                    ORDER BY CASE op.status
                        WHEN 'SUCCEEDED' THEN 0 WHEN 'STARTED' THEN 1
                        WHEN 'UNKNOWN' THEN 2 WHEN 'FAILED' THEN 3 ELSE 4 END
                    LIMIT 1
                ) o ON true
                WHERE t.workspace_id=:workspace AND t.owner_id=:actor AND c.confirmed_by=:actor
                ORDER BY c.confirmed_at DESC,c.run_id DESC
                LIMIT :fetch OFFSET :offset
            """),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "fetch": limit + 1,
                    "offset": offset,
                },
            )
            .mappings()
            .all()
        )
    return {
        "items": [dict(row) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }
