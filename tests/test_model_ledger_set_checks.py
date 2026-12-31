"""D3 regression tests for set-based deferred ledger consistency checks."""

import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.database import BASELINE_REVISION, database_health
from cr_core.research.ledger_coordinator import (
    prepare_operation,
    start_operation,
    unknown_operation,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_plans import decide_model_plan
from cr_core.research.tasks import RunLease, claim_run
from cr_core.tenancy import WorkspaceContext, workspace_session
from historical_transactions import historical_transactions
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_model_ledger_coordinator import configured, request, running
from test_model_ledger_schema import HISTORICAL_PRICE, put, seed
from test_model_plan_consent import create
from test_model_planning import synthetic_config

pytestmark = pytest.mark.integration


def _start(db, case):
    s, lease, config, binding, payload = case
    prepared = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    start_operation(db.app, db.a.context, lease, prepared.operation_id)
    return s, prepared.operation_id


def _prepared(env, owner):
    s = configured(env)
    lease = claim_run(env.app, env.a.context, s.run, owner, lease_seconds=300)
    config, binding, payload = request(s, env)
    prepared = prepare_operation(
        env.app, env.a.context, s.run, config=config, binding=binding, payload=payload
    )
    return s, lease, prepared


def _add_member(db, user_id):
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:w,:u,'member') "
                "ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": user_id},
        )


def _owner_env(db, user_id):
    return SimpleNamespace(
        owner=db.owner,
        app=db.app,
        a=SimpleNamespace(
            w=db.a.w,
            u=user_id,
            context=WorkspaceContext(db.a.w, user_id),
        ),
    )


def test_set_checks_keep_multiple_account_and_run_totals_separate(db):
    first = running(db)
    second = running(db)
    first_s, _ = _start(db, first)
    second_s, _ = _start(db, second)

    with db.owner.connect() as conn:
        rows = conn.execute(
            text("""
            SELECT a.id,a.requests_committed,a.input_tokens_committed,
                a.output_tokens_committed,a.held_cost_micro,a.settled_cost_micro,
                b.run_id,b.requests_committed,b.input_tokens_committed,
                b.output_tokens_committed,b.held_cost_micro,b.settled_cost_micro
            FROM model_budget_accounts a
            JOIN model_run_budgets b
              ON b.workspace_id=a.workspace_id AND b.account_id=a.id
            WHERE a.id IN (:first,:second)
            ORDER BY a.id
            """),
            {"first": first_s.account["id"], "second": second_s.account["id"]},
        ).all()

    assert len(rows) == 2
    assert {row[0] for row in rows} == {first_s.account["id"], second_s.account["id"]}
    assert all(tuple(row[1:6]) == (1, 1000, 20, 2080, 0) for row in rows)
    assert all(tuple(row[7:12]) == (1, 1000, 20, 2080, 0) for row in rows)
    assert {row[6] for row in rows} == {first_s.run, second_s.run}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"budget_changes": {"plan_digest": "f" * 64}}, "model budget binding mismatch"),
        ({"budget_changes": {"plan_revision": 2}}, "model budget binding mismatch"),
        ({"budget_changes": {"request_limit": 2}}, "model budget binding mismatch"),
        (
            {"binding_changes": {"plan_digest": "f" * 64}},
            "model operation binding mismatch",
        ),
        (
            {"binding_changes": {"workspace_id": str(uuid4())}},
            "model operation binding mismatch",
        ),
        ({"binding_changes": {"plan_digest": None}}, "ck_model_operation_binding"),
        ({"binding_changes": {"evidence_sha256": None}}, "ck_model_operation_binding"),
    ],
)
def test_set_checks_reject_bad_bindings(db, changes, message):
    with pytest.raises(DBAPIError) as error:
        seed(db, **changes)
    assert error.value.orig.sqlstate == "23514"
    assert message in str(error.value.orig)


