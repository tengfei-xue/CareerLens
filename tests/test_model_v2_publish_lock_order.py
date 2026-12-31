"""Reverse publish/revocation lock order, observed by the server (real PostgreSQL).

The publish entry point locks evidence with ``FOR SHARE`` on sources,
source_versions and chunks before it validates that evidence.  A concurrent
revocation (``UPDATE sources SET status='disabled'``) needs ``FOR NO KEY UPDATE``
on the same row, so it must wait for the publish transaction rather than
invalidating evidence half-way through publication.

No test guesses timing.  Blocking is proven with ``pg_locks`` and
``pg_blocking_pids``, and each participant is parked by an explicit barrier:
the publish transaction is held open at the SQLAlchemy ``commit`` event (before
the server receives COMMIT), the revocation is held open after its UPDATE.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from cr_core.research.model_v2_runtime import (
    operation_result_hash,
    publish_v2,
    run_v2_once,
)
from cr_core.research.report import load_published_report
from cr_core.tenancy import workspace_session
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_model_v2_crash import CountingTransport
from test_model_v2_publish_errors import publish_state, succeeded_unpublished_run
from test_model_v2_publish_race import report_state, run_status, sealed_source

pytestmark = pytest.mark.integration

EVIDENCE_TABLES = {"chunks", "source_versions", "sources"}
LOCK_QUERY = """
    SELECT locktype,mode,granted,
           CASE WHEN relation IS NULL THEN NULL ELSE relation::regclass::text END AS relation
    FROM pg_locks WHERE pid=:pid ORDER BY locktype,relation,mode
