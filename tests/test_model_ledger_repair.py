"""R1b-R2 contract tests: disposable PG/cr_app, synthetic objects/loopback only."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import pytest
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
    unknown_operation,
)
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_http import DeepSeekHTTPTransport
from cr_core.research.tasks import claim_run, request_cancel, request_pause
from cr_core.sources.publication import publish_bundle
from cr_core.tenancy import workspace_session
from historical_transactions import historical_transactions
from model_loopback import loopback_route
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_database import migration
from test_model_ledger_coordinator import request, running
from test_model_ledger_schema import CONFIG, PRICE, put, seed
from test_report_generation import encoded, envelope, output
from test_source_publication import artifact as artifact
from test_source_retrieval import reference
from test_source_retrieval import store as store

pytestmark = pytest.mark.integration
RESULT = {"synthetic": True}
USAGE = {"input_tokens": 10, "output_tokens": 5}


def prepared_call(db, *, timeout_ms=30000):
    cfg = {**CONFIG, "max_tokens": 20, "total_timeout_ms": timeout_ms}
    s = seed(
        db,
        with_operation=False,
        budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
    )
    lease = claim_run(db.app, db.a.context, s.run, "repair-worker")
    cfg, binding, payload = request(s, db, config=cfg)
    prepared = prepare_operation(
        db.app, db.a.context, s.run, config=cfg, binding=binding, payload=payload
    )
    return s, lease, prepared


def state(db, op):
    with db.owner.connect() as conn:
        return conn.execute(
            text("""SELECT o.status,u.cost_status,u.held_cost_micro,u.reported_input_tokens,
            u.reported_output_tokens,u.reported_estimate_micro FROM tool_operations o
            LEFT JOIN usage_ledger u ON u.workspace_id=o.workspace_id AND u.operation_id=o.id WHERE o.id=:op"""),
            {"op": op},
        ).one()


@contextmanager
def loopback(monkeypatch, response, before_response=None):
    posts = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            posts.append(self.rfile.read(int(self.headers["Content-Length"])))
            if before_response is not None:
                before_response()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever)
    worker.start()
    monkeypatch.setattr(
        "cr_core.research.model_http._route",
        loopback_route(server.server_port, "/synthetic"),
    )
    try:
        yield posts
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


def formal(db, refs=(), objects=None, *, timeout=30.0):
    config = GenerationConfig(
        allow_network=True, api_key="synthetic-not-real", max_tokens=20, total_timeout=timeout
    )
    budget = GenerationBudget(max_requests=1, max_input_bytes=65536, max_output_tokens=20)
    cfg = generation_binding(config, budget)
    s = seed(
        db,
        with_operation=False,
        budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
    )
    lease = claim_run(db.app, db.a.context, s.run, "repair-formal")
    prepared = prepare_generation(db.app, db.a.context, lease, config, budget, refs, objects)
    return s, lease, prepared, config, budget


def reuse(db, lease, prepared, objects=None):
    return reuse_result(
        db.app,
        db.a.context,
        prepared.operation_id,
        binding=prepared.binding,
        config=prepared.config,
        payload=prepared.payload,
        lease=lease,
        report=prepared.report,
        objects=objects,
    )


def test_trusted_ceiling_per_million_and_small_run_cap(db):
    s, lease, p = prepared_call(db)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    with db.owner.connect() as conn:
        assert tuple(
            conn.execute(
                text(
                    "SELECT reserved_input_tokens,reserved_output_tokens,reserved_cost_micro FROM usage_ledger WHERE operation_id=:op"
                ),
                {"op": permit.operation_id},
            ).one()
        ) == (1000, 20, 2080)
    s, lease, cfg, binding, payload = running(db)
    # Separate fixture with a smaller approved cap: no earlier rejection masks START.
    s = seed(db, with_operation=False, budget_changes={"input_token_limit": 100})
    lease = claim_run(db.app, db.a.context, s.run, "small-cap")
    cfg, binding, payload = request(s, db, config=CONFIG)
    p = prepare_operation(db.app, db.a.context, s.run, config=cfg, binding=binding, payload=payload)
    with pytest.raises(DBAPIError) as err:
        start_operation(db.app, db.a.context, lease, p.operation_id)
    assert err.value.orig.sqlstate == "54000"
    assert tuple(state(db, p.operation_id)) == ("PREPARED", None, None, None, None, None)


@pytest.mark.parametrize("control", [request_cancel, request_pause])
def test_control_before_finish_and_fail_rejects_original_attempt(db, control):
    s, lease, p = prepared_call(db)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    assert state(db, p.operation_id).status == "STARTED"
    control(db.app, db.a.context, s.task)
    with pytest.raises(DBAPIError):
        finish_operation(db.app, db.a.context, lease, permit, RESULT, USAGE)
    with pytest.raises(DBAPIError):
        fail_operation(db.app, db.a.context, lease, permit, "model_output_rejected")
    assert state(db, p.operation_id).status == "STARTED"


def test_takeover_cannot_adopt_original_attempt(db):
    s, old, p = prepared_call(db)
    permit = start_operation(db.app, db.a.context, old, p.operation_id)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:r"
            ),
            {"r": old.run_id},
        )
    new = claim_run(db.app, db.a.context, old.run_id, "new-owner")
    assert new.fencing_token > old.fencing_token
    for lease in (new, old):
        with pytest.raises(DBAPIError):
            finish_operation(db.app, db.a.context, lease, permit, RESULT, USAGE)
        with pytest.raises(DBAPIError):
            start_operation(db.app, db.a.context, lease, p.operation_id)
    assert state(db, p.operation_id).status == "STARTED"


def test_finish_after_network_deadline_rejected(db):
    s, lease, p = prepared_call(db, timeout_ms=20)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    time.sleep(0.04)
    with pytest.raises(DBAPIError):
        finish_operation(db.app, db.a.context, lease, permit, RESULT, USAGE)
    assert state(db, p.operation_id).status == "STARTED"


@pytest.mark.parametrize(
    "usage",
    [
        {},
        None,
        {"input_tokens": True, "output_tokens": 1},
        {"input_tokens": 1.5, "output_tokens": 1},
        {"input_tokens": -1, "output_tokens": 0},
    ],
)
def test_missing_bad_usage_succeeds_with_unknown_cost(db, usage):
    s, lease, p = prepared_call(db)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    finish_operation(db.app, db.a.context, lease, permit, RESULT, usage)
    assert tuple(state(db, p.operation_id)) == ("SUCCEEDED", "UNKNOWN", 2080, None, None, None)


def test_rejection_does_not_fabricate_zero_usage(db):
    s, lease, p = prepared_call(db)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    fail_operation(db.app, db.a.context, lease, permit, "model_http_error", http_status=429)
    assert tuple(state(db, p.operation_id)) == ("FAILED", "UNKNOWN", 2080, None, None, None)


def test_connect_timeout_fails_operation_instead_of_unknown(db, monkeypatch):
    """A request that never reached the provider must not freeze the run."""

    class RefusingClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def stream(self, *args, **kwargs):
            raise httpx.ConnectTimeout("synthetic connect timeout")

    import httpx

    monkeypatch.setattr("cr_core.research.model_http.httpx.AsyncClient", RefusingClient)
    s, lease, p, config, budget = formal(db)
    with pytest.raises(GenerationError, match="model_connect_timeout"):
        asyncio.run(
            execute_once(db.app, db.a.context, lease, p, DeepSeekHTTPTransport(), config, budget)
        )
    assert state(db, p.operation_id).status == "FAILED"
    with db.owner.connect() as conn:
        assert (
            conn.scalar(text("SELECT status FROM research_runs WHERE id=:run"), {"run": s.run})
            == "running"
        )


@pytest.mark.parametrize("control", [request_cancel, request_pause])
def test_deadline_cleanup_preserves_control_intent_and_projects_unknown(db, control):
    s, lease, p = prepared_call(db, timeout_ms=20)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    control(db.app, db.a.context, s.task)
    with db.owner.connect() as conn:
        before = conn.execute(
            text(
                "SELECT t.status,r.status,t.cancel_requested,t.pause_requested FROM research_tasks t JOIN research_runs r ON r.task_id=t.id WHERE r.id=:r"
            ),
            {"r": s.run},
        ).one()
    time.sleep(0.04)
    unknown_operation(
        db.app,
        db.a.context,
        replace(lease, owner="cleanup-owner", fencing_token=lease.fencing_token + 1),
        permit,
        "model_result_unknown",
    )
    with db.owner.connect() as conn:
        after = conn.execute(
            text(
                "SELECT t.status,r.status,t.cancel_requested,t.pause_requested FROM research_tasks t JOIN research_runs r ON r.task_id=t.id WHERE r.id=:r"
            ),
            {"r": s.run},
        ).one()
        # Migration 0024 supersedes the old running-state preservation rule:
        # a STARTED send has an unknown outcome even after a control request.
        assert tuple(before[:2]) == ("running", "running")
        assert tuple(after[:2]) == ("reconciling", "reconciling")
        assert before[2:] == after[2:]
        assert conn.execute(
            text("SELECT lease_owner,lease_until,error_code FROM research_runs WHERE id=:r"),
            {"r": s.run},
        ).one() == (None, None, "model_result_unknown")
        assert (
            conn.scalar(text("SELECT count(*) FROM research_reports WHERE run_id=:r"), {"r": s.run})
            == 0
        )
        # The unknown result is scoped to this run; the account stays usable.
        assert (
            conn.scalar(
                text("SELECT blocked FROM model_budget_accounts WHERE id=:a"),
                {"a": s.account["id"]},
            )
            is False
        )
    assert tuple(state(db, p.operation_id)) == ("UNKNOWN", "UNKNOWN", 2080, None, None, None)


def test_nonempty_formal_http_reuse_stable_claims_and_revocation(db, artifact, store, monkeypatch):
    published = publish_bundle(
        artifact("SYNTHETIC ledger source", max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, published)
    s, lease, p, config, budget = formal(db, (ref,), store)
    response = envelope(output(ref))
    response["usage"] = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    with loopback(monkeypatch, encoded(response)) as posts:
        draft = asyncio.run(
            execute_once(
                db.app,
                db.a.context,
                lease,
                p,
                DeepSeekHTTPTransport(),
                config,
                budget,
                objects=store,
            )
        )
        assert posts == [p.payload]
        assert reuse(db, lease, p, store) == draft
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:r"
                ),
                {"r": lease.run_id},
            )
        new = claim_run(db.app, db.a.context, lease.run_id, "reuse-new-owner")
        assert reuse(db, new, p, store) == draft
        with db.owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM tool_operation_evidence WHERE operation_id=:op"),
                    {"op": p.operation_id},
                )
                == 1
            )
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:s"), {"s": ref.source_id}
            )
        with pytest.raises(GenerationError, match="model_evidence_unavailable"):
            reuse(db, new, p, store)
        assert len(posts) == 1
    assert tuple(state(db, p.operation_id)) == ("SUCCEEDED", "REPORTED", 2080, 10, 5, 40)


@pytest.mark.parametrize("control", [request_cancel, request_pause])
def test_formal_reuse_control_denied(db, monkeypatch, control):
    s, lease, p, config, budget = formal(db)
    with loopback(monkeypatch, encoded(envelope(output()))) as posts:
        asyncio.run(
            execute_once(db.app, db.a.context, lease, p, DeepSeekHTTPTransport(), config, budget)
        )
        control(db.app, db.a.context, s.task)
        with pytest.raises(DBAPIError):
            reuse(db, lease, p)
        assert len(posts) == 1
    assert state(db, p.operation_id).cost_status == "UNKNOWN"


@pytest.mark.parametrize("mutation", ["payload", "config", "budget", "network"])
def test_binding_mismatch_never_posts(db, monkeypatch, mutation):
    s, lease, p, config, budget = formal(db)
    if mutation == "payload":
        p = replace(p, payload=b"{}")
    elif mutation == "config":
        config = config.model_copy(update={"io_timeout": 9.0})
    elif mutation == "network":
        config = config.model_copy(update={"allow_network": False})
    else:
        budget = budget.model_copy(update={"max_output_tokens": 19})
    with loopback(monkeypatch, b"{}") as posts:
        with pytest.raises(GenerationError):
            asyncio.run(
                execute_once(
                    db.app, db.a.context, lease, p, DeepSeekHTTPTransport(), config, budget
                )
            )
        assert posts == []
    assert state(db, p.operation_id).status == "PREPARED"


def test_commit_confirmation_lost_keeps_start_and_zero_posts(db, monkeypatch):
    s, lease, p, config, budget = formal(db)
    original = db.app.dialect.do_commit
    armed = False

    def commit_lost(raw):
        nonlocal armed
        original(raw)
        if armed:
            armed = False
            raise RuntimeError("synthetic COMMIT confirmation lost after commit")

    def arm_after_start(conn, cursor, statement, parameters, context, many):
        nonlocal armed
        if statement.startswith("SELECT * FROM cr_model_start_operation"):
            armed = True

    monkeypatch.setattr(db.app.dialect, "do_commit", commit_lost)
    event.listen(db.app, "after_cursor_execute", arm_after_start)
    transport = DeepSeekHTTPTransport()
    with loopback(monkeypatch, encoded(envelope(output()))) as posts:
        armed = False
        with pytest.raises(RuntimeError, match="COMMIT confirmation lost"):
            asyncio.run(execute_once(db.app, db.a.context, lease, p, transport, config, budget))
        assert posts == []
        assert tuple(state(db, p.operation_id)) == ("STARTED", "RESERVED", 2080, None, None, None)
        with pytest.raises(DBAPIError):
            asyncio.run(execute_once(db.app, db.a.context, lease, p, transport, config, budget))
        assert posts == []
    event.remove(db.app, "after_cursor_execute", arm_after_start)


def test_same_slot_real_competing_connections(db):
    s, lease, cfg, binding, payload = running(db)
    barrier = threading.Barrier(2)

    def contender(_):
        engine = create_engine(db.app.url, hide_parameters=True)
        try:
            barrier.wait(timeout=5)
            p = prepare_operation(
                engine, db.a.context, s.run, config=cfg, binding=binding, payload=payload
            )
            try:
                permit = start_operation(engine, db.a.context, lease, p.operation_id)
                return p.operation_id, permit
            except DBAPIError:
                return p.operation_id, None
        finally:
            engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(contender, range(2)))
    assert len({r[0] for r in results}) == 1 and sum(r[1] is not None for r in results) == 1
    assert state(db, results[0][0]).held_cost_micro == 2080


def test_shared_account_last_allowance_competition(db):
    cfg = {**CONFIG, "max_tokens": 20}
    first = seed(
        db,
        with_operation=False,
        budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
    )
    second = seed(
        db,
        with_operation=False,
        existing_account=first.account,
        budget_changes={"config_json": cfg, "config_sha256": canonical_sha256(cfg)},
    )
    cases = []
    for s in (first, second):
        lease = claim_run(db.app, db.a.context, s.run, "account-racer")
        config, binding, payload = request(s, db, config=cfg)
        p = prepare_operation(
            db.app, db.a.context, s.run, config=config, binding=binding, payload=payload
        )
        cases.append((lease, p))
    barrier = threading.Barrier(2)

    def contender(case):
        engine = create_engine(db.app.url, hide_parameters=True)
        try:
            barrier.wait(timeout=5)
            try:
                return start_operation(engine, db.a.context, case[0], case[1].operation_id)
            except DBAPIError as exc:
                assert exc.orig.sqlstate == "54000"
                return None
        finally:
            engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(contender, cases))
    assert sum(r is not None for r in results) == 1
    with db.owner.connect() as conn:
        assert tuple(
            conn.execute(
                text(
                    "SELECT requests_committed,input_tokens_committed,held_cost_micro FROM model_budget_accounts WHERE id=:id"
                ),
                {"id": first.account["id"]},
            ).one()
        ) == (1, 1000, 2080)


@pytest.mark.parametrize("window", ["before", "during", "reuse", "replace_during"])
def test_all_inputs_restored_even_when_only_first_is_cited(
    db, artifact, store, monkeypatch, window
):
    refs = tuple(
        reference(
            db,
            publish_bundle(
                artifact(f"SYNTHETIC input {i}", max_chars=100)[0], db.app, db.a.context, store
            ),
        )
        for i in range(2)
    )
    s, lease, p, config, budget = formal(db, refs, store)

    def revoke_second():
        if window == "replace_during":
            # Replace only this input's object bytes; DB authorization still succeeds.
            with db.owner.connect() as conn:
                key = conn.scalar(
                    text("SELECT object_key FROM source_versions WHERE id=:v"),
                    {"v": refs[1].source_version_id},
                )
            store.client.data[key] = b"synthetic replaced manifest"
        else:
            with db.owner.begin() as conn:
                conn.execute(
                    text("UPDATE sources SET status='disabled' WHERE id=:s"),
                    {"s": refs[1].source_id},
                )

    if window == "before":
        revoke_second()
    during = revoke_second if window in ("during", "replace_during") else None
    with loopback(monkeypatch, encoded(envelope(output(refs[0]))), during) as posts:
        if window == "reuse":
            asyncio.run(
                execute_once(
                    db.app,
                    db.a.context,
                    lease,
                    p,
                    DeepSeekHTTPTransport(),
                    config,
                    budget,
                    objects=store,
                )
            )
            revoke_second()
            with pytest.raises(GenerationError, match="model_evidence_unavailable"):
                reuse(db, lease, p, store)
        else:
            with pytest.raises(GenerationError, match="model_evidence_unavailable"):
                asyncio.run(
                    execute_once(
                        db.app,
                        db.a.context,
                        lease,
                        p,
                        DeepSeekHTTPTransport(),
                        config,
                        budget,
                        objects=store,
                    )
                )
        assert len(posts) == (0 if window == "before" else 1)
    assert state(db, p.operation_id).status == {"before": "PREPARED", "reuse": "SUCCEEDED"}.get(
        window, "FAILED"
    )


@pytest.mark.parametrize("revocation", ["user", "membership", "account"])
def test_revocation_after_start_rejects_finish(db, revocation):
    s, lease, p = prepared_call(db)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    sql, params = {
        "user": ("UPDATE users SET status=:status WHERE id=:id", {"id": db.a.u}),
        "membership": (
            "UPDATE memberships SET status=:status WHERE workspace_id=:w AND user_id=:id",
            {"w": db.a.w, "id": db.a.u},
        ),
        "account": (
            "UPDATE model_budget_accounts SET enabled=:status,version=version+1 WHERE id=:id",
            {"id": s.account["id"]},
        ),
    }[revocation]
    with db.owner.begin() as conn:
        conn.execute(
            text(sql),
            {
                **params,
                "status": False
                if revocation == "account"
                else ("disabled" if revocation == "user" else "revoked"),
            },
        )
    try:
        with pytest.raises((DBAPIError, PermissionError)):
            finish_operation(db.app, db.a.context, lease, permit, RESULT, USAGE)
        assert tuple(state(db, p.operation_id)) == ("STARTED", "RESERVED", 2080, None, None, None)
    finally:
        if revocation != "account":
            with db.owner.begin() as conn:
                conn.execute(text(sql), {**params, "status": "active"})


@pytest.mark.parametrize("terminal", ["paused", "cancelled", "takeover", "new_run"])
def test_deadline_cleanup_lost_or_terminal_run_does_not_revive(db, terminal):
    s, lease, p = prepared_call(db, timeout_ms=20)
    permit = start_operation(db.app, db.a.context, lease, p.operation_id)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_runs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=:r"
            ),
            {"r": s.run},
        )
    if terminal == "takeover":
        lease = claim_run(db.app, db.a.context, s.run, "cleanup-new-owner")
    elif terminal == "new_run":
        new_run = uuid4()
        with db.owner.begin() as conn:
            conn.execute(
                text("""INSERT INTO research_runs(workspace_id,id,task_id,generation,status,graph_version,input_snapshot,budget,model_ledger_required)
                SELECT workspace_id,:new,task_id,generation+1,'queued',graph_version,input_snapshot,budget,true FROM research_runs WHERE id=:old"""),
                {"new": new_run, "old": s.run},
            )
            budget_row = {**s.budget, "run_id": new_run}
            put(conn, "model_run_budgets", budget_row)
            conn.execute(
                text(
                    "UPDATE research_tasks SET current_run_id=:new,status='queued',version=version+1 WHERE id=:t"
                ),
                {"new": new_run, "t": s.task},
            )
    else:
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_runs SET status=:status,lease_owner=NULL,lease_until=NULL WHERE id=:r"
                ),
                {"status": terminal, "r": s.run},
            )
            conn.execute(
                text("UPDATE research_tasks SET status=:status,version=version+1 WHERE id=:t"),
                {"status": terminal, "t": s.task},
            )
    with db.owner.connect() as conn:
        before = conn.execute(
            text(
                "SELECT current_run_id,status,cancel_requested,pause_requested FROM research_tasks WHERE id=:t"
            ),
            {"t": s.task},
        ).one()
    time.sleep(0.04)
    unknown_operation(db.app, db.a.context, lease, permit, "model_result_unknown")
    with db.owner.connect() as conn:
        after = conn.execute(
            text(
                "SELECT current_run_id,status,cancel_requested,pause_requested FROM research_tasks WHERE id=:t"
            ),
            {"t": s.task},
        ).one()
        if terminal != "takeover":
            assert before == after
        else:
            assert after.status == "reconciling"
    assert tuple(state(db, p.operation_id)) == ("UNKNOWN", "UNKNOWN", 2080, None, None, None)


def test_upgrade_0013_preserves_prepared_started_and_hold_atomically(db):
    name = "cr_r1b_upgrade_" + uuid4().hex[:12]
    provisioner = create_engine(db.owner.url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    try:
        with provisioner.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        provisioner.dispose()
    owner = create_engine(db.owner.url.set(database=name), hide_parameters=True)
    app = create_engine(db.app.url.set(database=name), hide_parameters=True)
    try:
        with owner.begin() as conn:
            migration(conn, "0013_model_operation_coordinator")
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
        old = SimpleNamespace(owner=owner, app=app, a=db.a)
        # Historical 0013 units are deliberately kept, never repriced at upgrade.
        with historical_transactions(app, "0013_model_operation_coordinator"):
            cheap = {
                **PRICE,
                "input_rate_micro": 1,
                "output_rate_micro": 2,
                "output_ceiling": 4096,
            }
            cases = []
            for consume in (False, True):
                s = seed(
                    old,
                    with_operation=False,
                    account_changes={
                        "pricing_json": cheap,
                        "pricing_sha256": canonical_sha256(cheap),
                    },
                )
                cfg, binding, payload = request(s, old, config=CONFIG)
                with workspace_session(app, old.a.context) as session:
                    op = session.scalar(
                        text(
                            "SELECT operation_id FROM cr_model_prepare_operation(:run,CAST(:cfg AS jsonb),CAST(:binding AS jsonb),:hash,:size)"
                        ),
                        {
                            "run": s.run,
                            "cfg": __import__("json").dumps(cfg),
                            "binding": __import__("json").dumps(binding),
                            "hash": binding["payload_sha256"],
                            "size": len(payload),
                        },
                    )
                if consume:
                    # This database intentionally stops at historical 0013. The
                    # current claim_run helper depends on the later resume_no
                    # column, so establish the equivalent 0013 lease directly.
                    with owner.begin() as conn:
                        conn.execute(
                            text("""UPDATE research_runs SET status='running',
                            lease_owner='historical-0013',lease_until=now()+interval '60 seconds',
                            fencing_token=1 WHERE id=:run"""),
                            {"run": s.run},
                        )
                        conn.execute(
                            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
                            {"task": s.task},
                        )
                    lease = SimpleNamespace(
                        task_id=s.task,
                        run_id=s.run,
                        owner="historical-0013",
                        fencing_token=1,
                    )
                    start_operation(app, old.a.context, lease, op)
                cases.append(op)
        # Historical 0013 units are deliberately kept, never repriced at upgrade.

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
                    )
                ]

        before = snapshot()

        def fail_version(conn, cursor, statement, parameters, context, many):
            if statement.startswith("UPDATE alembic_version"):
                raise RuntimeError("synthetic 0014 commit stop")

        event.listen(owner, "before_cursor_execute", fail_version)
        try:
            with pytest.raises(RuntimeError, match="0014 commit stop"), owner.begin() as conn:
                migration(conn)
        finally:
            event.remove(owner, "before_cursor_execute", fail_version)
        assert snapshot() == before
        with owner.connect() as conn:
            assert (
                conn.scalar(text("SELECT version_num FROM alembic_version"))
                == "0013_model_operation_coordinator"
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT to_regprocedure('cr_model_validate_start_binding(uuid,uuid,jsonb,jsonb,text,integer)')"
                    )
                )
                is None
            )
        with owner.begin() as conn:
            migration(conn)
            migration(conn)
        assert snapshot() == before
        assert state(old, cases[0]).status == "PREPARED"
        assert tuple(state(old, cases[1])) == ("STARTED", "RESERVED", 1200, None, None, None)
    finally:
        app.dispose()
        owner.dispose()