def test_empty_evidence_and_absent_consumption_are_valid(db):
    s = seed(db, with_operation=True)
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM tool_operation_evidence WHERE operation_id=:op"),
                {"op": s.op},
            )
            == 0
        )
        assert (
            conn.scalar(
                text("SELECT count(*) FROM tool_attempts WHERE operation_id=:op"),
                {"op": s.op},
            )
            == 0
        )
        assert (
            conn.scalar(
                text("SELECT count(*) FROM usage_ledger WHERE operation_id=:op"),
                {"op": s.op},
            )
            == 0
        )
        assert conn.scalar(
            text("SELECT binding_json->>'evidence_sha256' FROM tool_operations WHERE id=:op"),
            {"op": s.op},
        ) == canonical_sha256([])

    with pytest.raises(DBAPIError) as error:
        seed(db, binding_changes={"evidence_sha256": "0" * 64})
    assert error.value.orig.sqlstate == "23514"
    assert "model operation binding mismatch" in str(error.value.orig)


def test_deferred_checks_validate_all_rows_in_one_transaction(db):
    valid = seed(db, with_operation=False)
    invalid = seed(db, with_operation=False, binding_changes={"plan_digest": "f" * 64})
    with pytest.raises(DBAPIError) as error, db.owner.begin() as conn:
        put(conn, "tool_operations", valid.operation)
        put(conn, "tool_operations", invalid.operation)
    assert error.value.orig.sqlstate == "23514"
    assert "model operation binding mismatch" in str(error.value.orig)


def test_set_constraints_immediate_then_more_dml_still_checks(db):
    first = seed(db, with_operation=False)
    second = seed(db, with_operation=False)
    invalid = seed(db, with_operation=False, binding_changes={"plan_digest": "f" * 64})
    with pytest.raises(DBAPIError) as error, db.owner.begin() as conn:
        put(conn, "tool_operations", first.operation)
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        put(conn, "tool_operations", second.operation)
        put(conn, "tool_operations", invalid.operation)
    assert error.value.orig.sqlstate == "23514"
    assert "model operation binding mismatch" in str(error.value.orig)


def test_set_checks_are_scoped_to_workspace_and_rls_isolates_rows(db):
    other = SimpleNamespace(owner=db.owner, app=db.app, a=db.b)
    other_seed = seed(other)
    case = running(db)
    _start(db, case)

    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM model_budget_accounts WHERE id=:id"),
                {"id": other_seed.account["id"]},
            )
            == 0
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM tool_operations WHERE id=:id"),
                {"id": other_seed.op},
            )
            == 0
        )
    with workspace_session(db.app, db.b.context) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM model_budget_accounts WHERE id=:id"),
                {"id": other_seed.account["id"]},
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM tool_operations WHERE id=:id"),
                {"id": other_seed.op},
            )
            == 1
        )

    # A second active actor in the SAME workspace is still owner-isolated.
    _add_member(db, db.b.u)
    same_workspace = WorkspaceContext(db.a.w, db.b.u)
    same_workspace_seed = seed(
        SimpleNamespace(
            owner=db.owner,
            app=db.app,
            a=SimpleNamespace(w=db.a.w, u=db.b.u, context=same_workspace),
        ),
        account_changes={"owner_actor_id": db.b.u, "authorized_by": db.b.u},
        budget_changes={"authorized_by": db.b.u},
    )
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM model_budget_accounts WHERE id=:id"),
                {"id": same_workspace_seed.account["id"]},
            )
            == 0
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM tool_operations WHERE id=:id"),
                {"id": same_workspace_seed.op},
            )
            == 0
        )
    with workspace_session(db.app, same_workspace) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM model_budget_accounts WHERE id=:id"),
                {"id": same_workspace_seed.account["id"]},
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM tool_operations WHERE id=:id"),
                {"id": same_workspace_seed.op},
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT cr_model_validate_budget(:run)"),
                {"run": same_workspace_seed.run},
            )
            == same_workspace_seed.account["id"]
        )


