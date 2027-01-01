"""Research ledger regressions use the retained real PostgreSQL database and cr_app LOGIN."""

import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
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
    renew_lease,
    request_cancel,
    request_pause,
    resume_task,
    schedule_expired_research_deliveries,
)
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import create_engine, event, text
from test_database import db as db

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolate_workspace(db):
    workspace, actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) VALUES (:user,'synthetic',:subject)"
            ),
            {"user": actor, "subject": str(actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:workspace,'synthetic')"),
            {"workspace": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:workspace,:user,'owner')"
            ),
            {"id": uuid4(), "workspace": workspace, "user": actor},
        )
    db.a = SimpleNamespace(w=workspace, u=actor, context=WorkspaceContext(workspace, actor))
    yield


def test_profile_plan_confirm_is_atomic_versioned_and_idempotent(db):
    from cr_core.research.planning import PlanContent, ProfileInput
    from cr_core.research.plans import create_plan, decide_plan, get_plan, revise_plan
    from test_research_planning import profile_input

    identity = db.a.context
    task_id = uuid4()
    request = ProfileInput.model_validate(profile_input())
    draft = create_plan(db.app, identity, task_id, request)
    assert draft == create_plan(db.app, identity, task_id, request)
    with db.owner.connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM research_outbox_events WHERE task_id=:t"), {"t": task_id}
            ).scalar_one()
            == 0
        )
    with pytest.raises(ResearchTaskError):
        claim_run(
            db.app,
            identity,
            UUID(draft["run_id"]),
            "unconfirmed-worker",
        )
    with pytest.raises(ResearchTaskError, match="plan_not_confirmed"):
        resume_task(db.app, identity, task_id)
    edited = PlanContent.model_validate(draft["snapshot"]["plan"]["content"])
    edited.research_questions = ["需要哪些事务隔离证据？"]
    edited.budget.max_results = 3
    second = revise_plan(db.app, identity, task_id, 1, edited)
    assert second["snapshot"]["plan"]["revision"] == 2 and second["digest"] != draft["digest"]
    assert second == revise_plan(db.app, identity, task_id, 1, edited)
    with pytest.raises(ResearchTaskError, match="plan_version_conflict"):
        decide_plan(db.app, identity, task_id, 1, draft["digest"], "confirmed")
    with pytest.raises(ResearchTaskError, match="plan_version_conflict"):
        decide_plan(db.app, identity, task_id, 2, "a" * 64, "confirmed")
    confirmed = decide_plan(db.app, identity, task_id, 2, second["digest"], "confirmed")
    assert (
        confirmed["task_status"] == "queued"
        and confirmed["snapshot"]["plan"]["status"] == "confirmed"
    )
    assert confirmed == decide_plan(db.app, identity, task_id, 2, second["digest"], "confirmed")
    assert create_plan(db.app, identity, task_id, request) == confirmed
    changed = request.model_copy(deep=True)
    changed.job.text = "不同岗位文本"
    with pytest.raises(ResearchTaskError, match="task_id_conflict"):
        create_plan(db.app, identity, task_id, changed)
    with pytest.raises(ResearchTaskError, match="plan_not_editable"):
        revise_plan(db.app, identity, task_id, 2, edited)
    with db.owner.connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM research_outbox_events WHERE task_id=:t"), {"t": task_id}
            ).scalar_one()
            == 1
        )
    history = get_plan(db.app, identity, task_id)["history"]
    assert [p["revision"] for p in history] == [1, 2, 2]
    assert (
        history[0]["content"]["research_questions"] != history[1]["content"]["research_questions"]
    )
    lease = claim_run(db.app, identity, UUID(draft["run_id"]), "confirmed-worker")
    assert lease.input_snapshot == confirmed["snapshot"] and lease.budget["max_results"] == 3
    mark_run_finished(db.app, identity, lease, "failed", "synthetic_stop")
    assert get_task(db.app, identity, task_id)["status"] == "failed"
    assert get_plan(db.app, identity, task_id)["snapshot"] == confirmed["snapshot"]


def test_profile_plan_rejection_and_owner_isolation(db):

    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan, decide_plan, get_plan
    from cr_core.tenancy import WorkspaceContext
    from test_research_planning import profile_input

    task_id = uuid4()
    request = ProfileInput.model_validate(profile_input())
    draft = create_plan(db.app, db.a.context, task_id, request)
    with pytest.raises(ResearchTaskError, match="plan_not_found"):
        get_plan(db.app, db.b.context, task_id)
    # A different active actor in the SAME workspace must not read or decide this plan.
    with db.owner.begin() as c:
        c.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member') ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    other = WorkspaceContext(db.a.w, db.b.u)
    for action in (
        lambda: get_plan(db.app, other, task_id),
        lambda: decide_plan(db.app, other, task_id, 1, draft["digest"], "confirmed"),
        lambda: get_task(db.app, other, task_id),
    ):
        with pytest.raises(ResearchTaskError):
            action()
    with pytest.raises(ResearchTaskError, match="task_id_conflict"):
        create_plan(db.app, other, task_id, request)
    with pytest.raises(PermissionError):
        get_plan(db.app, WorkspaceContext(db.a.w, uuid4()), task_id)
    rejected = decide_plan(db.app, db.a.context, task_id, 1, draft["digest"], "rejected")
    assert (
        rejected["task_status"] == "cancelled"
        and rejected["snapshot"]["plan"]["status"] == "rejected"
    )
    assert rejected == decide_plan(db.app, db.a.context, task_id, 1, draft["digest"], "rejected")
    with pytest.raises(ResearchTaskError):
        claim_run(db.app, db.a.context, UUID(draft["run_id"]), "rejected-worker")
    with db.owner.connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM research_outbox_events WHERE task_id=:t"), {"t": task_id}
            ).scalar_one()
            == 0
        )


def test_failed_run_persists_only_structured_failure_detail(db):
    task = create_task(db.app, db.a.context, "合成模型失败诊断")
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-diagnostic-worker")

    mark_run_finished(
        db.app,
        db.a.context,
        lease,
        "failed",
        "model_reference_rejected",
        failure_detail={"failure_stage": "extract_cardinality"},
    )

    with db.owner.connect() as conn:
        payload = conn.execute(
            text(
                "SELECT payload FROM research_task_events WHERE workspace_id=:w "
                "AND task_id=:t AND event_type='failed' ORDER BY seq DESC LIMIT 1"
            ),
            {"w": db.a.w, "t": task.task_id},
        ).scalar_one()
    assert payload == {
        "error_code": "model_reference_rejected",
        "failure_stage": "extract_cardinality",
    }


