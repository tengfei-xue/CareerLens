"""Durable claim, delivery and acknowledgement for the research task outbox."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text

from cr_core.research.errors import ResearchTaskError
from cr_core.research.planning import execution_plan
from cr_core.tenancy import WorkspaceContext, workspace_session

LOST_MODEL_MESSAGE_AFTER_SECONDS = 300
# Replay a lost model-run dispatch only when no model operation left the
# process. Any attempt or usage hold makes the outcome uncertain.
LOST_MODEL_MESSAGE_PREDICATE = """
published_at<=now()-make_interval(secs=>:lost_after)
AND (claim_until IS NULL OR claim_until < now())
AND event_type='research.run' AND delivery_no=0 AND resume_no=0
AND EXISTS (SELECT 1 FROM research_tasks t JOIN research_runs r
    ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id AND r.task_id=t.id
    WHERE t.workspace_id=research_outbox_events.workspace_id
      AND t.id=research_outbox_events.task_id
      AND r.id=research_outbox_events.run_id AND t.owner_id=:actor
      AND NOT t.pause_requested AND NOT t.cancel_requested
      AND t.model_ledger_required AND r.model_ledger_required
      AND r.resume_no=0 AND r.graph_version='research-model-v2'
      AND r.input_snapshot->>'schema_version'='profile-plan-v2'
      AND r.input_snapshot->'plan'->>'status'='confirmed'
      AND (
          (t.status='queued' AND r.status='queued'
           AND r.lease_owner IS NULL AND r.lease_until IS NULL)
          OR
          (t.status='running' AND r.status='running'
           AND r.lease_until<=now()-interval '30 seconds'
           AND NOT EXISTS (SELECT 1 FROM tool_operations o
               WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                 AND (o.status<>'PREPARED'
                      OR EXISTS (SELECT 1 FROM tool_attempts a
                          WHERE a.workspace_id=o.workspace_id
                            AND a.operation_id=o.id)
                      OR EXISTS (SELECT 1 FROM usage_ledger u
                          WHERE u.workspace_id=o.workspace_id
                            AND u.operation_id=o.id))))
      )
      AND NOT EXISTS (SELECT 1 FROM research_outbox_events newer
          WHERE newer.workspace_id=research_outbox_events.workspace_id
            AND newer.run_id=research_outbox_events.run_id
            AND (newer.delivery_no>0 OR newer.resume_no>0)))
"""
# A resume supersedes the original message even if publication never committed.
SUPERSEDED_INITIAL_MESSAGE_PREDICATE = """
NOT EXISTS (SELECT 1 FROM research_outbox_events newer
    WHERE newer.workspace_id=research_outbox_events.workspace_id
      AND newer.run_id=research_outbox_events.run_id
      AND newer.resume_no>0)