def test_same_workspace_owners_prepare_and_start_own_ledgers(db):
    _add_member(db, db.b.u)
    contexts = (db.a.context, WorkspaceContext(db.a.w, db.b.u))
    started = {}
    for context in contexts:
        env = _owner_env(db, context.actor_id)
        s = configured(env)
        lease = claim_run(
            env.app, context, s.run, "d3-owner-" + str(context.actor_id), lease_seconds=300
        )
        config, binding, payload = request(s, env)
        prepared = prepare_operation(
            env.app, context, s.run, config=config, binding=binding, payload=payload
        )
        assert prepared.reused is False
        start_operation(env.app, context, lease, prepared.operation_id)
        started[context.actor_id] = (s, prepared.operation_id)

    with db.owner.connect() as conn:
        rows = conn.execute(
            text("""
            SELECT o.id,o.account_id,o.status,
                (SELECT count(*) FROM tool_attempts a
                 WHERE a.workspace_id=o.workspace_id AND a.operation_id=o.id) attempts,
                (SELECT count(*) FROM usage_ledger u
                 WHERE u.workspace_id=o.workspace_id AND u.operation_id=o.id) usages,
                (SELECT count(*) FROM model_budget_accounts b
                 WHERE b.workspace_id=o.workspace_id AND b.id=o.account_id) accounts
            FROM tool_operations o WHERE o.id IN (:a,:b)
            """).bindparams(a=started[db.a.u][1], b=started[db.b.u][1]),
        ).all()
    assert len(rows) == 2
    assert all(row.status == "STARTED" for row in rows)
    assert all(row.attempts == 1 and row.usages == 1 and row.accounts == 1 for row in rows)
    assert {row.account_id for row in rows} == {
        started[db.a.u][0].account["id"],
        started[db.b.u][0].account["id"],
    }

    for context in contexts:
        own = started[context.actor_id]
        other = started[db.b.u if context.actor_id == db.a.u else db.a.u]
        with workspace_session(db.app, context) as session:
            assert (
                session.scalar(
                    text("SELECT count(*) FROM model_budget_accounts WHERE id=:id"),
                    {"id": own[0].account["id"]},
                )
                == 1
            )
            assert (
                session.scalar(
                    text("SELECT count(*) FROM model_budget_accounts WHERE id=:id"),
                    {"id": other[0].account["id"]},
                )
                == 0
            )
            assert (
                session.scalar(
                    text("SELECT count(*) FROM tool_operations WHERE id=:id"),
                    {"id": own[1]},
                )
                == 1
            )
            assert (
                session.scalar(
                    text("SELECT count(*) FROM tool_operations WHERE id=:id"),
                    {"id": other[1]},
                )
                == 0
            )
            assert (
                session.scalar(text("SELECT cr_model_validate_budget(:run)"), {"run": own[0].run})
                == own[0].account["id"]
            )
        with pytest.raises(DBAPIError) as error, workspace_session(db.app, context) as session:
            session.execute(text("SELECT cr_model_validate_budget(:run)"), {"run": other[0].run})
        assert error.value.orig.sqlstate == "42501"


