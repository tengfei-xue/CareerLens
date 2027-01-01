"""R1a only: real disposable PostgreSQL/cr_app, synthetic maintenance records, no HTTP."""

import hashlib
import json
import runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from cr_core.models import Base
from cr_core.research.ledger_json import canonical_bytes, canonical_sha256
from cr_core.research.planning import ProfileInput
from cr_core.research.plans import create_plan, decide_plan
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import create_engine, event, insert, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_research_planning import profile_input

pytestmark = pytest.mark.integration
TABLES = (
    "model_budget_accounts",
    "model_run_budgets",
    "tool_operations",
    "tool_operation_evidence",
    "tool_attempts",
    "usage_ledger",
    "approvals",
)
PRICE = {
    "input_ceiling": 1000,
    "output_ceiling": 8192,
    "input_rate_micro": 2_000_000,
    "output_rate_micro": 4_000_000,
    "fixed_micro": 0,
    "rounding": "ceil_total_v1",
    "bounds_evidence_sha256": "a" * 64,
}
# Schemas before 0076_model_output_8192 only accept this output ceiling, so fixtures
# seeded into a historical revision must use pricing from that time.
HISTORICAL_OUTPUT_CEILING = 4096


def with_historical_ceiling(price):
    return {**price, "output_ceiling": HISTORICAL_OUTPUT_CEILING}


HISTORICAL_PRICE = with_historical_ceiling(PRICE)
CONFIG = {
    "provider": "deepseek",
    "model": "deepseek-flash",
    "adapter_version": "deepseek-strict-report-v1",
    "report_schema": "research-report-v1",
    "prompt_version": "synthetic-prompt-v1",
    "schema_sha256": "b" * 64,
    "thinking": "disabled",
    "max_tokens": 100,
    "max_request_bytes": 65536,
    "max_response_bytes": 131072,
    "total_timeout_ms": 30000,
    "allow_network": False,
}


def account_values(db, **changes):
    now = datetime.now(UTC)
    return dict(
        dict(
            workspace_id=db.a.w,
            id=uuid4(),
            authorization_version=uuid4().hex,
            owner_actor_id=db.a.u,
            authorized_by=db.a.u,
            authorization_evidence_sha256="c" * 64,
            provider="deepseek",
            model="deepseek-flash",
            currency="CNY",
            pricing_version="synthetic-only-v1",
            pricing_json=PRICE,
            pricing_sha256=canonical_sha256(PRICE),
            enabled=True,
            valid_from=now - timedelta(days=1),
            expires_at=now + timedelta(days=1),
            authorized_at=now,
            request_limit=1,
            input_token_limit=1000,
            output_token_limit=100,
            cost_limit_micro=2400,
        ),
        **changes,
    )


def put(conn, table, values):
    conn.execute(insert(Base.metadata.tables[table]).values(**values))


