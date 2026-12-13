"""Allow the reviewed Java article that replaces the README index."""

import re

from alembic import op
from sqlalchemy import text

revision = "0090_java_content_source"
down_revision = "0089_dispatch_targets"
branch_labels = None
depends_on = None

_ANCHOR = (
    "'https://raw.githubusercontent.com/TheAlgorithms/Java/"
    "15a4a9d36387782eb324416984b6e465d1c3f7cc/README.md'"
)
_JAVA_URL = (
    "https://raw.githubusercontent.com/doocs/advanced-java/"
    "9ea42df9fa11f9db5617e9e0b863316f36939818/"
    "docs/high-concurrency/how-to-limit-current.md"
)


def _function(connection, signature: str) -> str:
    return connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Java content source requires the 0089 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Java content source requires the intact previous contract")

    validator = _function(connection, "public.cr_model_url_json(jsonb)")
    if validator.count(_ANCHOR) != 1:
        raise RuntimeError("Unexpected pinned source validator")
    if _JAVA_URL not in validator:
        connection.exec_driver_sql(
            validator.replace(_ANCHOR, _ANCHOR + ",\n        '" + _JAVA_URL + "'"),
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
        raise RuntimeError("Java content source readiness did not converge")


def downgrade():
    raise RuntimeError("Reverting a reviewed source file requires a reviewed recovery plan")