"""


@dataclass(frozen=True)
class OutboxClaim:
    event_id: UUID
    run_id: UUID
    task_id: UUID
    payload: dict
    resume_no: int = 0
    delivery_no: int = 0


def claim_outbox(
    engine: Engine, identity: WorkspaceContext, owner: str, *, lease_seconds: int = 30
) -> OutboxClaim | None:
    if not owner or len(owner) > 128:
        raise ResearchTaskError("invalid_dispatcher")
    with workspace_session(engine, identity) as session:
        row = (
            session.execute(
                text(
                    """
            SELECT id,task_id,run_id,payload,resume_no,delivery_no FROM research_outbox_events
            WHERE workspace_id=:workspace
              AND EXISTS (SELECT 1 FROM research_tasks owner_task
                  WHERE owner_task.workspace_id=research_outbox_events.workspace_id
                    AND owner_task.id=research_outbox_events.task_id
                    AND owner_task.owner_id=:actor
                    AND (owner_task.status IN ('queued','running')
                         OR (owner_task.status='retry_wait'
                             AND research_outbox_events.event_type='research.run'
                             AND owner_task.current_run_id=research_outbox_events.run_id
                             AND EXISTS (SELECT 1 FROM research_runs retry_run
                                 WHERE retry_run.workspace_id=research_outbox_events.workspace_id
                                   AND retry_run.id=research_outbox_events.run_id
                                   AND retry_run.status='retry_wait'
                                   AND retry_run.graph_version='research-model-v2'
                                   AND retry_run.input_snapshot->>'schema_version'='profile-plan-v2')))
                    AND NOT owner_task.pause_requested
                    AND NOT owner_task.cancel_requested)
              AND ((published_at IS NULL
                    AND (claim_until IS NULL OR claim_until < now())
                    AND next_attempt_at <= now()
                    AND (event_type<>'research.run' OR """
                    + SUPERSEDED_INITIAL_MESSAGE_PREDICATE
                    + """)
                    AND (event_type<>'research.run.delivery' OR EXISTS (
                  SELECT 1 FROM research_tasks t JOIN research_runs r
                    ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                  WHERE t.workspace_id=research_outbox_events.workspace_id
                    AND t.id=research_outbox_events.task_id AND r.id=research_outbox_events.run_id
                    AND t.owner_id=:actor AND NOT t.pause_requested AND NOT t.cancel_requested
                    AND t.status=r.status
                    AND (r.status='queued' OR (r.status='running'
                        AND r.lease_until<=now()-interval '30 seconds'))
                    AND NOT EXISTS (SELECT 1 FROM research_outbox_events newer
                        WHERE newer.workspace_id=r.workspace_id AND newer.run_id=r.id
                          AND newer.delivery_no>research_outbox_events.delivery_no))))
                OR ("""
                    + LOST_MODEL_MESSAGE_PREDICATE
                    + """))
            ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
            """
                ),
                {
                    "workspace": identity.workspace_id,
                    "actor": identity.actor_id,
                    "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        updated = (
            session.execute(
                text(
                    """
            UPDATE research_outbox_events
            SET claim_owner=:owner,claim_until=now()+(:seconds * interval '1 second'),attempts=attempts+1
            WHERE workspace_id=:workspace AND id=:event
              AND (published_at IS NULL
                   AND (claim_until IS NULL OR claim_until < now())
                   AND next_attempt_at <= now()
                   AND (event_type<>'research.run' OR """
                    + SUPERSEDED_INITIAL_MESSAGE_PREDICATE
                    + """)
                   OR ("""
                    + LOST_MODEL_MESSAGE_PREDICATE
                    + """))
            RETURNING id,task_id,run_id,payload,resume_no,delivery_no
            """
                ),
                {
                    "workspace": identity.workspace_id,
                    "event": row["id"],
                    "owner": owner,
                    "seconds": lease_seconds,
                    "actor": identity.actor_id,
                    "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
                },
            )
            .mappings()
            .one()
        )
    return OutboxClaim(
        updated["id"],
        updated["run_id"],
        updated["task_id"],
        updated["payload"],
        updated["resume_no"],
        updated["delivery_no"],
    )


def submit_outbox(engine: Engine, identity: WorkspaceContext, event_id: UUID, owner: str) -> None:
    with workspace_session(engine, identity) as session:
        count = session.execute(
            text("""
            UPDATE research_outbox_events SET
                published_at=coalesce(published_at,now()),
                claim_owner=NULL,claim_until=NULL
            WHERE workspace_id=:workspace AND id=:event AND claim_owner=:owner
              AND (published_at IS NULL
                   OR published_at<=now()-make_interval(secs=>:lost_after))
            """),
            {
                "workspace": identity.workspace_id,
                "event": event_id,
                "owner": owner,
                "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
            },
        ).rowcount
    if count != 1:
        raise ResearchTaskError("outbox_claim_lost")


def release_outbox(engine: Engine, identity: WorkspaceContext, event_id: UUID, owner: str) -> None:
    with workspace_session(engine, identity) as session:
        session.execute(
            text("""
            UPDATE research_outbox_events
            SET claim_owner=NULL,claim_until=NULL,next_attempt_at=now()+interval '5 seconds'
            WHERE workspace_id=:workspace AND id=:event AND claim_owner=:owner
              AND (published_at IS NULL
                   OR published_at<=now()-make_interval(secs=>:lost_after))
            """),
            {
                "workspace": identity.workspace_id,
                "event": event_id,
                "owner": owner,
                "lost_after": LOST_MODEL_MESSAGE_AFTER_SECONDS,
            },
        )


def _delivery_send_allowed(
    engine: Engine, identity: WorkspaceContext, claim: OutboxClaim, owner: str
) -> bool:
    with workspace_session(engine, identity) as session:
        params = {
            "workspace": identity.workspace_id,
            "actor": identity.actor_id,
            "task": claim.task_id,
            "run": claim.run_id,
            "event": claim.event_id,
            "owner": owner,
        }
        task = session.execute(
            text(
                "SELECT current_run_id,status,pause_requested,cancel_requested,"
                "model_ledger_required FROM research_tasks WHERE workspace_id=:workspace "
                "AND id=:task AND owner_id=:actor FOR UPDATE"
            ),
            params,
        ).one_or_none()
        if task is None or task.current_run_id != claim.run_id:
            return False
        run = session.execute(
            text(
                "SELECT status,generation,resume_no,input_snapshot,graph_version,"
                "model_ledger_required,lease_until<=now()-interval '30 seconds' expired "
                "FROM research_runs WHERE workspace_id=:workspace AND id=:run FOR UPDATE"
            ),
            params,
        ).one_or_none()
        outbox = session.execute(
            text(
                "SELECT payload,delivery_no,resume_no,published_at,claim_owner,"
                "claim_until>now() valid FROM research_outbox_events "
                "WHERE workspace_id=:workspace AND id=:event AND task_id=:task "
                "AND run_id=:run AND event_type='research.run.delivery' FOR UPDATE"
            ),
            params,
        ).one_or_none()
        if (
            run is None
            or outbox is None
            or task.pause_requested
            or task.cancel_requested
            or task.model_ledger_required
            or run.model_ledger_required
            or run.graph_version != "research-v1"
            or run.resume_no != 0
            or task.status != run.status
            or not (run.status == "queued" or (run.status == "running" and run.expired))
            or outbox.published_at is not None
            or outbox.claim_owner != owner
            or not outbox.valid
        ):
            return False
        try:
            execution_plan(run.input_snapshot)
        except ValueError:
            return False
        expected = {
            "workspace_id": str(identity.workspace_id),
            "actor_id": str(identity.actor_id),
            "task_id": str(claim.task_id),
            "run_id": str(claim.run_id),
            "generation": run.generation,
            "delivery_no": outbox.delivery_no,
        }
        if (
            outbox.payload != expected
            or claim.payload != expected
            or claim.delivery_no != outbox.delivery_no
            or claim.resume_no != run.resume_no
            or outbox.resume_no != run.resume_no
        ):
            return False
        return session.execute(
            text(
                "SELECT NOT EXISTS (SELECT 1 FROM research_outbox_events "
                "WHERE workspace_id=:workspace AND run_id=:run AND delivery_no>:delivery) "
                "AND NOT EXISTS (SELECT 1 FROM tool_operations "
                "WHERE workspace_id=:workspace AND run_id=:run) "
                "AND EXISTS (SELECT 1 FROM research_task_events "
                "WHERE workspace_id=:workspace AND task_id=:task AND run_id=:run "
                "AND event_type IN ('research_delivery_scheduled','resumed') "
                "AND payload=jsonb_build_object('event_id',:event,'delivery_no',:delivery))"
            ),
            {**params, "delivery": outbox.delivery_no},
        ).scalar_one()