def seed(
    db,
    *,
    with_evidence=False,
    with_operation=True,
    graph_version="research-model-v2",
    config_changes=None,
    budget_changes=None,
    binding_changes=None,
    account_changes=None,
    existing_account=None,
):
    """Maintenance-only atomic configuration; never a runtime activation API."""
    draft = create_plan(db.app, db.a.context, uuid4(), ProfileInput.model_validate(profile_input()))
    decide_plan(db.app, db.a.context, UUID(draft["task_id"]), 1, draft["digest"], "confirmed")
    t, r, op = UUID(draft["task_id"]), UUID(draft["run_id"]), uuid4()
    a = (
        existing_account
        if existing_account is not None
        else account_values(db, **(account_changes or {}))
    )
    config = {**CONFIG, **(config_changes or {})}
    evidence = []
    if with_evidence:
        evidence.append(
            dict(
                ordinal=1,
                evidence_id="e1",
                source_id=uuid4(),
                source_version_id=uuid4(),
                chunk_id=uuid4(),
                source_sha256="a" * 64,
                manifest_sha256="b" * 64,
                chunk_sha256="c" * 64,
                locator_json={"path": "合成😀.md", "line": 1},
                locator_sha256=canonical_sha256({"path": "合成😀.md", "line": 1}),
            )
        )
    encoded_evidence = [
        {key: str(value) if isinstance(value, UUID) else value for key, value in item.items()}
        for item in evidence
    ]
    binding = dict(
        version="model-binding-v1",
        workspace_id=str(db.a.w),
        task_id=str(t),
        run_id=str(r),
        account_id=str(a["id"]),
        goal_sha256=hashlib.sha256(draft["snapshot"]["request"]["goal"].encode()).hexdigest(),
        plan_revision=1,
        plan_digest=draft["digest"],
        config_sha256=canonical_sha256(config),
        payload_sha256="d" * 64,
        evidence_sha256=canonical_sha256(encoded_evidence),
        provider="deepseek",
        model="deepseek-flash",
        endpoint="deepseek-beta-chat-completions",
        graph_version="research-model-v2",
    )
    binding.update(binding_changes or {})
    budget = dict(
        workspace_id=db.a.w,
        run_id=r,
        task_id=t,
        account_id=a["id"],
        plan_schema="profile-plan-v1",
        plan_revision=1,
        plan_digest=draft["digest"],
        authorization_digest="e" * 64,
        authorized_by=db.a.u,
        authorized_at=a["authorized_at"],
        config_json=config,
        config_sha256=canonical_sha256(config),
        request_limit=1,
        input_token_limit=1000,
        output_token_limit=100,
        cost_limit_micro=2400,
    )
    budget.update(budget_changes or {})
    operation = dict(
        workspace_id=db.a.w,
        id=op,
        task_id=t,
        run_id=r,
        account_id=a["id"],
        operation_slot="report.generate.v1",
        classification="paid_model",
        status="PREPARED",
        plan_revision=1,
        plan_digest=draft["digest"],
        binding_json=binding,
        binding_sha256=canonical_sha256(binding),
        payload_sha256="d" * 64,
        payload_bytes=4000,
        provider="deepseek",
        model="deepseek-flash",
        adapter_version="deepseek-strict-report-v1",
        report_schema="research-report-v1",
        config_sha256=canonical_sha256(config),
    )
    with db.owner.begin() as conn:
        for item in evidence:
            conn.execute(
                text(
                    "INSERT INTO sources(id,workspace_id,owner_id,kind,status) VALUES (:id,:w,:u,'web','active')"
                ),
                {"id": item["source_id"], "w": db.a.w, "u": db.a.u},
            )
            conn.execute(
                text("""INSERT INTO source_versions(id,workspace_id,source_id,content_hash,
                object_key,parser_version,index_config_version,storage_format,manifest_sha256)
                VALUES (:v,:w,:s,:hash,'synthetic/not-read','test','test','sha256-v1',:manifest)"""),
                {
                    "v": item["source_version_id"],
                    "w": db.a.w,
                    "s": item["source_id"],
                    "hash": item["source_sha256"],
                    "manifest": item["manifest_sha256"],
                },
            )
            conn.execute(
                text("""INSERT INTO chunks(id,workspace_id,source_version_id,ordinal,text,locator_json,content_hash)
                VALUES (:c,:w,:v,0,'synthetic',CAST(:locator AS jsonb),:hash)"""),
                {
                    "c": item["chunk_id"],
                    "w": db.a.w,
                    "v": item["source_version_id"],
                    "locator": json.dumps(item["locator_json"]),
                    "hash": item["chunk_sha256"],
                },
            )
            conn.execute(
                text("UPDATE source_versions SET index_status='ready' WHERE id=:v"),
                {"v": item["source_version_id"]},
            )
        conn.execute(
            text("UPDATE research_tasks SET model_ledger_required=true WHERE id=:t"), {"t": t}
        )
        conn.execute(
            text(
                "UPDATE research_runs SET model_ledger_required=true,graph_version=:graph WHERE id=:r"
            ),
            {"r": r, "graph": graph_version},
        )
        if existing_account is None:
            put(conn, "model_budget_accounts", a)
        put(conn, "model_run_budgets", budget)
        if graph_version == "research-model-v2" and with_operation:
            put(conn, "tool_operations", operation)
        for item in evidence if with_operation else []:
            put(
                conn,
                "tool_operation_evidence",
                {**item, "workspace_id": db.a.w, "operation_id": op},
            )
    return SimpleNamespace(
        task=t, run=r, op=op, account=a, budget=budget, operation=operation, evidence=evidence
    )


