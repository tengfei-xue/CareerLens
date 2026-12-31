"""Formal regressions for the independent G1-A-U2 contract review."""

import copy
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_planning import (
    ModelPlanRevision,
    ModelPlanSnapshot,
    assemble_consent,
    model_plan_digest,
)
from cr_core.research.model_plans import (
    create_model_plan,
    decide_model_plan,
    revise_model_plan,
)
from cr_core.research.planning import PlanContent, ProfileInput, generate_plan
from cr_core.research.tasks import ResearchTaskError, create_task
from cr_core.tenancy import WorkspaceContext, workspace_session
from historical_transactions import historical_transactions
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_model_plan_consent import add_account, create, model_counts, quota
from test_model_planning import synthetic_config, synthetic_snapshot

pytestmark = pytest.mark.integration

SAMPLE_PLAN = synthetic_snapshot().model_dump(mode="json")
SAMPLE_CONFIG = synthetic_config().model_dump(mode="json")


def field_paths(value, prefix=()):
    for key, item in value.items():
        path = (*prefix, key)
        yield path
        if isinstance(item, dict):
            yield from field_paths(item, path)


def wrong_type(value):
    if isinstance(value, bool):
        return "false"
    if isinstance(value, int):
        return "not-an-integer"
    if isinstance(value, str):
        return []
    if isinstance(value, list):
        return {}
    return []


def mutate_path(document, path, value):
    current = document
    for part in path[:-1]:
        current = current[part]
    current[path[-1]] = value


def get_path(document, path):
    current = document
    for part in path:
        current = current[part]
    return current


PLAN_NULL_CASES = [
    pytest.param(path, id=".".join(path))
    for path in field_paths(SAMPLE_PLAN)
    if path[-1] != "excerpt"
]
PLAN_TYPE_CASES = [
    pytest.param(
        path,
        wrong_type(get_path(SAMPLE_PLAN, path)),
        id=".".join(path),
    )
    for path in field_paths(SAMPLE_PLAN)
]
CONFIG_NULL_CASES = [pytest.param(key, id=key) for key in SAMPLE_CONFIG]
CONFIG_TYPE_CASES = [
    pytest.param(key, wrong_type(SAMPLE_CONFIG[key]), id=key) for key in SAMPLE_CONFIG
]


def test_config_json_null_is_explicitly_false(db):
    config = synthetic_config().model_dump(mode="json")
    config["thinking"] = None
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_config_v3_valid(CAST(:value AS jsonb))"),
            {"value": json.dumps(config)},
        )
    assert valid is False


