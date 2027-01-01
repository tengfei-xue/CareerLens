"""Research delivery numbering, paired audit writes and expiry recovery."""

from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from cr_core.research.errors import ResearchTaskError
from cr_core.research.events import append_task_event
from cr_core.tenancy import WorkspaceContext, workspace_session

MAX_RECOVERY_DELIVERIES = 5


def current_delivery_no(session: Session, identity: WorkspaceContext, run_id: UUID) -> int:
    """Only this resume epoch can fence a claim. Allocation uses the full history."""
    return session.execute(
        text(
            "SELECT coalesce(max(delivery_no),0) FROM cr_current_research_outbox "
            "WHERE workspace_id=:workspace AND run_id=:run "
            "AND event_type='research.run.delivery'"
        ),
        {"workspace": identity.workspace_id, "run": run_id},
    ).scalar_one()


def schedule_expired_research_deliveries(
    engine: Engine, identity: WorkspaceContext, *, limit: int = 20
) -> int:
    """Append recovery messages for expired, non-model research-v1 runs."""
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ResearchTaskError("invalid_delivery_scan_limit")
    scheduled = 0
    eligible = """
                SELECT t.id task_id,t.current_run_id run_id,t.owner_id,r.generation,r.status run_status,
                    (SELECT count(*)
                     FROM research_outbox_events o
                     WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                       AND o.event_type='research.run.delivery'
                       AND NOT EXISTS (SELECT 1 FROM research_task_events e
                           WHERE e.workspace_id=o.workspace_id AND e.task_id=o.task_id
                             AND e.run_id=o.run_id AND e.event_type='resumed'
                             AND e.payload=jsonb_build_object(
                                 'event_id',o.id,'delivery_no',o.delivery_no))) automatic_deliveries
                FROM research_tasks t JOIN research_runs r
                  ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                WHERE t.workspace_id=:workspace AND t.owner_id=:actor
                  AND ((t.status='running' AND r.status='running'
                        AND r.lease_until<=now()-interval '30 seconds')
                    OR (t.status='queued' AND r.status='queued'))
                  AND NOT t.pause_requested AND NOT t.cancel_requested
                  AND NOT t.model_ledger_required AND NOT r.model_ledger_required
                  AND r.graph_version='research-v1' AND r.resume_no=0
                  AND r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2'
                  AND (r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v1'
                    OR r.input_snapshot->'plan'->>'status'='confirmed')
                  AND NOT EXISTS (SELECT 1 FROM public.tool_operations o
                      WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id)
                  AND (SELECT CASE WHEN o.task_id=t.id AND o.resume_no=r.resume_no
                        AND o.payload=(jsonb_build_object('workspace_id',t.workspace_id,
                            'actor_id',t.owner_id,'task_id',t.id,'run_id',r.id,
                            'generation',r.generation) || CASE
                            WHEN o.event_type='research.run.delivery'
                            THEN jsonb_build_object('delivery_no',o.delivery_no)
                            ELSE '{}'::jsonb END) THEN o.published_at END
                      FROM public.research_outbox_events o
                      WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                        AND o.event_type IN ('research.run','research.run.delivery')
                      ORDER BY o.delivery_no DESC LIMIT 1)<=now()-interval '5 minutes'
                  AND NOT EXISTS (SELECT 1 FROM public.cr_current_research_outbox o
                      WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                        AND o.event_type='research.run.delivery' AND o.published_at IS NULL)
                  AND NOT EXISTS (SELECT 1 FROM public.research_task_events e
                      WHERE e.workspace_id=t.workspace_id AND e.task_id=t.id
                        AND e.run_id=r.id AND e.event_type='research_delivery_scheduled'
                        AND e.created_at>now()-interval '5 minutes')
                """
    params = {"workspace": identity.workspace_id, "actor": identity.actor_id, "limit": limit}
    # Discovery never retains batch-long locks; each candidate is rechecked below.
    with workspace_session(engine, identity, read_only=True) as session:
        candidates = (
            session.execute(text(eligible + " ORDER BY r.lease_until,t.id LIMIT :limit"), params)
            .mappings()
            .all()
        )
    for candidate in candidates:
        with workspace_session(engine, identity) as session:
            params.update(task=candidate["task_id"], run=candidate["run_id"])
            task = session.execute(
                text(
                    "SELECT current_run_id FROM research_tasks WHERE workspace_id=:workspace "
                    "AND id=:task AND owner_id=:actor FOR UPDATE SKIP LOCKED"
                ),
                params,
            ).one_or_none()
            if task is None or task.current_run_id != candidate["run_id"]:
                continue
            run = session.execute(
                text(
                    "SELECT id FROM research_runs WHERE workspace_id=:workspace AND id=:run "
                    "FOR UPDATE SKIP LOCKED"
                ),
                params,
            ).one_or_none()
            if run is None:
                continue
            latest = session.execute(
                text(
                    "SELECT id FROM research_outbox_events WHERE workspace_id=:workspace "
                    "AND id=(SELECT id FROM research_outbox_events WHERE workspace_id=:workspace "
                    "AND run_id=:run AND event_type IN ('research.run','research.run.delivery') "
                    "ORDER BY delivery_no DESC LIMIT 1) FOR UPDATE SKIP LOCKED"
                ),
                params,
            ).one_or_none()
            if latest is None:
                continue
            row = (
                session.execute(text(eligible + " AND t.id=:task AND r.id=:run"), params)
                .mappings()
                .one_or_none()
            )
            if row is None:
                continue
            if row["automatic_deliveries"] >= MAX_RECOVERY_DELIVERIES:
                closed = session.execute(
                    text(
                        "UPDATE research_runs SET status='failed',lease_owner=NULL,lease_until=NULL,"
                        "finished_at=now(),error_code='worker_lost' WHERE workspace_id=:workspace "
                        "AND id=:run AND status=:status "
                        "AND (:status='queued' OR lease_until<=now())"
                    ),
                    {
                        "workspace": identity.workspace_id,
                        "run": row["run_id"],
                        "status": row["run_status"],
                    },
                ).rowcount
                if closed != 1:
                    continue
                session.execute(
                    text(
                        "UPDATE research_tasks SET status='failed',updated_at=now(),version=version+1 "
                        "WHERE workspace_id=:workspace AND id=:task AND current_run_id=:run"
                    ),
                    {
                        "workspace": identity.workspace_id,
                        "task": row["task_id"],
                        "run": row["run_id"],
                    },
                )
                append_task_event(
                    session,
                    identity,
                    row["task_id"],
                    row["run_id"],
                    "failed",
                    {"error_code": "worker_lost"},
                )
                scheduled += 1
                continue
            append_research_delivery(
                session, identity, row["task_id"], row["run_id"], row["generation"]
            )
            scheduled += 1
    return scheduled


