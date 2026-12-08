"""Allow a 30-minute single preparation budget.

The product only offered 10 and 20 minute sessions, which is too short for a
deep gap analysis. This widens the durable CHECK constraints and the two JSONB
validators that mirror them, then re-seals the model readiness manifest because
`cr_model_plan_valid` is part of it. The consent readiness revision string moves
with the schema revision so the ledger is not reported as tampered.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0078_preparation_budget_1800"
down_revision = "0077_model_unknown_scope"
branch_labels = None
depends_on = None

OLD_PLAN_VALID = (
    "public.cr_model_uint(prep->'time_budget_seconds',600,1200) IS NOT TRUE\n"
    "       OR prep->'time_budget_seconds' NOT IN ('600'::jsonb,'1200'::jsonb)"
)
NEW_PLAN_VALID = (
    "public.cr_model_uint(prep->'time_budget_seconds',600,1800) IS NOT TRUE\n"
    "       OR prep->'time_budget_seconds' NOT IN ('600'::jsonb,'1200'::jsonb,'1800'::jsonb)"
)


def _replace_once(definition: str, old: str, new: str, label: str) -> str:
    if definition.count(old) != 1:
        raise RuntimeError(f"Unexpected {label} definition (marker count={definition.count(old)})")
    return definition.replace(old, new)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    if connection.scalar(text("SELECT version_num FROM alembic_version")) != down_revision:
        raise RuntimeError("Budget widening requires the 0077 revision")
    if connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True:
        raise RuntimeError("Budget widening requires the intact previous contract")

    for table, constraint in (
        ("public.user_preferences", "ck_user_preferences_budget"),
        ("public.interview_preparation_plans", "ck_preparation_plans_budget"),
    ):
        definition = connection.scalar(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid=CAST(:table AS regclass) AND conname=:name"
            ),
            {"table": table, "name": constraint},
        )
        if definition is None or "600" not in definition or "1200" not in definition:
            raise RuntimeError(f"Unexpected {constraint} definition")
        connection.exec_driver_sql(
            f"ALTER TABLE {table} DROP CONSTRAINT {constraint}",
            execution_options={"no_parameters": True},
        )
        connection.exec_driver_sql(
            f"ALTER TABLE {table} ADD CONSTRAINT {constraint} "
            "CHECK (time_budget_seconds IN (600, 1200, 1800))",
            execution_options={"no_parameters": True},
        )

    budget = _function(connection, "public.cr_model_plan_budget_json(jsonb)")
    budget = _replace_once(
        budget,
        "public.cr_model_uint(value->'timeout_seconds',1,1200)",
        "public.cr_model_uint(value->'timeout_seconds',1,1800)",
        "plan budget timeout",
    )
    connection.exec_driver_sql(budget, execution_options={"no_parameters": True})

    plan_valid = _function(connection, "public.cr_model_plan_valid(jsonb)")
    plan_valid = _replace_once(plan_valid, OLD_PLAN_VALID, NEW_PLAN_VALID, "plan budget choices")
    connection.exec_driver_sql(plan_valid, execution_options={"no_parameters": True})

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
    raise RuntimeError("Narrowing the preparation budget requires a reviewed data plan")