def test_config_json_null_cannot_activate_confirmed_group(db):
    task_id, _, _, draft = create(db)
    config = synthetic_config().model_dump(mode="json")
    config["thinking"] = None
    document = draft["snapshot"]
    document["plan"]["revision"] = 2
    document["plan"]["model_consent"]["config_digest"] = canonical_sha256(config)
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_runs SET input_snapshot=CAST(:snapshot AS jsonb)
            WHERE id=:run
            """),
            {"snapshot": json.dumps(document), "run": draft["run_id"]},
        )
        digest = session.scalar(
            text("""
            SELECT cr_model_plan_digest(input_snapshot)
            FROM research_runs WHERE id=:run
            """),
            {"run": draft["run_id"]},
        )
        session.execute(
            text("""
            SELECT cr_model_confirm_plan(
                :task,2,:digest,'confirmed',CAST(:config AS jsonb))
            """),
            {
                "task": task_id,
                "digest": digest,
                "config": json.dumps(config),
            },
        )
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_profile_evidence_status_null_is_invalid(db):
    _, _, _, draft = create(db)
    document = draft["snapshot"]
    document["request"]["profile"][0]["evidence_status"] = None
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_plan_valid(CAST(:snapshot AS jsonb))"),
            {"snapshot": json.dumps(document)},
        )
    assert valid is False


@pytest.mark.parametrize("path", PLAN_NULL_CASES)
def test_every_plan_field_rejects_json_null(db, path):
    document = copy.deepcopy(SAMPLE_PLAN)
    mutate_path(document, path, None)
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_plan_valid(CAST(:snapshot AS jsonb))"),
            {"snapshot": json.dumps(document)},
        )
    assert valid is False


@pytest.mark.parametrize(("path", "value"), PLAN_TYPE_CASES)
def test_every_plan_field_rejects_wrong_type(db, path, value):
    document = copy.deepcopy(SAMPLE_PLAN)
    mutate_path(document, path, value)
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_plan_valid(CAST(:snapshot AS jsonb))"),
            {"snapshot": json.dumps(document)},
        )
    assert valid is False


def test_nullable_profile_excerpt_remains_valid_only_as_json_null(db):
    document = copy.deepcopy(SAMPLE_PLAN)
    document["request"]["profile"][0]["excerpt"] = None
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT cr_model_plan_valid(CAST(:snapshot AS jsonb))"),
                {"snapshot": json.dumps(document)},
            )
            is True
        )


@pytest.mark.parametrize("key", CONFIG_NULL_CASES)
def test_every_config_field_rejects_json_null(db, key):
    config = copy.deepcopy(SAMPLE_CONFIG)
    config[key] = None
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_config_v3_valid(CAST(:config AS jsonb))"),
            {"config": json.dumps(config)},
        )
    assert valid is False


@pytest.mark.parametrize(("key", "value"), CONFIG_TYPE_CASES)
def test_every_config_field_rejects_wrong_type(db, key, value):
    config = copy.deepcopy(SAMPLE_CONFIG)
    config[key] = value
    with db.owner.connect() as conn:
        valid = conn.scalar(
            text("SELECT cr_model_config_v3_valid(CAST(:config AS jsonb))"),
            {"config": json.dumps(config)},
        )
    assert valid is False


@pytest.mark.parametrize(
    "raw",
    [None, "null", "[]", "{}", '"string"', "1", "true"],
)
def test_validators_never_return_null_for_sql_or_scalar_input(db, raw):
    with db.owner.connect() as conn:
        config_valid = conn.scalar(
            text("SELECT cr_model_config_v3_valid(CAST(:raw AS jsonb))"),
            {"raw": raw},
        )
        plan_valid = conn.scalar(
            text("SELECT cr_model_plan_valid(CAST(:raw AS jsonb))"),
            {"raw": raw},
        )
    assert config_valid is False
    assert plan_valid is False


@pytest.mark.parametrize(
    "value",
    ["2026-10-23T24:00:00Z", "2026-10-23T23:59:60Z"],
)
def test_timestamp_normalization_must_not_accept_invalid_clock(db, value):
    with pytest.raises(DBAPIError), db.owner.begin() as conn:
        conn.scalar(
            text("SELECT cr_model_timestamp_json(CAST(:value AS jsonb))"),
            {"value": json.dumps(value)},
        )


def test_confirmed_outbox_identity_payload_cannot_be_tampered(db):
    task_id, _, _, draft = create(db)
    decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_outbox_events
            SET payload=jsonb_set(payload,'{actor_id}',to_jsonb(CAST(:actor AS text)))
            WHERE task_id=:task
            """),
            {"actor": str(db.b.u), "task": task_id},
        )
    with db.owner.connect() as conn:
        assert conn.scalar(
            text("""
                SELECT payload->>'actor_id'
                FROM research_outbox_events WHERE task_id=:task
                """),
            {"task": task_id},
        ) == str(db.a.u)


def confirmed_plan(db):
    task_id, _, _, draft = create(db)
    decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    with db.owner.connect() as conn:
        outbox_id = conn.scalar(
            text("""
            SELECT id FROM research_outbox_events
            WHERE workspace_id=:workspace AND task_id=:task
              AND event_type='research.run'
            """),
            {"workspace": db.a.w, "task": task_id},
        )
    return task_id, draft, outbox_id


@pytest.mark.parametrize(
    ("assignment", "value"),
    [
        ("workspace_id", "workspace"),
        ("task_id", "random"),
        ("run_id", "random"),
        ("id", "random"),
        ("event_type", "other"),
        ("payload", "payload"),
        ("created_at", "created"),
    ],
)
def test_confirmed_outbox_immutable_columns_reject_update(db, assignment, value):
    _, _, outbox_id = confirmed_plan(db)
    values = {
        "workspace": db.b.w,
        "random": uuid4(),
        "other": "research.other",
        "payload": json.dumps(
            {
                "workspace_id": str(db.a.w),
                "actor_id": str(db.b.u),
                "task_id": str(uuid4()),
                "run_id": str(uuid4()),
                "generation": 1,
            }
        ),
        "created": datetime.now(UTC) - timedelta(seconds=1),
    }
    cast = {
        "workspace_id": "uuid",
        "task_id": "uuid",
        "run_id": "uuid",
        "id": "uuid",
        "event_type": "text",
        "payload": "jsonb",
        "created_at": "timestamptz",
    }[assignment]
    with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(f"""
            UPDATE research_outbox_events
            SET {assignment}=CAST(:value AS {cast})
            WHERE id=:outbox
            """),
            {"value": values[value], "outbox": outbox_id},
        )
    assert error.value.orig.sqlstate in {"23514", "42501"}


