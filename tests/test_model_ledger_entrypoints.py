"""R1a workflow/schema attack tests; no actual generation, storage or HTTP."""

import json
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cr_core.research.tasks import (
    ResearchTaskError,
    assert_run_continues,
    claim_run,
    create_task,
)
from cr_core.research.workflow import execute_claimed_run
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_ledger_schema import CONFIG, put, seed

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("graph_version", ["research-v1", "research-model-v2", "unsupported-v99"])
def test_marked_run_is_rejected_before_settings_or_any_client(db, monkeypatch, graph_version):
    configured = seed(db, graph_version=graph_version)
    lease = claim_run(db.app, db.a.context, configured.run, "synthetic-legacy-worker")

    def forbidden(*args, **kwargs):
        pytest.fail("Unsupported workflow reached configuration, model, source or storage")

    monkeypatch.setattr("cr_core.config.get_settings", forbidden)
    for name in (
        "create_embedding_backend",
        "storage_client",
        "acquire_markdown",
        "checkpoint_for",
    ):
        monkeypatch.setattr("cr_core.research.workflow." + name, forbidden)
    with pytest.raises(ResearchTaskError, match="model_workflow_not_enabled"):
        execute_claimed_run(db.app, db.a.context, lease)
    with pytest.raises(ResearchTaskError, match="model_workflow_not_enabled"):
        assert_run_continues(db.app, db.a.context, lease, time.monotonic())
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM research_reports WHERE run_id=:r"), {"r": lease.run_id}
            )
            == 0
        )
        assert conn.scalar(text("SELECT count(*) FROM usage_ledger")) == 0


def test_unmarked_unsupported_graph_also_stops_before_side_effects(db, monkeypatch):
    task = create_task(db.app, db.a.context, "synthetic future graph")
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET graph_version='unsupported-v99' WHERE id=:id"),
            {"id": task.run_id},
        )
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-unsupported-worker")
    monkeypatch.setattr("cr_core.config.get_settings", lambda: pytest.fail("settings accessed"))
    with pytest.raises(ResearchTaskError, match="model_workflow_not_enabled"):
        execute_claimed_run(db.app, db.a.context, lease)
    with pytest.raises(DBAPIError), workspace_session(db.app, db.a.context) as session:
        session.execute(
            text("UPDATE research_runs SET status='succeeded' WHERE id=:r"), {"r": task.run_id}
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"max_tokens": 0},
        {"max_tokens": 8193},
        {"max_tokens": "100"},
        {"max_request_bytes": 131073},
        {"max_response_bytes": 262145},
        {"total_timeout_ms": 300001},
        {"allow_network": "true"},
        {"provider": "other"},
        {"extra": "forbidden"},
        {"schema_sha256": "A" * 64},
    ],
)
def test_invalid_closed_config_rejected_atomically(db, changes):
    with db.owner.connect() as conn:
        before = conn.scalar(text("SELECT count(*) FROM model_run_budgets"))
    with pytest.raises(DBAPIError) as err:
        seed(db, config_changes=changes)
    assert err.value.orig.sqlstate == "23514"
    with db.owner.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM model_run_budgets")) == before
        assert (
            conn.scalar(
                text("""SELECT count(*) FROM research_tasks t WHERE model_ledger_required
            AND NOT EXISTS (SELECT 1 FROM model_run_budgets b WHERE b.workspace_id=t.workspace_id AND b.task_id=t.id)""")
            )
            == 0
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"plan_revision": 2},
        {"plan_digest": "f" * 64},
        {"config_sha256": "e" * 64},
        {"request_limit": 2},
        {"cost_limit_micro": 2401},
        {"requests_committed": 1},
        {"held_cost_micro": 1},
    ],
)
def test_budget_requires_real_confirmed_plan_caps_hash_and_zero_unconsumed_totals(db, changes):
    with pytest.raises(DBAPIError) as err:
        seed(db, budget_changes=changes)
    assert err.value.orig.sqlstate == "23514"


@pytest.mark.parametrize(
    "changes",
    [
        {"workspace_id": str(uuid4())},
        {"goal_sha256": "f" * 64},
        {"evidence_sha256": "b" * 64},
        {"payload_sha256": "a" * 64},
        {"plan_revision": 2},
        {"config_sha256": "a" * 64},
        {"extra": "forbidden"},
    ],
)
def test_binding_json_cannot_self_authorize_even_with_a_matching_recomputed_hash(db, changes):
    with pytest.raises(DBAPIError) as err:
        seed(db, binding_changes=changes)
    assert err.value.orig.sqlstate == "23514"


