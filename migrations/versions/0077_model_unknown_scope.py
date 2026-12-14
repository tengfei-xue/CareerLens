"""Stop an UNKNOWN model outcome from permanently blocking the whole account.

An upstream 5xx or a dropped response makes the result of that single send
unknown. 0024 recorded that by setting `model_budget_accounts.blocked=true`,
which is the same flag used for a real quota breach. The history guard forbids
clearing it, so one transient provider failure locked the account for every
later plan confirmation (403 PLAN_AUTHORIZATION_DENIED) with no product exit.

An unknown result is a property of the run, not of the account authorization:
the run budget stays frozen, the usage row keeps its full hold, and the
operation/attempt stay UNKNOWN. Only a real breach keeps the account blocked.

This migration also repairs accounts already blocked by the old behaviour. The
reset is narrow: `blocked AND NOT breached`, only `blocked/version` may change,
and only `cr_model_ledger_executor` may perform it. The readiness manifest is
re-sealed afterwards.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0077_model_unknown_scope"
down_revision = "0076_model_output_8192"
branch_labels = None
depends_on = None

ACCOUNT_BLOCK = (
    " UPDATE public.model_budget_accounts SET blocked=true,version=version+1 "
    "WHERE workspace_id=w AND id=o.account_id;\n"
)

HISTORY_BLOCK_HEAD = """   IF TG_TABLE_NAME IN ('model_budget_accounts','model_run_budgets') THEN
     IF (TG_TABLE_NAME='model_budget_accounts' AND NOT (to_jsonb(OLD)->>'enabled')::boolean AND (to_jsonb(NEW)->>'enabled')::boolean)"""

HISTORY_REPAIR = """   IF TG_TABLE_NAME IN ('model_budget_accounts','model_run_budgets') THEN
     -- A transient UNKNOWN never becomes an account-level breach. The ledger
     -- executor may clear exactly that flag once, changing nothing else.
     IF TG_TABLE_NAME='model_budget_accounts' AND current_user='cr_model_ledger_executor'
       AND OLD.blocked AND NOT OLD.breached AND NOT NEW.blocked
       AND (to_jsonb(NEW)-ARRAY['blocked','version'])
           IS NOT DISTINCT FROM (to_jsonb(OLD)-ARRAY['blocked','version'])
       AND NEW.version=OLD.version+1 THEN
       RETURN NEW;
     END IF;
     IF (TG_TABLE_NAME='model_budget_accounts' AND NOT (to_jsonb(OLD)->>'enabled')::boolean AND (to_jsonb(NEW)->>'enabled')::boolean)"""


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition (marker count={definition.count(old)})")
    return definition.replace(old, new)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def _repair_accounts(connection) -> int:
    rows = connection.execute(
        text(
            "SELECT workspace_id,id,owner_actor_id FROM public.model_budget_accounts "
            "WHERE blocked AND NOT breached ORDER BY workspace_id,id"
        )
    ).all()
    repaired = 0
    for workspace_id, account_id, actor_id in rows:
        connection.exec_driver_sql("SET LOCAL ROLE cr_model_ledger_executor")
        try:
            connection.execute(
                text(
                    "SELECT set_config('cr.workspace_id',:w,true),set_config('cr.actor_id',:a,true)"
                ),
                {"w": str(workspace_id), "a": str(actor_id)},
            )
            repaired += connection.execute(
                text(
                    "UPDATE public.model_budget_accounts "
                    "SET blocked=false,version=version+1 "
                    "WHERE workspace_id=:w AND id=:id AND blocked AND NOT breached"
                ),
                {"w": workspace_id, "id": account_id},
            ).rowcount
        finally:
            connection.exec_driver_sql("RESET ROLE")
    return repaired


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Unknown-outcome repair requires the 0076 revision")
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Unknown-outcome repair requires the intact previous contract")

    unknown = _function(connection, "public.cr_model_unknown_operation(uuid,text,integer,text)")
    unknown = _replace_once(unknown, ACCOUNT_BLOCK, "", "unknown operation account block")
    connection.exec_driver_sql(unknown, execution_options={"no_parameters": True})

    guard = _function(connection, "public.cr_model_history_guard()")
    guard = _replace_once(guard, HISTORY_BLOCK_HEAD, HISTORY_REPAIR, "history guard")
    connection.exec_driver_sql(guard, execution_options={"no_parameters": True})

    _repair_accounts(connection)
    # The repair UPDATE queues the deferred `*_consistent` constraint triggers.
    # Run them now so the repair is validated here and no pending trigger event
    # blocks a later ALTER TABLE in the same upgrade transaction (e.g. 0087).
    connection.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
    connection.exec_driver_sql("SET CONSTRAINTS ALL DEFERRED")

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

    consent_ready = _function(connection, "public.cr_model_consent_ready()")
    if consent_ready.count(down_revision) != 1:
        raise RuntimeError("Unexpected consent readiness revision")
    connection.exec_driver_sql(
        consent_ready.replace(down_revision, revision),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Restoring account-wide blocking requires a reviewed recovery plan")