def test_confirmed_outbox_delete_and_unrelated_insert_are_rejected(db):
    task_id, draft, outbox_id = confirmed_plan(db)
    with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("DELETE FROM research_outbox_events WHERE id=:outbox"),
            {"outbox": outbox_id},
        )
    assert error.value.orig.sqlstate in {"23514", "42501"}
    with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            INSERT INTO research_outbox_events(
                id,workspace_id,task_id,run_id,event_type,payload)
            VALUES (
                :id,:workspace,:task,:run,'research.other',
                jsonb_build_object('workspace_id',CAST(:workspace AS uuid),
                    'actor_id',CAST(:actor AS uuid),'task_id',CAST(:task AS uuid),
                    'run_id',CAST(:run AS uuid),'generation',1))
            """),
            {
                "id": uuid4(),
                "workspace": db.a.w,
                "task": task_id,
                "run": draft["run_id"],
                "actor": db.a.u,
            },
        )
    assert error.value.orig.sqlstate == "23514"


def test_outbox_dispatcher_lease_attempt_and_publication_updates_remain_valid(db):
    _, _, outbox_id = confirmed_plan(db)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_outbox_events
            SET attempts=attempts+1,claim_owner='synthetic-dispatcher',
                claim_until=now()+interval '10 seconds',
                next_attempt_at=now()+interval '1 second'
            WHERE id=:outbox
            """),
            {"outbox": outbox_id},
        )
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_outbox_events
            SET published_at=now(),claim_owner=NULL,claim_until=NULL
            WHERE id=:outbox
            """),
            {"outbox": outbox_id},
        )
    with db.owner.connect() as conn:
        row = conn.execute(
            text("""
            SELECT attempts,claim_owner,claim_until,published_at
            FROM research_outbox_events WHERE id=:outbox
            """),
            {"outbox": outbox_id},
        ).one()
    assert row.attempts == 1
    assert row.claim_owner is None and row.claim_until is None
    assert row.published_at is not None


def test_legacy_v1_outbox_dispatcher_update_remains_allowed(db):
    handle = create_task(db.app, db.a.context, "旧v1投递")
    with workspace_session(db.app, db.a.context) as session:
        row = session.execute(
            text("""
            UPDATE research_outbox_events
            SET attempts=attempts+1,claim_owner='legacy-dispatcher',
                claim_until=now()+interval '10 seconds'
            WHERE workspace_id=:workspace AND run_id=:run
            RETURNING attempts,claim_owner
            """),
            {"workspace": db.a.w, "run": handle.run_id},
        ).one()
    assert tuple(row) == (1, "legacy-dispatcher")


def test_confirmed_decision_event_cannot_be_duplicated_updated_or_deleted(db):
    task_id, draft, _ = confirmed_plan(db)
    with db.owner.connect() as conn:
        event = conn.execute(
            text("""
            SELECT seq,payload FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task
              AND event_type='plan_confirmed'
            """),
            {"workspace": db.a.w, "task": task_id},
        ).one()
    with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            INSERT INTO research_task_events(
                workspace_id,task_id,seq,run_id,event_type,payload)
            VALUES (
                :workspace,:task,
                (SELECT coalesce(max(seq),0)+1 FROM research_task_events
                 WHERE workspace_id=:workspace AND task_id=:task),
                :run,'plan_confirmed',CAST(:payload AS jsonb))
            """),
            {
                "workspace": db.a.w,
                "task": task_id,
                "run": draft["run_id"],
                "payload": json.dumps(event.payload),
            },
        )
    assert error.value.orig.sqlstate == "23514"
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_task_events SET payload=payload
            WHERE workspace_id=:workspace AND task_id=:task AND seq=:seq
            """),
            {"workspace": db.a.w, "task": task_id, "seq": event.seq},
        )
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            DELETE FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task AND seq=:seq
            """),
            {"workspace": db.a.w, "task": task_id, "seq": event.seq},
        )


