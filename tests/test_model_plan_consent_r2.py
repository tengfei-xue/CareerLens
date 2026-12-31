"""Formal G1-A-U2-R2 regressions for account-contained consent windows."""

import copy
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.research.model_plans import decide_model_plan
from cr_core.research.tasks import ResearchTaskError
from cr_core.tenancy import workspace_session
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_plan_consent import create, model_counts
from test_model_planning import synthetic_config

pytestmark = pytest.mark.integration

HEAD = BASELINE_REVISION


def boundary(value, delta):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (parsed + timedelta(days=delta)).isoformat(timespec="seconds").replace("+00:00", "Z")


def prepare_window(db, task_id, draft, *, valid_from, expires_at):
    document = copy.deepcopy(draft["snapshot"])
    consent = document["plan"]["model_consent"]
    consent["valid_from"] = valid_from
    consent["expires_at"] = expires_at
    document["plan"]["revision"] = 2
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("""
            UPDATE research_runs SET input_snapshot=CAST(:snapshot AS jsonb)
            WHERE workspace_id=:workspace AND id=:run
            """),
            {
                "snapshot": json.dumps(document, ensure_ascii=False),
                "workspace": db.a.w,
                "run": draft["run_id"],
            },
        )
        digest = session.scalar(
            text("""
            SELECT cr_model_plan_digest(input_snapshot) FROM research_runs
            WHERE workspace_id=:workspace AND id=:run
            """),
            {"workspace": db.a.w, "run": draft["run_id"]},
        )
        session.execute(
            text("""
            INSERT INTO research_task_events(
                workspace_id,task_id,seq,run_id,event_type,payload)
            SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,
                'plan_pending_confirmation',
                jsonb_build_object('task_id',CAST(:task AS uuid),
                    'run_id',CAST(:run AS uuid),'plan_revision',2,
                    'plan_digest',CAST(:digest AS text),
                    'status','pending_confirmation')
            FROM research_task_events
            WHERE workspace_id=:workspace AND task_id=:task
            """),
            {
                "workspace": db.a.w,
                "task": task_id,
                "run": draft["run_id"],
                "digest": digest,
            },
        )
    return digest


def confirm_sql(db, task_id, revision, digest):
    with workspace_session(db.app, db.a.context) as session:
        return session.scalar(
            text("""
            SELECT cr_model_confirm_plan(
                :task,:revision,:digest,'confirmed',CAST(:config AS jsonb))
            """),
            {
                "task": task_id,
                "revision": revision,
                "digest": digest,
                "config": json.dumps(synthetic_config().model_dump(mode="json")),
            },
        )


def plan_state(db, task_id):
    with db.owner.connect() as conn:
        return conn.execute(
            text("""
            SELECT t.status,t.model_ledger_required,r.status,
                r.model_ledger_required,r.graph_version,
                r.input_snapshot->'plan'->>'status',
                (r.input_snapshot->'plan'->>'revision')::integer
            FROM research_tasks t JOIN research_runs r
              ON r.workspace_id=t.workspace_id AND r.id=t.current_run_id
            WHERE t.id=:task
            """),
            {"task": task_id},
        ).one()


@pytest.mark.parametrize(
    ("field", "delta"),
    [("valid_from", -2), ("expires_at", 2)],
)
def test_sql_confirmation_rejects_consent_window_expansion(db, field, delta):
    task_id, _, _, draft = create(db)
    consent = draft["snapshot"]["plan"]["model_consent"]
    values = {
        "valid_from": consent["valid_from"],
        "expires_at": consent["expires_at"],
    }
    values[field] = boundary(values[field], delta)
    digest = prepare_window(
        db,
        task_id,
        draft,
        valid_from=values["valid_from"],
        expires_at=values["expires_at"],
    )
    with pytest.raises(DBAPIError) as error:
        confirm_sql(db, task_id, 2, digest)
    assert error.value.orig.sqlstate == "42501"
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)
    assert plan_state(db, task_id) == (
        "waiting_user",
        False,
        "waiting_user",
        False,
        "research-v1",
        "pending_confirmation",
        2,
    )


def test_consent_window_equal_to_account_boundary_is_accepted(db):
    base = datetime.now(UTC).replace(microsecond=0)
    valid_from = base - timedelta(days=1)
    expires_at = base + timedelta(days=1)
    task_id, _, _, draft = create(
        db,
        account_changes={
            "valid_from": valid_from,
            "expires_at": expires_at,
            "authorized_at": base,
        },
    )
    consent = draft["snapshot"]["plan"]["model_consent"]
    assert consent["valid_from"] == valid_from.isoformat(timespec="seconds").replace("+00:00", "Z")
    assert consent["expires_at"] == expires_at.isoformat(timespec="seconds").replace("+00:00", "Z")
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    assert confirmed["plan_status"] == "confirmed"
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)
    with db.owner.connect() as conn:
        stored = conn.execute(
            text("""
            SELECT valid_from,expires_at FROM model_run_consents WHERE task_id=:task
            """),
            {"task": task_id},
        ).one()
    assert stored == (valid_from, expires_at)