@pytest.mark.parametrize("mode", ["cr_app", "maintenance"])
@pytest.mark.parametrize("owner", ["a", "b"])
def test_flags_require_budget_for_own_and_all_maintenance_owners(db, mode, owner):
    _add_member(db, db.b.u)
    actor = db.a.u if owner == "a" else db.b.u
    with pytest.raises(DBAPIError) as error, db.owner.begin() as conn:
        task, run = uuid4(), uuid4()
        conn.execute(
            text(
                "INSERT INTO research_tasks(workspace_id,id,owner_id,goal,status) "
                "VALUES (:w,:t,:u,'synthetic flags without budget','waiting_user')"
            ),
            {"w": db.a.w, "t": task, "u": actor},
        )
        conn.execute(
            text(
                "INSERT INTO research_runs(workspace_id,id,task_id,generation,status,"
                "graph_version,input_snapshot,budget) VALUES "
                "(:w,:r,:t,1,'waiting_user','research-v1','{}'::jsonb,'{}'::jsonb)"
            ),
            {"w": db.a.w, "r": run, "t": task},
        )
        conn.execute(
            text("UPDATE research_tasks SET current_run_id=:r WHERE workspace_id=:w AND id=:t"),
            {"w": db.a.w, "r": run, "t": task},
        )
        conn.execute(
            text(
                "UPDATE research_tasks SET model_ledger_required=true "
                "WHERE workspace_id=:w AND id=:t"
            ),
            {"w": db.a.w, "t": task},
        )
        conn.execute(
            text(
                "UPDATE research_runs SET model_ledger_required=true,"
                "graph_version='research-model-v2' WHERE workspace_id=:w AND id=:r"
            ),
            {"w": db.a.w, "r": run},
        )
        if mode == "cr_app":
            conn.execute(
                text(
                    "SELECT set_config('cr.workspace_id',:w,true),set_config('cr.actor_id',:u,true)"
                ),
                {"w": str(db.a.w), "u": str(actor)},
            )
            conn.execute(text("SET LOCAL ROLE cr_app"))
    assert error.value.orig.sqlstate == "23514"
    assert "model flags require matching budget" in str(error.value.orig)