def append_research_delivery(
    session: Session,
    identity: WorkspaceContext,
    task_id: UUID,
    run_id: UUID,
    generation: int,
    *,
    resume_no: int = 0,
) -> tuple[UUID, int]:
    """Caller holds task/run locks; paired audit and Outbox commit together."""
    delivery_no = session.execute(
        text(
            "SELECT coalesce(max(delivery_no),0)+1 FROM research_outbox_events "
            "WHERE workspace_id=:workspace AND run_id=:run "
            "AND event_type='research.run.delivery'"
        ),
        {"workspace": identity.workspace_id, "run": run_id},
    ).scalar_one()
    event_id = uuid4()
    append_task_event(
        session,
        identity,
        task_id,
        run_id,
        "research_delivery_scheduled",
        {"event_id": str(event_id), "delivery_no": delivery_no},
    )
    session.execute(
        text(
            """
            INSERT INTO research_outbox_events
                (id,workspace_id,task_id,run_id,event_type,payload,delivery_no)
            VALUES (:event,:workspace,:task,:run,'research.run.delivery',
                jsonb_build_object('workspace_id',:workspace,'actor_id',:actor,
                    'task_id',:task,'run_id',:run,'generation',:generation,
                    'delivery_no',:delivery)
                || CASE WHEN CAST(:resume_no AS integer)>0
                    THEN jsonb_build_object('resume_no',CAST(:resume_no AS integer))
                    ELSE '{}'::jsonb END,
                :delivery)
            """
        ),
        {
            "event": event_id,
            "workspace": identity.workspace_id,
            "actor": identity.actor_id,
            "task": task_id,
            "run": run_id,
            "generation": generation,
            "delivery": delivery_no,
            "resume_no": resume_no,
        },
    )
    return event_id, delivery_no
