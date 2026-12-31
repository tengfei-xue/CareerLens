"""Allow controlled v2 resume delivery and current recovery-key references."""

import re

from alembic import op
from sqlalchemy import text

revision = "0116_model_delivery_keys"
down_revision = "0115_dispatcher_orphaned_targets"
branch_labels = None
depends_on = None


def _advance_model_readiness(connection) -> None:
    consent_ready = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_consent_ready()'::regprocedure)")
    )
    if consent_ready.count(down_revision) == 1:
        consent_ready = consent_ready.replace(down_revision, revision)
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(consent_ready, execution_options={"no_parameters": True})

    resume = connection.scalar(
        text("SELECT pg_get_functiondef('public.cr_model_resume_ready()'::regprocedure)")
    )
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match.group(1), execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current != down_revision:
        raise RuntimeError("Model delivery migration requires the 0115 revision")

    connection.exec_driver_sql(
        """
        GRANT SELECT (recovery_key_id)
            ON public.local_auth_credentials TO cr_app;
        CREATE POLICY local_auth_recovery_key_refs_read
            ON public.local_auth_credentials FOR SELECT TO cr_app
            USING (true);

        CREATE OR REPLACE FUNCTION public.cr_model_outbox_guard() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
        DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
            expected_payload jsonb; w uuid; task_key uuid; run_key uuid;
            recovery boolean; delivery boolean;
        BEGIN
            IF TG_OP='INSERT' THEN w:=NEW.workspace_id; task_key:=NEW.task_id; run_key:=NEW.run_id;
            ELSE w:=OLD.workspace_id; task_key:=OLD.task_id; run_key:=OLD.run_id; END IF;
            recovery:=CASE WHEN TG_OP='INSERT' THEN NEW.event_type='research.run.resume'
                           ELSE OLD.event_type='research.run.resume' END;
            delivery:=CASE WHEN TG_OP='INSERT' THEN NEW.event_type='research.run.delivery'
                           ELSE OLD.event_type='research.run.delivery' END;
            SELECT * INTO t FROM public.research_tasks WHERE workspace_id=w AND id=task_key;
            SELECT * INTO r FROM public.research_runs
                WHERE workspace_id=w AND id=run_key AND task_id=task_key;
            IF recovery AND TG_OP='DELETE' THEN
                RAISE EXCEPTION 'model outbox immutable' USING ERRCODE='23514';
            END IF;
            IF TG_OP='INSERT' AND recovery AND current_user<>'cr_model_resume_executor' THEN
                RAISE EXCEPTION 'resume outbox requires executor' USING ERRCODE='42501';
            END IF;
            IF TG_OP='INSERT' AND delivery AND current_user<>'cr_app' THEN
                RAISE EXCEPTION 'delivery outbox requires app' USING ERRCODE='42501';
            END IF;
            IF r.id IS NULL OR r.input_snapshot->>'schema_version' IS DISTINCT FROM 'profile-plan-v2' THEN
                IF TG_OP='DELETE' THEN RETURN OLD; END IF;
                RETURN NEW;
            END IF;
            IF r.input_snapshot->'plan'->>'status' IS DISTINCT FROM 'confirmed' THEN
                RAISE EXCEPTION 'model outbox requires confirmed plan' USING ERRCODE='23514';
            END IF;
            expected_payload:=jsonb_build_object('workspace_id',w,'actor_id',t.owner_id,
                'task_id',t.id,'run_id',r.id,'generation',r.generation);
            IF recovery THEN
                expected_payload:=expected_payload||jsonb_build_object('resume_no',
                    CASE WHEN TG_OP='INSERT' THEN NEW.resume_no ELSE OLD.resume_no END);
            ELSIF delivery THEN
                expected_payload:=expected_payload||jsonb_build_object('delivery_no',
                    CASE WHEN TG_OP='INSERT' THEN NEW.delivery_no ELSE OLD.delivery_no END);
                IF r.resume_no>0 THEN
                    expected_payload:=expected_payload||jsonb_build_object('resume_no',r.resume_no);
                END IF;
            END IF;
            IF TG_OP='INSERT' THEN
                IF recovery THEN
                    IF NEW.payload IS DISTINCT FROM expected_payload
                       OR NEW.resume_actor_id IS DISTINCT FROM public.cr_actor_id()
                       OR t.owner_id IS DISTINCT FROM public.cr_actor_id()
                       OR t.current_run_id IS DISTINCT FROM r.id
                       OR t.status<>'queued' OR r.status<>'queued' OR NEW.resume_no<>r.resume_no
                       OR NEW.attempts<>0 OR NEW.published_at IS NOT NULL
                       OR NEW.claim_owner IS NOT NULL OR NEW.claim_until IS NOT NULL THEN
                        RAISE EXCEPTION 'resume outbox state mismatch' USING ERRCODE='23514';
                    END IF;
                ELSIF delivery THEN
                    IF NEW.payload IS DISTINCT FROM expected_payload
                       OR NEW.delivery_no<=0 OR NEW.resume_no<>0
                       OR NEW.delivery_no<>(
                           SELECT coalesce(max(delivery.delivery_no),0)+1
                           FROM public.research_outbox_events delivery
                           WHERE delivery.workspace_id=w AND delivery.run_id=r.id
                             AND delivery.event_type='research.run.delivery')
                       OR NEW.resume_key IS NOT NULL OR NEW.resume_actor_id IS NOT NULL
                       OR NEW.attempts<>0 OR NEW.published_at IS NOT NULL
                       OR NEW.claim_owner IS NOT NULL OR NEW.claim_until IS NOT NULL
                       OR t.owner_id IS DISTINCT FROM public.cr_actor_id()
                       OR t.current_run_id IS DISTINCT FROM r.id
                       OR t.status<>'queued' OR r.status<>'queued'
                       OR t.pause_requested OR t.cancel_requested
                       OR NOT t.model_ledger_required OR NOT r.model_ledger_required
                       OR r.graph_version<>'research-model-v2'
                       OR EXISTS (SELECT 1 FROM public.tool_operations o
                           WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                             AND o.status IN ('STARTED','UNKNOWN')) THEN
                        RAISE EXCEPTION 'model delivery outbox state mismatch'
                            USING ERRCODE='23514';
                    END IF;
                ELSIF NEW.payload IS DISTINCT FROM expected_payload
                      OR NEW.event_type<>'research.run' THEN
                    RAISE EXCEPTION 'model outbox binding mismatch' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            ELSIF TG_OP='DELETE' THEN
                RAISE EXCEPTION 'model outbox immutable' USING ERRCODE='23514';
            END IF;
            IF (to_jsonb(NEW)-ARRAY['attempts','claim_owner','claim_until','published_at',
                                    'next_attempt_at'])
                IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['attempts','claim_owner','claim_until',
                    'published_at','next_attempt_at'])
                OR NEW.attempts<OLD.attempts
                OR (OLD.published_at IS NOT NULL AND NEW.published_at IS NULL)
                OR (NOT delivery AND NEW.payload IS DISTINCT FROM expected_payload) THEN
                RAISE EXCEPTION 'model outbox history immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;

        CREATE OR REPLACE FUNCTION public.cr_research_outbox_delivery_guard()
        RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public AS $$
        DECLARE t public.research_tasks%ROWTYPE; r public.research_runs%ROWTYPE;
            hi integer; expected jsonb; model boolean;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.event_type = 'research.run.delivery' THEN
                    SELECT * INTO t FROM public.research_tasks
                        WHERE workspace_id=NEW.workspace_id AND id=NEW.task_id FOR UPDATE;
                    SELECT * INTO r FROM public.research_runs
                        WHERE workspace_id=NEW.workspace_id AND task_id=NEW.task_id
                          AND id=NEW.run_id FOR UPDATE;
                    SELECT coalesce(max(delivery_no),0) INTO hi
                        FROM public.research_outbox_events
                        WHERE workspace_id=NEW.workspace_id AND run_id=NEW.run_id
                          AND event_type='research.run.delivery';
                    model:=coalesce(r.input_snapshot->>'schema_version','')
                        ='profile-plan-v2';
                    expected:=jsonb_build_object('workspace_id',NEW.workspace_id,
                        'actor_id',t.owner_id,'task_id',t.id,'run_id',r.id,
                        'generation',r.generation,'delivery_no',NEW.delivery_no);
                    IF model AND r.resume_no>0 THEN
                        expected:=expected||jsonb_build_object('resume_no',r.resume_no);
                    END IF;
                    IF t.id IS NULL OR r.id IS NULL OR NEW.delivery_no<=0 OR NEW.resume_no<>0
                       OR NEW.delivery_no<>hi+1 OR NEW.payload IS DISTINCT FROM expected
                       OR NEW.resume_key IS NOT NULL OR NEW.resume_actor_id IS NOT NULL
                       OR NEW.attempts<>0 OR NEW.published_at IS NOT NULL
                       OR NEW.claim_owner IS NOT NULL OR NEW.claim_until IS NOT NULL
                       OR t.owner_id IS DISTINCT FROM public.cr_actor_id()
                       OR t.current_run_id IS DISTINCT FROM r.id
                       OR t.pause_requested OR t.cancel_requested THEN
                        RAISE EXCEPTION 'research delivery binding mismatch'
                            USING ERRCODE='23514';
                    END IF;
                    IF model THEN
                        IF NOT t.model_ledger_required OR NOT r.model_ledger_required
                           OR r.graph_version<>'research-model-v2'
                           OR r.input_snapshot->'plan'->>'status'
                              IS DISTINCT FROM 'confirmed'
                           OR t.status<>'queued' OR r.status<>'queued'
                           OR EXISTS (SELECT 1 FROM public.tool_operations o
                               WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id
                                 AND o.status IN ('STARTED','UNKNOWN')) THEN
                            RAISE EXCEPTION 'model delivery state mismatch'
                                USING ERRCODE='23514';
                        END IF;
                    ELSIF r.graph_version<>'research-v1' OR r.model_ledger_required
                       OR t.model_ledger_required
                       OR NOT ((t.status='queued' AND r.status='queued')
                           OR (t.status='running' AND r.status='running'
                               AND r.lease_until<=now()))
                       OR EXISTS (SELECT 1 FROM public.tool_operations o
                           WHERE o.workspace_id=r.workspace_id AND o.run_id=r.id) THEN
                        RAISE EXCEPTION 'research delivery binding mismatch'
                            USING ERRCODE='23514';
                    END IF;
                    RETURN NEW;
                ELSIF NEW.delivery_no<>0 THEN
                    RAISE EXCEPTION 'only research.run.delivery may have a delivery number'
                        USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END IF;
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'research outbox history is immutable' USING ERRCODE='23514';
            END IF;
            IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
               OR NEW.task_id IS DISTINCT FROM OLD.task_id
               OR NEW.run_id IS DISTINCT FROM OLD.run_id
               OR NEW.event_type IS DISTINCT FROM OLD.event_type
               OR NEW.payload IS DISTINCT FROM OLD.payload
               OR NEW.resume_no IS DISTINCT FROM OLD.resume_no
               OR NEW.delivery_no IS DISTINCT FROM OLD.delivery_no
               OR NEW.resume_key IS DISTINCT FROM OLD.resume_key
               OR NEW.resume_actor_id IS DISTINCT FROM OLD.resume_actor_id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at
               OR NEW.attempts<OLD.attempts
               OR (OLD.published_at IS NOT NULL
                   AND NEW.published_at IS DISTINCT FROM OLD.published_at) THEN
                RAISE EXCEPTION 'research outbox history immutable' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        """,
        execution_options={"no_parameters": True},
    )
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Model delivery and recovery-key access requires an explicit rollback plan")
