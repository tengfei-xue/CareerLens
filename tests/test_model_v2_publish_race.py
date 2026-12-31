"""Publish/evidence race checks against isolated PostgreSQL."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from cr_core.research import model_v2_runtime
from cr_core.research.model_v2_runtime import (
    operation_result_hash,
    publish_v2,
    run_v2_once,
    sealed_evidence_id,
)
from cr_core.research.report import load_published_report
from cr_core.research.tasks import claim_run, fail_expired_run
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_graph_adapter import add_source, confirmed_run
from test_model_v2_crash import CountingTransport, expire_lease
from test_model_v2_publish_errors import publish_state, succeeded_unpublished_run
from test_model_v2_runtime import StaticTransport

pytestmark = pytest.mark.integration


def report_state(db, run):
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT "
                    "(SELECT count(*) FROM research_reports WHERE run_id=:run),"
                    "(SELECT count(*) FROM model_report_publications WHERE run_id=:run),"
                    "(SELECT count(*) FROM research_claims c JOIN research_reports r "
                    "ON r.workspace_id=c.workspace_id AND r.id=c.report_id WHERE r.run_id=:run),"
                    "(SELECT count(*) FROM research_citations c JOIN research_reports r "
                    "ON r.workspace_id=c.workspace_id AND r.id=c.report_id WHERE r.run_id=:run)"
                ),
                {"run": run.run_id},
            ).one()
        )


def run_status(db, run):
    with db.owner.connect() as conn:
        row = conn.execute(
            text(
                "SELECT r.status,t.status,r.lease_owner "
                "FROM research_runs r JOIN research_tasks t ON t.id=r.task_id "
                "WHERE r.id=:run"
            ),
            {"run": run.run_id},
        ).one()
    return tuple(row)


def sealed_source(db, run):
    seal_id = sealed_evidence_id(db.app, db.a.context, run.run_id)
    with db.owner.connect() as conn:
        source_id = conn.scalar(
            text(
                "SELECT source_id FROM model_run_evidence_seal_items "
                "WHERE seal_id=:seal ORDER BY ordinal LIMIT 1"
            ),
            {"seal": seal_id},
        )
    return seal_id, source_id


def test_published_commit_survives_lost_checkpoint_and_readback(db, monkeypatch):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    transport = StaticTransport(source.refs[0].text)

    def fail_return_published(step, state):
        if step == "return_published":
            raise RuntimeError("synthetic checkpoint write failed after publication")

    real_load = model_v2_runtime.load_published_report

    def unreadable_after_publication(engine, identity, run_id):
        with db.owner.connect() as conn:
            committed = conn.scalar(
                text("SELECT count(*) FROM model_report_publications WHERE run_id=:run"),
                {"run": run_id},
            )
        if committed:
            raise RuntimeError("synthetic publication readback failed")
        return real_load(engine, identity, run_id)

    with monkeypatch.context() as patch:
        patch.setattr(model_v2_runtime, "load_published_report", unreadable_after_publication)
        with pytest.raises(RuntimeError, match="synthetic publication readback failed"):
            asyncio.run(
                run_v2_once(
                    db.app,
                    db.a.context,
                    run.lease,
                    transport,
                    references=(source.refs[0],),
                    checkpoint=fail_return_published,
                )
            )

    assert transport.posts == 1
    # The publish transaction is authoritative even though the caller lost both
    # the checkpoint and the readback: one report, one publication, citations intact.
    assert report_state(db, run) == (1, 1, 1, 1)
    assert run_status(db, run) == ("succeeded", "succeeded", None)
    committed_state = publish_state(db, run)
    assert committed_state[0] == "SUCCEEDED" and committed_state[4] == 1

    replay = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport))
    assert replay.status == "succeeded"
    assert transport.posts == 1
    published = load_published_report(db.app, db.a.context, run.run_id)
    assert published["report_id"] == replay.report_id
    assert published["citations"][0]["quote"] == source.refs[0].text
    assert published["citations"][0]["locator_json"] == source.refs[0].locator.model_dump(
        mode="json"
    )
    assert report_state(db, run) == (1, 1, 1, 1)
    assert publish_state(db, run) == committed_state


def test_evidence_revoked_before_publish_rejects_without_report(db):
    run, prepared, transport = succeeded_unpublished_run(db)
    _, source_id = sealed_source(db, run)
    before = publish_state(db, run)
    assert before[0] == "SUCCEEDED" and before[4] == 0
    retry = CountingTransport()

    def revoke_at_reuse(step, state):
        if step == "reuse":
            with db.owner.begin() as conn:
                assert (
                    conn.execute(
                        text("UPDATE sources SET status='disabled' WHERE id=:source"),
                        {"source": source_id},
                    ).rowcount
                    == 1
                )

    with pytest.raises(DBAPIError) as caught:
        asyncio.run(run_v2_once(db.app, db.a.context, run.lease, retry, checkpoint=revoke_at_reuse))

    assert caught.value.orig.sqlstate == "42501"
    assert caught.value.orig.diag.message_primary == "model publish evidence unavailable"
    assert retry.posts == 0
    assert transport.posts == 1
    assert report_state(db, run) == (0, 0, 0, 0)
    assert publish_state(db, run) == before
    assert run_status(db, run)[:2] == ("running", "running")

    # Production gap recorded, not fixed here: the workflow boundary does not
    # classify this DBAPIError, and fail_expired_run keeps a SUCCEEDED operation
    # recoverable, so an expired lease neither closes the run nor changes state.
    expire_lease(db, run.run_id)
    assert fail_expired_run(db.app, db.a.context, run.run_id) is False
    assert run_status(db, run)[:2] == ("running", "running")
    assert publish_state(db, run) == before

    # Re-entry repeats the same deterministic refusal: no POST, no report and no
    # ledger mutation, but also no terminal publish-blocked reason.
    newer = claim_run(db.app, db.a.context, run.run_id, "publish-evidence-race-recovery")
    retry_again = CountingTransport()
    with pytest.raises(DBAPIError) as repeated:
        asyncio.run(run_v2_once(db.app, db.a.context, newer, retry_again))
    assert repeated.value.orig.diag.message_primary == "model publish evidence unavailable"
    assert retry_again.posts == 0
    assert report_state(db, run) == (0, 0, 0, 0)
    assert publish_state(db, run) == before
    assert run_status(db, run)[:2] == ("running", "running")
    assert prepared.operation_id is not None


def test_published_report_survives_later_evidence_revocation(db):
    run = confirmed_run(db)
    source = add_source(db, run.urls[0])
    transport = StaticTransport(source.refs[0].text)
    result = asyncio.run(
        run_v2_once(db.app, db.a.context, run.lease, transport, references=source.refs)
    )
    assert result.status == "succeeded"
    counts = report_state(db, run)
    assert counts == (1, 1, 1, 1)
    published = load_published_report(db.app, db.a.context, run.run_id)
    citation = published["citations"][0]
    assert citation["quote"] == source.refs[0].text
    assert citation["locator_json"] == source.refs[0].locator.model_dump(mode="json")

    with db.owner.begin() as conn:
        assert (
            conn.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:source"),
                {"source": source.source_id},
            ).rowcount
            == 1
        )

    # Published history is not erased or revalidated against a later revocation.
    assert load_published_report(db.app, db.a.context, run.run_id) == published
    assert report_state(db, run) == counts
    replay_transport = CountingTransport()
    replay = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, replay_transport))
    assert replay.report_id == result.report_id
    assert replay_transport.posts == 0
    assert report_state(db, run) == counts


def test_concurrent_publish_reuses_single_publication(db):
    run, prepared, transport = succeeded_unpublished_run(db)
    seal_id, _ = sealed_source(db, run)
    result_hash = operation_result_hash(db.app, db.a.context, prepared.operation_id)
    before = publish_state(db, run)
    barrier = threading.Barrier(2)

    def publish():
        barrier.wait(timeout=10)
        return publish_v2(
            db.app,
            db.a.context,
            run.lease,
            prepared.operation_id,
            result_hash,
            seal_id,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [future.result() for future in (pool.submit(publish), pool.submit(publish))]

    assert sorted(outcome["reused"] for outcome in outcomes) == [False, True]
    assert len({str(outcome["report_id"]) for outcome in outcomes}) == 1
    assert len({outcome["readback_sha256"] for outcome in outcomes}) == 1
    assert transport.posts == 1
    assert report_state(db, run) == (1, 1, 1, 1)
    assert publish_state(db, run) == before[:4] + (1,)

    replay_transport = CountingTransport()
    replay = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, replay_transport))
    assert str(replay.report_id) == str(outcomes[0]["report_id"])
    assert replay_transport.posts == 0
    assert report_state(db, run) == (1, 1, 1, 1)