def test_profile_plan_control_owner_guard_has_no_side_effects(db):
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan, decide_plan
    from cr_core.tenancy import WorkspaceContext
    from test_research_planning import profile_input

    task_id = uuid4()
    draft = create_plan(db.app, db.a.context, task_id, ProfileInput.model_validate(profile_input()))
    decide_plan(db.app, db.a.context, task_id, 1, draft["digest"], "confirmed")
    with db.owner.begin() as c:
        c.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member') ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    other = WorkspaceContext(db.a.w, db.b.u)

    def persisted():
        with db.owner.connect() as c:
            return tuple(
                c.execute(text(sql), {"t": task_id}).all()
                for sql in (
                    "SELECT row_to_json(t) FROM research_tasks t WHERE id=:t",
                    "SELECT row_to_json(r) FROM research_runs r WHERE task_id=:t ORDER BY id",
                    "SELECT row_to_json(e) FROM research_task_events e WHERE task_id=:t ORDER BY seq",
                    "SELECT row_to_json(o) FROM research_outbox_events o WHERE task_id=:t ORDER BY id",
                )
            )

    before = persisted()
    for operation in (request_cancel, request_pause, resume_task):
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            operation(db.app, other, task_id)
        assert persisted() == before
    request_pause(db.app, db.a.context, task_id)
    before = persisted()
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        resume_task(db.app, other, task_id)
    assert persisted() == before
    resume_task(db.app, db.a.context, task_id)
    assert get_task(db.app, db.a.context, task_id)["status"] == "queued"


def test_plan_confirmation_outbox_failure_rolls_back_entire_decision(db):
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan, decide_plan, get_plan
    from test_research_planning import profile_input

    task_id = uuid4()
    draft = create_plan(db.app, db.a.context, task_id, ProfileInput.model_validate(profile_input()))

    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO RESEARCH_OUTBOX_EVENTS"):
            raise RuntimeError("synthetic outbox insert failure")

    event.listen(db.app, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="synthetic outbox"):
            decide_plan(db.app, db.a.context, task_id, 1, draft["digest"], "confirmed")
    finally:
        event.remove(db.app, "before_cursor_execute", fail)
    current = get_plan(db.app, db.a.context, task_id)
    assert current["snapshot"] == draft["snapshot"] and current["task_status"] == "waiting_user"
    assert len(current["history"]) == 1


def test_submit_is_idempotent_and_workspace_scoped(db):
    task_id = uuid4()
    source_url = (
        "https://raw.githubusercontent.com/langchain-ai/langgraph/" + "a" * 40 + "/README.md"
    )
    input_snapshot = {"goal": "合成研究问题", "source_urls": [source_url]}
    first = create_task(
        db.app, db.a.context, "合成研究问题", task_id=task_id, input_snapshot=input_snapshot
    )
    replay = create_task(
        db.app, db.a.context, "合成研究问题", task_id=task_id, input_snapshot=input_snapshot
    )
    assert replay == first
    with pytest.raises(ResearchTaskError, match="task_id_conflict"):
        create_task(db.app, db.a.context, "不同请求", task_id=task_id)
    other_sources = {
        "goal": "合成研究问题",
        "source_urls": [source_url.replace("README.md", "CONTRIBUTING.md")],
    }
    with pytest.raises(ResearchTaskError, match="task_id_conflict"):
        create_task(
            db.app, db.a.context, "合成研究问题", task_id=task_id, input_snapshot=other_sources
        )
    assert get_task(db.app, db.a.context, task_id)["status"] == "queued"
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        get_task(db.app, db.b.context, task_id)


def test_plan_edit_and_confirmation_race_has_one_winner(db):
    from cr_core.research.planning import PlanContent, ProfileInput
    from cr_core.research.plans import create_plan, decide_plan, get_plan, revise_plan
    from test_research_planning import profile_input

    task_id = uuid4()
    draft = create_plan(db.app, db.a.context, task_id, ProfileInput.model_validate(profile_input()))
    content = PlanContent.model_validate(draft["snapshot"]["plan"]["content"])
    content.research_questions = ["并发修订的合成研究问题"]
    engine = create_engine(db.app.url, pool_size=2, max_overflow=0, hide_parameters=True)
    ready = threading.Barrier(2, timeout=10)

    def operation(edit):
        ready.wait()
        try:
            if edit:
                return revise_plan(engine, db.a.context, task_id, 1, content)
            return decide_plan(engine, db.a.context, task_id, 1, draft["digest"], "confirmed")
        except ResearchTaskError as exc:
            return exc.code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(operation, (True, False)))
    finally:
        engine.dispose()
    assert sum(isinstance(v, dict) for v in results) == 1
    assert next(v for v in results if isinstance(v, str)) in {
        "plan_not_editable",
        "plan_version_conflict",
    }
    current = get_plan(db.app, db.a.context, task_id)
    with db.owner.connect() as c:
        outbox = c.execute(
            text("SELECT count(*) FROM research_outbox_events WHERE task_id=:t"), {"t": task_id}
        ).scalar_one()
    assert (
        current["snapshot"]["plan"]["status"],
        current["snapshot"]["plan"]["revision"],
        outbox,
    ) in {("confirmed", 1, 1), ("pending_confirmation", 2, 0)}


def test_plan_cli_resume_cannot_bypass_pending_or_rejection(db, monkeypatch, capsys):
    from cr_core.config import Settings
    from cr_core.research import cli
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan, decide_plan
    from test_research_planning import profile_input

    draft = create_plan(db.app, db.a.context, uuid4(), ProfileInput.model_validate(profile_input()))
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    monkeypatch.setattr(cli, "_identity", lambda: db.a.context)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "create_db_engine", lambda _: db.app)
    assert cli.main(["resume", draft["task_id"]]) == 1
    assert "plan_not_confirmed" in capsys.readouterr().err
    decide_plan(db.app, db.a.context, UUID(draft["task_id"]), 1, draft["digest"], "rejected")
    assert cli.main(["resume", draft["task_id"]]) == 1
    assert "task_not_resumable" in capsys.readouterr().err


def test_worker_gate_rejects_unconfirmed_snapshot_even_if_status_is_queued(db):
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan
    from test_research_planning import profile_input

    draft = create_plan(db.app, db.a.context, uuid4(), ProfileInput.model_validate(profile_input()))
    with db.owner.begin() as c:
        c.execute(
            text("UPDATE research_runs SET status='queued' WHERE id=:r"),
            {"r": UUID(draft["run_id"])},
        )
        c.execute(
            text("UPDATE research_tasks SET status='queued' WHERE id=:t"),
            {"t": UUID(draft["task_id"])},
        )
    with pytest.raises(ResearchTaskError, match="plan_not_confirmed"):
        claim_run(db.app, db.a.context, UUID(draft["run_id"]), "bypass-attempt")
    with db.owner.connect() as c:
        assert (
            c.execute(
                text("SELECT fencing_token FROM research_runs WHERE id=:r"),
                {"r": UUID(draft["run_id"])},
            ).scalar_one()
            == 0
        )


