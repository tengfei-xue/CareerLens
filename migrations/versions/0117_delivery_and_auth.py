"""Resolve active deliveries and disambiguate local account password updates."""

import re

from alembic import op
from sqlalchemy import text

revision = "0117_delivery_and_auth"
down_revision = "0116_model_delivery_keys"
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


def _fix_password_updates(connection) -> None:
    # RETURNS TABLE output names also become PL/pgSQL variables. Both functions
    # already lock the credential row and capture its version before the UPDATE.
    for signature in (
        "public.cr_local_auth_reset_password_keyed(text,text,text,text,text,text)",
        "public.cr_local_auth_change_password(text,uuid,integer,text)",
    ):
        definition = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": signature},
        )
        for source, replacement in (
            ("auth_version=auth_version+1", "auth_version=stored_version+1"),
            ("WHERE user_id=account_id", "WHERE local_auth_credentials.user_id=account_id"),
        ):
            if definition.count(source) != 1:
                raise RuntimeError(f"Unexpected local account UPDATE in {signature}")
            definition = definition.replace(source, replacement)
        connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Current outbox requires the 0116 revision")

    # Delivery numbers grow across the whole run. Each publication resume
    # starts at zero until a delivery is appended in that specific epoch.
    connection.exec_driver_sql(
        """
        GRANT SELECT (resume_no) ON public.research_runs TO cr_dispatch_reader;
        GRANT SELECT (payload,created_at) ON public.research_outbox_events TO cr_dispatch_reader;
        CREATE VIEW public.cr_current_research_outbox WITH (security_invoker=true) AS
            SELECT o.id,o.workspace_id,o.task_id,o.run_id,o.event_type,o.delivery_no,
                   o.resume_no,o.published_at,o.next_attempt_at,o.claim_until,o.created_at
            FROM public.research_outbox_events o
            JOIN public.research_runs r ON r.workspace_id=o.workspace_id AND r.id=o.run_id
            WHERE CASE WHEN o.event_type='research.run.delivery'
                       THEN coalesce(o.payload->>'resume_no','0')=r.resume_no::text
                       ELSE o.resume_no=r.resume_no END
              AND NOT EXISTS (
                  SELECT 1 FROM public.research_outbox_events newer
                  WHERE newer.workspace_id=o.workspace_id AND newer.run_id=o.run_id
                    AND newer.event_type='research.run.delivery'
                    AND newer.delivery_no>o.delivery_no
                    AND coalesce(newer.payload->>'resume_no','0')=r.resume_no::text
              );
        REVOKE ALL ON public.cr_current_research_outbox FROM PUBLIC;
        GRANT SELECT ON public.cr_current_research_outbox
            TO cr_app,cr_model_consent_executor,cr_dispatch_reader;
        """
    )
    retry = connection.scalar(
        text(
            "SELECT pg_get_functiondef("
            "'public.cr_model_retry_task(uuid,integer,uuid,uuid)'::regprocedure)"
        )
    )
    source = "FROM public.research_outbox_events"
    if retry.count(source) != 1:
        raise RuntimeError("Unexpected retry outbox check")
    connection.exec_driver_sql(
        retry.replace(source, "FROM public.cr_current_research_outbox"),
        execution_options={"no_parameters": True},
    )
    # Keep the orphan cleanup branch on raw history. Only discovery of active
    # work and lost publications uses the current delivery.
    targets = connection.scalar(
        text("SELECT pg_get_viewdef('public.cr_dispatch_pending_targets'::regclass,true)")
    )
    if targets.count("research_outbox_events") != 4:
        raise RuntimeError("Unexpected dispatcher outbox sources")
    connection.exec_driver_sql(
        "CREATE OR REPLACE VIEW public.cr_dispatch_pending_targets AS "
        + targets.replace("research_outbox_events", "cr_current_research_outbox", 2),
        execution_options={"no_parameters": True},
    )
    _fix_password_updates(connection)
    _advance_model_readiness(connection)


def downgrade():
    raise RuntimeError("Rolling back delivery selection requires an explicit recovery plan")
