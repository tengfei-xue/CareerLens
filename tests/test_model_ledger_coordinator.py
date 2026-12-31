"""R1b durable coordinator tests against real isolated PostgreSQL/cr_app."""

import pytest
from cr_core.research.ledger_coordinator import (
    finish_operation,
    payload_sha256,
    prepare_operation,
    start_operation,
    unknown_operation,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.tasks import claim_run
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_ledger_schema import CONFIG, PRICE, seed

pytestmark = pytest.mark.integration


PRICE_R1B = PRICE


def configured(db):
    budget_config = {**CONFIG, "max_tokens": 20}
    return seed(
        db,
        with_operation=False,
        account_changes={
            "pricing_json": PRICE_R1B,
            "pricing_sha256": canonical_sha256(PRICE_R1B),
        },
        budget_changes={
            "input_token_limit": 1000,
            "output_token_limit": 20,
            "cost_limit_micro": 2400,
            "config_json": budget_config,
            "config_sha256": canonical_sha256(budget_config),
        },
    )


def request(s, db, config=None, payload=b'{"synthetic":true}'):
    config = config or {**CONFIG, "max_tokens": 20}
    digest = payload_sha256(payload)
    binding = {
        "version": "model-binding-v1",
        "workspace_id": str(db.a.w),
        "task_id": str(s.task),
        "run_id": str(s.run),
        "account_id": str(s.account["id"]),
        "goal_sha256": s.operation["binding_json"]["goal_sha256"],
        "plan_revision": 1,
        "plan_digest": s.operation["plan_digest"],
        "config_sha256": canonical_sha256(config),
        "payload_sha256": digest,
        "evidence_sha256": canonical_sha256([]),
        "provider": "deepseek",
        "model": "deepseek-flash",
        "endpoint": "deepseek-beta-chat-completions",
        "graph_version": "research-model-v2",
    }
    return config, binding, payload


def running(db):
    s = configured(db)
    lease = claim_run(db.app, db.a.context, s.run, "r1b-worker")
    config, binding, payload = request(s, db)
    return s, lease, config, binding, payload


def test_prepare_is_server_stable_and_conflicts_are_rejected(db):
    s, lease, config, binding, payload = running(db)
    first = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    second = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    assert first.operation_id == second.operation_id
    assert not first.reused and second.reused
    altered = {**binding, "endpoint": "deepseek-beta-chat-completions-v2"}
    with pytest.raises(DBAPIError) as err:
        prepare_operation(
            db.app, db.a.context, lease.run_id, config=config, binding=altered, payload=payload
        )
    assert err.value.orig.sqlstate == "23505"


def test_start_finish_reuse_uses_one_atomic_reservation_and_zero_extra_posts(db):
    s, lease, config, binding, payload = running(db)
    prepared = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    permit = start_operation(db.app, db.a.context, lease, prepared.operation_id)
    result = {"schema_version": "research-report-v1", "claims": [], "unknowns": ["synthetic"]}
    finish_operation(
        db.app,
        db.a.context,
        lease,
        permit,
        result,
        {"input_tokens": 10, "output_tokens": 5},
        response=payload,
    )
    with db.owner.connect() as conn:
        row = conn.execute(
            text("""SELECT o.status,u.cost_status,u.held_cost_micro,a.held_cost_micro,
                a.requests_committed,b.requests_committed FROM tool_operations o
                JOIN usage_ledger u ON u.workspace_id=o.workspace_id AND u.operation_id=o.id
                JOIN model_budget_accounts a ON a.workspace_id=o.workspace_id AND a.id=o.account_id
                JOIN model_run_budgets b ON b.workspace_id=o.workspace_id AND b.run_id=o.run_id
                WHERE o.id=:op"""),
            {"op": prepared.operation_id},
        ).one()
    assert tuple(row) == ("SUCCEEDED", "REPORTED", 2080, 2080, 1, 1)


def test_second_start_and_bad_usage_are_fenced_without_second_reservation(db):
    s, lease, config, binding, payload = running(db)
    prepared = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    permit = start_operation(db.app, db.a.context, lease, prepared.operation_id)
    with pytest.raises(DBAPIError):
        start_operation(db.app, db.a.context, lease, prepared.operation_id)
    finish_operation(
        db.app,
        db.a.context,
        lease,
        permit,
        {"schema_version": "research-report-v1"},
        {"input_tokens": 1001, "output_tokens": 1},
    )
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT status FROM tool_operations WHERE id=:id"),
                {"id": prepared.operation_id},
            )
            == "SUCCEEDED"
        )
        assert conn.scalar(
            text("SELECT blocked AND breached FROM model_budget_accounts WHERE id=:id"),
            {"id": s.account["id"]},
        )


def test_unknown_freezes_run_but_not_the_whole_account(db):
    s, lease, config, binding, payload = running(db)
    prepared = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    permit = start_operation(db.app, db.a.context, lease, prepared.operation_id)
    unknown_operation(db.app, db.a.context, lease, permit, "model_timeout_unknown")
    with db.owner.connect() as conn:
        row = conn.execute(
            text("""SELECT o.status,u.cost_status,u.held_cost_micro,a.blocked,b.blocked,
                r.status,t.status FROM tool_operations o
                JOIN usage_ledger u ON u.operation_id=o.id AND u.workspace_id=o.workspace_id
                JOIN model_budget_accounts a ON a.id=o.account_id AND a.workspace_id=o.workspace_id
                JOIN model_run_budgets b ON b.run_id=o.run_id AND b.workspace_id=o.workspace_id
                JOIN research_runs r ON r.id=o.run_id AND r.workspace_id=o.workspace_id
                JOIN research_tasks t ON t.id=o.task_id AND t.workspace_id=o.workspace_id
                WHERE o.id=:id"""),
            {"id": prepared.operation_id},
        ).one()
    # The unknown result freezes this run's budget and keeps the full hold, but
    # the account authorization itself stays usable for the next run.
    assert tuple(row) == ("UNKNOWN", "UNKNOWN", 2080, False, True, "reconciling", "reconciling")


def test_stale_fence_cannot_start_operation(db):
    s, lease, config, binding, payload = running(db)
    prepared = prepare_operation(
        db.app, db.a.context, lease.run_id, config=config, binding=binding, payload=payload
    )
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": lease.run_id},
        )
    newer = claim_run(db.app, db.a.context, lease.run_id, "r1b-new-worker")
    assert newer.fencing_token > lease.fencing_token
    with pytest.raises(DBAPIError):
        start_operation(db.app, db.a.context, lease, prepared.operation_id)
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text("SELECT status FROM tool_operations WHERE id=:op"),
                {"op": prepared.operation_id},
            )
            == "PREPARED"
        )