def test_microsecond_account_window_narrows_consent_and_is_accepted(db):
    base = datetime.now(UTC).replace(microsecond=400000)
    valid_from = base - timedelta(days=1)
    expires_at = base + timedelta(days=1)
    task_id, _, _, draft = create(
        db,
        account_changes={
            "valid_from": valid_from,
            "expires_at": expires_at,
            "authorized_at": base,
        },
    )
    consent = draft["snapshot"]["plan"]["model_consent"]
    consent_start = datetime.fromisoformat(consent["valid_from"].replace("Z", "+00:00"))
    consent_end = datetime.fromisoformat(consent["expires_at"].replace("Z", "+00:00"))
    assert valid_from < consent_start < consent_end < expires_at
    assert consent_start.microsecond == consent_end.microsecond == 0
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    assert confirmed["plan_status"] == "confirmed"
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)
    with db.owner.connect() as conn:
        stored = conn.execute(
            text("""
            SELECT c.valid_from,c.expires_at,a.valid_from,a.expires_at
            FROM model_run_consents c JOIN model_budget_accounts a
              ON a.workspace_id=c.workspace_id AND a.id=c.account_id
            WHERE c.task_id=:task
            """),
            {"task": task_id},
        ).one()
    assert stored == (consent_start, consent_end, valid_from, expires_at)


def test_rejection_still_works_when_consent_window_is_outside_account(db):
    task_id, _, _, draft = create(db)
    consent = draft["snapshot"]["plan"]["model_consent"]
    digest = prepare_window(
        db,
        task_id,
        draft,
        valid_from=consent["valid_from"],
        expires_at=boundary(consent["expires_at"], 2),
    )
    rejected = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        2,
        digest,
        "rejected",
        None,
    )
    assert rejected["plan_status"] == "rejected"
    assert rejected["task_status"] == rejected["run_status"] == "cancelled"
    assert model_counts(db, task_id) == (0, 0, 0, 0, 0, 0)


def test_expired_account_is_rechecked_at_commit_boundary(db):
    now = datetime.now(UTC)
    task_id, _, _, draft = create(
        db,
        account_changes={
            "valid_from": (now - timedelta(minutes=1)).replace(microsecond=0),
            "expires_at": (now + timedelta(seconds=6)).replace(microsecond=0),
            "authorized_at": now,
        },
    )
    engine = create_engine(db.app.url, hide_parameters=True)
    with db.owner.begin() as conn:
        conn.execute(
            text("""
            CREATE FUNCTION public.zz_u2_r2_delay_commit() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                PERFORM pg_sleep(6.5);
                RETURN NEW;
            END $$;
            """)
        )
        conn.execute(
            text("""
            CREATE TRIGGER zz_u2_r2_delay_commit BEFORE INSERT ON research_outbox_events
            FOR EACH ROW EXECUTE FUNCTION public.zz_u2_r2_delay_commit()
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
        assert plan_state(db, task_id) == (
            "waiting_user",
            False,
            "waiting_user",
            False,
            "research-v1",
            "pending_confirmation",
            1,
        )
    finally:
        engine.dispose()
        with db.owner.begin() as conn:
            conn.execute(text("DROP TRIGGER zz_u2_r2_delay_commit ON research_outbox_events"))
            conn.execute(text("DROP FUNCTION zz_u2_r2_delay_commit()"))


def test_confirmed_repeat_is_idempotent_after_account_expiry_and_history_readable(db):
    now = datetime.now(UTC)
    task_id, _, _, draft = create(
        db,
        account_changes={
            "valid_from": (now - timedelta(minutes=1)).replace(microsecond=0),
            "expires_at": (now + timedelta(seconds=5)).replace(microsecond=0),
            "authorized_at": now,
        },
    )
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    time.sleep(5.5)
    assert (
        decide_model_plan(
            db.app,
            db.a.context,
            task_id,
            draft["revision"],
            draft["digest"],
            "confirmed",
            synthetic_config(),
        )
        == confirmed
    )
    assert model_counts(db, task_id) == (1, 1, 1, 0, 0, 0)
    with workspace_session(db.app, db.a.context) as session:
        history = session.execute(
            text("""
            SELECT plan_revision,plan_digest,valid_from,expires_at
            FROM model_run_consents WHERE task_id=:task
            """),
            {"task": task_id},
        ).one()
    assert history[0] == draft["revision"]
    assert history[1] == draft["digest"]


def test_readiness_requires_0018_not_0017(db):
    with db.owner.begin() as conn:
        original = conn.scalar(text("SELECT version_num FROM alembic_version"))
        assert original == BASELINE_REVISION == HEAD
        conn.execute(
            text("UPDATE alembic_version SET version_num=:head"),
            {"head": "0017_model_consent_hardening"},
        )
    try:
        with db.app.connect() as conn:
            assert conn.scalar(text("SELECT public.cr_model_consent_ready()")) is False
        with pytest.raises(RuntimeError):
            database_health(db.app)
    finally:
        with db.owner.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num=:head"), {"head": original})


def test_confirm_function_owner_and_grants_are_restored(db):
    signature = "public.cr_model_confirm_plan(uuid,integer,text,text,jsonb)"
    with db.owner.connect() as conn:
        row = conn.execute(
            text("""
            SELECT proowner::regrole::text,prosecdef,
                EXISTS (
                    SELECT 1 FROM aclexplode(coalesce(proacl,acldefault('f',proowner))) a
                    WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
            FROM pg_proc WHERE oid=CAST(:signature AS regprocedure)
            """),
            {"signature": signature},
        ).one()
        assert row == ("cr_model_consent_executor", True, False)
        assert conn.scalar(
            text(
                "SELECT has_function_privilege('cr_app',CAST(:signature AS regprocedure),'EXECUTE')"
            ),
            {"signature": signature},
        )
        assert conn.scalar(text("SELECT public.cr_model_consent_ready()")) is True