"""


def locks(db, pid):
    """Every lock row the server reports for one backend, granted or not."""
    with db.owner.connect() as conn:
        return [tuple(row) for row in conn.execute(text(LOCK_QUERY), {"pid": pid}).all()]


def shared_evidence_locks(db, pid):
    """Relations on which this backend holds the relation-level FOR SHARE lock."""
    return {
        relation
        for locktype, mode, granted, relation in locks(db, pid)
        if locktype == "relation" and granted and mode == "RowShareLock"
    }


def ungranted(db, pid):
    return {(locktype, mode) for locktype, mode, granted, _ in locks(db, pid) if not granted}


def blockers(db, pid):
    with db.owner.connect() as conn:
        return tuple(conn.execute(text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}).scalar_one())


def wait_until(predicate, *, message, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError(message)


def backend_pid(engine):
    """Record the single pooled backend of a participant engine at connect time."""
    seen = {}

    def capture(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SELECT pg_backend_pid()")
            seen["pid"] = cursor.fetchone()[0]
        finally:
            cursor.close()

    event.listen(engine, "connect", capture)
    return seen


class PublishCommitBarrier:
    """Park the publish transaction at COMMIT with every row lock still held."""

    def __init__(self, engine, run_id):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.pid = None
        self.run_id = run_id
        event.listen(engine, "commit", self.before_commit)

    def before_commit(self, conn):
        # Fires before COMMIT reaches the server, so the publish transaction has
        # already inserted the report and still holds its FOR SHARE evidence locks.
        if self.entered.is_set():
            return
        marker = text("SELECT EXISTS (SELECT 1 FROM model_report_publications WHERE run_id=:run)")
        if not conn.execute(marker, {"run": self.run_id}).scalar_one():
            return
        self.pid = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
        self.entered.set()
        if not self.release.wait(timeout=60):
            raise AssertionError("publish commit barrier was never released")


def participant(db):
    return create_engine(db.app.url, hide_parameters=True, pool_size=1, max_overflow=0)


def test_publish_share_lock_blocks_revocation_until_commit(db):
    run, prepared, transport = succeeded_unpublished_run(db)
    seal_id, source_id = sealed_source(db, run)
    # Snapshot the authoritative seal item before publication, so the later
    # citation check cannot be satisfied by reading back the publish output.
    with db.owner.connect() as conn:
        sealed = (
            conn.execute(
                text(
                    "SELECT source_id,source_version_id,chunk_id,locator_json "
                    "FROM model_run_evidence_seal_items WHERE seal_id=:seal ORDER BY ordinal"
                ),
                {"seal": seal_id},
            )
            .mappings()
            .one()
        )
    result_hash = operation_result_hash(db.app, db.a.context, prepared.operation_id)
    before = publish_state(db, run)
    assert before[0] == "SUCCEEDED" and before[4] == 0

    publisher, revoker = participant(db), participant(db)
    barrier = PublishCommitBarrier(publisher, run.run_id)
    revoker_pid = backend_pid(revoker)

    def publish():
        return publish_v2(
            publisher,
            db.a.context,
            run.lease,
            prepared.operation_id,
            result_hash,
            seal_id,
        )

    def revoke():
        try:
            with workspace_session(revoker, db.a.context) as session:
                session.execute(text("SET LOCAL statement_timeout='30s'"))
                changed = session.execute(
                    text("UPDATE sources SET status='disabled' WHERE id=:source"),
                    {"source": source_id},
                ).rowcount
            return ("committed", changed)
        except DBAPIError as exc:
            return ("error", exc.orig.sqlstate)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                publishing = pool.submit(publish)
                assert barrier.entered.wait(timeout=60), "publish never reached COMMIT"
                assert not publishing.done()
                # The real cr_model_publish_report call has taken the evidence
                # share locks; nothing else here acquires them.
                assert shared_evidence_locks(db, barrier.pid) >= EVIDENCE_TABLES
                assert ("transactionid", "ExclusiveLock") in {
                    (locktype, mode)
                    for locktype, mode, granted, _ in locks(db, barrier.pid)
                    if locktype == "transactionid" and granted
                }

                revoking = pool.submit(revoke)
                wait_until(lambda: revoker_pid.get("pid"), message="revocation never connected")
                wait_until(
                    lambda: barrier.pid in blockers(db, revoker_pid["pid"]),
                    message="revocation never waited on the publish transaction",
                )
                # The revoker already holds the conflicting row lock on sources
                # and waits for the publisher's transaction id; the server
                # reports both facts.
                assert ("tuple", "ExclusiveLock") in {
                    (locktype, mode)
                    for locktype, mode, granted, _ in locks(db, revoker_pid["pid"])
                    if granted
                }
                assert ("transactionid", "ShareLock") in ungranted(db, revoker_pid["pid"])
                assert not revoking.done()

                barrier.release.set()
                outcome = publishing.result(timeout=60)
                assert revoking.result(timeout=60) == ("committed", 1)
            finally:
                # Release the parked transaction before the executor waits, so a
                # failed lock assertion does not hang until the barrier timeout.
                barrier.release.set()
    finally:
        publisher.dispose()
        revoker.dispose()

    # Publication won the lock order: one report/publication, terminal state
    # committed, and the ledger keeps the hold recorded by the operation.
    assert outcome["reused"] is False
    assert report_state(db, run) == (1, 1, 1, 1)
    assert run_status(db, run) == ("succeeded", "succeeded", None)
    assert publish_state(db, run) == before[:4] + (1,)
    with db.owner.connect() as conn:
        assert (
            conn.scalar(text("SELECT status FROM sources WHERE id=:source"), {"source": source_id})
            == "disabled"
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM research_task_events "
                    "WHERE run_id=:run AND event_type='succeeded'"
                ),
                {"run": run.run_id},
            )
            == 1
        )
        assert conn.execute(
            text("SELECT lease_owner,lease_until FROM research_runs WHERE id=:run"),
            {"run": run.run_id},
        ).one() == (None, None)

    # The revocation that followed the commit cannot rewrite published history.
    published = load_published_report(db.app, db.a.context, run.run_id)
    assert str(published["report_id"]) == str(outcome["report_id"])
    citation = published["citations"][0]
    assert citation["quote"] == transport.text
    assert citation["source_id"] == sealed["source_id"]
    assert citation["source_version_id"] == sealed["source_version_id"]
    assert citation["chunk_id"] == sealed["chunk_id"]
    assert citation["locator_json"] == sealed["locator_json"]
    replay_transport = CountingTransport()
    replay = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, replay_transport))
    assert str(replay.report_id) == str(outcome["report_id"])
    assert replay_transport.posts == 0
    assert report_state(db, run) == (1, 1, 1, 1)
    assert publish_state(db, run) == before[:4] + (1,)


def test_publish_waits_for_revocation_and_refuses_stale_evidence(db):
    run, prepared, transport = succeeded_unpublished_run(db)
    seal_id, source_id = sealed_source(db, run)
    result_hash = operation_result_hash(db.app, db.a.context, prepared.operation_id)
    before = publish_state(db, run)
    assert before[0] == "SUCCEEDED" and before[4] == 0

    publisher, revoker = participant(db), participant(db)
    publisher_pid = backend_pid(publisher)
    revoker_pid = backend_pid(revoker)
    revocation_written = threading.Event()
    release_revocation = threading.Event()

    def revoke():
        with workspace_session(revoker, db.a.context) as session:
            session.execute(text("SET LOCAL statement_timeout='30s'"))
            changed = session.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:source"),
                {"source": source_id},
            ).rowcount
            revocation_written.set()
            assert release_revocation.wait(timeout=60)
        return ("committed", changed)

    def publish():
        try:
            return publish_v2(
                publisher,
                db.a.context,
                run.lease,
                prepared.operation_id,
                result_hash,
                seal_id,
            )
        except DBAPIError as exc:
            return exc

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                revoking = pool.submit(revoke)
                assert revocation_written.wait(timeout=60), "revocation never wrote the row"
                wait_until(lambda: revoker_pid.get("pid"), message="revocation never connected")
                # The uncommitted revocation holds its own transaction lock; that
                # is what a concurrent FOR SHARE has to queue behind.
                assert ("transactionid", "ExclusiveLock") in {
                    (locktype, mode)
                    for locktype, mode, granted, _ in locks(db, revoker_pid["pid"])
                    if granted
                }

                publishing = pool.submit(publish)
                wait_until(lambda: publisher_pid.get("pid"), message="publisher never connected")
                wait_until(
                    lambda: revoker_pid["pid"] in blockers(db, publisher_pid["pid"]),
                    message="publisher never waited on the revocation",
                )
                assert ("transactionid", "ShareLock") in ungranted(db, publisher_pid["pid"])
                assert not publishing.done()

                release_revocation.set()
                assert revoking.result(timeout=60) == ("committed", 1)
                refusal = publishing.result(timeout=60)
            finally:
                # Same reasoning as above: never leave the revoker parked.
                release_revocation.set()
    finally:
        publisher.dispose()
        revoker.dispose()

    # The publisher resumed against the committed revocation and refused: the
    # evidence share lock makes the revocation an ordering point, not a torn read.
    assert isinstance(refusal, DBAPIError)
    assert refusal.orig.sqlstate == "42501"
    assert refusal.orig.diag.message_primary == "model publish evidence unavailable"
    assert transport.posts == 1
    assert report_state(db, run) == (0, 0, 0, 0)
    assert publish_state(db, run) == before
    assert run_status(db, run)[:2] == ("running", "running")