def test_outbox_send_is_outside_database_transaction_and_replay_safe(db):
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    handle = create_task(db.app, db.a.context, "合成投递", task_id=uuid4())
    sent = []

    def send(payload):
        assert db.app.pool.checkedout() == 0
        sent.append(payload)

    assert dispatch_one(db.app, db.a.context, send, owner="synthetic-dispatcher")
    assert not dispatch_one(db.app, db.a.context, send, owner="synthetic-dispatcher-2")
    assert len(sent) == 1
    assert sent[0]["task_id"] == str(handle.task_id)
    assert sent[0]["run_id"] == str(handle.run_id)
    assert sent[0]["actor_id"] == str(db.a.u)


def test_failed_task_legacy_outbox_does_not_block_later_dispatch(db):
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    failed = create_task(db.app, db.a.context, "合成失败任务遗留投递", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, failed.run_id, "synthetic-failed-worker")
    mark_run_finished(db.app, db.a.context, lease, "failed", "object_verification_failed")
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM research_outbox_events "
                    "WHERE run_id=:run AND published_at IS NULL"
                ),
                {"run": failed.run_id},
            )
            == 1
        )

    handle = create_task(db.app, db.a.context, "合成后续投递", task_id=uuid4())
    sent = []
    assert dispatch_one(db.app, db.a.context, sent.append, owner="synthetic-dispatcher")
    assert [payload["run_id"] for payload in sent] == [str(handle.run_id)]


def test_orphaned_initial_outbox_of_failed_run_is_retired_once(db):
    from cr_core.research.tasks import close_orphaned_initial_outbox

    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    failed = create_task(db.app, db.a.context, "合成失败任务孤儿投递", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, failed.run_id, "synthetic-orphan-worker")
    mark_run_finished(db.app, db.a.context, lease, "failed", "object_verification_failed")

    assert close_orphaned_initial_outbox(db.app, db.a.context) == 1
    assert close_orphaned_initial_outbox(db.app, db.a.context) == 0
    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM research_outbox_events "
                    "WHERE run_id=:run AND published_at IS NULL"
                ),
                {"run": failed.run_id},
            )
            == 0
        )


def test_orphaned_initial_outbox_keeps_delivery_rows_and_reports(db):
    from cr_core.research.tasks import close_orphaned_initial_outbox

    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    task = create_task(db.app, db.a.context, "合成有报告的任务", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-report-worker")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO research_reports"
                "(id,workspace_id,task_id,run_id,revision,schema_version,body_json) "
                "VALUES (gen_random_uuid(),:workspace,:task,:run,1,'synthetic-report-v1','{}'::jsonb)"
            ),
            {"workspace": db.a.w, "task": task.task_id, "run": task.run_id},
        )
    mark_run_finished(db.app, db.a.context, lease, "failed", "object_verification_failed")

    assert close_orphaned_initial_outbox(db.app, db.a.context) == 0


def test_outbox_delivery_epoch_is_append_only_and_original_publication_is_immutable(db):
    from sqlalchemy.exc import DBAPIError

    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    task = create_task(db.app, db.a.context, "合成恢复投递", task_id=uuid4())
    delivery_id = uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE run_id=:run AND published_at IS NULL"
            ),
            {"run": task.run_id},
        )
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(
                    "UPDATE research_outbox_events SET published_at=NULL "
                    "WHERE run_id=:run AND event_type='research.run'"
                ),
                {"run": task.run_id},
            )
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
                "task": task.task_id,
                "run": task.run_id,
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
                "task": task.task_id,
                "run": task.run_id,
            },
        )
    with db.owner.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id,event_type,delivery_no,published_at FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY delivery_no"
            ),
            {"run": task.run_id},
        ).all()
    assert len(rows) == 2
    assert rows[0].event_type == "research.run" and rows[0].delivery_no == 0
    assert rows[0].published_at is not None
    assert rows[1].event_type == "research.run.delivery" and rows[1].delivery_no == 1
    with db.owner.begin() as conn, pytest.raises(DBAPIError):
        conn.execute(
            text("DELETE FROM research_outbox_events WHERE run_id=:run AND delivery_no=1"),
            {"run": task.run_id},
        )
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, db.a.context) as session:
            session.execute(
                text(
                    "INSERT INTO research_task_events "
                    "(workspace_id,task_id,seq,run_id,event_type,payload) "
                    "SELECT :workspace,:task,coalesce(max(seq),0)+1,:run,"
                    "'research_delivery_scheduled',"
                    "jsonb_build_object('event_id',:event,'delivery_no',2) "
                    "FROM research_task_events WHERE workspace_id=:workspace AND task_id=:task"
                ),
                {
                    "workspace": db.a.w,
                    "task": task.task_id,
                    "run": task.run_id,
                    "event": uuid4(),
                },
            )
    claim = claim_outbox(db.app, db.a.context, "delivery-dispatcher")
    assert claim is not None
    assert claim.event_id == delivery_id and claim.delivery_no == 1
    assert claim.payload["delivery_no"] == claim.delivery_no
    with pytest.raises(FencedRunError, match="run_fenced"):
        claim_run(db.app, db.a.context, task.run_id, "stale-delivery", expected_generation=1)
    lease = claim_run(
        db.app,
        db.a.context,
        task.run_id,
        "current-delivery",
        expected_generation=1,
        expected_delivery_no=1,
    )
    with pytest.raises(FencedRunError, match="run_fenced"):
        claim_run(
            db.app,
            db.a.context,
            task.run_id,
            "duplicate-delivery",
            expected_generation=1,
            expected_delivery_no=1,
        )
    assert lease.fencing_token == 1