def test_bootstrap_repeat_metadata_and_restricted_executor(db):
    bootstrap = runpy.run_path(str(Path("scripts/bootstrap_database.py")))["bootstrap"]
    from cr_core.config import Settings

    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        migration_database_url=db.owner.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    bootstrap(settings)
    bootstrap(settings)
    with db.owner.connect() as conn:
        assert conn.scalar(text("SELECT to_regrole('cr_identity_provisioner') IS NULL"))
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
        row = conn.execute(
            text("""SELECT rolcanlogin,rolinherit,rolsuper,rolbypassrls,
            rolcreatedb,rolcreaterole,rolreplication FROM pg_roles WHERE rolname='cr_model_ledger_executor'""")
        ).one()
        assert not any(row)
        assert (
            conn.scalar(
                text("""SELECT count(*) FROM pg_auth_members m JOIN pg_roles r
            ON r.oid=m.member OR r.oid=m.roleid WHERE r.rolname='cr_model_ledger_executor'""")
            )
            == 0
        )
        assert (
            conn.scalar(
                text("""SELECT count(*) FROM pg_class c JOIN pg_roles r ON c.relowner=r.oid
            WHERE r.rolname='cr_model_ledger_executor'""")
            )
            == 0
        )
        assert (
            conn.scalar(
                text("""SELECT count(*) FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid
            WHERE r.rolname='cr_model_ledger_executor'""")
            )
            == 0
        )
        f = conn.execute(
            text("""SELECT p.prosecdef,r.rolname,p.proconfig FROM pg_proc p
            JOIN pg_roles r ON r.oid=p.proowner WHERE p.proname='cr_model_validate_budget'""")
        ).one()
        assert f.prosecdef and f.rolname == "cr_model_ledger_executor"
        assert set(f.proconfig) == {"search_path=pg_catalog, public", "row_security=on"}
        assert (
            conn.scalar(
                text("""SELECT count(*) FROM pg_proc p,
            LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
            WHERE p.proname LIKE 'cr_model_%' AND a.grantee=0 AND a.privilege_type='EXECUTE'""")
            )
            == 0
        )
        assert (
            conn.scalar(
                text("""SELECT count(*) FROM pg_proc WHERE proname IN
            ('start_model_operation','finish_model_operation','prepare_model_operation','mark_model_operation_unknown')""")
            )
            == 0
        )
    with pytest.raises(DBAPIError), db.app.begin() as conn:
        conn.exec_driver_sql("SET ROLE cr_model_ledger_executor")


@pytest.mark.parametrize("table", TABLES)
def test_runtime_select_only_no_dml_or_ddl_even_with_forged_gucs(db, table):
    with db.owner.connect() as conn:
        assert conn.execute(
            text("SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE relname=:name"),
            {"name": table},
        ).one() == (True, True)
    for sql in (
        f"DELETE FROM {table}",
        f"UPDATE {table} SET workspace_id=workspace_id",
        f"INSERT INTO {table} DEFAULT VALUES",
        f"TRUNCATE {table}",
        f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
    ):
        with pytest.raises(DBAPIError) as err, workspace_session(db.app, db.a.context) as session:
            session.execute(text("SELECT set_config('cr.model_internal','true',true)"))
            session.execute(text(sql))
        assert err.value.orig.sqlstate == "42501"
    with db.app.connect() as conn:
        assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0


