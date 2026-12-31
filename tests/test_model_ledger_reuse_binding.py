"""R1b-R3: real disposable PG/cr_app and synthetic loopback HTTP only."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.database import BASELINE_REVISION
from cr_core.research.generation import GenerationBudget, GenerationConfig, GenerationError
from cr_core.research.ledger_coordinator import (
    execute_once,
    fail_operation,
    finish_operation,
    generation_binding,
    prepare_generation,
    prepare_operation,
    reuse_result,
    start_operation,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.tenancy import workspace_session
from historical_transactions import historical_transactions
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_model_ledger_coordinator import request
from test_model_ledger_repair import RESULT, USAGE, formal, loopback, prepared_call, reuse, state
from test_model_ledger_schema import CONFIG, HISTORICAL_PRICE, seed
from test_report_generation import encoded, envelope, output

pytestmark = pytest.mark.integration
# The 0014 contract predates 0076, so seeded accounts use the historical ceiling.
HISTORICAL_ACCOUNT = {
    "pricing_json": HISTORICAL_PRICE,
    "pricing_sha256": canonical_sha256(HISTORICAL_PRICE),
}


def complete(db, lease, p, config, budget):
    return asyncio.run(
        execute_once(db.app, db.a.context, lease, p, DeepSeekHTTPTransport(), config, budget)
    )


def obligations(db, operation_id):
    with db.owner.connect() as conn:
        return conn.execute(
            text("""SELECT o.status,o.result_sha256,u.held_cost_micro,
            a.requests_committed,a.held_cost_micro,b.requests_committed,b.held_cost_micro,
            (SELECT count(*) FROM tool_attempts WHERE operation_id=o.id) attempts
            FROM tool_operations o JOIN usage_ledger u ON u.operation_id=o.id AND u.workspace_id=o.workspace_id
            JOIN model_budget_accounts a ON a.id=o.account_id AND a.workspace_id=o.workspace_id
            JOIN model_run_budgets b ON b.run_id=o.run_id AND b.workspace_id=o.workspace_id WHERE o.id=:op"""),
            {"op": operation_id},
        ).one()


def historical_lease(db, seed_result, owner):
    """Build a lease on schemas predating the resume_no column."""
    with db.owner.begin() as conn:
        row = (
            conn.execute(
                text("""
                SELECT t.goal, r.generation, r.input_snapshot, r.budget
                FROM research_tasks t
                JOIN research_runs r ON r.workspace_id=t.workspace_id AND r.task_id=t.id
                WHERE t.id=:task AND r.id=:run
            """),
                {"task": seed_result.task, "run": seed_result.run},
            )
            .mappings()
            .one()
        )
        conn.execute(
            text("""
                UPDATE research_runs
                SET status='running', lease_owner=:owner,
                    lease_until=now()+interval '60 seconds', fencing_token=1
                WHERE id=:run
            """),
            {"owner": owner, "run": seed_result.run},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": seed_result.task},
        )
    return SimpleNamespace(
        task_id=seed_result.task,
        run_id=seed_result.run,
        generation=row["generation"],
        owner=owner,
        fencing_token=1,
        goal=row["goal"],
        input_snapshot=row["input_snapshot"],
        budget=row["budget"],
    )


def historical_formal(db):
    config = GenerationConfig(
        allow_network=True, api_key="synthetic-not-real", max_tokens=20, total_timeout=30.0
    )
    budget = GenerationBudget(max_requests=1, max_input_bytes=65536, max_output_tokens=20)
    cfg = generation_binding(config, budget)
    s = seed(
        db,
        with_operation=False,
        budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
        account_changes=HISTORICAL_ACCOUNT,
    )
    lease = historical_lease(db, s, "historical-0014")
    prepared = prepare_generation(db.app, db.a.context, lease, config, budget, (), None)
    return s, lease, prepared, config, budget


def historical_prepared_call(db):
    cfg = {**CONFIG, "max_tokens": 20, "total_timeout_ms": 30000}
    s = seed(
        db,
        with_operation=False,
        budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
        account_changes=HISTORICAL_ACCOUNT,
    )
    lease = historical_lease(db, s, "historical-0014")
    cfg, binding, payload = request(s, db, config=cfg)
    prepared = prepare_operation(
        db.app, db.a.context, s.run, config=cfg, binding=binding, payload=payload
    )
    return s, lease, prepared


@pytest.mark.parametrize(
    "mutation",
    [
        "sql_null_both",
        "sql_null_binding",
        "sql_null_hash",
        "json_null_binding",
        "missing_binding_key",
        "null_binding_key",
        "empty_hash",
        "wrong_hash",
        "wrong_binding",
        "sql_null_config",
        "json_null_config",
        "missing_config_key",
        "wrong_config",
        "null_owner",
        "null_fence",
        "missing_operation",
    ],
)
def test_sql_reuse_rejects_incomplete_or_mismatched_inputs(db, monkeypatch, mutation):
    s, lease, p, config, budget = formal(db)
    with loopback(monkeypatch, encoded(envelope(output()))) as posts:
        draft = complete(db, lease, p, config, budget)
        before = obligations(db, p.operation_id)
        values = dict(
            op=p.operation_id,
            binding=json.dumps(p.binding),
            payload=p.binding["payload_sha256"],
            cfg=json.dumps(p.config),
            owner=lease.owner,
            fence=lease.fencing_token,
        )
        if mutation in ("sql_null_both", "sql_null_binding"):
            values["binding"] = None
        if mutation in ("sql_null_both", "sql_null_hash"):
            values["payload"] = None
        if mutation == "json_null_binding":
            values["binding"] = "null"
        if mutation == "missing_binding_key":
            values["binding"] = json.dumps({k: v for k, v in p.binding.items() if k != "run_id"})
        if mutation == "null_binding_key":
            values["binding"] = json.dumps({**p.binding, "run_id": None})
        if mutation == "empty_hash":
            values["payload"] = ""
        if mutation == "wrong_hash":
            values["payload"] = "0" * 64
        if mutation == "wrong_binding":
            values["binding"] = json.dumps({**p.binding, "run_id": str(uuid4())})
        if mutation == "sql_null_config":
            values["cfg"] = None
        if mutation == "json_null_config":
            values["cfg"] = "null"
        if mutation == "missing_config_key":
            values["cfg"] = json.dumps({k: v for k, v in p.config.items() if k != "max_tokens"})
        if mutation == "wrong_config":
            values["cfg"] = json.dumps({**p.config, "io_timeout_ms": 999})
        if mutation == "null_owner":
            values["owner"] = None
        if mutation == "null_fence":
            values["fence"] = None
        if mutation == "missing_operation":
            values["op"] = uuid4()
        try:
            with workspace_session(db.app, db.a.context) as session:
                result = session.scalar(
                    text(
                        "SELECT cr_model_reuse_operation(:op,CAST(:binding AS jsonb),:payload,CAST(:cfg AS jsonb),:owner,:fence)"
                    ),
                    values,
                )
        except DBAPIError as exc:
            assert exc.orig.sqlstate in ("23514", "42501")
        else:
            assert result is None
        assert reuse(db, lease, p) == draft
        assert posts == [p.payload]
        assert obligations(db, p.operation_id) == before
        assert before.held_cost_micro == 2080 and before.attempts == 1


@pytest.mark.parametrize("changed", ["task", "run", "both", "forged_binding"])
def test_reuse_checks_database_lease_identity_with_real_owner_fence_collision(
    db, monkeypatch, changed
):
    s, lease, p, config, budget = formal(db)
    other, other_lease, other_p, _, _ = formal(db)
    assert (lease.owner, lease.fencing_token) == (other_lease.owner, other_lease.fencing_token)
    alien = replace(
        lease,
        task_id=other.task if changed != "run" else s.task,
        run_id=other.run if changed != "task" else s.run,
    )
    binding = dict(p.binding)
    if changed == "forged_binding":
        binding.update(task_id=str(other.task), run_id=str(other.run))
    with loopback(monkeypatch, encoded(envelope(output()))) as posts:
        draft = complete(db, lease, p, config, budget)
        before = obligations(db, p.operation_id)
        with pytest.raises(GenerationError, match="model_lease_binding_mismatch"):
            reuse_result(
                db.app,
                db.a.context,
                p.operation_id,
                binding=binding,
                config=p.config,
                payload=p.payload,
                lease=alien,
                report=p.report,
                objects=None,
            )
        assert reuse(db, lease, p) == draft
        assert posts == [p.payload]
        assert obligations(db, p.operation_id) == before
        assert tuple(state(db, other_p.operation_id)) == ("PREPARED", None, None, None, None, None)


@pytest.mark.parametrize("entrypoint", ["start", "finish", "fail"])
@pytest.mark.parametrize("changed", ["task", "run", "both"])
def test_mutating_entrypoints_bind_explicit_lease_identity(db, entrypoint, changed):
    s, lease, p = prepared_call(db)
    other, other_lease, _ = prepared_call(db)
    assert (lease.owner, lease.fencing_token) == (other_lease.owner, other_lease.fencing_token)
    alien = replace(
        lease,
        task_id=other.task if changed != "run" else s.task,
        run_id=other.run if changed != "task" else s.run,
    )
    permit = (
        None
        if entrypoint == "start"
        else start_operation(db.app, db.a.context, lease, p.operation_id)
    )
    before = None if permit is None else obligations(db, p.operation_id)
    with pytest.raises(GenerationError, match="model_lease_binding_mismatch"):
        if entrypoint == "start":
            start_operation(db.app, db.a.context, alien, p.operation_id)
        elif entrypoint == "finish":
            finish_operation(db.app, db.a.context, alien, permit, RESULT, USAGE)
        else:
            fail_operation(db.app, db.a.context, alien, permit, "model_output_rejected")
    if permit is None:
        assert tuple(state(db, p.operation_id)) == ("PREPARED", None, None, None, None, None)
        permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    else:
        assert obligations(db, p.operation_id) == before
    finish_operation(db.app, db.a.context, lease, permit, RESULT, USAGE)
    assert tuple(state(db, p.operation_id)) == ("SUCCEEDED", "REPORTED", 2080, 10, 5, 40)


def test_upgrade_0014_atomic_and_preserves_all_historical_obligations(db, monkeypatch):
    name = "cr_reuse_upgrade_" + uuid4().hex[:12]
    provisioner = create_engine(db.owner.url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        provisioner.dispose()
    owner = create_engine(db.owner.url.set(database=name), hide_parameters=True)
    app = create_engine(db.app.url.set(database=name), hide_parameters=True)
    old = SimpleNamespace(owner=owner, app=app, a=db.a)
    try:
        with owner.begin() as conn:
            migration(conn, "0014_model_coordinator_repair")
            conn.execute(
                text(
                    "INSERT INTO users(id,issuer,external_subject) VALUES (:u,'https://synthetic.invalid',:subject)"
                ),
                {"u": db.a.u, "subject": str(db.a.u)},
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
        with historical_transactions(app, "0014_model_coordinator_repair"):
            _, lease, p, config, budget = historical_formal(old)
            with loopback(monkeypatch, encoded(envelope(output()))) as posts:
                draft = complete(old, lease, p, config, budget)
            _, pending, prepared = historical_prepared_call(old)
            _, active, started = historical_prepared_call(old)
            start_operation(app, old.a.context, active, started.operation_id)

        def snapshot():
            with owner.connect() as conn:
                return [
                    conn.execute(
                        text("SELECT to_jsonb(t) FROM " + tab + " t ORDER BY to_jsonb(t)::text")
                    ).all()
                    for tab in (
                        "tool_operations",
                        "tool_attempts",
                        "usage_ledger",
                        "model_budget_accounts",
                        "model_run_budgets",
                        "research_task_events",
                    )
                ]

        before = snapshot()
        signature = "cr_model_reuse_operation(uuid,jsonb,text,jsonb,text,integer)"
        with owner.connect() as conn:
            old_function = conn.scalar(
                text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
                {"signature": signature},
            )

        def stop_at_version(conn, cursor, statement, parameters, context, many):
            if statement.startswith("UPDATE alembic_version"):
                raise RuntimeError("synthetic 0015 migration stop")

        event.listen(owner, "before_cursor_execute", stop_at_version)
        try:
            with (
                pytest.raises(RuntimeError, match="0015 migration stop"),
                owner.begin() as conn,
            ):
                migration(conn)
        finally:
            event.remove(owner, "before_cursor_execute", stop_at_version)
        assert snapshot() == before
        with owner.connect() as conn:
            assert (
                conn.scalar(text("SELECT version_num FROM alembic_version"))
                == "0014_model_coordinator_repair"
            )
            assert (
                conn.scalar(
                    text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
                    {"signature": signature},
                )
                == old_function
            )
        with owner.begin() as conn:
            migration(conn)
            migration(conn)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == BASELINE_REVISION
        assert snapshot() == before
        assert reuse(old, lease, p) == draft
        assert state(old, prepared.operation_id).status == "PREPARED"
        assert tuple(state(old, started.operation_id)) == (
            "STARTED",
            "RESERVED",
            2080,
            None,
            None,
            None,
        )
        assert posts == [p.payload]
    finally:
        app.dispose()
        owner.dispose()
