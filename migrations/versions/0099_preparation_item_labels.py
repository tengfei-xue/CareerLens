"""Published preparation items carry display labels and rehearsal answer points."""

import re

from alembic import op
from sqlalchemy import text

revision = "0099_preparation_item_labels"
down_revision = "0098_saved_resource_source"
branch_labels = None
depends_on = None

SIGNATURE = "public.cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)"

LABEL_VALIDATOR = """
CREATE FUNCTION public.cr_preparation_item_label_valid(item jsonb, section_kind text)
 RETURNS boolean
 LANGUAGE plpgsql
 IMMUTABLE PARALLEL SAFE
 SET search_path=pg_catalog,public
AS $function$
DECLARE point jsonb;
BEGIN
    -- The labels are server-derived display fields: a published item always
    -- carries them, and a rehearsal outline only exists for the checklist.
    IF jsonb_typeof(item->'short_title') IS DISTINCT FROM 'string'
       OR length(btrim(item->>'short_title')) NOT BETWEEN 1 AND 120
       OR jsonb_typeof(item->'category') IS DISTINCT FROM 'string'
       OR length(btrim(item->>'category')) NOT BETWEEN 1 AND 64 THEN
        RETURN false;
    END IF;
    IF section_kind='interview_checklist' THEN
        IF jsonb_typeof(item->'answer_outline') IS DISTINCT FROM 'array'
           OR jsonb_array_length(item->'answer_outline') NOT BETWEEN 2 AND 3 THEN
            RETURN false;
        END IF;
    ELSIF item ? 'answer_outline' THEN
        RETURN jsonb_array_length(item->'answer_outline')=0;
    END IF;
    FOR point IN SELECT value FROM jsonb_array_elements(
        coalesce(item->'answer_outline','[]'::jsonb)) LOOP
        IF jsonb_typeof(point) IS DISTINCT FROM 'string'
           OR length(btrim(point#>>'{}')) NOT BETWEEN 1 AND 2000 THEN
            RETURN false;
        END IF;
    END LOOP;
    RETURN true;
END
$function$;
"""


def replace_function(connection, signature, changes):
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
    )
    for old, new, count in changes:
        if definition.count(old) != count:
            raise RuntimeError("Unexpected previous function contract: " + signature)
        definition = definition.replace(old, new)
    connection.exec_driver_sql(definition, execution_options={"no_parameters": True})


def upgrade():
    connection = op.get_bind()
    current = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if current not in {down_revision, revision}:
        raise RuntimeError("Preparation item labels require the 0098 revision")
    if (
        current == down_revision
        and connection.scalar(text("SELECT public.cr_model_consent_ready()")) is not True
    ):
        raise RuntimeError("Preparation item labels require the intact previous contract")

    connection.exec_driver_sql(LABEL_VALIDATOR, execution_options={"no_parameters": True})
    replace_function(
        connection,
        SIGNATURE,
        [
            (
                "public.cr_model_keys(item - 'answer_status',ARRAY['requirement_line'",
                "public.cr_model_keys(item - 'answer_status' - 'short_title' - 'category'\n"
                "                    - 'answer_outline',ARRAY['requirement_line'",
                1,
            ),
            (
                "                focus:=saved.snapshot_json->'preparation_focus'->item_n;\n"
                "                IF public.cr_preparation_item_answer_valid(",
                "                focus:=saved.snapshot_json->'preparation_focus'->item_n;\n"
                "                IF public.cr_preparation_item_label_valid(item,section->>'kind')\n"
                "                    IS NOT TRUE THEN\n"
                "                    RAISE EXCEPTION 'model preparation label invalid'\n"
                "                        USING ERRCODE='23514';\n"
                "                END IF;\n"
                "                IF public.cr_preparation_item_answer_valid(",
                1,
            ),
        ],
    )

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
        r"RETURN (\(SELECT md5\(.*\) manifest\)) = '([0-9a-f]{32})';",
        resume,
        re.DOTALL,
    )
    if match is None:
        raise RuntimeError("Unexpected model resume readiness manifest")
    digest = connection.exec_driver_sql(
        "SELECT " + match.group(1),
        execution_options={"no_parameters": True},
    ).scalar_one()
    connection.exec_driver_sql(
        resume[: match.start(2)] + digest + resume[match.end(2) :],
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Preparation item labels require an explicit reviewed recovery plan")