def test_owner_space_and_revocation_isolation_real_cr_app(db):
    s = seed(db)
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.scalar(text("SELECT count(*) FROM tool_operations WHERE id=:op"), {"op": s.op})
            == 1
        )
        assert (
            session.scalar(text("SELECT cr_model_validate_budget(:r)"), {"r": s.run})
            == s.account["id"]
        )
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member') ON CONFLICT DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    for context in (db.b.context, WorkspaceContext(db.a.w, db.b.u)):
        with workspace_session(db.app, context) as session:
            for table in ("tool_operations", "model_run_budgets", "model_budget_accounts"):
                assert session.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        with pytest.raises(DBAPIError) as err, workspace_session(db.app, context) as session:
            session.execute(text("SELECT cr_model_validate_budget(:r)"), {"r": s.run})
        assert err.value.orig.sqlstate == "42501"
    with pytest.raises(DBAPIError), db.app.connect() as conn:
        conn.execute(text("SELECT cr_model_validate_budget(:r)"), {"r": s.run})
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": db.a.w, "u": db.a.u},
        )
    try:
        with db.app.begin() as conn:
            conn.execute(
                text(
                    "SELECT set_config('cr.workspace_id',:w,true),set_config('cr.actor_id',:u,true)"
                ),
                {"w": str(db.a.w), "u": str(db.a.u)},
            )
            assert conn.scalar(text("SELECT count(*) FROM tool_operations")) == 0
            with pytest.raises(DBAPIError):
                conn.execute(text("SELECT cr_model_validate_budget(:r)"), {"r": s.run})
    finally:
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE memberships SET status='active' WHERE workspace_id=:w AND user_id=:u"),
                {"w": db.a.w, "u": db.a.u},
            )


@pytest.mark.parametrize(
    "value",
    [
        {"中": "中文😀", "a": ['\n\r\t\b\f"\\/', None, True, False, -2, 0]},
        {"😀": {"z": 12, "é": "e\u0301", "A": "\u2028\u2029"}, "a": [{"b": [1, 2, 3]}]},
        {"\x01": "\x1f", "a": "<>&", "a\n": "正文"},
        [],
        {},
        "中文😀",
        -9999999999999999999999,
    ],
)
def test_python_postgres_canonical_json_vectors(db, value):
    with workspace_session(db.app, db.a.context) as session:
        result = session.execute(
            text(
                "SELECT cr_model_canonical(CAST(:j AS jsonb)),cr_model_json_sha(CAST(:j AS jsonb))"
            ),
            {"j": json.dumps(value, ensure_ascii=False)},
        ).one()
    assert result[0].encode() == canonical_bytes(value)
    assert result[1] == canonical_sha256(value)


def test_representation_cannot_create_new_hash_identity(db):
    documents = ['{"b": "\\u4e2d\\ud83d\\ude00", "a": [1, true]}', '{"a":[1,true],"b":"中😀"}']
    with workspace_session(db.app, db.a.context) as session:
        hashes = [
            session.scalar(text("SELECT cr_model_json_sha(CAST(:j AS jsonb))"), {"j": raw})
            for raw in documents
        ]
    assert hashes == [canonical_sha256({"b": "中😀", "a": [1, True]})] * 2
    for value in (1.0, {"n": float("nan")}, {"n": 0.1}, {"x": (1, 2)}, "\x00"):
        with pytest.raises(ValueError):
            canonical_bytes(value)
    for raw in ("1.0", '{"n": 0.1}'):
        with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
            session.scalar(text("SELECT cr_model_json_sha(CAST(:j AS jsonb))"), {"j": raw})


@pytest.mark.parametrize(
    "changes",
    [
        {"request_limit": -1},
        {"cost_limit_micro": -1},
        {"input_token_limit": -1},
        {"output_token_limit": -1},
        {"version": 0},
        {"cost_limit_micro": 2**63},
        {"pricing_sha256": "f" * 64},
        {"currency": "USD"},
        {"provider": "other"},
        {"authorization_evidence_sha256": "A" * 64},
        {"requests_committed": 2},
        {"held_cost_micro": 2401},
        {"held_cost_micro": 1},
        {"settled_cost_micro": 1},
        {"pricing_json": {**PRICE, "extra": "forbidden"}},
        {"pricing_json": {**PRICE, "input_ceiling": "1000"}},
        {"pricing_json": {**PRICE, "input_rate_micro": 0}},
    ],
)
def test_invalid_account_numbers_hash_and_totals_rejected(db, changes):
    values = account_values(db, **changes)
    if "pricing_json" in changes:
        values["pricing_sha256"] = canonical_sha256(values["pricing_json"])
    with pytest.raises(DBAPIError) as error, db.owner.begin() as conn:
        put(conn, "model_budget_accounts", values)
    assert error.value.orig.sqlstate in {"23514", "22003"}


