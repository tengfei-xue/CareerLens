"""Workflow/worker boundary behaviour for publish evidence denial (real PostgreSQL)."""

import inspect
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from cr_core.config import Settings
from cr_core.research import model_v2_runtime, workflow
from cr_core.research.tasks import fail_expired_run
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_v2_crash import expire_lease
from test_model_v2_publish_errors import publish_state, succeeded_unpublished_run
from test_model_v2_publish_race import sealed_source

pytestmark = pytest.mark.integration


class EmptyGraph:
    """Checkpoint sink only: this unit never exercises graph execution."""

    def get_state(self, config):
        return SimpleNamespace(values={}, next=())

    def invoke(self, state, config, **kwargs):
        return state

    def update_state(self, config, state, **kwargs):
        return None


class GraphBuilder:
    def compile(self, checkpointer):
        return EmptyGraph()


class FakeClient:
    def close(self):
        return None


def settings_for(db):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )


def patch_boundary(monkeypatch, db):
    """Explicit test doubles for storage/checkpoint only; runtime stays production."""

    @contextmanager
    def fake_checkpoint_for(*args, **kwargs):
        yield object()

    monkeypatch.setattr(workflow, "checkpoint_for", fake_checkpoint_for)
    monkeypatch.setattr(workflow, "build_model_v2_graph", lambda: GraphBuilder())
    monkeypatch.setattr(workflow, "storage_client", lambda settings: FakeClient())
    monkeypatch.setattr(workflow, "SnapshotObjects", lambda client, bucket: object())
    monkeypatch.setattr(model_v2_runtime, "read_evidence", lambda *args, **kwargs: None)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings_for(db))


def test_execute_claimed_run_propagates_publish_evidence_denial(db, monkeypatch):
    run, prepared, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    before = publish_state(db, run)
    assert before[0] == "SUCCEEDED" and before[4] == 0
    patch_boundary(monkeypatch, db)

    with db.owner.begin() as conn:
        assert (
            conn.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:source"),
                {"source": source_id},
            ).rowcount
            == 1
        )

    with pytest.raises(DBAPIError) as caught:
        workflow.execute_claimed_run(db.app, db.a.context, run.lease)

    # Exact frozen 0021 denial, not reclassified as a control outcome.
    assert caught.value.orig.sqlstate == "42501"
    assert caught.value.orig.diag.message_primary == "model publish evidence unavailable"

    # No report/publication, no extra POST, and the SUCCEEDED result plus hold
    # are untouched; the exact evidence denial stops the run for explicit recovery.
    assert transport.posts == 1
    assert publish_state(db, run) == before
    with db.owner.connect() as conn:
        counts = conn.execute(
            text(
                "SELECT (SELECT count(*) FROM research_reports WHERE run_id=:run),"
                "(SELECT count(*) FROM model_report_publications WHERE run_id=:run)"
            ),
            {"run": run.run_id},
        ).one()
        state = conn.execute(
            text(
                "SELECT r.status AS run_status,t.status AS task_status,r.lease_owner,"
                "r.lease_until,r.error_code "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                "WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    assert tuple(counts) == (0, 0)
    assert state.run_status == state.task_status == "retry_wait"
    assert state.lease_owner is None
    assert state.lease_until is None
    assert state.error_code == "model_publish_evidence_unavailable"
    assert prepared.operation_id is not None

    # A stopped run has no lease; the expiry scanner cannot close it.
    assert fail_expired_run(db.app, db.a.context, run.run_id) is False
    assert publish_state(db, run) == before


def test_worker_task_does_not_retry_publish_evidence_denial(db, monkeypatch):
    run, prepared, _ = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE sources SET status='disabled' WHERE id=:source"),
            {"source": source_id},
        )
    expire_lease(db, run.run_id)

    from cr_core.research.tasks import ResearchTaskError
    from cr_worker import tasks as worker_tasks

    def unclassified_publish(*args, **kwargs):
        with pytest.raises(DBAPIError) as caught:
            with db.owner.connect() as conn:
                conn.exec_driver_sql(
                    "DO $$ BEGIN RAISE EXCEPTION 'model publish evidence unavailable' "
                    "USING ERRCODE='42501'; END $$"
                )
        raise caught.value

    retries = []

    class FakeTask:
        request = SimpleNamespace(hostname="synthetic-worker", retries=0)
        max_retries = 5

        def retry(self, **kwargs):
            retries.append(kwargs)
            raise AssertionError("publish evidence denial must not be retried")

    monkeypatch.setattr(worker_tasks, "engine", lambda: db.app)
    monkeypatch.setattr(workflow, "execute_claimed_run", unclassified_publish)
    payload = {
        "workspace_id": str(db.a.w),
        "actor_id": str(db.a.u),
        "task_id": str(run.task_id),
        "run_id": str(run.run_id),
        "generation": run.lease.generation,
    }

    with pytest.raises(DBAPIError) as caught:
        worker_tasks.research_run.run.__func__(FakeTask(), payload)

    assert caught.value.orig.sqlstate == "42501"
    assert caught.value.orig.diag.message_primary == "model publish evidence unavailable"
    assert retries == []
    # The real claim_run ran inside the task: a new lease/fence was written.
    with db.owner.connect() as conn:
        claimed = conn.execute(
            text("SELECT lease_owner,fencing_token FROM research_runs WHERE id=:run"),
            {"run": run.run_id},
        ).one()
    assert claimed.lease_owner.startswith("synthetic-worker:")
    assert claimed.fencing_token == run.lease.fencing_token + 1
    assert prepared.operation_id is not None

    # Static policy check: self.retry is reachable only for run_fenced, so an
    # unclassified DB error becomes a Celery FAILURE rather than a retry.
    source = inspect.getsource(worker_tasks.research_run.run)
    retry_lines = [line.strip() for line in source.splitlines() if "self.retry" in line]
    assert retry_lines == ["raise self.retry(exc=exc, countdown=30)"]
    assert "except ResearchTaskError as exc:" in source
    assert 'if exc.code == "run_fenced" and self.request.retries < self.max_retries:' in source
    assert worker_tasks.research_run.max_retries == 5
    assert worker_tasks.research_run.acks_late is True
    assert worker_tasks.research_run.reject_on_worker_lost is True
    assert ResearchTaskError("run_fenced").code == "run_fenced"