def test_two_real_backends_compete_and_stale_fence_is_rejected(db):
    task = create_task(db.app, db.a.context, "合成并发", task_id=uuid4())
    engine = create_engine(db.app.url, pool_size=2, max_overflow=0, hide_parameters=True)
    barrier = threading.Barrier(2, timeout=10)
    backend_pids = set()

    def synchronize_before_claim(conn, cursor, statement, parameters, context, executemany):
        normalized = statement.lstrip().upper()
        if (
            "FROM RESEARCH_TASKS T JOIN RESEARCH_RUNS R" in normalized
            and "FOR UPDATE OF T,R" in normalized
        ):
            backend_pids.add(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
            barrier.wait()

    event.listen(engine, "before_cursor_execute", synchronize_before_claim)

    def worker(owner):
        try:
            return claim_run(engine, db.a.context, task.run_id, owner, expected_generation=1)
        except FencedRunError:
            return None

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            leases = list(pool.map(worker, ("synthetic-worker-a", "synthetic-worker-b")))
    finally:
        event.remove(engine, "before_cursor_execute", synchronize_before_claim)
        engine.dispose()
    winners = [lease for lease in leases if lease is not None]
    assert len(backend_pids) == 2
    assert len(winners) == 1

    old = winners[0]
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": task.run_id},
        )
    newer = claim_run(
        db.app, db.a.context, task.run_id, "synthetic-recovery", expected_generation=1
    )
    assert newer.fencing_token == old.fencing_token + 1
    with pytest.raises(FencedRunError, match="run_fenced"):
        mark_run_finished(db.app, db.a.context, old, "succeeded")
    mark_run_finished(db.app, db.a.context, newer, "succeeded")
    result = get_task(db.app, db.a.context, task.task_id)
    assert result["status"] == "succeeded"


def test_pause_and_resume_reuses_same_run_and_checkpoint_thread(db):
    task = create_task(db.app, db.a.context, "合成暂停恢复", task_id=uuid4())
    with db.owner.begin() as conn:
        original = conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE run_id=:run RETURNING id,published_at,payload"
            ),
            {"run": task.run_id},
        ).one()
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-pause-worker")
    request_pause(db.app, db.a.context, task.task_id)
    with pytest.raises(ResearchTaskError, match="task_paused"):
        from cr_core.research.tasks import assert_run_continues

        assert_run_continues(db.app, db.a.context, lease, time.monotonic())
    mark_run_finished(db.app, db.a.context, lease, "paused")
    resume_task(db.app, db.a.context, task.task_id)
    state = get_task(db.app, db.a.context, task.task_id)
    assert state["status"] == "queued"
    assert state["current_run_id"] == task.run_id
    with db.owner.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id,published_at,payload,delivery_no FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY delivery_no"
            ),
            {"run": task.run_id},
        ).all()
    assert len(rows) == 2
    assert tuple(rows[0][:3]) == tuple(original)
    assert rows[1].published_at is None and rows[1].delivery_no == 1
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, task.run_id, "stale-before-resume")
    newer = claim_run(db.app, db.a.context, task.run_id, "resumed", expected_delivery_no=1)
    assert newer.fencing_token > lease.fencing_token


def test_legacy_resume_denies_non_owner_before_any_write(db):
    from cr_core.tenancy import WorkspaceContext

    task = create_task(db.app, db.a.context, "synthetic local resume owner boundary")
    lease = claim_run(db.app, db.a.context, task.run_id, "owner-pause")
    mark_run_finished(db.app, db.a.context, lease, "paused")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:w,:u,'member') ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )

    def snapshot():
        with db.owner.connect() as conn:
            return [
                conn.execute(
                    text(
                        f"SELECT row_to_json(t) FROM {table} t WHERE {column}=:id "
                        "ORDER BY to_jsonb(t)::text"
                    ),
                    {"id": task.task_id},
                ).all()
                for table, column in (
                    ("research_tasks", "id"),
                    ("research_runs", "task_id"),
                    ("research_outbox_events", "task_id"),
                    ("research_task_events", "task_id"),
                )
            ]

    before = snapshot()
    member = WorkspaceContext(db.a.w, db.b.u)
    shared = get_task(db.app, member, task.task_id)
    assert shared["status"] == "paused" and not shared["available_actions"]
    assert not shared["requires_user_action"]
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        resume_task(db.app, member, task.task_id)
    assert snapshot() == before


def is_delivery_insert(statement, parameters):
    return (
        statement.lstrip().startswith("INSERT INTO research_task_events")
        and parameters.get("kind") == "research_delivery_scheduled"
    )


def historical_event(conn, cursor, statement, parameters, context, executemany):
    # Inject the test clock at insert time to preserve audit immutability.
    if is_delivery_insert(statement, parameters):
        statement = statement.replace(
            "event_type,payload)", "event_type,payload,created_at)", 1
        ).replace(
            "FROM research_task_events",
            ",now()-interval '6 minutes' FROM research_task_events",
            1,
        )
    return statement, parameters


def test_manual_resumes_do_not_consume_automatic_recovery_budget(db):
    task = create_task(db.app, db.a.context, "synthetic repeated manual resume")

    event.listen(db.app, "before_cursor_execute", historical_event, retval=True)
    try:
        for delivery in range(6):
            with db.owner.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                        "WHERE run_id=:run AND published_at IS NULL"
                    ),
                    {"run": task.run_id},
                )
            lease = claim_run(
                db.app,
                db.a.context,
                task.run_id,
                "manual-resume",
                expected_delivery_no=delivery,
            )
            mark_run_finished(db.app, db.a.context, lease, "paused")
            resume_task(db.app, db.a.context, task.task_id)
            with pytest.raises(ResearchTaskError, match="task_not_resumable"):
                resume_task(db.app, db.a.context, task.task_id)
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                    "WHERE run_id=:run AND published_at IS NULL"
                ),
                {"run": task.run_id},
            )
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
        assert get_task(db.app, db.a.context, task.task_id)["status"] == "queued"
        with db.owner.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT max(delivery_no) FROM research_outbox_events WHERE run_id=:run"),
                    {"run": task.run_id},
                ).scalar_one()
                == 7
            )
    finally:
        event.remove(db.app, "before_cursor_execute", historical_event)


def test_exhausted_redelivery_closes_expired_lost_worker_run(db):
    task = create_task(db.app, db.a.context, "合成 worker 丢失", task_id=uuid4())
    claim_run(db.app, db.a.context, task.run_id, "synthetic-lost-worker")
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": task.run_id},
        )
    assert fail_expired_run(db.app, db.a.context, task.run_id)
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "failed"
    assert get_task(db.app, db.a.context, task.task_id)["error_code"] == "worker_lost"


