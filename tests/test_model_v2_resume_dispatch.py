"""D2 recovery dispatch on real, disposable PostgreSQL; no broker or model calls."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.config import Settings
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.research.model_recovery import stop_model_publish_for_evidence
from cr_core.research.model_resume import resume_model_publish
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    claim_outbox,
    claim_run,
    converge_expired_controlled_runs,
    create_task,
    dispatch_one,
    fail_expired_run,
    get_task,
    mark_run_finished,
    release_outbox,
    request_cancel,
    request_pause,
    resume_task,
    retry_failed_task,
    submit_outbox,
)
from cr_core.tenancy import WorkspaceContext, workspace_session
from historical_transactions import historical_transactions
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_model_graph_adapter import confirmed_run
from test_model_v2_publish_errors import invoke_publish, succeeded_unpublished_run
from test_model_v2_publish_race import sealed_source
from test_model_v2_recovery import unknown_v2_run
from test_model_v2_recovery_denial import set_source_status
from test_model_v2_recovery_stop import preserved, state

pytestmark = pytest.mark.integration


def stopped_run(db):
    run, prepared, transport = succeeded_unpublished_run(db)
    stop_model_publish_for_evidence(db.app, db.a.context, run.lease)
    return run, prepared, transport


def resume(db, run, key):
    from cr_core.research.model_resume import resume_model_publish

    return resume_model_publish(db.app, db.a.context, run.task_id, run.run_id, key)


def test_resume_key_survives_committed_response_loss_and_worker_claim(db):
    run, _, _ = stopped_run(db)
    key = uuid4().hex
    first = resume(db, run, key)
    assert first["resume_no"] == 1
    claim_run(db.app, db.a.context, run.run_id, "resumed-worker", expected_resume_no=1)
    assert resume(db, run, key) == first
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, run.run_id, "old-initial-message")


@pytest.mark.parametrize("table", ["research_runs", "research_tasks"])
def test_cr_app_cannot_bypass_resume_dispatch_with_queued_update(db, table):
    run, _, _ = stopped_run(db)
    before = state(db, run), preserved(db, run)
    with pytest.raises(DBAPIError) as caught:
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(f"UPDATE {table} SET status='queued' WHERE id=:id"),
                {"id": run.run_id if table == "research_runs" else run.task_id},
            )
    assert caught.value.orig.sqlstate == "42501"
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.parametrize("clear_reason_first", [False, True])
def test_stopped_run_cannot_use_paused_to_resume_and_claim_old_message(db, clear_reason_first):
    """Execute the complete exploit if SQL permits its first step."""
    run, _, _ = stopped_run(db)
    before = state(db, run), preserved(db, run)
    with pytest.raises(DBAPIError) as caught:
        if clear_reason_first:
            with workspace_session(db.app, db.a.context) as session:
                session.execute(
                    text("UPDATE research_runs SET error_code=NULL WHERE id=:r"), {"r": run.run_id}
                )
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text("UPDATE research_runs SET status='paused' WHERE id=:r"), {"r": run.run_id}
            )
            session.execute(
                text("UPDATE research_tasks SET status='paused' WHERE id=:t"), {"t": run.task_id}
            )
        resume_task(db.app, db.a.context, run.task_id)
        # Before the fix this obtains a new lease with no key, no generation
        # increase and no recovery outbox: the old five-field message works.
        lease = claim_run(db.app, db.a.context, run.run_id, "bypass-old-message")
        assert lease.fencing_token > run.lease.fencing_token
        assert state(db, run)[1]["resume_no"] == 0
        assert len(resume_rows(db, run)) == 1
    assert caught.value.orig.sqlstate == "42501"
    assert (state(db, run), preserved(db, run)) == before
    assert resume(db, run, uuid4().hex)["resume_no"] == 1
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, run.run_id, "old-message-after-authorized-resume")


@pytest.mark.parametrize("table", ["research_runs", "research_tasks"])
@pytest.mark.parametrize(
    "target", ["paused", "waiting_user", "running", "reconciling", "failed", "cancelled"]
)
def test_stopped_state_cannot_be_relabelled_by_cr_app(db, table, target):
    run, _, _ = stopped_run(db)
    before = state(db, run), preserved(db, run)
    extra = (
        ",lease_owner='bypass',lease_until=now()+interval '1 minute'"
        if table == "research_runs" and target == "running"
        else ""
    )
    with pytest.raises(DBAPIError) as caught:
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(f"UPDATE {table} SET status=:target{extra} WHERE id=:id"),
                {"target": target, "id": run.run_id if table == "research_runs" else run.task_id},
            )
    assert caught.value.orig.sqlstate == "42501"
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.parametrize(
    "control,code", [(request_cancel, "task_cancelled"), (request_pause, "task_paused")]
)
def test_stopped_run_retains_control_requests_and_rejects_stale_terminal_lease(db, control, code):
    run, _, _ = stopped_run(db)
    immutable = preserved(db, run), state(db, run)[1]
    control(db.app, db.a.context, run.task_id)
    after = state(db, run)
    assert after[0]["cancel_requested" if control is request_cancel else "pause_requested"] is True
    assert after[0]["status"] == after[1]["status"] == "retry_wait"
    assert (preserved(db, run), after[1]) == immutable
    with pytest.raises(ResearchTaskError, match=code):
        resume(db, run, uuid4().hex)
    with pytest.raises(FencedRunError):
        mark_run_finished(db.app, db.a.context, run.lease, "failed", "stale-terminal")
    assert fail_expired_run(db.app, db.a.context, run.run_id) is False
    assert state(db, run) == after


def test_normal_v2_paused_run_still_resumes_without_key(db):
    run, _, _ = succeeded_unpublished_run(db)
    mark_run_finished(db.app, db.a.context, run.lease, "paused", "task_paused")
    resume_task(db.app, db.a.context, run.task_id)
    assert (
        claim_run(db.app, db.a.context, run.run_id, "normal-paused", expected_delivery_no=1).run_id
        == run.run_id
    )
    with db.owner.connect() as connection:
        events = connection.execute(
            text(
                "SELECT event_type,resume_no,delivery_no FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY created_at,id"
            ),
            {"run": run.run_id},
        ).all()
    assert [tuple(event) for event in events] == [
        ("research.run", 0, 0),
        ("research.run.delivery", 0, 1),
    ]
    assert state(db, run)[1]["resume_no"] == 0


def test_schema_has_persistent_resume_generation(db):
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name='research_runs' AND column_name='resume_no'"
                )
            )
            == 1
        )


def ledger(db, run):
    return {
        k: v
        for k, v in preserved(db, run).items()
        if k not in {"research_outbox_events", "model_report_publications", "research_reports"}
    }


def resume_rows(db, run):
    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT id,resume_no,resume_key,resume_actor_id,payload,published_at "
                "FROM research_outbox_events WHERE run_id=:r "
                "ORDER BY resume_no"
            ),
            {"r": run.run_id},
        ).all()


def test_two_cycles_reuse_result_preserve_initial_history_and_fence_old_messages(db):
    run, prepared, transport = stopped_run(db)
    before = ledger(db, run)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE run_id=:r AND event_type='research.run' AND published_at IS NULL"
            ),
            {"r": run.run_id},
        )
    original = resume_rows(db, run)[0]
    first = resume(db, run, uuid4().hex)
    one = claim_run(db.app, db.a.context, run.run_id, "cycle-one", expected_resume_no=1)
    _, source_id = sealed_source(db, run)
    set_source_status(db, source_id, "disabled")
    run.lease = one
    with pytest.raises(DBAPIError) as denied:
        invoke_publish(db, run, prepared.operation_id)
    assert denied.value.orig.sqlstate == "42501"
    assert denied.value.orig.diag.message_primary == "model publish evidence unavailable"
    stop_model_publish_for_evidence(db.app, db.a.context, one)
    second = resume(db, run, uuid4().hex)
    assert second["resume_no"] == 2 and second["event_id"] != first["event_id"]
    before_claim = state(db, run)
    for old in (0, 1):
        with pytest.raises(FencedRunError):
            claim_run(db.app, db.a.context, run.run_id, "stale-message", expected_resume_no=old)
        assert state(db, run) == before_claim
    run.lease = claim_run(db.app, db.a.context, run.run_id, "cycle-two", expected_resume_no=2)
    set_source_status(db, source_id, "active")
    invoke_publish(db, run, prepared.operation_id)
    assert ledger(db, run) == before
    assert resume_rows(db, run)[0] == original
    assert transport.posts == 1
    assert state(db, run)[1]["status"] == "succeeded"


def test_key_conflict_across_runs_and_response_retry_after_claim(db):
    a, _, _ = stopped_run(db)
    b, _, _ = stopped_run(db)
    key = uuid4().hex
    first = resume(db, a, key)
    before = state(db, b), preserved(db, b)
    with pytest.raises(ResearchTaskError, match="resume_key_conflict"):
        resume(db, b, key)
    assert (state(db, b), preserved(db, b)) == before
    assert resume(db, a, key) == first


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_resume_serializes_one_transition(db, same_key):
    run, _, _ = stopped_run(db)
    keys = [uuid4().hex, uuid4().hex]
    if same_key:
        keys[1] = keys[0]
    engine = create_engine(db.app.url, hide_parameters=True, pool_size=2, max_overflow=0)

    def call(key):
        try:
            return resume_model_publish(engine, db.a.context, run.task_id, run.run_id, key)
        except ResearchTaskError as exc:
            return exc.code

    before = ledger(db, run)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(call, keys))
    finally:
        engine.dispose()
    success = [v for v in values if isinstance(v, dict)]
    assert len(success) == (2 if same_key else 1)
    if same_key:
        assert success[0] == success[1]
    else:
        assert "model_publish_not_eligible" in values
    assert len(resume_rows(db, run)) == 2
    assert state(db, run)[1]["resume_no"] == 1
    assert ledger(db, run) == before


@pytest.mark.parametrize("other", ["member", "workspace"])
def test_owner_and_workspace_isolation(db, other):
    run, _, _ = stopped_run(db)
    if other == "member":
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) "
                    "VALUES (:id,:w,:u,'member')"
                ),
                {"id": uuid4(), "w": db.a.w, "u": db.b.u},
            )
        identity = WorkspaceContext(db.a.w, db.b.u)
    else:
        identity = db.b.context
    before = state(db, run), preserved(db, run)
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        resume_model_publish(db.app, identity, run.task_id, run.run_id, uuid4().hex)
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.parametrize("principal", ["membership", "user", "workspace"])
def test_same_key_retry_rechecks_active_principal(db, principal):
    run, _, _ = stopped_run(db)
    key = uuid4().hex
    resume(db, run, key)
    before = state(db, run), preserved(db, run)
    table, predicate, inactive = {
        "membership": ("memberships", "workspace_id=:w AND user_id=:u", "revoked"),
        "user": ("users", "id=:u", "disabled"),
        "workspace": ("workspaces", "id=:w", "disabled"),
    }[principal]
    sql = text(f"UPDATE {table} SET status=:status WHERE {predicate}")
    with db.owner.begin() as conn:
        conn.execute(sql, {"w": db.a.w, "u": db.a.u, "status": inactive})
    try:
        with pytest.raises(PermissionError):
            resume(db, run, key)
    finally:
        with db.owner.begin() as conn:
            conn.execute(sql, {"w": db.a.w, "u": db.a.u, "status": "active"})
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.parametrize("bad_key", [None, "", " ", "a" * 129, 7])
def test_invalid_key_has_no_effect(db, bad_key):
    run, _, _ = stopped_run(db)
    before = state(db, run), preserved(db, run)
    with pytest.raises(ResearchTaskError, match="invalid_resume_key"):
        resume(db, run, bad_key)
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.parametrize(
    "condition", ["cancel", "pause", "prepared", "unknown", "published", "current_run"]
)
def test_ineligible_or_controlled_run_is_unchanged(db, condition):
    if condition == "prepared":
        run = confirmed_run(db)
    elif condition == "unknown":
        run, _ = unknown_v2_run(db)
    elif condition == "published":
        run, prepared, _ = succeeded_unpublished_run(db)
        invoke_publish(db, run, prepared.operation_id)
    else:
        run, _, _ = stopped_run(db)
    if condition in {"cancel", "pause"}:
        with workspace_session(db.app, db.a.context) as session:
            field = "cancel_requested" if condition == "cancel" else "pause_requested"
            session.execute(
                text(f"UPDATE research_tasks SET {field}=true WHERE id=:id"), {"id": run.task_id}
            )
    before = state(db, run), preserved(db, run)
    task = uuid4() if condition == "current_run" else run.task_id
    expected = {
        "cancel": "task_cancelled",
        "pause": "task_paused",
        "current_run": "task_not_found",
    }.get(condition, "model_publish_not_eligible")
    with pytest.raises(ResearchTaskError, match=expected):
        resume_model_publish(db.app, db.a.context, task, run.run_id, uuid4().hex)
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.parametrize("legacy", [False, True])
def test_cr_app_cannot_directly_insert_recovery_even_for_legacy(db, legacy):
    if legacy:
        run = create_task(db.app, db.a.context, "synthetic legacy resume outbox denial")
    else:
        run, _, _ = stopped_run(db)
    with pytest.raises(DBAPIError) as caught:
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(
                    "INSERT INTO research_outbox_events(id,workspace_id,task_id,run_id,event_type,payload,"
                    "resume_no,resume_key,resume_actor_id) VALUES (:id,:w,:t,:r,'research.run.resume',"
                    "jsonb_build_object('workspace_id',CAST(:w AS uuid),'actor_id',CAST(:u AS uuid),"
                    "'task_id',CAST(:t AS uuid),'run_id',CAST(:r AS uuid),'generation',1,'resume_no',1),1,:key,:u)"
                ),
                {
                    "id": uuid4(),
                    "w": db.a.w,
                    "t": run.task_id,
                    "r": run.run_id,
                    "u": db.a.u,
                    "key": uuid4().hex,
                },
            )
    assert caught.value.orig.sqlstate == "42501"


def test_resume_task_requires_stable_key_and_legacy_pause_still_resumes(db):
    from cr_core.research.activity import list_task_activity

    run, _, _ = stopped_run(db)
    with pytest.raises(ResearchTaskError, match="resume_key_required"):
        resume_task(db.app, db.a.context, run.task_id)
    key = uuid4().hex
    resume_task(db.app, db.a.context, run.task_id, resume_key=key)
    original = resume_rows(db, run)
    claim_run(db.app, db.a.context, run.run_id, "wrapper-retry", expected_resume_no=1)
    resume_task(db.app, db.a.context, run.task_id, resume_key=key)
    assert resume_rows(db, run) == original
    assert len(resume_rows(db, run)) == 2
    activity = list_task_activity(db.app, db.a.context, run.task_id)
    kinds = [item["event_type"] for item in activity["items"]]
    assert kinds.count("model_publish_resumed") == 1
    assert "model_operation_state" not in kinds
    legacy = create_task(db.app, db.a.context, "synthetic legacy resume regression")
    lease = claim_run(db.app, db.a.context, legacy.run_id, "legacy-pause")
    mark_run_finished(db.app, db.a.context, lease, "paused", "task_paused")
    resume_task(db.app, db.a.context, legacy.task_id)
    assert claim_run(db.app, db.a.context, legacy.run_id, "legacy-resumed", expected_delivery_no=1)


def test_deferred_pairing_rejects_missing_task_event_and_rolls_back(db):
    """Test admin assumes the restricted role to attempt an incomplete transaction.

    cr_app cannot SET ROLE. No guards are disabled or replaced; the real deferred
    validator must reject a resume outbox without its matching task event.
    """
    run, _, _ = stopped_run(db)
    before = state(db, run), preserved(db, run)
    with pytest.raises(DBAPIError) as caught:
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "SELECT set_config('cr.workspace_id',:w,true),set_config('cr.actor_id',:u,true)"
                ),
                {"w": str(db.a.w), "u": str(db.a.u)},
            )
            conn.exec_driver_sql("SET LOCAL ROLE cr_model_resume_executor")
            conn.execute(
                text(
                    "UPDATE research_runs SET status='queued',resume_no=1,finished_at=NULL,error_code=NULL WHERE id=:r"
                ),
                {"r": run.run_id},
            )
            conn.execute(
                text(
                    "UPDATE research_tasks SET status='queued',version=version+1,updated_at=now() WHERE id=:t"
                ),
                {"t": run.task_id},
            )
            conn.execute(
                text(
                    "INSERT INTO research_outbox_events(id,workspace_id,task_id,run_id,event_type,payload,"
                    "resume_no,resume_key,resume_actor_id) VALUES (:id,:w,:t,:r,'research.run.resume',"
                    "jsonb_build_object('workspace_id',CAST(:w AS uuid),'actor_id',CAST(:u AS uuid),"
                    "'task_id',CAST(:t AS uuid),'run_id',CAST(:r AS uuid),'generation',1,'resume_no',1),1,:key,:u)"
                ),
                {
                    "id": uuid4(),
                    "w": db.a.w,
                    "t": run.task_id,
                    "r": run.run_id,
                    "u": db.a.u,
                    "key": uuid4().hex,
                },
            )
            conn.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
    assert caught.value.orig.sqlstate == "23514"
    assert caught.value.orig.diag.message_primary == "model resume history mismatch"
    assert (state(db, run), preserved(db, run)) == before


def test_response_boundary_failure_rolls_back_entire_resume(db):
    """SQLAlchemy injection after real function execution, before outer commit."""
    run, _, _ = stopped_run(db)
    before = state(db, run), preserved(db, run)

    def fail_response(conn, cursor, statement, parameters, context, executemany):
        if "SELECT public.cr_model_resume_publish_run" in statement:
            raise RuntimeError("synthetic response before commit")

    event.listen(db.app, "after_cursor_execute", fail_response)
    try:
        with pytest.raises(RuntimeError, match="synthetic response before commit"):
            resume(db, run, uuid4().hex)
    finally:
        event.remove(db.app, "after_cursor_execute", fail_response)
    assert (state(db, run), preserved(db, run)) == before


def test_dispatcher_carries_six_fields_and_preserves_original_publication(db):
    env = SimpleNamespace(**vars(db))
    env.a = db.b
    run, _, _ = stopped_run(env)
    initial = claim_outbox(db.app, db.b.context, "d2-dispatcher")
    assert initial.run_id == run.run_id and initial.resume_no == 0
    assert "resume_no" not in initial.payload
    submit_outbox(db.app, db.b.context, initial.event_id, "d2-dispatcher")
    original = resume_rows(db, run)[0]
    result = resume_model_publish(db.app, db.b.context, run.task_id, run.run_id, uuid4().hex)
    claim = claim_outbox(db.app, db.b.context, "d2-dispatcher")
    assert str(claim.event_id) == result["event_id"]
    assert claim.resume_no == claim.payload["resume_no"] == 1
    assert len(claim.payload) == 6
    release_outbox(db.app, db.b.context, claim.event_id, "d2-dispatcher")
    with workspace_session(db.app, db.b.context) as session:
        session.execute(
            text("UPDATE research_outbox_events SET next_attempt_at=now() WHERE id=:id"),
            {"id": claim.event_id},
        )
    sent = []
    assert dispatch_one(db.app, db.b.context, sent.append, owner="d2-dispatcher")
    assert sent == [claim.payload]
    assert resume_rows(db, run)[0] == original
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, db.b.context) as session:
            session.execute(
                text("UPDATE research_outbox_events SET published_at=NULL WHERE id=:id"),
                {"id": claim.event_id},
            )


def test_readiness_and_restricted_owner(db):
    assert database_health(db.app)["migration"] == BASELINE_REVISION
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT rolcanlogin,rolinherit,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole "
                    "FROM pg_roles WHERE rolname='cr_model_resume_executor'"
                )
            ).one()
            == (False,) * 6
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r "
                    "ON r.oid=m.member OR r.oid=m.roleid WHERE r.rolname='cr_model_resume_executor'"
                )
            )
            == 0
        )
        for table in (
            "tool_operations",
            "tool_attempts",
            "usage_ledger",
            "model_run_budgets",
            "model_run_consents",
            "model_report_publications",
        ):
            for privilege in ("INSERT", "UPDATE", "DELETE"):
                assert not conn.scalar(
                    text("SELECT has_table_privilege('cr_model_resume_executor',:t,:p)"),
                    {"t": table, "p": privilege},
                )
        assert not conn.scalar(
            text(
                "SELECT has_function_privilege('cr_model_resume_executor',"
                "'cr_model_publish_report(uuid,uuid,text,text,integer,jsonb)','EXECUTE')"
            )
        )


@pytest.mark.parametrize(
    "tamper",
    [
        "bypass",
        "policy",
        "grant",
        "trigger",
        "column_grant",
        "function_acl",
        "function_config",
        "rls",
        "unique",
        "membership",
        "schema_create",
        "database_create",
    ],
)
def test_readiness_fails_closed_on_resume_contract_drift(db, tamper):
    changes = {
        "bypass": "ALTER ROLE cr_model_resume_executor BYPASSRLS",
        "policy": "ALTER POLICY model_resume_insert ON research_outbox_events WITH CHECK (true)",
        "grant": "GRANT INSERT ON usage_ledger TO cr_model_resume_executor",
        "trigger": "ALTER TABLE research_runs DISABLE TRIGGER model_resume_run_consistent",
        "column_grant": "GRANT UPDATE(input_snapshot) ON research_runs TO cr_model_resume_executor",
        "function_acl": "GRANT EXECUTE ON FUNCTION cr_model_resume_publish_run(uuid,uuid,text) TO PUBLIC",
        "function_config": "ALTER FUNCTION cr_model_resume_publish_run(uuid,uuid,text) SET row_security=off",
        "rls": "ALTER TABLE research_runs NO FORCE ROW LEVEL SECURITY",
        "unique": "ALTER TABLE research_outbox_events DROP CONSTRAINT uq_research_outbox_resume_key",
        "membership": "GRANT cr_app TO cr_model_resume_executor",
        "schema_create": "GRANT CREATE ON SCHEMA public TO cr_model_resume_executor",
        "database_create": f'GRANT CREATE ON DATABASE "{db.database}" TO cr_model_resume_executor',
    }
    # Catalog mutation exists only in an uncommitted disposable test transaction.
    with db.owner.connect() as conn:
        tx = conn.begin()
        try:
            conn.exec_driver_sql(changes[tamper])
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is False
        finally:
            tx.rollback()
    assert database_health(db.app)["model_consent"] == "ok"


def test_resume_validators_read_other_owner_ledger_without_mutating_it(db):
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:w,:u,'member') ON CONFLICT DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    sibling_env = SimpleNamespace(
        owner=db.owner,
        app=db.app,
        a=SimpleNamespace(w=db.a.w, u=db.b.u, context=WorkspaceContext(db.a.w, db.b.u)),
    )
    sibling, _, _ = stopped_run(sibling_env)
    sibling_before = state(db, sibling), preserved(db, sibling)
    run, _, _ = stopped_run(db)
    # The resume function forces all real deferred checks while its restricted
    # owner is active, including the workspace-wide ledger totals.
    assert resume(db, run, uuid4().hex)["resume_no"] == 1
    assert (state(db, sibling), preserved(db, sibling)) == sibling_before


def settings_for(db):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )


def worker_entry(db, monkeypatch):
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))
    from cr_core.research import workflow
    from cr_worker import tasks

    monkeypatch.setattr(tasks, "engine", lambda: db.app)
    # Stop after the real parser and database claim, before any workflow clients.
    monkeypatch.setattr(workflow, "execute_claimed_run", lambda engine, identity, lease: lease)
    task = SimpleNamespace(request=SimpleNamespace(hostname="d2-test", retries=5), max_retries=5)
    return lambda payload: tasks.research_run.run.__func__(task, payload)


def message(db, run):
    return dict(
        workspace_id=str(db.a.w),
        actor_id=str(db.a.u),
        task_id=str(run.task_id),
        run_id=str(run.run_id),
        generation=1,
    )


def test_real_worker_rejects_old_and_duplicate_messages_without_fence_writes(db, monkeypatch):
    run, _, _ = stopped_run(db)
    resume(db, run, uuid4().hex)
    entry = worker_entry(db, monkeypatch)
    payload = message(db, run)
    before = state(db, run)
    with pytest.raises(FencedRunError):
        entry(payload)
    assert state(db, run) == before
    payload["resume_no"] = 1
    lease = entry(payload)
    assert lease.run_id == run.run_id
    before = state(db, run)
    with pytest.raises(FencedRunError):
        entry(payload)
    assert state(db, run) == before
    stop_model_publish_for_evidence(db.app, db.a.context, lease)
    resume(db, run, uuid4().hex)
    before = state(db, run)
    with pytest.raises(FencedRunError):
        entry(payload)
    assert state(db, run) == before
    payload["resume_no"] = 2
    assert entry(payload).fencing_token > lease.fencing_token


def test_resume_supersedes_unpublished_initial_message(db):
    """A dispatcher crash before submit must not replay the pre-resume message."""
    run, _, _ = stopped_run(db)
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM research_outbox_events "
                    "WHERE run_id=:run AND resume_no=0 AND published_at IS NULL"
                ),
                {"run": run.run_id},
            ).scalar_one()
            == 1
        )
    resumed = resume(db, run, uuid4().hex)
    with isolated_pending_outbox(db, run):
        claim = claim_outbox(db.app, db.a.context, "resume-dispatcher")
    assert claim is not None and claim.run_id == run.run_id
    assert str(claim.event_id) == resumed["event_id"]
    assert claim.resume_no == 1


def test_real_worker_fences_stale_delivery_epoch_and_accepts_current_epoch(db, monkeypatch):
    run = create_task(db.app, db.a.context, "synthetic delivery epoch worker")
    delivery_id = uuid4()
    publish_initial_message(db, run)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "INSERT INTO research_task_events "
                "(workspace_id,task_id,seq,run_id,event_type,payload) "
                "SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,"
                "'research_delivery_scheduled',"
                "jsonb_build_object('event_id',:event,'delivery_no',1) "
                "FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"
            ),
            {
                "workspace": db.a.w,
                "task": run.task_id,
                "run": run.run_id,
                "event": delivery_id,
            },
        )
        session.execute(
            text(
                "INSERT INTO research_outbox_events "
                "(id,workspace_id,task_id,run_id,event_type,payload,delivery_no) "
                "VALUES (:id,:workspace,:task,:run,'research.run.delivery',"
                "jsonb_build_object('workspace_id',:workspace,'actor_id',:actor,"
                "'task_id',:task,'run_id',:run,'generation',1,'delivery_no',1),1)"
            ),
            {
                "id": delivery_id,
                "workspace": db.a.w,
                "actor": db.a.u,
                "task": run.task_id,
                "run": run.run_id,
            },
        )
    with isolated_pending_outbox(db, run):
        claim = claim_outbox(db.app, db.a.context, "delivery-worker-dispatcher")
    assert claim is not None and claim.delivery_no == 1
    assert claim.payload["delivery_no"] == 1
    entry = worker_entry(db, monkeypatch)
    with pytest.raises(FencedRunError):
        entry(message(db, run))
    lease = entry(claim.payload)
    assert lease.run_id == run.run_id
    with pytest.raises(FencedRunError):
        entry(claim.payload)


def test_exhausted_stale_delivery_cannot_finalize_expired_current_epoch(db, monkeypatch):
    from cr_core.research.tasks import schedule_expired_research_deliveries

    run = create_task(db.app, db.a.context, "synthetic expired current delivery")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND published_at IS NULL"
            ),
            {"run": run.run_id},
        )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    lease = claim_run(db.app, db.a.context, run.run_id, "current-delivery", expected_delivery_no=1)
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": run.run_id},
        )

    def persisted():
        with db.owner.connect() as conn:
            return tuple(
                conn.execute(text(sql), {"run": run.run_id}).all()
                for sql in (
                    "SELECT row_to_json(r) FROM research_runs r WHERE id=:run",
                    "SELECT row_to_json(t) FROM research_tasks t WHERE current_run_id=:run",
                    "SELECT row_to_json(e) FROM research_task_events e WHERE run_id=:run ORDER BY seq",
                    "SELECT row_to_json(o) FROM research_outbox_events o WHERE run_id=:run ORDER BY id",
                )
            )

    before = persisted()
    entry = worker_entry(db, monkeypatch)
    with pytest.raises(FencedRunError):
        entry(message(db, run))
    assert persisted() == before
    assert lease.fencing_token == 1


@pytest.mark.parametrize("number", [True, 1.0, -1, 0, "1", None])
def test_worker_rejects_invalid_resume_number_before_database(db, monkeypatch, number):
    entry = worker_entry(db, monkeypatch)
    with pytest.raises(ResearchTaskError, match="invalid_message"):
        entry(
            {
                "workspace_id": "invalid",
                "actor_id": "invalid",
                "task_id": "invalid",
                "run_id": "invalid",
                "generation": 1,
                "resume_no": number,
            }
        )


def test_worker_initial_five_fields_remain_compatible(db, monkeypatch):
    run = create_task(db.app, db.a.context, "synthetic initial worker compatibility")
    assert worker_entry(db, monkeypatch)(message(db, run)).run_id == run.run_id


def queued_unleased_confirmed_run(db, run):
    """A confirmed model run whose only message was lost before any worker lease."""
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET status='queued',lease_owner=NULL,lease_until=NULL,"
                "error_code=NULL WHERE workspace_id=:workspace AND id=:run"
            ),
            {"workspace": db.a.w, "run": run.run_id},
        )
        session.execute(
            text(
                "UPDATE research_tasks SET status='queued' WHERE workspace_id=:workspace AND id=:task"
            ),
            {"workspace": db.a.w, "task": run.task_id},
        )
    assert publish_initial_message(db, run) is not None


def publish_initial_message(db, run):
    with isolated_pending_outbox(db, run):
        claim = claim_outbox(db.app, db.a.context, "initial-dispatcher")
        assert claim is not None and claim.run_id == run.run_id
        assert "delivery_no" not in claim.payload and "resume_no" not in claim.payload
        submit_outbox(db.app, db.a.context, claim.event_id, "initial-dispatcher")
    return claim


def test_lost_confirmed_message_is_redispatched_after_timeout(db, monkeypatch):
    run = confirmed_run(db)
    queued_unleased_confirmed_run(db, run)
    entry = worker_entry(db, monkeypatch)

    with isolated_pending_outbox(db, run):
        assert claim_outbox(db.app, db.a.context, "recovery-dispatcher") is None
        # published_at is immutable, so the timeout is simulated through its threshold.
        monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
        sent = []
        assert dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")
        assert len(sent) == 1 and sent[0]["run_id"] == str(run.run_id)
        # The republished five-field message is accepted by the production worker.
        lease = entry(sent[0])
        assert lease.run_id == run.run_id and lease.fencing_token > run.lease.fencing_token
        # Once leased, the published row is never offered again.
        assert claim_outbox(db.app, db.a.context, "recovery-dispatcher") is None


def test_redispatched_model_message_keeps_first_publish_and_backs_off(db, monkeypatch):
    run = confirmed_run(db)
    queued_unleased_confirmed_run(db, run)
    first = initial_event(db, run)
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    sent = []

    with isolated_pending_outbox(db, run):
        assert dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")
        assert len(sent) == 1
        with db.owner.connect() as connection:
            after_first = (
                connection.execute(
                    text(
                        "SELECT published_at,next_attempt_at,attempts "
                        "FROM research_outbox_events WHERE id=:id"
                    ),
                    {"id": first.id},
                )
                .mappings()
                .one()
            )
        assert after_first["published_at"] == first["published_at"]
        assert after_first["attempts"] == 2
        assert after_first["next_attempt_at"] > after_first["published_at"]

        assert not dispatch_one(
            db.app, db.a.context, sent.append, owner="immediate-recovery-dispatcher"
        )
        assert len(sent) == 1

        with db.owner.begin() as connection:
            connection.execute(
                text(
                    "UPDATE research_outbox_events "
                    "SET next_attempt_at=now()-interval '1 second' WHERE id=:id"
                ),
                {"id": first.id},
            )
        assert dispatch_one(db.app, db.a.context, sent.append, owner="second-recovery-dispatcher")
        assert len(sent) == 2
        with db.owner.connect() as connection:
            second = (
                connection.execute(
                    text("SELECT next_attempt_at FROM research_outbox_events WHERE id=:id"),
                    {"id": first.id},
                )
                .mappings()
                .one()
            )
        assert second["next_attempt_at"] > after_first["next_attempt_at"] + timedelta(seconds=60)


def test_concurrent_redispatchers_send_the_model_message_once(db, monkeypatch):
    run = confirmed_run(db)
    queued_unleased_confirmed_run(db, run)
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    sent = []
    engines = [
        create_engine(db.app.url, hide_parameters=True, pool_size=1, max_overflow=0)
        for _ in range(2)
    ]

    def dispatch(args):
        engine, owner = args
        return dispatch_one(engine, db.a.context, sent.append, owner=owner)

    try:
        with isolated_pending_outbox(db, run):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(
                    pool.map(dispatch, [(engines[0], "recovery-one"), (engines[1], "recovery-two")])
                )
    finally:
        for engine in engines:
            engine.dispose()
    assert sorted(results) == [False, True]
    assert len(sent) == 1


def test_publish_resume_after_pause_delivery_reuses_result_and_fences_old_epoch(db, monkeypatch):
    run, prepared, transport = succeeded_unpublished_run(db)
    identity = db.a.context
    publish_initial_message(db, run)
    entry = worker_entry(db, monkeypatch)
    sent = []
    with isolated_pending_outbox(db, run):
        for epoch in (1, 2):
            request_pause(db.app, identity, run.task_id)
            mark_run_finished(db.app, identity, run.lease, "paused")
            version = get_task(db.app, identity, run.task_id)["version"]
            resume_task(db.app, identity, run.task_id, expected_version=version)
            assert dispatch_one(db.app, identity, sent.append, owner="pause-dispatcher")
            assert sent[-1]["delivery_no"] == epoch
            run.lease = entry(sent[-1])
            stop_model_publish_for_evidence(db.app, identity, run.lease)
            resume(db, run, uuid4().hex)
            assert dispatch_one(db.app, identity, sent.append, owner="publish-dispatcher")
            assert sent[-1]["resume_no"] == epoch
            with pytest.raises(FencedRunError):
                entry(sent[-2])
            run.lease = entry(sent[-1])
        invoke_publish(db, run, prepared.operation_id)
    assert get_task(db.app, identity, run.task_id)["status"] == "succeeded"
    assert transport.posts == 1


def test_superseded_unpublished_delivery_is_history_and_does_not_block_retry(db):
    run = confirmed_run(db)
    identity = db.a.context
    publish_initial_message(db, run)
    for index in range(2):
        request_pause(db.app, identity, run.task_id)
        if index == 0:
            mark_run_finished(db.app, identity, run.lease, "paused")
        version = get_task(db.app, identity, run.task_id)["version"]
        resume_task(db.app, identity, run.task_id, expected_version=version)
    sent = []
    with isolated_pending_outbox(db, run):
        assert dispatch_one(db.app, identity, sent.append, owner="latest-dispatcher")
        assert sent[0]["delivery_no"] == 2
        assert claim_outbox(db.app, identity, "another-dispatcher") is None
    lease = claim_run(db.app, identity, run.run_id, "worker", expected_delivery_no=2)
    mark_run_finished(db.app, identity, lease, "failed", "model_config_mismatch")
    with db.owner.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT delivery_no,published_at IS NOT NULL FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY delivery_no"
            ),
            {"run": run.run_id},
        ).all()
    assert rows == [(0, True), (1, False), (2, True)]
    failed = get_task(db.app, identity, run.task_id)
    assert failed["retry_available"]
    result = retry_failed_task(
        db.app,
        identity,
        run.task_id,
        expected_version=failed["version"],
        expected_run_id=run.run_id,
        request_id=uuid4(),
    )
    assert str(result["run_id"]) != str(run.run_id)


@pytest.mark.parametrize("acknowledge", [submit_outbox, release_outbox])
def test_large_attempt_count_saturates_before_exponentiation(db, monkeypatch, acknowledge):
    run = confirmed_run(db)
    queued_unleased_confirmed_run(db, run)
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_outbox_events SET attempts=100000 WHERE run_id=:r"),
            {"r": run.run_id},
        )
    with isolated_pending_outbox(db, run):
        claim = claim_outbox(db.app, db.a.context, "old-dispatcher")
        acknowledge(db.app, db.a.context, claim.event_id, "old-dispatcher")
    with db.owner.connect() as conn:
        remaining = conn.scalar(
            text(
                "SELECT extract(epoch FROM next_attempt_at-now()) "
                "FROM research_outbox_events WHERE id=:id"
            ),
            {"id": claim.event_id},
        )
    assert 3500 < remaining <= 3600


def test_leased_confirmed_run_is_not_redispatched(db, monkeypatch):
    run = confirmed_run(db)
    queued_unleased_confirmed_run(db, run)
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='live-worker',"
                "lease_until=now()+interval '1 minute' WHERE id=:run"
            ),
            {"workspace": db.a.w, "run": run.run_id},
        )
        session.execute(
            text(
                "UPDATE research_tasks SET status='running' WHERE workspace_id=:workspace AND id=:task"
            ),
            {"workspace": db.a.w, "task": run.task_id},
        )
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    with isolated_pending_outbox(db, run):
        sent = []
        assert claim_outbox(db.app, db.a.context, "recovery-dispatcher") is None
        assert not dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")


def expire_confirmed_lease(db, run):
    with workspace_session(db.app, db.a.context) as session:
        session.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '31 seconds' "
                "WHERE id=:run"
            ),
            {"run": run.run_id},
        )


@contextmanager
def isolated_pending_outbox(db, run):
    """Let the real SKIP LOCKED selector skip other runs without rewriting their history."""
    with db.owner.begin() as conn:
        conn.execute(
            text("SELECT id FROM research_outbox_events WHERE run_id<>:run FOR UPDATE"),
            {"run": run.run_id},
        ).all()
        yield


def initial_event(db, run):
    with db.owner.connect() as conn:
        return (
            conn.execute(
                text(
                    "SELECT id,published_at,attempts FROM research_outbox_events "
                    "WHERE run_id=:run AND event_type='research.run'"
                ),
                {"run": run.run_id},
            )
            .mappings()
            .one()
        )


def test_expired_unstarted_v2_run_is_redispatched(db, monkeypatch):
    run = confirmed_run(db)
    entry = worker_entry(db, monkeypatch)
    publish_initial_message(db, run)
    expire_confirmed_lease(db, run)
    assert entry(message(db, run)).run_id == run.run_id
    expire_confirmed_lease(db, run)
    first = initial_event(db, run)
    assert first.published_at is not None and first.attempts == 1

    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    sent = []
    with isolated_pending_outbox(db, run):
        assert dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")
    assert sent[0] == message(db, run)
    assert initial_event(db, run).attempts == 2
    recovered = entry(sent[0])
    assert recovered.run_id == run.run_id
    assert recovered.fencing_token > run.lease.fencing_token


def test_expired_v2_run_with_operation_is_not_redispatched(db, monkeypatch):
    run, _, _ = succeeded_unpublished_run(db)
    publish_initial_message(db, run)
    expire_confirmed_lease(db, run)
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM tool_operations WHERE run_id=:run"),
                {"run": run.run_id},
            )
            == 1
        )
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    sent = []
    with isolated_pending_outbox(db, run):
        assert not dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")
    assert sent == []


def test_expired_v2_run_with_unstarted_prepared_operation_is_redispatched(db, monkeypatch):
    """PREPARED with no attempt proves the send never left; the run must not hang."""
    from test_model_v2_recovery import prepared_v2

    run, _, prepared, _, _ = prepared_v2(db)
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT status FROM tool_operations WHERE id=:op"),
                {"op": prepared.operation_id},
            ).scalar_one()
            == "PREPARED"
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM tool_attempts WHERE operation_id=:op"),
                {"op": prepared.operation_id},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM usage_ledger WHERE operation_id=:op"),
                {"op": prepared.operation_id},
            ).scalar_one()
            == 0
        )
    publish_initial_message(db, run)
    expire_confirmed_lease(db, run)
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    sent = []
    with isolated_pending_outbox(db, run):
        assert dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")
    assert sent == [message(db, run)]
    assert initial_event(db, run).attempts == 2
    recovered = worker_entry(db, monkeypatch)(sent[0])
    assert recovered.run_id == run.run_id
    assert recovered.fencing_token > run.lease.fencing_token


def test_expired_v2_run_with_live_lease_is_not_redispatched(db, monkeypatch):
    run = confirmed_run(db)
    publish_initial_message(db, run)
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)
    sent = []
    with isolated_pending_outbox(db, run):
        assert not dispatch_one(db.app, db.a.context, sent.append, owner="recovery-dispatcher")
    assert sent == []
    assert initial_event(db, run).attempts == 1


def test_current_generation_concurrent_claim_has_one_winner(db):
    run, _, _ = stopped_run(db)
    resume(db, run, uuid4().hex)
    engine = create_engine(db.app.url, hide_parameters=True, pool_size=2, max_overflow=0)

    def claim(owner):
        try:
            return claim_run(engine, db.a.context, run.run_id, owner, expected_resume_no=1)
        except FencedRunError:
            return None

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, ["claim-one", "claim-two"]))
        assert sum(result is not None for result in results) == 1
    finally:
        engine.dispose()


def test_upgrade_0022_preserves_existing_result_ledger_and_outbox(db, monkeypatch):
    # The 0022 contract predates 0076, so the fixture uses the historical ceiling.
    import test_model_graph_adapter
    from test_model_ledger_schema import with_historical_ceiling
    from test_model_plan_consent import PRICE

    historical_price = with_historical_ceiling(PRICE)
    from cr_core.research.ledger_json import canonical_sha256

    historical_add_account = test_model_graph_adapter.add_account
    monkeypatch.setattr(
        test_model_graph_adapter,
        "add_account",
        lambda database, **changes: historical_add_account(
            database,
            **{
                "pricing_json": historical_price,
                "pricing_sha256": canonical_sha256(historical_price),
                **changes,
            },
        ),
    )
    admin_url = make_url(os.environ["db_test_admin_url"]).set(drivername="postgresql+psycopg")
    database = "cr_d2_upgrade_" + uuid4().hex[:12]
    provisioner = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        provisioner.dispose()
    owner_url = admin_url.set(database=database)
    owner = create_engine(owner_url, hide_parameters=True)
    app = create_engine(
        owner_url.set(username="cr_app", password=os.environ["db_test_app_password"]),
        hide_parameters=True,
    )
    old = SimpleNamespace(owner=owner, app=app, a=db.a)
    try:
        with owner.begin() as conn:
            migration(conn, "0022_checkpoint_model_owner")
            conn.execute(
                text(
                    "INSERT INTO users(id,issuer,external_subject) VALUES (:u,'https://synthetic.invalid',:s)"
                ),
                {"u": db.a.u, "s": str(db.a.u)},
            )
            conn.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic upgrade')"),
                {"w": db.a.w},
            )
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
                ),
                {"id": uuid4(), "w": db.a.w, "u": db.a.u},
            )
        with historical_transactions(app, "0022_checkpoint_model_owner"):
            run, _, _ = stopped_run(old)
            with workspace_session(app, db.a.context) as session:
                session.execute(
                    text(
                        "UPDATE research_outbox_events SET published_at=now(),attempts=2 WHERE run_id=:r"
                    ),
                    {"r": run.run_id},
                )
        before = preserved(old, run), state(old, run)
        for unexpected_grant in (
            "GRANT INSERT ON usage_ledger TO cr_model_resume_executor",
            "GRANT UPDATE(input_snapshot) ON research_runs TO cr_model_resume_executor",
            "GRANT CREATE ON SCHEMA public TO cr_model_resume_executor",
        ):
            with pytest.raises(DBAPIError) as caught:
                with owner.begin() as conn:
                    conn.exec_driver_sql(unexpected_grant)
                    migration(conn)
            assert caught.value.orig.sqlstate == "42501"
            assert (preserved(old, run), state(old, run)) == before
        with owner.begin() as conn:
            migration(conn)
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is True
        after_ledger, after_state = preserved(old, run), state(old, run)
        # Compare every old field; only the declared additive defaults may differ.
        for row in after_ledger["research_outbox_events"]:
            assert row.pop("resume_no") == 0
            assert row.pop("resume_key") is None
            assert row.pop("resume_actor_id") is None
            assert row.pop("delivery_no") == 0
        assert after_state[1].pop("resume_no") == 0
        assert after_state[0].pop("removed_at") is None
        assert (after_ledger, after_state) == before
        assert database_health(app)["migration"] == BASELINE_REVISION
        assert (
            resume_model_publish(app, db.a.context, run.task_id, run.run_id, uuid4().hex)[
                "resume_no"
            ]
            == 1
        )
    finally:
        app.dispose()
        owner.dispose()


def test_expired_unpublished_result_can_be_resumed_after_message_loss(db):
    from cr_core.research.model_resume import get_model_publish_recovery
    from cr_core.research.model_v2_runtime import run_v2_once

    run, _, transport = succeeded_unpublished_run(db)
    publish_initial_message(db, run)
    before = preserved(db, run)
    converge_expired_controlled_runs(db.app, db.a.context)
    assert state(db, run)[0]["status"] == "running"
    expire_confirmed_lease(db, run)
    converge_expired_controlled_runs(db.app, db.b.context)
    assert state(db, run)[0]["status"] == "running"
    assert converge_expired_controlled_runs(db.app, db.a.context) >= 1
    assert converge_expired_controlled_runs(db.app, db.a.context) == 0
    assert state(db, run)[0]["status"] == "retry_wait"
    assert preserved(db, run) == before
    assert get_model_publish_recovery(db.app, db.a.context, run.task_id)["eligible"]
    assert resume(db, run, uuid4().hex)["resume_no"] == 1
    lease = claim_run(db.app, db.a.context, run.run_id, "recover-result", expected_resume_no=1)
    result = asyncio.run(run_v2_once(db.app, db.a.context, lease, transport))
    assert result.status == "succeeded" and transport.posts == 1


def test_expired_model_failure_retains_ledger_error_after_message_loss(db):
    from cr_core.research.generation import GenerationError
    from cr_core.research.model_v2_runtime import run_v2_once
    from test_model_graph_adapter import add_source
    from test_model_v2_runtime import RejectedTransport

    run = confirmed_run(db)
    publish_initial_message(db, run)
    source = add_source(db, run.urls[0])
    transport = RejectedTransport()
    with pytest.raises(GenerationError, match="model_output_rejected"):
        asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport, references=source.refs))
    expire_confirmed_lease(db, run)
    assert converge_expired_controlled_runs(db.app, db.a.context) >= 1
    task = get_task(db.app, db.a.context, run.task_id)
    assert task["status"] == "failed" and task["error_code"] == "model_output_rejected"
    assert transport.posts == 1
