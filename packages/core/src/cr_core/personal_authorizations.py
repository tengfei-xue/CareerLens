"""Account view of confirmed model processing authorizations."""

from sqlalchemy import Engine, text

from cr_core.tenancy import WorkspaceContext, workspace_session


class AuthorizationError(ValueError):
    pass


_USAGE_SCOPE = """
    FROM usage_ledger u
    JOIN tool_operations o ON (o.workspace_id,o.id)=(u.workspace_id,u.operation_id)
    JOIN research_tasks t ON (t.workspace_id,t.id)=(o.workspace_id,o.task_id)
    WHERE t.workspace_id=:workspace AND t.owner_id=:actor
"""


def list_model_usage(
    engine: Engine, identity: WorkspaceContext, *, limit: int, offset: int
) -> dict:
    """Expose billing references and charges only, including previous runs of owned tasks."""
    params = {"workspace": identity.workspace_id, "actor": identity.actor_id}
    with workspace_session(
        engine.execution_options(isolation_level="REPEATABLE READ"), identity, read_only=True
    ) as session:
        totals = (
            session.execute(
                text(f"""SELECT count(*) AS requests,
                   count(*) FILTER (WHERE u.cost_status <> 'RECONCILED' OR u.held_cost_micro <> 0) AS pending,
                   coalesce(sum(u.held_cost_micro),0)::text AS held_micro,
                   coalesce(sum(u.settled_cost_micro),0)::text AS settled_micro
                   {_USAGE_SCOPE}"""),
                params,
            )
            .mappings()
            .one()
        )
        rows = (
            session.execute(
                text(f"""SELECT o.task_id,o.run_id,u.operation_id,o.provider,o.model,u.created_at,
                   u.cost_status,u.held_cost_micro::text,u.reported_estimate_micro::text,
                   u.invoice_cost_micro::text,u.reported_input_tokens,u.reported_output_tokens
                   {_USAGE_SCOPE}
                   ORDER BY u.created_at DESC,u.operation_id DESC LIMIT :limit OFFSET :offset"""),
                {**params, "limit": limit, "offset": offset},
            )
            .mappings()
            .all()
        )
    return {"summary": dict(totals), "items": [dict(row) for row in rows], "offset": offset}


def list_model_authorizations(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20, offset: int = 0
) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        rows = (
            session.execute(
                text("""
                SELECT c.run_id,c.task_id,c.confirmed_at,c.expires_at,withdrawal.withdrawn_at,
                       c.consent_json #>> '{processing,provider}' AS provider,
                       c.consent_json #>> '{processing,model}' AS model,
                       c.consent_json ->> 'purpose' AS purpose,
                       c.consent_json -> 'data_categories' AS data_categories,
                       CASE
                         WHEN withdrawal.withdrawn_at IS NOT NULL THEN 'withdrawn'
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
                    SELECT min(e.created_at) AS withdrawn_at FROM research_task_events e
                    WHERE e.workspace_id=c.workspace_id AND e.task_id=c.task_id
                      AND e.run_id=c.run_id AND e.event_type='model_authorization_withdrawn'
                ) withdrawal ON true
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


def withdraw_model_authorization(engine, identity, run_id):
    params = {"workspace": identity.workspace_id, "actor": identity.actor_id, "run": run_id}
    with workspace_session(engine, identity) as session:
        # The ledger takes the task lock before granting a network permit.
        row = session.execute(
            text("""
            SELECT t.id,t.status,t.current_run_id,t.cancel_requested,
                   c.expires_at > clock_timestamp() AS valid
            FROM model_run_consents c JOIN research_tasks t
              ON t.workspace_id=c.workspace_id AND t.id=c.task_id
            WHERE t.workspace_id=:workspace AND t.owner_id=:actor
              AND c.confirmed_by=:actor AND c.run_id=:run
            FOR UPDATE OF t
        """),
            params,
        ).one_or_none()
        if row is None:
            raise AuthorizationError("model_authorization_not_found")
        params["task"] = row.id
        previous = session.scalar(
            text("""
            SELECT min(created_at) FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task AND run_id=:run
              AND event_type='model_authorization_withdrawn'
        """),
            params,
        )
        if previous is not None:
            return {"run_id": run_id, "status": "withdrawn", "withdrawn_at": previous}
        if session.scalar(
            text("""
            SELECT EXISTS(SELECT 1 FROM tool_operations
            WHERE workspace_id=:workspace AND run_id=:run AND status <> 'PREPARED')
        """),
            params,
        ):
            raise AuthorizationError("model_authorization_already_used")
        if (
            row.current_run_id != run_id
            or not row.valid
            or row.cancel_requested
            or row.status not in {"queued", "running", "paused", "waiting_user", "retry_wait"}
        ):
            raise AuthorizationError("model_authorization_closed")
        if row.status != "running":
            session.execute(
                text("""
                UPDATE research_runs SET status='cancelled',finished_at=now(),error_code='task_cancelled'
                WHERE workspace_id=:workspace AND task_id=:task AND id=:run
            """),
                params,
            )
        session.execute(
            text("""
            UPDATE research_tasks SET cancel_requested=true,updated_at=now(),version=version+1,
                status=CASE WHEN status='running' THEN status ELSE 'cancelled' END
            WHERE workspace_id=:workspace AND id=:task
        """),
            params,
        )
        withdrawn_at = session.execute(
            text("""
            INSERT INTO research_task_events(workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,
                   'model_authorization_withdrawn','{}'::jsonb
            FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
            RETURNING created_at
        """),
            params,
        ).scalar_one()
        return {"run_id": run_id, "status": "withdrawn", "withdrawn_at": withdrawn_at}