@pytest.mark.parametrize(
    ("task_status", "run_status"), [("running", "running"), ("queued", "queued")]
)
def test_expired_research_run_gets_append_only_delivery_and_cooldown(db, task_status, run_status):
    task = create_task(db.app, db.a.context, "synthetic expired research recovery")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL AND run_id<>:run"
            ),
            {"workspace": db.a.w, "run": task.run_id},
        )
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND event_type='research.run'"
            ),
            {"run": task.run_id},
        )
        if run_status == "running":
            conn.execute(
                text(
                    "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                    "lease_until=now()-interval '31 seconds' WHERE id=:run"
                ),
                {"run": task.run_id},
            )
        else:
            conn.execute(
                text(
                    "UPDATE research_runs SET status='queued',lease_owner=NULL,lease_until=NULL "
                    "WHERE id=:run"
                ),
                {"run": task.run_id},
            )
        conn.execute(
            text("UPDATE research_tasks SET status=:task_status WHERE id=:task"),
            {"task": task.task_id, "task_status": task_status},
        )
    before = get_task(db.app, db.a.context, task.task_id)
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
    with db.owner.connect() as conn:
        outbox = conn.execute(
            text(
                "SELECT id,event_type,delivery_no,published_at,payload FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY delivery_no"
            ),
            {"run": task.run_id},
        ).all()
        events = conn.execute(
            text(
                "SELECT event_type,payload FROM research_task_events "
                "WHERE run_id=:run AND event_type='research_delivery_scheduled'"
            ),
            {"run": task.run_id},
        ).all()
    assert len(outbox) == 2 and len(events) == 1
    assert outbox[0].event_type == "research.run" and outbox[0].published_at is not None
    assert outbox[1].event_type == "research.run.delivery"
    assert outbox[1].delivery_no == outbox[1].payload["delivery_no"] == 1
    assert events[0].payload == {"event_id": str(outbox[1].id), "delivery_no": 1}
    recovery = get_task(db.app, db.a.context, task.task_id)["delivery_recovery"]
    assert recovery["status"] == "scheduled"
    assert recovery["attempts"] == 1 and recovery["limit"] == 5
    assert recovery["last_attempt_at"] is not None
    claim = claim_outbox(db.app, db.a.context, "expired-recovery-dispatcher")
    assert claim is not None and claim.delivery_no == 1
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, task.run_id, "old-payload", expected_generation=1)
    assert before["status"] == task_status


@pytest.mark.parametrize("expired_seconds,expected", [(1, 0), (29, 0), (31, 1)])
def test_recovery_respects_thirty_second_lease_grace(db, expired_seconds, expected):
    task = create_task(db.app, db.a.context, "synthetic lease grace")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='lost',"
                "lease_until=now()-(:seconds * interval '1 second') WHERE id=:run"
            ),
            {"run": task.run_id, "seconds": expired_seconds},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": task.task_id},
        )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == expected
    # This module-scoped database survives the case: no live timer may become
    # eligible during a later test's scan of the same workspace.
    request_cancel(db.app, db.a.context, task.task_id)


def test_recovery_scan_releases_other_candidate_locks_between_transactions(db):
    handles = [create_task(db.app, db.a.context, "synthetic short scan locks") for _ in range(2)]
    handles.sort(key=lambda item: item.task_id)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE task_id IN (:first,:second)"
            ),
            {"first": handles[0].task_id, "second": handles[1].task_id},
        )
    observed = []

    def inspect_first_append(conn, cursor, statement, parameters, context, executemany):
        if is_delivery_insert(statement, parameters):
            if not observed:
                with db.owner.begin() as other:
                    other.execute(
                        text("SELECT id FROM research_tasks WHERE id=:task FOR UPDATE NOWAIT"),
                        {"task": handles[1].task_id},
                    ).one()
                observed.append(True)

    event.listen(db.app, "before_cursor_execute", inspect_first_append)
    try:
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 2
    finally:
        event.remove(db.app, "before_cursor_execute", inspect_first_append)
    assert observed == [True]


@pytest.mark.parametrize("control", [request_pause, request_cancel])
def test_delivery_rechecks_control_after_outbox_claim_before_send(db, monkeypatch, control):
    from cr_core.research import tasks

    task = create_task(db.app, db.a.context, "synthetic presend control")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    original_claim = tasks.claim_outbox

    def claim_then_control(*args, **kwargs):
        claim = original_claim(*args, **kwargs)
        assert claim is not None and claim.delivery_no == 1
        control(db.app, db.a.context, task.task_id)
        return claim

    monkeypatch.setattr(tasks, "claim_outbox", claim_then_control)
    sent = []
    assert not dispatch_one(db.app, db.a.context, sent.append, owner="presend-dispatcher")
    assert sent == []
    with db.owner.connect() as conn:
        pending = conn.execute(
            text(
                "SELECT published_at,claim_owner FROM research_outbox_events "
                "WHERE run_id=:run AND delivery_no=1"
            ),
            {"run": task.run_id},
        ).one()
    assert pending.published_at is None and pending.claim_owner is None
    monkeypatch.setattr(tasks, "claim_outbox", original_claim)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET next_attempt_at=now() "
                "WHERE run_id=:run AND delivery_no=1"
            ),
            {"run": task.run_id},
        )
        attempts = conn.execute(
            text("SELECT attempts FROM research_outbox_events WHERE run_id=:run AND delivery_no=1"),
            {"run": task.run_id},
        ).scalar_one()
    assert not dispatch_one(db.app, db.a.context, sent.append, owner="presend-dispatcher")
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT attempts FROM research_outbox_events WHERE run_id=:run AND delivery_no=1"
                ),
                {"run": task.run_id},
            ).scalar_one()
            == attempts
        )
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, task.run_id, "controlled-worker", expected_delivery_no=1)
    if control is request_pause:
        resume_task(db.app, db.a.context, task.task_id)
        assert dispatch_one(db.app, db.a.context, sent.append, owner="presend-dispatcher")
        assert len(sent) == 1 and sent[0]["delivery_no"] == 2


def test_authorized_supplement_sends_outside_transaction(db):
    create_task(db.app, db.a.context, "synthetic presend success")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    sent = []

    def send(payload):
        assert db.app.pool.checkedout() == 0
        sent.append(payload)

    assert dispatch_one(db.app, db.a.context, send, owner="presend-dispatcher")
    assert len(sent) == 1 and sent[0]["delivery_no"] == 1
    assert not dispatch_one(db.app, db.a.context, send, owner="presend-dispatcher")


def test_recovery_scan_does_not_fall_back_when_latest_delivery_is_locked(db):
    task = create_task(db.app, db.a.context, "synthetic locked latest delivery")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run"
            ),
            {"run": task.run_id},
        )

    event.listen(db.app, "before_cursor_execute", historical_event, retval=True)
    try:
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    finally:
        event.remove(db.app, "before_cursor_execute", historical_event)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND delivery_no=1"
            ),
            {"run": task.run_id},
        )
    with db.owner.begin() as lock:
        lock.execute(
            text(
                "SELECT id FROM research_outbox_events WHERE run_id=:run "
                "AND delivery_no=1 FOR UPDATE"
            ),
            {"run": task.run_id},
        ).one()
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 1


