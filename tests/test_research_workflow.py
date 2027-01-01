"""End-to-end research worker test with real PostgreSQL/model and synthetic source objects."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.config import Settings
from cr_core.research.report import ReportDraft, ReportError, load_report, persist_report
from cr_core.research.tasks import (
    FencedRunError,
    ResearchTaskError,
    claim_run,
    create_task,
    get_task,
    mark_run_finished,
    request_cancel,
)
from cr_core.research.workflow import checkpoint_for
from cr_core.sources.acquire import normalize_public_markdown_urls
from cr_core.sources.embedding import LocalEmbedding, model_config
from cr_core.sources.markdown import MarkdownConfig
from cr_core.sources.publication import PublicationError, SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import event, text
from test_database import db as db
from test_source_publication import SyntheticS3
from test_source_publication import artifact as make_artifact

pytestmark = pytest.mark.integration

LOCAL_MODEL_DIR = Path(__file__).resolve().parents[1] / ".local" / "embedding-model"


def local_embedding_backend():
    """Gate on the hash-pinned local ONNX model; never download or fake it."""
    if not LOCAL_MODEL_DIR.is_dir() or not all(
        (LOCAL_MODEL_DIR / name).is_file() for name in model_config()["files_sha256"]
    ):
        pytest.skip("真实本地 embedding 模型目录不存在，embedding 集成门禁未就绪")
    return LocalEmbedding(LOCAL_MODEL_DIR)


def test_confirmed_profile_plan_enters_real_run_and_records_failure_without_model(db, monkeypatch):
    from uuid import UUID

    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan, decide_plan, get_plan
    from cr_core.research.workflow import execute_claimed_run
    from test_research_planning import profile_input

    draft = create_plan(db.app, db.a.context, uuid4(), ProfileInput.model_validate(profile_input()))
    decided = decide_plan(
        db.app, db.a.context, UUID(draft["task_id"]), 1, draft["digest"], "confirmed"
    )
    lease = claim_run(db.app, db.a.context, UUID(draft["run_id"]), "profile-plan-local-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setenv("research_model_dir", "")
    monkeypatch.setenv("chat_api_key", "")
    monkeypatch.setenv("embedding_provider", "")
    monkeypatch.setenv("embedding_api_key", "")
    monkeypatch.setattr(
        "cr_core.research.workflow.storage_client",
        lambda _: pytest.fail("No storage access without model"),
    )
    result = execute_claimed_run(db.app, db.a.context, lease)
    assert result["error"] == "model_unavailable"
    assert get_task(db.app, db.a.context, lease.task_id)["status"] == "failed"
    assert get_plan(db.app, db.a.context, lease.task_id)["snapshot"] == decided["snapshot"]


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    saved = db.a
    workspace, actor = uuid4(), uuid4()
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:u,'https://synthetic.invalid',:subject)"
            ),
            {"u": actor, "subject": str(actor)},
        )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic research fixture')"),
            {"w": workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": workspace, "u": actor},
        )
    db.a = SimpleNamespace(w=workspace, u=actor, context=WorkspaceContext(workspace, actor))
    try:
        yield
    finally:
        db.a = saved


@pytest.mark.parametrize("profile_plan", [False, True])
def test_research_task_publishes_verified_synthetic_evidence_report(
    db, tmp_path, monkeypatch, record_testsuite_property, profile_plan
):
    backend = local_embedding_backend()
    store = SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    run, snapshot, _ = make_artifact.__wrapped__(tmp_path)(
        "小猫在窗边睡觉。\r\nPostgreSQL事务可回滚。", max_chars=MarkdownConfig().max_chars
    )
    published = publish_bundle(run, db.app, db.a.context, store, embedding=backend)

    if profile_plan:
        from uuid import UUID

        from cr_core.research.planning import ProfileInput
        from cr_core.research.plans import create_plan, decide_plan, get_plan
        from test_research_planning import profile_input

        request = profile_input()
        request["source_urls"] = [snapshot.metadata.request_url]
        request["profile"][0]["statement"] = "学习数据库事务、Redis队列以及Python编程。" * 10
        request["profile"][0]["excerpt"] = request["profile"][0]["statement"]
        draft = create_plan(db.app, db.a.context, uuid4(), ProfileInput.model_validate(request))
        confirmed = decide_plan(
            db.app, db.a.context, UUID(draft["task_id"]), 1, draft["digest"], "confirmed"
        )
        task = SimpleNamespace(task_id=UUID(draft["task_id"]), run_id=UUID(draft["run_id"]))
    else:
        task = create_task(
            db.app,
            db.a.context,
            "小猫睡觉",
            task_id=uuid4(),
            input_snapshot={"goal": "小猫睡觉", "source_urls": [snapshot.metadata.request_url]},
        )
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-integration-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:16379/15",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setenv("research_model_dir", str(LOCAL_MODEL_DIR))
    monkeypatch.setattr("cr_core.research.workflow.create_embedding_backend", lambda: backend)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    monkeypatch.setattr("cr_core.research.workflow.acquire_markdown", lambda _: snapshot)

    from cr_core.research.workflow import execute_claimed_run

    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["report_id"]
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "succeeded"
    if profile_plan:
        assert get_plan(db.app, db.a.context, task.task_id)["snapshot"] == confirmed["snapshot"]
    report = load_report(db.app, db.a.context, task.task_id)
    assert report["body_json"]["adapter"] == "deterministic-copy-v1"
    assert report["body_json"]["claims"]
    assert len(report["citations"]) == len(report["body_json"]["claims"])
    for citation in report["citations"]:
        reference = EvidenceReference(
            source_id=citation["source_id"],
            source_version_id=citation["source_version_id"],
            chunk_id=citation["chunk_id"],
            text=citation["quote"],
            locator=citation["locator_json"],
        )
        assert reference.source_version_id == published.source_version_id
        assert read_evidence(db.app, db.a.context, store, reference) == citation["quote"]
    assert store.client.gets
    record_testsuite_property("research_test_data", "SYNTHETIC Markdown and synthetic S3 objects")
    record_testsuite_property("research_embedding", "hash-pinned local ONNX model")


def test_permanent_source_404_keeps_usable_report_and_marks_partial(db, tmp_path, monkeypatch):
    backend = local_embedding_backend()
    store = SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    run, snapshot, _ = make_artifact.__wrapped__(tmp_path)(
        "小猫在窗边睡觉。\r\nPostgreSQL事务可回滚。", max_chars=MarkdownConfig().max_chars
    )
    published = publish_bundle(run, db.app, db.a.context, store, embedding=backend)
    valid_url = snapshot.metadata.request_url
    missing_url = valid_url.rsplit("/", 1)[0] + f"/missing-{uuid4().hex}.md"
    source_urls = normalize_public_markdown_urls([valid_url, missing_url])
    task = create_task(
        db.app,
        db.a.context,
        "小猫睡觉",
        task_id=uuid4(),
        input_snapshot={"goal": "小猫睡觉", "source_urls": list(source_urls)},
    )
    lease = claim_run(db.app, db.a.context, task.run_id, "partial-source-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setenv("research_model_dir", str(LOCAL_MODEL_DIR))
    monkeypatch.setattr("cr_core.research.workflow.create_embedding_backend", lambda: backend)
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)

    def acquire(url):
        if url == missing_url:
            raise SourceError("http_status_404")
        assert url == valid_url
        return snapshot

    monkeypatch.setattr("cr_core.research.workflow.acquire_markdown", acquire)
    from cr_core.research.workflow import execute_claimed_run

    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["report_id"]
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "partial"
    report = load_report(db.app, db.a.context, task.task_id)
    assert report["body_json"]["claims"]
    assert any("永久不可用" in item for item in report["body_json"]["unknowns"])
    assert len(report["citations"]) == len(report["body_json"]["claims"])
    for citation in report["citations"]:
        assert citation["source_version_id"] == published.source_version_id


def test_publication_error_is_failed_not_partial(db, tmp_path, monkeypatch):
    local_embedding_backend()
    store = SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    run, snapshot, _ = make_artifact.__wrapped__(tmp_path)(
        "小猫在窗边睡觉。", max_chars=MarkdownConfig().max_chars
    )
    task = create_task(
        db.app,
        db.a.context,
        "小猫睡觉",
        task_id=uuid4(),
        input_snapshot={"goal": "小猫睡觉", "source_urls": [snapshot.metadata.request_url]},
    )
    lease = claim_run(db.app, db.a.context, task.run_id, "publication-failure-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setenv("research_model_dir", str(LOCAL_MODEL_DIR))
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    monkeypatch.setattr("cr_core.research.workflow.acquire_markdown", lambda _: snapshot)
    monkeypatch.setattr(
        "cr_core.research.workflow.publish_snapshot",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PublicationError("object_stage_failed")),
    )
    from cr_core.research.workflow import execute_claimed_run

    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["error"] == "object_stage_failed"
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "failed"
    with pytest.raises(ReportError):
        load_report(db.app, db.a.context, task.task_id)


@pytest.mark.parametrize(
    "failure_code",
    [
        "http_status_404",
        "http_status_410",
        "network_timeout",
        "tls_failure",
        "dns_failure",
        "http_status_500",
    ],
)
def test_non_partial_source_failures_leave_task_failed_without_report(
    db, tmp_path, monkeypatch, failure_code
):
    local_embedding_backend()
    store = SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")
    run, snapshot, _ = make_artifact.__wrapped__(tmp_path)(
        "小猫在窗边睡觉。", max_chars=MarkdownConfig().max_chars
    )
    valid_url = snapshot.metadata.request_url
    missing_url = valid_url.rsplit("/", 1)[0] + f"/missing-{uuid4().hex}.md"
    task = create_task(
        db.app,
        db.a.context,
        "小猫睡觉",
        task_id=uuid4(),
        input_snapshot={"goal": "小猫睡觉", "source_urls": [valid_url, missing_url]},
    )
    lease = claim_run(db.app, db.a.context, task.run_id, "source-failure-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    monkeypatch.setenv("research_model_dir", str(LOCAL_MODEL_DIR))
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr("cr_core.research.workflow.storage_client", lambda _: store.client)
    monkeypatch.setattr(
        "cr_core.research.workflow.create_embedding_backend", lambda: SimpleNamespace()
    )
    monkeypatch.setattr(
        "cr_core.research.workflow.acquire_markdown",
        lambda _: (_ for _ in ()).throw(SourceError(failure_code)),
    )
    from cr_core.research.workflow import execute_claimed_run

    outcome = execute_claimed_run(db.app, db.a.context, lease)
    assert outcome["error"] == failure_code
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "failed"
    with pytest.raises(ReportError):
        load_report(db.app, db.a.context, task.task_id)


def test_stale_checkpoint_writer_is_rejected_after_fencing(db):
    task = create_task(db.app, db.a.context, "合成 checkpoint fencing", task_id=uuid4())
    old = claim_run(db.app, db.a.context, task.run_id, "synthetic-old")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:16379/15",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    with checkpoint_for(settings, db.a.context, old) as saver:
        saver.put(
            {"configurable": {"thread_id": str(old.run_id), "checkpoint_ns": ""}},
            {
                "v": 1,
                "ts": "1",
                "id": "1",
                "channel_values": {},
                "channel_versions": {},
                "versions_seen": {},
            },
            {"source": "input", "step": 0, "writes": {}, "parents": {}},
            {},
        )
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": task.run_id},
        )
    newer = claim_run(db.app, db.a.context, task.run_id, "synthetic-new")
    with pytest.raises(Exception, match="checkpoint lease lost"):
        with checkpoint_for(settings, db.a.context, old) as saver:
            saver.put(
                {"configurable": {"thread_id": str(old.run_id), "checkpoint_ns": ""}},
                {
                    "v": 2,
                    "ts": "2",
                    "id": "2",
                    "channel_values": {},
                    "channel_versions": {},
                    "versions_seen": {},
                },
                {"source": "input", "step": 1, "writes": {}, "parents": {}},
                {},
            )
    from cr_core.research.tasks import mark_run_finished

    mark_run_finished(db.app, db.a.context, newer, "failed", "synthetic_stop")


def test_checkpoint_writer_cannot_cross_workspace_boundary(db):
    task = create_task(db.app, db.a.context, "合成 cross workspace checkpoint", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-cross-workspace")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:16379/15",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    with pytest.raises(Exception, match="research checkpoint lease lost"):
        with checkpoint_for(settings, db.b.context, lease) as saver:
            saver.put(
                {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}},
                {
                    "v": 1,
                    "ts": "1",
                    "id": "1",
                    "channel_values": {},
                    "channel_versions": {},
                    "versions_seen": {},
                },
                {"source": "input", "step": 0, "writes": {}, "parents": {}},
                {},
            )
    mark_run_finished(db.app, db.a.context, lease, "failed", "synthetic_stop")


def test_stale_checkpoint_delete_is_rejected_and_new_lease_can_clean_up(db):
    task = create_task(db.app, db.a.context, "合成 checkpoint delete fencing", task_id=uuid4())
    old = claim_run(db.app, db.a.context, task.run_id, "synthetic-delete-old")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:16379/15",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    checkpoint = {
        "v": 1,
        "ts": "1",
        "id": "1",
        "channel_values": {"payload": {"synthetic": True}},
        "channel_versions": {"payload": "1"},
        "versions_seen": {},
    }
    with checkpoint_for(settings, db.a.context, old) as saver:
        saved = saver.put(
            {"configurable": {"thread_id": str(old.run_id), "checkpoint_ns": ""}},
            checkpoint,
            {"source": "input", "step": 0, "writes": {}, "parents": {}},
            {"payload": "1"},
        )
        saver.put_writes(saved, [("payload", "synthetic")], "synthetic-task")
    with db.owner.connect() as conn:
        counts = conn.execute(
            text(
                "SELECT (SELECT count(*) FROM checkpoints WHERE thread_id=:run), "
                "(SELECT count(*) FROM checkpoint_blobs WHERE thread_id=:run), "
                "(SELECT count(*) FROM checkpoint_writes WHERE thread_id=:run)"
            ),
            {"run": str(old.run_id)},
        ).one()
    assert all(counts)
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": task.run_id},
        )
    newer = claim_run(db.app, db.a.context, task.run_id, "synthetic-delete-new")
    with pytest.raises(Exception, match="checkpoint lease lost"):
        with checkpoint_for(settings, db.a.context, old) as saver:
            saver.delete_thread(str(old.run_id))
    with db.owner.connect() as conn:
        retained = tuple(
            conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM checkpoints WHERE thread_id=:run), "
                    "(SELECT count(*) FROM checkpoint_blobs WHERE thread_id=:run), "
                    "(SELECT count(*) FROM checkpoint_writes WHERE thread_id=:run)"
                ),
                {"run": str(old.run_id)},
            ).one()
        )
    assert retained == tuple(counts)
    with checkpoint_for(settings, db.a.context, newer) as saver:
        saver.delete_thread(str(newer.run_id))
    with db.owner.connect() as conn:
        counts = conn.execute(
            text(
                "SELECT (SELECT count(*) FROM checkpoints WHERE thread_id=:run), "
                "(SELECT count(*) FROM checkpoint_blobs WHERE thread_id=:run), "
                "(SELECT count(*) FROM checkpoint_writes WHERE thread_id=:run)"
            ),
            {"run": str(newer.run_id)},
        ).one()
    assert counts == (0, 0, 0)
    mark_run_finished(db.app, db.a.context, newer, "failed", "synthetic_stop")


def test_stale_report_writer_cannot_publish_after_reclaim(db):
    task = create_task(db.app, db.a.context, "synthetic stale report publication")
    old = claim_run(db.app, db.a.context, task.run_id, "old-report-writer")
    with db.owner.begin() as conn:
        conn.execute(
            text("UPDATE research_runs SET lease_until=now()-interval '1 second' WHERE id=:run"),
            {"run": task.run_id},
        )
    newer = claim_run(db.app, db.a.context, task.run_id, "new-report-writer")
    assert newer.run_id == old.run_id
    assert newer.fencing_token == old.fencing_token + 1
    draft = ReportDraft(
        {"schema_version": "research-report-v1", "claims": [], "unknowns": ["synthetic"]},
        (),
    )

    def snapshot():
        with db.owner.connect() as conn:
            state = conn.execute(
                text(
                    "SELECT t.status,r.status,r.lease_owner,r.fencing_token,r.lease_until "
                    "FROM research_tasks t JOIN research_runs r ON r.id=t.current_run_id "
                    "WHERE t.id=:task"
                ),
                {"task": task.task_id},
            ).one()
            counts = conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM research_reports WHERE run_id=:run),"
                    "(SELECT count(*) FROM research_claims c JOIN research_reports r "
                    "ON r.id=c.report_id WHERE r.run_id=:run),"
                    "(SELECT count(*) FROM research_citations c JOIN research_reports r "
                    "ON r.id=c.report_id WHERE r.run_id=:run),"
                    "(SELECT count(*) FROM research_task_events WHERE run_id=:run)"
                ),
                {"run": task.run_id},
            ).one()
        return tuple(state), tuple(counts)

    before = snapshot()
    assert before[1][:3] == (0, 0, 0)
    with pytest.raises(FencedRunError, match="run_fenced"):
        persist_report(db.app, db.a.context, old, draft, outcome="partial")
    assert snapshot() == before
    report_id = persist_report(db.app, db.a.context, newer, draft, outcome="partial")
    after = snapshot()
    assert after[0][:2] == ("partial", "partial")
    assert after[1] == (1, 0, 0, before[1][3] + 1)
    assert load_report(db.app, db.a.context, task.task_id)["id"] == report_id
    with pytest.raises(FencedRunError):
        persist_report(db.app, db.a.context, old, draft, outcome="partial")
    assert snapshot() == after


def test_report_and_terminal_state_rollback_and_commit_together(db):
    task = create_task(db.app, db.a.context, "合成提交窗口", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-report-writer")
    draft = ReportDraft(
        {
            "schema_version": "research-report-v1",
            "adapter": "deterministic-copy-v1",
            "claims": [],
            "unknowns": ["synthetic"],
        },
        (),
    )

    def fail_terminal_update(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("UPDATE RESEARCH_RUNS SET STATUS="):
            raise RuntimeError("synthetic crash before report transaction commit")

    event.listen(db.app, "before_cursor_execute", fail_terminal_update)
    try:
        with pytest.raises(RuntimeError, match="synthetic crash"):
            persist_report(db.app, db.a.context, lease, draft, outcome="partial")
    finally:
        event.remove(db.app, "before_cursor_execute", fail_terminal_update)
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                {"run": task.run_id},
            ).scalar_one()
            == 0
        )
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "running"

    persist_report(db.app, db.a.context, lease, draft, outcome="partial")
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "partial"
    assert load_report(db.app, db.a.context, task.task_id)["body_json"]["unknowns"] == ["synthetic"]


def test_cancel_winning_before_report_publish_prevents_report(db):
    task = create_task(db.app, db.a.context, "合成取消竞争", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-cancel-race")
    request_cancel(db.app, db.a.context, task.task_id)
    draft = ReportDraft({"schema_version": "research-report-v1", "claims": [], "unknowns": []}, ())
    with pytest.raises(ResearchTaskError, match="task_cancelled"):
        persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")
    mark_run_finished(db.app, db.a.context, lease, "cancelled", "task_cancelled")
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                {"run": task.run_id},
            ).scalar_one()
            == 0
        )
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "cancelled"