def test_operation_slot_foreign_keys_and_binding_immutable(db):
    s = seed(db)
    for changes, code in (
        ({"id": uuid4()}, "23505"),
        # The slot is unique per run, so a changed task with the same run now
        # trips that constraint before the task/run FK can be evaluated.
        ({"id": uuid4(), "task_id": uuid4()}, "23505"),
        ({"id": uuid4(), "workspace_id": db.b.w}, "23503"),
        ({"id": uuid4(), "run_id": uuid4(), "task_id": uuid4()}, "23503"),
    ):
        with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
            put(conn, "tool_operations", {**s.operation, **changes})
        assert err.value.orig.sqlstate == code
    for sql in (
        "UPDATE tool_operations SET payload_sha256='" + "a" * 64 + "' WHERE id=:op",
        "UPDATE tool_operations SET status='STARTED' WHERE id=:op",
        "UPDATE tool_operations SET operation_slot='other' WHERE id=:op",
        "DELETE FROM tool_operations WHERE id=:op",
        "UPDATE model_budget_accounts SET request_limit=999 WHERE id=:account",
        "DELETE FROM model_run_budgets WHERE run_id=:run",
    ):
        with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
            conn.execute(text(sql), {"op": s.op, "account": s.account["id"], "run": s.run})
        assert err.value.orig.sqlstate == "23514"


def test_schema_has_no_post_prepared_or_reconciliation_write_path(db):
    s = seed(db)
    for status in ("STARTED", "SUCCEEDED", "FAILED", "UNKNOWN", "OTHER"):
        with pytest.raises(DBAPIError), db.owner.begin() as conn:
            put(conn, "tool_operations", {**s.operation, "id": uuid4(), "status": status})
    # Even maintenance cannot fabricate consumption before R1b implements an entry point.
    for table in ("tool_attempts", "usage_ledger"):
        with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
            conn.exec_driver_sql(f"INSERT INTO {table} DEFAULT VALUES")
        assert err.value.orig.sqlstate == "23514"
    with db.owner.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM usage_ledger")) == 0
        assert (
            conn.scalar(
                text("SELECT sum(requests_committed+held_cost_micro) FROM model_budget_accounts")
            )
            == 0
        )


def test_valid_evidence_binding_and_history_survives_revocation(db):
    s = seed(db, with_evidence=True)
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM tool_operation_evidence WHERE operation_id=:op"),
                {"op": s.op},
            )
            == 1
        )
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE sources SET status='disabled' WHERE id=:s"),
            {"s": s.evidence[0]["source_id"]},
        )
    # Revocation must not make an immutable historical input prevent unrelated DB work.
    from cr_core.research.tasks import create_task

    assert create_task(db.app, db.a.context, "synthetic independent task").task_id
    for changes, code in (
        ({"source_id": uuid4()}, "23503"),
        ({"chunk_id": db.b.c, "source_version_id": db.b.v, "source_id": db.b.s}, "23503"),
        ({"locator_sha256": "f" * 64}, "23514"),
    ):
        values = {
            **s.evidence[0],
            "workspace_id": db.a.w,
            "operation_id": s.op,
            "ordinal": 2,
            "evidence_id": "e2",
            "chunk_id": s.evidence[0]["chunk_id"] if "locator_sha256" in changes else uuid4(),
            **changes,
        }
        with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
            put(conn, "tool_operation_evidence", values)
        assert err.value.orig.sqlstate == code