def test_recovery_cooldown_starts_at_latest_delivery_publication(db):
    task = create_task(db.app, db.a.context, "synthetic delayed recovery publication")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND published_at IS NULL"
            ),
            {"run": task.run_id},
        )

    event.listen(db.app, "before_cursor_execute", historical_event, retval=True)
    try:
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    finally:
        event.remove(db.app, "before_cursor_execute", historical_event)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE run_id=:run AND delivery_no=1 AND published_at IS NULL"
            ),
            {"run": task.run_id},
        )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT max(delivery_no) FROM research_outbox_events WHERE run_id=:run"),
                {"run": task.run_id},
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize(
    "guard", ["pause", "cancel", "model", "succeeded", "failed", "reconciling"]
)
def test_expired_delivery_scan_excludes_controlled_or_model_runs(db, guard):
    task = create_task(db.app, db.a.context, f"synthetic excluded recovery {guard}")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND event_type='research.run'"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                "lease_until=now()-interval '31 seconds' "
                "WHERE id=:run"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": task.task_id},
        )
        if guard in {"pause", "cancel"}:
            column = "pause_requested" if guard == "pause" else "cancel_requested"
            conn.execute(
                text(f"UPDATE research_tasks SET {column}=true WHERE id=:task"),
                {"task": task.task_id},
            )
        elif guard == "model":
            conn.execute(
                text("UPDATE research_runs SET graph_version='research-model-v2' WHERE id=:run"),
                {"run": task.run_id},
            )
        else:
            conn.execute(
                text("UPDATE research_tasks SET status=:status WHERE id=:task"),
                {"task": task.task_id, "status": guard},
            )
            conn.execute(
                text("UPDATE research_runs SET status=:status WHERE id=:run"),
                {"run": task.run_id, "status": guard},
            )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:run"),
                {"run": task.run_id},
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize("attempts,expected_status", [(0, "none"), (1, "scheduled")])
def test_task_read_exposes_delivery_recovery_summary(db, attempts, expected_status):
    task = create_task(db.app, db.a.context, "synthetic recovery status")
    if attempts:
        with db.owner.begin() as conn:
            conn.execute(
                text(
                    "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' WHERE run_id=:run"
                ),
                {"run": task.run_id},
            )
            conn.execute(
                text(
                    "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                    "lease_until=now()-interval '31 seconds' WHERE id=:run"
                ),
                {"run": task.run_id},
            )
            conn.execute(
                text("UPDATE research_tasks SET status='running' WHERE id=:task"),
                {"task": task.task_id},
            )
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    state = get_task(db.app, db.a.context, task.task_id)
    recovery = state["delivery_recovery"]
    assert recovery["status"] == expected_status
    assert recovery["attempts"] == attempts and recovery["limit"] == 5
    assert (recovery["last_attempt_at"] is not None) is (attempts > 0)


@pytest.mark.parametrize("terminal_status", ["succeeded", "partial"])
def test_task_read_hides_stale_recovery_summary_after_terminal_completion(db, terminal_status):
    task = create_task(db.app, db.a.context, "synthetic terminal recovery summary")
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET status=:status,error_code=:error WHERE id=:run"),
            {
                "status": terminal_status,
                "error": "worker_lost" if terminal_status == "failed" else None,
                "run": task.run_id,
            },
        )
        conn.execute(
            text("UPDATE research_tasks SET status=:status WHERE id=:task"),
            {"status": terminal_status, "task": task.task_id},
        )
    recovery = get_task(db.app, db.a.context, task.task_id)["delivery_recovery"]
    assert recovery["status"] == "none"


def test_manual_resume_delivery_does_not_count_as_automatic_recovery(db):
    task = create_task(db.app, db.a.context, "synthetic manual resume summary")
    lease = claim_run(db.app, db.a.context, task.run_id, "summary-manual-resume")
    request_pause(db.app, db.a.context, task.task_id)
    mark_run_finished(db.app, db.a.context, lease, "paused")
    resume_task(db.app, db.a.context, task.task_id)
    recovery = get_task(db.app, db.a.context, task.task_id)["delivery_recovery"]
    assert recovery == {"status": "none", "attempts": 0, "limit": 5, "last_attempt_at": None}


def test_model_tasks_do_not_report_automatic_recovery(db):
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan
    from test_research_planning import profile_input

    plan = create_plan(
        db.app,
        db.a.context,
        uuid4(),
        ProfileInput.model_validate(profile_input()),
    )
    assert get_task(db.app, db.a.context, UUID(plan["task_id"]))["delivery_recovery"] is None


def test_concurrent_recovery_scanners_append_one_delivery_and_event(db):
    task = create_task(db.app, db.a.context, "synthetic concurrent recovery scanners")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND event_type='research.run'"
            ),
            {"run": task.run_id},
        )
    engine = create_engine(db.app.url, pool_size=2, max_overflow=0, hide_parameters=True)
    barrier = threading.Barrier(2, timeout=10)
    backend_pids = set()

    def synchronize_scans(conn, cursor, statement, parameters, context, executemany):
        if "ORDER BY r.lease_until,t.id LIMIT" in statement:
            backend_pids.add(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
            barrier.wait()

    event.listen(engine, "before_cursor_execute", synchronize_scans)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    lambda _: schedule_expired_research_deliveries(engine, db.a.context), range(2)
                )
            )
    finally:
        event.remove(engine, "before_cursor_execute", synchronize_scans)
        engine.dispose()
    assert len(backend_pids) == 2
    assert sorted(results) == [0, 1]
    with db.owner.connect() as conn:
        deliveries = conn.execute(
            text(
                "SELECT id,delivery_no FROM research_outbox_events WHERE run_id=:run "
                "AND event_type='research.run.delivery'"
            ),
            {"run": task.run_id},
        ).all()
        events = (
            conn.execute(
                text(
                    "SELECT payload FROM research_task_events WHERE run_id=:run "
                    "AND event_type='research_delivery_scheduled'"
                ),
                {"run": task.run_id},
            )
            .scalars()
            .all()
        )
    assert len(deliveries) == 1 and deliveries[0].delivery_no == 1
    assert events == [{"event_id": str(deliveries[0].id), "delivery_no": 1}]