def test_upgrade_0018_preserves_prepared_started_unknown_and_v2(db, monkeypatch):
    # The 0018 contract predates 0076, so seeded accounts use the historical ceiling.
    import test_model_ledger_coordinator

    historical_account = {
        "pricing_json": HISTORICAL_PRICE,
        "pricing_sha256": canonical_sha256(HISTORICAL_PRICE),
    }
    monkeypatch.setattr(test_model_ledger_coordinator, "PRICE_R1B", HISTORICAL_PRICE)
    admin = os.getenv("db_test_admin_url")
    password = os.getenv("db_test_app_password")
    assert admin and password
    admin_url = make_url(admin).set(drivername="postgresql+psycopg")
    database = "cr_d3_upgrade_" + uuid4().hex[:10]
    provisioner = create_engine(admin_url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        provisioner.dispose()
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
            migration(conn, "0018_model_consent_windows")
            conn.execute(
                text(
                    "INSERT INTO users(id,issuer,external_subject) VALUES (:u,'https://synthetic.invalid',:subject)"
                ),
                {"u": db.a.u, "subject": str(db.a.u)},
            )
            conn.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic D3 upgrade')"),
                {"w": db.a.w},
            )
            conn.execute(
                text(
                    "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
                ),
                {"id": uuid4(), "w": db.a.w, "u": db.a.u},
            )

        old = SimpleNamespace(owner=owner, app=app, a=db.a)
        with historical_transactions(app, "0018_model_consent_windows"):
            v2_task, _, _, v2_draft = create(old, account_changes=historical_account)
            decide_model_plan(
                old.app,
                old.a.context,
                v2_task,
                v2_draft["revision"],
                v2_draft["digest"],
                "confirmed",
                synthetic_config(),
            )

            def prepared_0018(worker):
                # Seed the historical schema without calling the current-head claim
                # API, which now requires the 0023 resume generation column.
                s = configured(old)
                with workspace_session(app, old.a.context) as session:
                    row = session.execute(
                        text("""
                        UPDATE research_runs SET status='running',lease_owner=:worker,
                            lease_until=now()+interval '5 minutes',fencing_token=fencing_token+1,
                            started_at=coalesce(started_at,now()) WHERE id=:run
                        RETURNING generation,fencing_token,input_snapshot,budget,
                            (SELECT goal FROM research_tasks WHERE id=:task) AS goal
                        """),
                        {"worker": worker, "run": s.run, "task": s.task},
                    ).one()
                    session.execute(
                        text(
                            "UPDATE research_tasks SET status='running',version=version+1 WHERE id=:task"
                        ),
                        {"task": s.task},
                    )
                lease = RunLease(
                    s.task,
                    s.run,
                    row.generation,
                    row.fencing_token,
                    row.goal,
                    row.input_snapshot,
                    row.budget,
                    worker,
                )
                config, binding, payload = request(s, old)
                operation = prepare_operation(
                    app, old.a.context, s.run, config=config, binding=binding, payload=payload
                )
                return s, lease, operation

            prepared_s, prepared_lease, prepared = prepared_0018("d3-prepared")
            started_s, started_lease, started = prepared_0018("d3-started")
            start_operation(old.app, old.a.context, started_lease, started.operation_id)
            unknown_s, unknown_lease, unknown = prepared_0018("d3-unknown")
            permit = start_operation(old.app, old.a.context, unknown_lease, unknown.operation_id)
            unknown_operation(old.app, old.a.context, unknown_lease, permit, "model_result_unknown")

        tables = (
            "tool_operations",
            "tool_attempts",
            "usage_ledger",
            "model_budget_accounts",
            "model_run_budgets",
            "model_run_consents",
            "research_tasks",
            "research_runs",
            "research_task_events",
            "research_outbox_events",
        )

        def snapshot():
            with owner.connect() as conn:
                return [
                    conn.execute(
                        text(
                            "SELECT to_jsonb(t)-ARRAY['resume_no','resume_key','resume_actor_id','delivery_no','removed_at'] "
                            "FROM " + table + " t ORDER BY "
                            "(to_jsonb(t)-ARRAY['resume_no','resume_key','resume_actor_id','delivery_no','removed_at'])::text"
                        )
                    ).all()
                    for table in tables
                ]

        before = snapshot()

        def repaired_by_0077(snap):
            # 0077 clears an UNKNOWN-only account block exactly once (blocked/version);
            # every other table and column must survive the upgrade unchanged.
            accounts = tables.index("model_budget_accounts")
            expected = [[row[0] for row in rows] for rows in snap]
            expected[accounts] = [
                {**row, "blocked": False, "version": row["version"] + 1}
                if row["blocked"] and not row["breached"]
                else row
                for row in expected[accounts]
            ]
            return normalized(expected)

        def normalized(snap):
            return [
                sorted(
                    (row if isinstance(row, dict) else row[0] for row in rows),
                    key=lambda item: json.dumps(item, sort_keys=True, default=str),
                )
                for rows in snap
            ]

        assert any(row[0]["blocked"] for row in before[tables.index("model_budget_accounts")])
        with owner.begin() as conn:
            migration(conn)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == BASELINE_REVISION
            assert conn.scalar(text("SELECT cr_model_consent_ready()")) is True
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM model_run_consents WHERE task_id=:task"),
                    {"task": v2_task},
                )
                == 1
            )
        assert normalized(snapshot()) == repaired_by_0077(before)
        assert database_health(app)["migration"] == BASELINE_REVISION

        start_operation(old.app, old.a.context, prepared_lease, prepared.operation_id)
        with owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT status FROM tool_operations WHERE id=:id"),
                    {"id": prepared.operation_id},
                )
                == "STARTED"
            )
            assert (
                conn.scalar(
                    text("SELECT status FROM tool_operations WHERE id=:id"),
                    {"id": started.operation_id},
                )
                == "STARTED"
            )
            assert (
                conn.scalar(
                    text("SELECT status FROM tool_operations WHERE id=:id"),
                    {"id": unknown.operation_id},
                )
                == "UNKNOWN"
            )
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM model_run_consents WHERE task_id=:task"),
                    {"task": v2_task},
                )
                == 1
            )
    finally:
        app.dispose()
        owner.dispose()