def test_rejected_decision_event_cannot_be_inserted_into_confirmed_plan(db):
    task_id, draft, _ = confirmed_plan(db)
    with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            INSERT INTO research_task_events(
                workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,'plan_rejected',
                jsonb_build_object('task_id',CAST(:task AS uuid),
                    'run_id',CAST(:run AS uuid),'plan_revision',1,
                    'plan_digest',CAST(:digest AS text),'status','rejected')
            FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task
            """),
            {
                "workspace": db.a.w,
                "task": task_id,
                "run": draft["run_id"],
                "digest": draft["digest"],
            },
        )
    assert error.value.orig.sqlstate == "23514"


def test_confirmed_group_requires_exact_outbox(db):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.u2_r1_drop_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.event_type='research.run' THEN RETURN NULL; END IF;
                RETURN NEW;
            END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_r1_drop_outbox BEFORE INSERT ON research_outbox_events
            FOR EACH ROW EXECUTE FUNCTION u2_r1_drop_outbox()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER u2_r1_drop_outbox ON research_outbox_events"))
            conn.execute(text("DROP FUNCTION u2_r1_drop_outbox()"))


def test_rejected_group_requires_decision_event(db):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.u2_r1_drop_rejected() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.event_type='plan_rejected' THEN RETURN NULL; END IF;
                RETURN NEW;
            END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_r1_drop_rejected BEFORE INSERT ON research_task_events
            FOR EACH ROW EXECUTE FUNCTION u2_r1_drop_rejected()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "rejected",
                None,
            )
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER u2_r1_drop_rejected ON research_task_events"))
            conn.execute(text("DROP FUNCTION u2_r1_drop_rejected()"))


def test_confirmed_group_requires_decision_event(db):
    task_id, _, _, draft = create(db)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.u2_r1_drop_event() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.event_type='plan_confirmed' THEN RETURN NULL; END IF;
                RETURN NEW;
            END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_r1_drop_event BEFORE INSERT ON research_task_events
            FOR EACH ROW EXECUTE FUNCTION u2_r1_drop_event()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER u2_r1_drop_event ON research_task_events"))
            conn.execute(text("DROP FUNCTION u2_r1_drop_event()"))


def test_readiness_rejects_bad_consent_role(db):
    with db.owner.begin() as conn:
        conn.execute(text("ALTER ROLE cr_model_consent_executor LOGIN"))
    try:
        with pytest.raises(RuntimeError):
            database_health(db.app)
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("ALTER ROLE cr_model_consent_executor NOLOGIN"))


def test_plan_create_rejects_mismatched_head_before_writes(db):
    with db.owner.begin() as conn:
        original_head = conn.scalar(text("SELECT version_num FROM alembic_version"))
        conn.execute(text("UPDATE alembic_version SET version_num='0015_model_reuse_binding'"))
    try:
        with pytest.raises((RuntimeError, ResearchTaskError)):
            create(db)
    finally:
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE alembic_version SET version_num=:head"),
                {"head": original_head},
            )


def test_all_internal_write_entrypoints_reject_mismatched_head_before_writes(db):
    task_id, account_id, request, draft = create(db)
    original = get_plan_state = None
    with db.owner.connect() as conn:
        original = conn.scalar(text("SELECT version_num FROM alembic_version"))
        get_plan_state = conn.execute(
            text("""
            SELECT input_snapshot,status FROM research_runs WHERE id=:run
            """),
            {"run": draft["run_id"]},
        ).one()
        conn.execute(text("UPDATE alembic_version SET version_num='0016_model_plan_consent'"))
        conn.commit()
    try:
        with pytest.raises(RuntimeError):
            database_health(db.app)
        new_task = uuid4()
        with pytest.raises(ResearchTaskError, match="database_not_ready"):
            create_model_plan(
                db.app,
                db.a.context,
                new_task,
                ProfileInput.model_validate(request.model_dump()),
                account_id,
                synthetic_config(),
                quota(),
            )
        content = PlanContent.model_validate(draft["snapshot"]["plan"]["content"])
        with pytest.raises(ResearchTaskError, match="database_not_ready"):
            revise_model_plan(
                db.app,
                db.a.context,
                task_id,
                1,
                content,
                account_id,
                synthetic_config(),
                quota(),
            )
        with pytest.raises(ResearchTaskError, match="database_not_ready"):
            decide_model_plan(
                db.app,
                db.a.context,
                task_id,
                1,
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        with pytest.raises(DBAPIError) as error, workspace_session(db.app, db.a.context) as session:
            session.execute(
                text("""
                SELECT cr_model_confirm_plan(
                    :task,1,:digest,'confirmed',CAST(:config AS jsonb))
                """),
                {
                    "task": task_id,
                    "digest": draft["digest"],
                    "config": json.dumps(synthetic_config().model_dump(mode="json")),
                },
            )
        assert error.value.orig.sqlstate == "55000"
        with db.owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM research_tasks WHERE id=:task"),
                    {"task": new_task},
                )
                == 0
            )
            assert (
                conn.execute(
                    text("""
                SELECT input_snapshot,status FROM research_runs WHERE id=:run
                """),
                    {"run": draft["run_id"]},
                ).one()
                == get_plan_state
            )
    finally:
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE alembic_version SET version_num=:head"),
                {"head": original},
            )


def test_readiness_rejects_damaged_executor_grant(db):
    with db.owner.begin() as conn:
        conn.execute(text("REVOKE INSERT ON research_task_events FROM cr_model_consent_executor"))
    try:
        with pytest.raises(RuntimeError):
            database_health(db.app)
        account_id = add_account(db)
        task_id = uuid4()
        with pytest.raises(ResearchTaskError, match="database_not_ready"):
            create_model_plan(
                db.app,
                db.a.context,
                task_id,
                ProfileInput.model_validate(
                    {
                        "goal": "合成岗位研究",
                        "profile": [{"statement": "合成事实", "evidence_status": "insufficient"}],
                        "job": {"title": "合成岗位", "text": "合成岗位描述"},
                        "source_urls": [
                            "https://raw.githubusercontent.com/langchain-ai/langgraph/"
                            + "a" * 40
                            + "/README.md"
                        ],
                    }
                ),
                account_id,
                synthetic_config(),
                quota(),
            )
        with db.owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM research_tasks WHERE id=:task"),
                    {"task": task_id},
                )
                == 0
            )
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("GRANT INSERT ON research_task_events TO cr_model_consent_executor"))


def test_consent_expiry_is_rechecked_at_commit_boundary(db):
    now = datetime.now(UTC)
    task_id, _, _, draft = create(
        db,
        account_changes={
            "valid_from": now - timedelta(minutes=1),
            "expires_at": now + timedelta(seconds=5),
            "authorized_at": now,
        },
    )
    engine = create_engine(db.app.url, hide_parameters=True)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.zz_u2_r1_delay_commit() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                PERFORM pg_sleep(4.5);
                RETURN NEW;
            END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER zz_u2_r1_delay_commit BEFORE INSERT ON research_outbox_events
            FOR EACH ROW EXECUTE FUNCTION public.zz_u2_r1_delay_commit()
            """)
        )
    try:
        with pytest.raises(ResearchTaskError, match="model_consent_invalid"):
            decide_model_plan(
                engine,
                db.a.context,
                task_id,
                draft["revision"],
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    finally:
        engine.dispose()
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER zz_u2_r1_delay_commit ON research_outbox_events"))
            conn.execute(text("DROP FUNCTION zz_u2_r1_delay_commit()"))


def test_authorizer_revocation_cannot_commit_inside_confirmation(db):
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO UPDATE
              SET status='active',version=memberships.version+1
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
    task_id, _, _, draft = create(db, account_changes={"authorized_by": db.b.u})
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION u2_r1_pause_confirm() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.input_snapshot->'plan'->>'status'='confirmed' THEN
                    PERFORM pg_advisory_xact_lock(9261023);
                END IF;
                RETURN NEW;
            END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_r1_pause_confirm BEFORE UPDATE ON research_runs
            FOR EACH ROW EXECUTE FUNCTION u2_r1_pause_confirm()
            """)
        )
    try:
        with db.owner.connect() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
            blocker.execute(text("SELECT pg_advisory_lock(9261023)"))
            confirming = pool.submit(
                decide_model_plan,
                db.app,
                db.a.context,
                task_id,
                1,
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
            revocation = None
            try:
                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline:
                    if blocker.scalar(
                        text("""
                        SELECT EXISTS(
                            SELECT 1 FROM pg_locks
                            WHERE locktype='advisory' AND objid=9261023 AND NOT granted)
                        """)
                    ):
                        break
                    time.sleep(0.01)
                else:
                    pytest.fail("confirmation did not reach the post-authorization barrier")
                confirmation_pid = blocker.scalar(
                    text("""
                    SELECT pid FROM pg_locks
                    WHERE locktype='advisory' AND objid=9261023 AND NOT granted
                    LIMIT 1
                    """)
                )
                locked_relations = set(
                    blocker.execute(
                        text("""
                        SELECT c.relname
                        FROM pg_locks l JOIN pg_class c ON c.oid=l.relation
                        WHERE l.pid=:pid AND l.granted
                        """),
                        {"pid": confirmation_pid},
                    ).scalars()
                )
                assert {
                    "users",
                    "memberships",
                    "workspaces",
                    "research_tasks",
                    "research_runs",
                    "model_budget_accounts",
                    "model_run_budgets",
                }.issubset(locked_relations)
                try:
                    with db.owner.begin() as conn:
                        conn.execute(text("SET LOCAL lock_timeout='400ms'"))
                        conn.execute(
                            text("""
                            UPDATE memberships SET status='revoked',version=version+1
                            WHERE workspace_id=:workspace AND user_id=:user
                            """),
                            {"workspace": db.a.w, "user": db.b.u},
                        )
                    revocation = "committed"
                except DBAPIError as exc:
                    revocation = exc.orig.sqlstate
            finally:
                blocker.execute(text("SELECT pg_advisory_unlock(9261023)"))
            result = confirming.result(timeout=5)
            assert result["plan_status"] == "confirmed"
            assert revocation == "55P03"
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER u2_r1_pause_confirm ON research_runs"))
            conn.execute(text("DROP FUNCTION u2_r1_pause_confirm()"))
            conn.execute(
                text("""
                UPDATE memberships SET status='active',version=version+1
                WHERE workspace_id=:workspace AND user_id=:user
                """),
                {"workspace": db.a.w, "user": db.b.u},
            )


def test_authorizer_user_revocation_cannot_commit_inside_confirmation(db):
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO UPDATE
              SET status='active',version=memberships.version+1
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
        conn.execute(
            text("UPDATE users SET status='active',version=version+1 WHERE id=:user"),
            {"user": db.b.u},
        )
    task_id, _, _, draft = create(db, account_changes={"authorized_by": db.b.u})
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION u2_r1_pause_user_confirm() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.input_snapshot->'plan'->>'status'='confirmed' THEN
                    PERFORM pg_advisory_xact_lock(9261024);
                END IF;
                RETURN NEW;
            END $$
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER u2_r1_pause_user_confirm BEFORE UPDATE ON research_runs
            FOR EACH ROW EXECUTE FUNCTION u2_r1_pause_user_confirm()
            """)
        )
    try:
        with db.owner.connect() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
            blocker.execute(text("SELECT pg_advisory_lock(9261024)"))
            confirming = pool.submit(
                decide_model_plan,
                db.app,
                db.a.context,
                task_id,
                1,
                draft["digest"],
                "confirmed",
                synthetic_config(),
            )
            revocation = None
            try:
                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline:
                    if blocker.scalar(
                        text("""
                        SELECT EXISTS(
                            SELECT 1 FROM pg_locks
                            WHERE locktype='advisory' AND objid=9261024 AND NOT granted)
                        """)
                    ):
                        break
                    time.sleep(0.01)
                else:
                    pytest.fail("confirmation did not reach the post-authorization barrier")
                try:
                    with db.owner.begin() as conn:
                        conn.execute(text("SET LOCAL lock_timeout='400ms'"))
                        conn.execute(
                            text("""
                            UPDATE users SET status='disabled',version=version+1
                            WHERE id=:user
                            """),
                            {"user": db.b.u},
                        )
                    revocation = "committed"
                except DBAPIError as exc:
                    revocation = exc.orig.sqlstate
            finally:
                blocker.execute(text("SELECT pg_advisory_unlock(9261024)"))
            result = confirming.result(timeout=5)
            assert result["plan_status"] == "confirmed"
            assert revocation == "55P03"
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER u2_r1_pause_user_confirm ON research_runs"))
            conn.execute(text("DROP FUNCTION u2_r1_pause_user_confirm()"))
            conn.execute(
                text("UPDATE users SET status='active',version=version+1 WHERE id=:user"),
                {"user": db.b.u},
            )