def test_pause_committed_before_recovery_scan_prevents_supplemental_delivery(db):
    task = create_task(db.app, db.a.context, "synthetic pause and recovery race")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND event_type='research.run'"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                "lease_until=now()-interval '31 seconds' WHERE id=:run"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": task.task_id},
        )

    scan_reached = threading.Event()
    allow_scan = threading.Event()
    engine = create_engine(db.app.url, pool_size=1, max_overflow=0, hide_parameters=True)

    def pause_before_candidate_read(conn, cursor, statement, parameters, context, executemany):
        if "SELECT current_run_id FROM research_tasks" in statement:
            scan_reached.set()
            assert allow_scan.wait(10)

    event.listen(engine, "before_cursor_execute", pause_before_candidate_read)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            scan = pool.submit(schedule_expired_research_deliveries, engine, db.a.context)
            assert scan_reached.wait(10)
            request_pause(db.app, db.a.context, task.task_id)
            allow_scan.set()
            assert scan.result(timeout=10) == 0
    finally:
        allow_scan.set()
        event.remove(engine, "before_cursor_execute", pause_before_candidate_read)
        engine.dispose()

    assert get_task(db.app, db.a.context, task.task_id)["pause_requested"] is True
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:run"),
                {"run": task.run_id},
            ).scalar_one()
            == 1
        )


def test_expired_delivery_scan_does_not_cross_owner_boundary(db):
    task = create_task(db.app, db.b.context, "synthetic other owner recovery")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND event_type='research.run'"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                "lease_until=now()-interval '31 seconds' "
                "WHERE id=:run"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": task.task_id},
        )
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
    assert schedule_expired_research_deliveries(db.app, db.b.context) == 1


def test_expired_delivery_scan_closes_run_after_recovery_delivery_limit(db):
    from cr_core.research import tasks

    assert tasks.MAX_RECOVERY_DELIVERIES == 5
    task = create_task(db.app, db.a.context, "synthetic exhausted recovery")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                "WHERE run_id=:run AND event_type='research.run'"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                "lease_until=now()-interval '31 seconds' "
                "WHERE id=:run"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": task.task_id},
        )

    with db.owner.connect() as conn:
        original = conn.execute(
            text("SELECT id,published_at FROM research_outbox_events WHERE run_id=:run"),
            {"run": task.run_id},
        ).one()

    event.listen(db.app, "before_cursor_execute", historical_event, retval=True)
    try:
        _exercise_recovery_delivery_bound(db, task)
    finally:
        event.remove(db.app, "before_cursor_execute", historical_event)
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "failed"
    recovery = get_task(db.app, db.a.context, task.task_id)["delivery_recovery"]
    assert recovery["status"] == "exhausted"
    assert recovery["attempts"] == recovery["limit"] == 5
    with db.owner.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id,event_type,delivery_no,published_at FROM research_outbox_events "
                "WHERE run_id=:run ORDER BY delivery_no"
            ),
            {"run": task.run_id},
        ).all()
        failures = conn.execute(
            text(
                "SELECT count(*) FROM research_task_events WHERE run_id=:run "
                "AND event_type='failed' AND payload->>'error_code'='worker_lost'"
            ),
            {"run": task.run_id},
        ).scalar_one()
    assert len(rows) == 6
    assert [row.delivery_no for row in rows] == list(range(6))
    assert (rows[0].id, rows[0].published_at) == tuple(original)
    assert rows[0].event_type == "research.run" and rows[0].published_at is not None
    assert failures == 1
    assert schedule_expired_research_deliveries(db.app, db.a.context) == 0


def _exercise_recovery_delivery_bound(db, task):
    for delivery_no in range(1, 6):
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 1
        assert get_task(db.app, db.a.context, task.task_id)["status"] == "running"
        assert schedule_expired_research_deliveries(db.app, db.a.context) == 0
        # Publish each delivery exactly once. Its audit event was inserted with
        # a historical test clock; no published fact or event is rewritten.
        with db.owner.begin() as conn:
            assert (
                conn.execute(
                    text(
                        "UPDATE research_outbox_events SET published_at=now()-interval '6 minutes' "
                        "WHERE run_id=:run AND delivery_no=:delivery AND published_at IS NULL"
                    ),
                    {"run": task.run_id, "delivery": delivery_no},
                ).rowcount
                == 1
            )


def test_dispatch_and_run_leases_are_bound_to_task_owner(db):
    from cr_core.tenancy import WorkspaceContext

    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:w,:u,'member') ON CONFLICT (workspace_id,user_id) DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
        conn.execute(
            text(
                "UPDATE research_outbox_events SET published_at=now() "
                "WHERE workspace_id=:workspace AND published_at IS NULL"
            ),
            {"workspace": db.a.w},
        )
    other = WorkspaceContext(db.a.w, db.b.u)
    task = create_task(db.app, db.a.context, "synthetic owner-bound delivery")
    other_task = create_task(db.app, other, "synthetic second owner delivery")
    sent = []
    assert dispatch_one(db.app, other, sent.append, owner="dispatcher")
    assert sent[-1]["task_id"] == str(other_task.task_id)
    assert not dispatch_one(db.app, other, sent.append, owner="dispatcher")
    assert dispatch_one(db.app, db.a.context, sent.append, owner="dispatcher")
    assert sent[-1]["task_id"] == str(task.task_id)

    for identity, task_id in ((other, task.task_id), (db.a.context, other_task.task_id)):
        with pytest.raises(FencedRunError):
            claim_run(db.app, identity, task.run_id, "worker", expected_task_id=task_id)
    lease = claim_run(db.app, db.a.context, task.run_id, "worker", expected_task_id=task.task_id)
    assert lease.fencing_token == 1
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": task.run_id},
        )
    assert not fail_expired_run(db.app, other, task.run_id, expected_task_id=task.task_id)
    assert not fail_expired_run(
        db.app, db.a.context, task.run_id, expected_task_id=other_task.task_id
    )
    assert fail_expired_run(db.app, db.a.context, task.run_id, expected_task_id=task.task_id)


