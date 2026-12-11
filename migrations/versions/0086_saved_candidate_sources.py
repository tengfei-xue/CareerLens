"""Accept any discovered GitHub repository README pinned to a full commit SHA.

Collected learning candidates were link-only bookmarks: publication had no
reviewed-catalog entry for them and the sealed-plan URL contract rejected every
repository outside the pinned list, so saved resources could never be cited.
Widen the contract to the same URL shape the acquisition layer validates
(`owner/repo/<40-hex>/....md`); the reviewed pinned list stays a fast path and
the LangGraph/FastAPI branches keep their existing semantics.
"""

import re

from alembic import op
from sqlalchemy import text

revision = "0086_saved_candidate_sources"
down_revision = "0085_task_catalog_removal"
branch_labels = None
depends_on = None

OLD_ELSE = "    ELSE\n        RETURN false;\n    END IF;"
NEW_ELSE = (
    "    ELSE\n"
    "        rest:=substr(raw,length('https://raw.githubusercontent.com/')+1);\n"
    "        IF rest !~ '^[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}/[0-9a-f]{40}/README\\.md$'\n"
    "           OR split_part(rest,'/',2) IN ('.','..') THEN RETURN false; END IF;\n"
    "        rest:=substr(rest,length(split_part(rest,'/',1))+length(split_part(rest,'/',2))+3);\n"
    "    END IF;"
)
OLD_GUARD = (
    "    IF TG_OP = 'UPDATE' AND (OLD.removed_at IS NOT NULL\n"
    "        OR (NEW.workspace_id, NEW.owner_id, NEW.id, NEW.created_at, NEW.source_id, NEW.source_version_id)\n"
    "        IS DISTINCT FROM (OLD.workspace_id, OLD.owner_id, OLD.id, OLD.created_at, OLD.source_id, OLD.source_version_id)\n"
    "        OR NEW.revision <> OLD.revision + 1) THEN"
)
NEW_GUARD = (
    "    IF TG_OP = 'UPDATE' AND (OLD.removed_at IS NOT NULL\n"
    "        OR (NEW.workspace_id, NEW.owner_id, NEW.id, NEW.created_at)\n"
    "        IS DISTINCT FROM (OLD.workspace_id, OLD.owner_id, OLD.id, OLD.created_at)\n"
    "        OR (OLD.source_id IS NOT NULL AND (NEW.source_id, NEW.source_version_id)\n"
    "        IS DISTINCT FROM (OLD.source_id, OLD.source_version_id))\n"
    "        OR NEW.revision <> OLD.revision + 1) THEN"
)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Saved candidate sources require the 0085 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Saved candidate sources require the intact previous contract")

    validator = _function(connection, "public.cr_model_url_json(jsonb)")
    if validator.count(NEW_ELSE) == 0:
        if validator.count(OLD_ELSE) != 1:
            raise RuntimeError("Unexpected model URL validator")
        connection.exec_driver_sql(
            validator.replace(OLD_ELSE, NEW_ELSE), execution_options={"no_parameters": True}
        )
    elif validator.count(OLD_ELSE) != 0:
        raise RuntimeError("Unexpected model URL validator")

    guard = _function(connection, "public.saved_resource_guard_row()")
    if guard.count(NEW_GUARD) == 0:
        if guard.count(OLD_GUARD) != 1:
            raise RuntimeError("Unexpected saved resource guard")
        connection.exec_driver_sql(
            guard.replace(OLD_GUARD, NEW_GUARD), execution_options={"no_parameters": True}
        )
    elif guard.count(OLD_GUARD) != 0:
        raise RuntimeError("Unexpected saved resource guard")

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
        raise RuntimeError("Saved candidate sources readiness did not converge")


def downgrade():
    raise RuntimeError("Narrowing the source URL contract requires a reviewed recovery plan")