def test_disabled_expired_or_blocked_account_cannot_pass_readonly_validator(db):
    old = datetime.now(UTC) - timedelta(days=3)
    for changes in (
        {"enabled": False},
        {"blocked": True},
        {"valid_from": old, "expires_at": old + timedelta(days=1), "authorized_at": old},
    ):
        configured = seed(db, account_changes=changes)
        with pytest.raises(DBAPIError) as err, workspace_session(db.app, db.a.context) as session:
            session.execute(text("SELECT cr_model_validate_budget(:r)"), {"r": configured.run})
        assert err.value.orig.sqlstate == "42501"
    # Maintenance identity cannot impersonate an application session through this function.
    configured = seed(db)
    with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
        conn.execute(
            text("SELECT set_config('cr.workspace_id',:w,true),set_config('cr.actor_id',:u,true)"),
            {"w": str(db.a.w), "u": str(db.a.u)},
        )
        conn.execute(text("SELECT cr_model_validate_budget(:r)"), {"r": configured.run})
    assert err.value.orig.sqlstate == "42501"


def test_approval_is_bound_immutable_and_not_a_retry_capability(db):
    s = seed(db)
    approval = dict(
        workspace_id=db.a.w,
        id=uuid4(),
        operation_id=s.op,
        account_id=s.account["id"],
        actor_id=db.a.u,
        decision="STOP_KEEP_HOLD",
        operation_version=1,
        binding_sha256=s.operation["binding_sha256"],
        payload_sha256=s.operation["payload_sha256"],
        plan_digest=s.operation["plan_digest"],
        pricing_sha256=s.account["pricing_sha256"],
        evidence_sha256="f" * 64,
        reason_code="unverifiable_execution",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    with db.owner.begin() as conn:
        put(conn, "approvals", approval)
    with workspace_session(db.app, db.a.context) as session:
        assert (
            session.scalar(
                text("SELECT decision FROM approvals WHERE id=:id"), {"id": approval["id"]}
            )
            == "STOP_KEEP_HOLD"
        )
    for changes in (
        {"id": uuid4(), "binding_sha256": "c" * 64, "evidence_sha256": "a" * 64},
        {"id": uuid4(), "operation_version": 2, "evidence_sha256": "b" * 64},
        {"id": uuid4(), "decision": "RETRY", "evidence_sha256": "c" * 64},
        {"id": uuid4(), "consumed_at": datetime.now(UTC), "evidence_sha256": "d" * 64},
    ):
        with pytest.raises(DBAPIError) as err, db.owner.begin() as conn:
            put(conn, "approvals", {**approval, **changes})
        assert err.value.orig.sqlstate == "23514"
    with pytest.raises(DBAPIError), db.owner.begin() as conn:
        conn.execute(
            text("UPDATE approvals SET consumed_at=now() WHERE id=:id"), {"id": approval["id"]}
        )
    with workspace_session(db.app, db.b.context) as session:
        assert session.scalar(text("SELECT count(*) FROM approvals")) == 0


def test_executor_write_grants_are_coordinator_scoped(db):
    with db.app.connect() as conn:
        rows = conn.execute(
            text("""SELECT c.relname,
            has_table_privilege('cr_model_ledger_executor',c.oid,'INSERT') AS can_insert,
            has_table_privilege('cr_model_ledger_executor',c.oid,'UPDATE') AS can_update,
            has_table_privilege('cr_model_ledger_executor',c.oid,'DELETE') AS can_delete,
            has_table_privilege('cr_model_ledger_executor',c.oid,'TRUNCATE') AS can_truncate,
            has_table_privilege('cr_model_ledger_executor',c.oid,'REFERENCES') AS can_references,
            has_table_privilege('cr_model_ledger_executor',c.oid,'TRIGGER') AS can_trigger
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind='r'""")
        ).all()
        actual = {
            row.relname: (
                row.can_insert,
                row.can_update,
                row.can_delete,
                row.can_truncate,
                row.can_references,
                row.can_trigger,
            )
            for row in rows
        }
        assert {name for name, privileges in actual.items() if any(privileges)} == {
            "model_budget_accounts",
            "model_run_budgets",
            "tool_attempts",
            "tool_operations",
            "usage_ledger",
            "tool_operation_evidence",
            "research_task_events",
            "model_run_evidence_seals",
            "model_run_evidence_seal_items",
        }
        assert all(not any(privileges[2:]) for privileges in actual.values())
        assert actual["model_budget_accounts"][:2] == (False, True)
        assert actual["model_run_budgets"][:2] == (False, True)
        assert actual["tool_attempts"][:2] == (True, True)
        assert actual["tool_operations"][:2] == (True, True)
        assert actual["usage_ledger"][:2] == (True, True)
        assert actual["tool_operation_evidence"][:2] == (True, False)
        assert actual["model_run_evidence_seals"][:2] == (True, False)
        assert actual["model_run_evidence_seal_items"][:2] == (True, False)
        assert conn.scalar(
            text(
                "SELECT has_column_privilege('cr_model_ledger_executor','research_tasks','status','UPDATE')"
            )
        )
        assert conn.scalar(
            text(
                "SELECT has_column_privilege('cr_model_ledger_executor','research_runs','status','UPDATE')"
            )
        )
        assert conn.scalar(
            text("SELECT public.cr_model_config_valid(CAST(:c AS jsonb))"),
            {"c": json.dumps(CONFIG)},
        )