def test_marked_task_cannot_publish_or_downgrade_with_runtime_sql(db):
    s = seed(db)
    attacks = (
        ("UPDATE research_tasks SET model_ledger_required=false WHERE id=:t", {}),
        ("UPDATE research_runs SET model_ledger_required=false WHERE id=:r", {}),
        ("UPDATE research_runs SET graph_version='research-v1' WHERE id=:r", {}),
        ("UPDATE research_runs SET input_snapshot='{}' WHERE id=:r", {}),
        ("UPDATE research_tasks SET status='succeeded' WHERE id=:t", {}),
        ("UPDATE research_runs SET status='succeeded' WHERE id=:r", {}),
        ("UPDATE research_tasks SET status='partial' WHERE id=:t", {}),
        (
            "INSERT INTO research_reports(workspace_id,id,task_id,run_id,revision,schema_version,body_json) VALUES (:w,:report,:t,:r,1,'research-report-v1','{}')",
            {"w": db.a.w, "report": uuid4()},
        ),
    )
    for sql, extra in attacks:
        with pytest.raises(DBAPIError) as err, workspace_session(db.app, db.a.context) as session:
            session.execute(text(sql), {"t": s.task, "r": s.run, **extra})
        assert err.value.orig.sqlstate in {"23514", "42501"}
    with db.owner.connect() as conn:
        assert (
            conn.scalar(text("SELECT count(*) FROM research_reports WHERE run_id=:r"), {"r": s.run})
            == 0
        )


def test_marker_cannot_be_enabled_without_atomic_matching_configuration(db):
    from cr_core.research.tasks import create_task

    t = create_task(db.app, db.a.context, "synthetic unmarked")
    for table, key in (("research_tasks", t.task_id), ("research_runs", t.run_id)):
        for engine in (db.app, db.owner):
            with pytest.raises(DBAPIError):
                if engine is db.app:
                    with workspace_session(engine, db.a.context) as session:
                        session.execute(
                            text(f"UPDATE {table} SET model_ledger_required=true WHERE id=:id"),
                            {"id": key},
                        )
                else:
                    with engine.begin() as conn:
                        conn.execute(
                            text(f"UPDATE {table} SET model_ledger_required=true WHERE id=:id"),
                            {"id": key},
                        )


def test_upgrade_0011_failure_is_atomic_and_success_preserves_records(db):
    name = "cr_model_upgrade_" + uuid4().hex[:12]
    provisioner = create_engine(db.owner.url, isolation_level="AUTOCOMMIT")
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        provisioner.dispose()
    engine = create_engine(db.owner.url.set(database=name), hide_parameters=True)
    try:
        with engine.begin() as conn:
            migration(conn, "0011_source_integrity")
            conn.execute(
                text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic retained 0011')"),
                {"w": db.a.w},
            )

        def fail_after_tables(conn, cursor, statement, parameters, context, many):
            if "CREATE FUNCTION cr_model_r1a_guard" in statement:
                raise RuntimeError("synthetic migration stop")

        event.listen(engine, "before_cursor_execute", fail_after_tables)
        try:
            with (
                pytest.raises(RuntimeError, match="synthetic migration stop"),
                engine.begin() as conn,
            ):
                migration(conn)
        finally:
            event.remove(engine, "before_cursor_execute", fail_after_tables)
        with engine.connect() as conn:
            assert (
                conn.scalar(text("SELECT version_num FROM alembic_version"))
                == "0011_source_integrity"
            )
            assert conn.scalar(text("SELECT to_regclass('model_budget_accounts')")) is None
            assert (
                conn.scalar(text("SELECT count(*) FROM pg_proc WHERE proname='cr_model_canonical'"))
                == 0
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT count(*) FROM information_schema.columns WHERE table_name='research_tasks' AND column_name='model_ledger_required'"
                    )
                )
                == 0
            )
        with engine.begin() as conn:
            migration(conn)
            migration(conn)
            assert (
                conn.scalar(text("SELECT name FROM workspaces WHERE id=:w"), {"w": db.a.w})
                == "synthetic retained 0011"
            )
            assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []
    finally:
        engine.dispose()
