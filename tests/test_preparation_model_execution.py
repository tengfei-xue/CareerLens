"""Real v2 worker/database; provider and object storage are explicit test doubles."""

from uuid import UUID, uuid4

import pytest
from cr_core.config import Settings
from cr_core.research import workflow
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.planning import PreparationBinding, ProfileInput
from cr_core.research.report import load_report
from cr_core.research.tasks import claim_run, get_task
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_model_v2_real_snapshot_worker_e2e import PayloadEchoTransport
from test_preparation_execution import convert, preparation, source
from test_preparation_execution import isolated_workspace as isolated_workspace
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("disabled", [False, True])
def test_v2_preparation_reuses_reviewed_version(db, artifact, monkeypatch, disabled):
    identity, original = preparation(db, identity=db.a.context)
    path = "synthetic-v2-frozen-" + uuid4().hex + ".md"
    published, _, store = source(db, identity, artifact, path=path)
    reviewed = convert(db, identity, original)["snapshot"]
    task_id = uuid4()
    draft = create_model_plan(
        db.app,
        identity,
        task_id,
        ProfileInput.model_validate(reviewed["request"]),
        add_account(db),
        synthetic_config(),
        quota(),
        preparation=PreparationBinding.model_validate(reviewed["preparation"]),
    )
    decide_model_plan(
        db.app, identity, task_id, 1, draft["digest"], "confirmed", synthetic_config()
    )
    source(
        db,
        identity,
        artifact,
        path=path,
        commit="b" * 40,
        store=store,
        content="LangGraph durable execution unreviewed new content",
    )
    if disabled:
        with db.owner.begin() as conn:
            conn.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:s"), {"s": published.source_id}
            )
    lease = claim_run(db.app, identity, UUID(draft["run_id"]), "synthetic-v2-frozen-worker")
    settings = Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        minio_bucket=store.bucket,
    )
    transport = PayloadEchoTransport()
    monkeypatch.setattr("cr_core.config.get_settings", lambda: settings)
    monkeypatch.setattr(workflow, "storage_client", lambda _: store.client)
    monkeypatch.setattr(workflow, "DeepSeekHTTPTransport", lambda: transport)
    monkeypatch.delenv("research_model_dir", raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Reviewed preparation must not refetch, republish, or use embeddings")

    for name in (
        "acquire_markdown",
        "publish_snapshot",
        "create_embedding_backend",
        "search_hybrid",
    ):
        monkeypatch.setattr(workflow, name, forbidden)
    if disabled:
        outcome = workflow.execute_claimed_run(db.app, identity, lease)
        assert outcome["error"] == "preparation_source_unavailable"
        assert get_task(db.app, identity, task_id)["status"] == "failed"
        assert transport.posts == 0
        with db.owner.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM tool_operations WHERE run_id=:r"),
                    {"r": lease.run_id},
                )
                == 0
            )
    else:
        outcome = workflow.execute_claimed_run(db.app, identity, lease)
        assert outcome.get("report_id"), outcome
        report = load_report(db.app, identity, task_id)
        assert report["citations"] and store.client.gets
        assert all(
            c["source_version_id"] == published.source_version_id for c in report["citations"]
        )
        assert transport.posts == 1
        assert (
            workflow.execute_claimed_run(db.app, identity, lease)["report_id"]
            == outcome["report_id"]
        )
        assert transport.posts == 1
        assert get_task(db.app, identity, task_id)["status"] == "succeeded"
        with workflow.checkpoint_for(settings, identity, lease) as saver:
            graph = workflow.build_model_v2_graph().compile(checkpointer=saver)
            checkpoint = graph.get_state(
                {"configurable": {"thread_id": str(lease.run_id), "checkpoint_ns": ""}}
            )
            assert "开发 LangGraph 应用" not in str(checkpoint.values)
            assert "durable execution checkpoint recovery" not in str(checkpoint.values)
    assert store.client.closed
