"""Replay submitted answer batches before the child run exists.

`cr_preparation_answer_snapshot_guard` validates the child run against its
`task_user_questions` rows during the INSERT. The retry entrypoint inserted the
run first and copied the answers afterwards, so every V5 retry with submitted
answers failed with `answer batch storage mismatch`.

Copy the batches first and make the run foreign key deferrable, so the child
rows can reference a run that is inserted later in the same transaction.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0084_retry_answer_batches"
down_revision = "0083_model_retry_allowlist"
branch_labels = None
depends_on = None

RUN_INSERT = """    INSERT INTO public.research_runs(
        workspace_id,id,task_id,parent_run_id,generation,status,graph_version,
        model_ledger_required,input_snapshot,budget)
    VALUES(w,child,t.id,r.id,r.generation+1,'queued',r.graph_version,
        r.model_ledger_required,snapshot,r.budget);
"""

ANSWER_COPY = """    FOR answer IN SELECT batch_no,plan_digest,questions_json,answers_json,
            submitted_request_id,submitted_at
        FROM public.task_user_questions
        WHERE workspace_id=w AND task_id=t.id AND run_id=r.id
        ORDER BY batch_no LOOP
        INSERT INTO public.task_user_questions(
            workspace_id,owner_id,task_id,run_id,batch_no,revision,plan_digest,
            questions_json,answers_json)
        VALUES(w,t.owner_id,t.id,child,answer.batch_no,1,answer.plan_digest,
            answer.questions_json,'[]'::jsonb);
        UPDATE public.task_user_questions SET
            answers_json=answer.answers_json,revision=2,
            submitted_request_id=answer.submitted_request_id,
            submitted_at=answer.submitted_at,updated_at=now()
        WHERE workspace_id=w AND run_id=child AND batch_no=answer.batch_no;
    END LOOP;
"""


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Retry answer batches requires the 0083 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Retry answer batches requires the intact previous contract")

    connection.execute(
        text(
            "ALTER TABLE public.task_user_questions "
            "ALTER CONSTRAINT fk_task_questions_run DEFERRABLE INITIALLY DEFERRED"
        )
    )

    retry = _function(connection, "public.cr_model_retry_task(uuid,integer,uuid,uuid)")
    if retry.count(RUN_INSERT) != 1 or retry.count(ANSWER_COPY) != 1:
        raise RuntimeError("Unexpected model retry answer copy")
    if retry.index(ANSWER_COPY) < retry.index(RUN_INSERT):
        raise RuntimeError("Model retry answer copy already precedes the run insert")
    connection.exec_driver_sql(
        retry.replace(RUN_INSERT, "").replace(ANSWER_COPY, ANSWER_COPY + "\n" + RUN_INSERT),
        execution_options={"no_parameters": True},
    )

    consent_ready = _function(connection, "public.cr_model_consent_ready()")
    if consent_ready.count(down_revision) == 1:
        connection.exec_driver_sql(
            consent_ready.replace(down_revision, revision),
            execution_options={"no_parameters": True},
        )
    elif consent_ready.count(revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")

    resume = _function(connection, "public.cr_model_resume_ready()")
    match = re.search(
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';", resume, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match[1], execution_options={"no_parameters": True}
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )

    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": revision},
    )
    ready = connection.scalar(text("SELECT public.cr_model_consent_ready()"))
    connection.execute(
        text("UPDATE alembic_version SET version_num=:revision"),
        {"revision": down_revision},
    )
    if ready is not True:
        raise RuntimeError("Retry answer batches readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting the retry answer copy requires a reviewed plan")
