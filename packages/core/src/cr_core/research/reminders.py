"""Owner-scoped in-app reminders derived from current, durable task state."""

from sqlalchemy import Engine, text

from cr_core.tenancy import WorkspaceContext, workspace_session


def list_task_reminders(engine: Engine, identity: WorkspaceContext) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        rows = session.execute(
            text("""
            SELECT task_id, goal, updated_at, kind FROM (
                SELECT t.id AS task_id, t.goal, t.updated_at, CASE
                  WHEN p.remind_questions AND t.status='waiting_user'
                    AND EXISTS (
                      SELECT 1 FROM task_user_questions q
                      WHERE q.workspace_id=t.workspace_id AND q.owner_id=t.owner_id
                        AND q.task_id=t.id AND q.run_id=r.id AND q.submitted_at IS NULL
                    ) THEN 'questions'
                  WHEN (p.remind_results OR p.notify_report_done) AND r.status=t.status AND t.status IN ('succeeded','partial')
                    AND r.finished_at >= now() - interval '7 days'
                    AND EXISTS (
                      SELECT 1 FROM research_reports result
                      WHERE result.workspace_id=t.workspace_id AND result.task_id=t.id
                        AND result.run_id=r.id AND (
                          NOT (coalesce(r.input_snapshot->>'schema_version','')='profile-plan-v2'
                            OR t.model_ledger_required OR r.model_ledger_required
                            OR r.graph_version='research-model-v2')
                          OR EXISTS (
                            SELECT 1 FROM model_report_publications pub
                            WHERE pub.workspace_id=t.workspace_id AND pub.task_id=t.id
                              AND pub.run_id=r.id AND pub.report_id=result.id
                          )
                        )
                    ) THEN 'results'
                  WHEN p.remind_interrupted AND t.status IN ('failed','paused','reconciling')
                    THEN 'interrupted'
                END AS kind
                FROM user_preferences p
                JOIN research_tasks t ON t.workspace_id=p.workspace_id AND t.owner_id=p.owner_id
                JOIN research_runs r ON r.workspace_id=t.workspace_id
                  AND r.task_id=t.id AND r.id=t.current_run_id
                WHERE p.workspace_id=:workspace AND p.owner_id=:actor
                  AND t.removed_at IS NULL
                  AND (p.remind_questions OR p.remind_results OR p.notify_report_done OR p.remind_interrupted)
            ) reminders
            WHERE kind IS NOT NULL ORDER BY updated_at DESC,task_id DESC LIMIT 20
            """),
            {"workspace": identity.workspace_id, "actor": identity.actor_id},
        ).mappings()
        return {"items": [dict(row) for row in rows]}