def test_celery_worker_subprocess_records_durable_failure(db, monkeypatch):
    """Real Celery process consumes a synthetic run; no model call is configured."""
    for key, value in {
        "database_url": db.app.url.render_as_string(hide_password=False),
        "redis_url": os.environ.get("redis_url", "redis://127.0.0.1:6379/15"),
        "minio_endpoint": "http://127.0.0.1:1",
        "minio_access_key": "synthetic",
        "minio_secret_key": "synthetic",
        "minio_bucket": "cr-synthetic-worker-test",
    }.items():
        monkeypatch.setenv(key, value)
    from cr_worker.app import app

    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_outbox_events SET published_at=now() WHERE published_at IS NULL")
        )
    task = create_task(
        db.app,
        db.a.context,
        "合成 worker 进程",
        task_id=uuid4(),
        input_snapshot={
            "goal": "合成 worker 进程",
            "source_urls": [
                "https://raw.githubusercontent.com/langchain-ai/langgraph/"
                + "a" * 40
                + "/README.md"
            ],
        },
    )
    monkeypatch.setenv("research_workspace_id", str(db.a.w))
    monkeypatch.setenv("research_actor_id", str(db.a.u))
    monkeypatch.setenv("research_model_dir", "")
    monkeypatch.setenv("chat_api_key", "")
    monkeypatch.setenv("embedding_provider", "")
    monkeypatch.setenv("embedding_api_key", "")
    broker_url = os.environ.get("redis_url", "redis://127.0.0.1:6379/15")
    app.conf.update(broker_url=broker_url, result_backend=broker_url)
    event_id = None
    with workspace_session(db.app, db.a.context) as session:
        event_id = session.execute(
            text("SELECT id FROM research_outbox_events WHERE run_id=:run"),
            {"run": task.run_id},
        ).scalar_one()
    from cr_core.research.tasks import claim_outbox

    claim = claim_outbox(db.app, db.a.context, "test-dispatcher")
    assert claim is not None and claim.event_id == event_id
    worker_env = os.environ.copy()
    worker_env.update(
        {
            "database_url": db.app.url.render_as_string(hide_password=False),
            "migration_database_url": "",
            "redis_url": broker_url,
            "minio_endpoint": "http://127.0.0.1:1",
            "minio_access_key": "synthetic",
            "minio_secret_key": "synthetic",
            "minio_bucket": "cr-synthetic-worker-test",
        }
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "cr_worker.app",
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "--loglevel=ERROR",
            "--without-gossip",
            "--without-mingle",
        ],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=worker_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        app.send_task("cr.research.run", args=[claim.payload], queue="cr-infrastructure")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = get_task(db.app, db.a.context, task.task_id)
            if state["status"] == "failed":
                assert state["error_code"] == "model_unavailable"
                return
            if process.poll() is not None:
                pytest.fail("Celery worker subprocess exited before consuming research task")
            time.sleep(0.2)
        pytest.fail("Celery worker subprocess did not persist the expected terminal status")
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@pytest.mark.parametrize(
    ("control", "expected"),
    ((request_pause, "paused"), (request_cancel, "cancelled")),
)
def test_expired_controlled_run_converges_without_celery_retry(db, control, expected):
    task = create_task(db.app, db.a.context, f"synthetic orphaned {expected}")
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "UPDATE research_runs SET status='running',lease_owner='lost-worker',"
                "lease_until=now()-interval '1 second' WHERE id=:run"
            ),
            {"run": task.run_id},
        )
        conn.execute(
            text("UPDATE research_tasks SET status='running' WHERE id=:task"),
            {"task": task.task_id},
        )
    control(db.app, db.a.context, task.task_id)

    assert converge_expired_controlled_runs(db.app, db.a.context) == 1
    state = get_task(db.app, db.a.context, task.task_id)
    assert state["status"] == state["run_status"] == expected
    assert state["available_actions"] == (["resume", "cancel"] if expected == "paused" else [])
    assert converge_expired_controlled_runs(db.app, db.a.context) == 0
    with db.owner.connect() as conn:
        lease = conn.execute(
            text("SELECT lease_owner,lease_until,error_code FROM research_runs WHERE id=:run"),
            {"run": task.run_id},
        ).one()
        final_events = conn.execute(
            text(
                "SELECT event_type FROM research_task_events WHERE task_id=:task "
                "AND event_type=:status"
            ),
            {"task": task.task_id, "status": expected},
        ).all()
    assert lease.lease_owner is None and lease.lease_until is None
    assert lease.error_code == f"task_{expected}"
    assert len(final_events) == 1


def test_renewal_never_shortens_live_lease_and_checks_generation(db):
    from dataclasses import replace

    task = create_task(db.app, db.a.context, "合成续租检查")
    lease = claim_run(db.app, db.a.context, task.run_id, "owner", lease_seconds=480)

    def deadline():
        with db.owner.connect() as connection:
            return connection.scalar(
                text("SELECT lease_until FROM research_runs WHERE id=:run"), {"run": task.run_id}
            )

    before = deadline()
    renew_lease(db.app, db.a.context, lease)
    assert deadline() == before
    with pytest.raises(FencedRunError):
        renew_lease(db.app, db.a.context, replace(lease, generation=lease.generation + 1))
    for invalid in (0, -1, True):
        with pytest.raises(ResearchTaskError, match="invalid_lease_seconds"):
            renew_lease(db.app, db.a.context, lease, lease_seconds=invalid)
    assert deadline() == before


@pytest.mark.parametrize("operation", ["renew", "finish", "report"])
def test_lock_wait_cannot_revive_expired_lease_or_commit_results(db, operation):
    from cr_core.research.report import ReportDraft, persist_report

    task = create_task(db.app, db.a.context, "合成续租锁等待")
    lease = claim_run(db.app, db.a.context, task.run_id, "blocked", lease_seconds=1)
    attempted = threading.Event()

    def write_result():
        if operation == "renew":
            return renew_lease(db.app, db.a.context, lease)
        if operation == "finish":
            return mark_run_finished(db.app, db.a.context, lease, "failed", "worker_lost")
        body = {
            "schema_version": "research-report-v1",
            "adapter": "synthetic-test",
            "goal": lease.goal,
            "claims": [],
            "unknowns": ["合成测试"],
        }
        return persist_report(
            db.app, db.a.context, lease, ReportDraft(body=body, claims=()), outcome="partial"
        )

    def started(conn, cursor, statement, parameters, context, many):
        if "UPDATE research_runs" in statement or "FOR UPDATE OF t,r" in statement:
            attempted.set()

    event.listen(db.app, "before_cursor_execute", started)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with db.owner.begin() as connection:
                remaining = connection.scalar(
                    text(
                        "SELECT extract(epoch FROM lease_until-clock_timestamp()) FROM research_runs WHERE id=:id FOR UPDATE"
                    ),
                    {"id": task.run_id},
                )
                future = pool.submit(write_result)
                assert attempted.wait(timeout=2)
                assert not future.done()
                time.sleep(max(0, float(remaining)) + 0.1)
            with pytest.raises(FencedRunError):
                future.result(timeout=5)
    finally:
        event.remove(db.app, "before_cursor_execute", started)
    newer = claim_run(db.app, db.a.context, task.run_id, "replacement")
    assert newer.fencing_token > lease.fencing_token