def test_revocation_that_wins_before_confirmation_rejects_without_writes(db):
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO memberships(id,workspace_id,user_id,role)
            VALUES (:id,:workspace,:user,'member')
            ON CONFLICT (workspace_id,user_id) DO UPDATE
              SET status='active',version=memberships.version+1
            """),
            {"id": uuid4(), "workspace": db.a.w, "user": db.b.u},
        )
        conn.execute(
            text("UPDATE users SET status='active',version=version+1 WHERE id=:user"),
            {"user": db.b.u},
        )
    try:
        membership_task, _, _, membership_draft = create(
            db, account_changes={"authorized_by": db.b.u}
        )
        with db.owner.begin() as conn:
            conn.execute(
                text("""
                UPDATE memberships SET status='revoked',version=version+1
                WHERE workspace_id=:workspace AND user_id=:user
                """),
                {"workspace": db.a.w, "user": db.b.u},
            )
        with pytest.raises(ResearchTaskError, match="plan_authorization_denied"):
            decide_model_plan(
                db.app,
                db.a.context,
                membership_task,
                membership_draft["revision"],
                membership_draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        assert model_counts(db, membership_task) == (0, 0, 0, 0, 0, 0)
        with db.owner.begin() as conn:
            conn.execute(
                text("""
                UPDATE memberships SET status='active',version=version+1
                WHERE workspace_id=:workspace AND user_id=:user
                """),
                {"workspace": db.a.w, "user": db.b.u},
            )
        user_task, _, _, user_draft = create(db, account_changes={"authorized_by": db.b.u})
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE users SET status='disabled',version=version+1 WHERE id=:user"),
                {"user": db.b.u},
            )
        with pytest.raises(ResearchTaskError, match="plan_authorization_denied"):
            decide_model_plan(
                db.app,
                db.a.context,
                user_task,
                user_draft["revision"],
                user_draft["digest"],
                "confirmed",
                synthetic_config(),
            )
        assert model_counts(db, user_task) == (0, 0, 0, 0, 0, 0)
    finally:
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE users SET status='active',version=version+1 WHERE id=:user"),
                {"user": db.b.u},
            )
            conn.execute(
                text("""
                UPDATE memberships SET status='active',version=version+1
                WHERE workspace_id=:workspace AND user_id=:user
                """),
                {"workspace": db.a.w, "user": db.b.u},
            )


def test_upgrade_from_0016_preserves_existing_confirmed_group(db):
    admin = os.getenv("db_test_admin_url")
    password = os.getenv("db_test_app_password")
    assert admin and password
    admin_url = make_url(admin).set(drivername="postgresql+psycopg")
    database = "cr_u2_0016_upgrade_" + uuid4().hex[:10]
    provisioner = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
        owner_url = admin_url.set(database=database)
        owner = create_engine(owner_url, hide_parameters=True)
        app = create_engine(
            owner_url.set(username="cr_app", password=password),
            pool_size=2,
            max_overflow=0,
            hide_parameters=True,
        )
        try:
            with owner.begin() as conn:
                migration(conn, "0016_model_plan_consent")
                workspace_id, user_id = uuid4(), uuid4()
                conn.execute(
                    text("""
                    INSERT INTO users(id,issuer,external_subject)
                    VALUES (:user,'https://synthetic.invalid',:subject)
                    """),
                    {"user": user_id, "subject": str(user_id)},
                )
                conn.execute(
                    text("INSERT INTO workspaces(id,name) VALUES (:workspace,'synthetic')"),
                    {"workspace": workspace_id},
                )
                conn.execute(
                    text("""
                    INSERT INTO memberships(id,workspace_id,user_id,role)
                    VALUES (:id,:workspace,:user,'owner')
                    """),
                    {"id": uuid4(), "workspace": workspace_id, "user": user_id},
                )
                now = datetime.now(UTC)
                account_id = uuid4()
                pricing = {
                    "input_ceiling": 1000,
                    "output_ceiling": 4096,
                    "input_rate_micro": 2_000_000,
                    "output_rate_micro": 4_000_000,
                    "fixed_micro": 0,
                    "rounding": "ceil_total_v1",
                    "bounds_evidence_sha256": "d" * 64,
                }
                conn.execute(
                    text("""
                    INSERT INTO model_budget_accounts(
                        workspace_id,id,authorization_version,owner_actor_id,authorized_by,
                        authorization_evidence_sha256,provider,model,currency,pricing_version,
                        pricing_json,pricing_sha256,enabled,valid_from,expires_at,authorized_at,
                        request_limit,input_token_limit,output_token_limit,cost_limit_micro)
                    VALUES (:workspace,:account,:authorization_version,:owner,:owner,
                        :evidence,'deepseek','deepseek-flash','CNY',:pricing_version,
                        CAST(:pricing AS jsonb),:pricing_sha,true,
                        :valid_from,:expires_at,:authorized_at,1,1000,4096,10000)
                    """),
                    {
                        "workspace": workspace_id,
                        "account": account_id,
                        "authorization_version": uuid4().hex,
                        "owner": user_id,
                        "evidence": "e" * 64,
                        "pricing_version": uuid4().hex,
                        "pricing": json.dumps(pricing),
                        "pricing_sha": canonical_sha256(pricing),
                        "valid_from": now - timedelta(days=1),
                        "expires_at": now + timedelta(days=1),
                        "authorized_at": now,
                    },
                )
            request = ProfileInput.model_validate(
                {
                    "goal": "0016历史计划",
                    "profile": [{"statement": "合成事实", "evidence_status": "insufficient"}],
                    "job": {"title": "合成岗位", "text": "合成岗位描述"},
                    "source_urls": [
                        "https://raw.githubusercontent.com/langchain-ai/langgraph/"
                        + "a" * 40
                        + "/README.md"
                    ],
                }
            )
            with owner.connect() as conn:
                account = dict(
                    conn.execute(
                        text("SELECT * FROM model_budget_accounts WHERE id=:id"),
                        {"id": account_id},
                    )
                    .mappings()
                    .one()
                )
            consent = assemble_consent(account, synthetic_config(), quota())
            snapshot = ModelPlanSnapshot(
                schema_version="profile-plan-v2",
                request=request,
                plan=ModelPlanRevision(
                    revision=1,
                    status="pending_confirmation",
                    content=generate_plan(request),
                    model_consent=consent,
                ),
            )
            task_id, run_id = uuid4(), uuid4()
            identity = WorkspaceContext(workspace_id, user_id)
            with historical_transactions(app, "0016_model_plan_consent"):
                with workspace_session(app, identity) as session:
                    session.execute(
                        text("""
                        INSERT INTO research_tasks(
                            workspace_id,id,owner_id,goal,status)
                        VALUES (:workspace,:task,:user,:goal,'waiting_user')
                        """),
                        {
                            "workspace": workspace_id,
                            "task": task_id,
                            "user": user_id,
                            "goal": request.goal,
                        },
                    )
                    session.execute(
                        text("""
                        INSERT INTO research_runs(
                            workspace_id,id,task_id,generation,status,graph_version,
                            input_snapshot,budget)
                        VALUES (:workspace,:run,:task,1,'waiting_user','research-v1',
                            CAST(:snapshot AS jsonb),CAST(:budget AS jsonb))
                        """),
                        {
                            "workspace": workspace_id,
                            "run": run_id,
                            "task": task_id,
                            "snapshot": snapshot.model_dump_json(),
                            "budget": snapshot.plan.content.budget.model_dump_json(),
                        },
                    )
                    session.execute(
                        text("""
                        UPDATE research_tasks SET current_run_id=:run
                        WHERE workspace_id=:workspace AND id=:task
                        """),
                        {"workspace": workspace_id, "run": run_id, "task": task_id},
                    )
                    session.execute(
                        text("""
                        INSERT INTO research_task_events(
                            workspace_id,task_id,seq,run_id,event_type,payload)
                        VALUES (:workspace,:task,1,:run,'plan_pending_confirmation',
                            jsonb_build_object('task_id',CAST(:task AS uuid),
                                'run_id',CAST(:run AS uuid),'plan_revision',1,
                                'plan_digest',CAST(:digest AS text),
                                'status','pending_confirmation'))
                        """),
                        {
                            "workspace": workspace_id,
                            "task": task_id,
                            "run": run_id,
                            "digest": model_plan_digest(snapshot),
                        },
                    )
                    session.execute(
                        text("""
                        SELECT cr_model_confirm_plan(
                            :task,1,:digest,'confirmed',CAST(:config AS jsonb))
                        """),
                        {
                            "task": task_id,
                            "digest": model_plan_digest(snapshot),
                            "config": json.dumps(synthetic_config().model_dump(mode="json")),
                        },
                    )
            with owner.begin() as conn:
                assert (
                    conn.scalar(text("SELECT version_num FROM alembic_version"))
                    == "0016_model_plan_consent"
                )
                migration(conn)
                assert (
                    conn.scalar(text("SELECT version_num FROM alembic_version"))
                    == BASELINE_REVISION
                )
                assert tuple(
                    conn.execute(
                        text("""
                        SELECT t.model_ledger_required,r.model_ledger_required,
                            (SELECT count(*) FROM model_run_consents c
                             WHERE c.task_id=t.id),
                            (SELECT count(*) FROM research_outbox_events o
                             WHERE o.task_id=t.id)
                        FROM research_tasks t JOIN research_runs r
                          ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
                        WHERE t.id=:task
                        """),
                        {"task": task_id},
                    ).one()
                ) == (True, True, 1, 1)
            assert database_health(app)["migration"] == BASELINE_REVISION
        finally:
            app.dispose()
            owner.dispose()
    finally:
        provisioner.dispose()
