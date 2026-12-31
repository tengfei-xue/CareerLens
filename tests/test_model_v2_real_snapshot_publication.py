"""Real public snapshot -> v2 evidence seal -> cr_model_publish_report -> readback.

Provenance labels for every result in this module:

- REAL public snapshot: ``.local/live-source-02/downloaded-live-snapshot/`` is a
  downloaded copy of ``langchain-ai/langgraph`` ``README.md`` at commit
  ``a24fc97778fca67cfac4cd3fc63e508ee1d29f59``, re-hashed against its own
  ``verification.json``/``readback.json`` before use. Nothing is refetched.
- Real isolated PostgreSQL: a fresh admin-provisioned database; every product call
  runs through the real ``cr_app`` LOGIN, FORCE RLS and ``workspace_session``.
- SYNTHETIC object store: ``SyntheticS3`` in-memory client. No MinIO/S3 call.
- SYNTHETIC model: a scripted transport returns a fixed tool-call body. It is not a
  DeepSeek call, not a model capability claim and not a quality evaluation.

What this module adds beyond the existing suites: the v2 publication chain is fed
by real snapshot bytes that were imported through the real publication path, so the
sealed evidence, the published citations and the readback all carry the recorded
snapshot digests, chunk locators and chunk hashes.
"""

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cr_core.research.ledger_json import canonical_sha256
from cr_core.research.model_plans import create_model_plan, decide_model_plan
from cr_core.research.model_v2 import (
    ADAPTER_VERSION,
    evidence_items,
    seal_evidence,
    seal_manifest_sha256,
)
from cr_core.research.model_v2_runtime import (
    operation_result_hash,
    publish_v2,
    run_v2_once,
    sealed_evidence_id,
)
from cr_core.research.planning import ProfileInput
from cr_core.research.report import ReportError, load_published_report
from cr_core.research.tasks import RunLease
from cr_core.sources.markdown import load_bundle
from cr_core.sources.publication import SnapshotObjects, publish_bundle
from cr_core.sources.retrieval import EvidenceReference, read_evidence
from cr_core.sources.snapshot import SourceError
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text
from test_database import db as db
from test_model_plan_consent import add_account, quota
from test_model_planning import synthetic_config
from test_research_planning import profile_input
from test_source_publication import SyntheticS3

pytestmark = pytest.mark.integration

SNAPSHOT = Path(__file__).resolve().parents[1] / ".local/live-source-02/downloaded-live-snapshot"
EXPECTED_COMMIT = "a24fc97778fca67cfac4cd3fc63e508ee1d29f59"
EXPECTED_CONTENT_SHA256 = "3a13e257af1216962d53d72414a7f44ac1fc5cea34d994bdff60ea2a3b045933"
EXPECTED_CHUNK_COUNT = 5
OWNER = "real-snapshot-v2-publish"
LABELS = (
    "REAL public snapshot langchain-ai/langgraph README.md @ "
    + EXPECTED_COMMIT
    + " / REAL isolated PostgreSQL + cr_app RLS / SYNTHETIC object store / "
    + "SYNTHETIC scripted model / NOT quality evaluation"
)


@pytest.fixture(autouse=True)
def isolated_workspace(db):
    """Admin provisions only a fresh SYNTHETIC actor/space; runtime stays cr_app."""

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
            text("INSERT INTO workspaces(id,name) VALUES (:w,'real snapshot v2 fixture')"),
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


@pytest.fixture(scope="module")
def snapshot_dir():
    if not (SNAPSHOT / "snapshot.bin").is_file():
        pytest.skip("UNVERIFIED real snapshot: .local/live-source-02/downloaded-live-snapshot")
    return SNAPSHOT


@pytest.fixture
def store(db):
    return SnapshotObjects(SyntheticS3(db.app), "synthetic-private-bucket")


def assert_recorded_snapshot(snapshot_dir, snapshot):
    """Re-hash the recorded artifacts; the fixture is never re-acquired."""

    verification = json.loads((snapshot_dir / "verification.json").read_text(encoding="utf-8"))
    readback = json.loads((snapshot_dir / "readback.json").read_text(encoding="utf-8"))
    assert verification["success"] is True
    assert verification["verified_chunks"] == EXPECTED_CHUNK_COUNT
    assert verification["snapshot_sha256"] == EXPECTED_CONTENT_SHA256
    assert verification["snapshot_sha256"] == snapshot.metadata.content_sha256
    assert snapshot.metadata.source.commit_sha == EXPECTED_COMMIT
    assert snapshot.verify()
    for name, recorded in readback["artifact_hashes"].items():
        assert hashlib.sha256((snapshot_dir / name).read_bytes()).hexdigest() == recorded, name


def published_snapshot(db, snapshot_dir, store):
    """Import the real snapshot through the real publication path (SyntheticS3 only).

    No embedding backend is registered: this slice proves the source/chunk/evidence
    and v2 publication chain, not semantic retrieval.
    """

    snapshot, bundle = load_bundle(snapshot_dir)
    assert_recorded_snapshot(snapshot_dir, snapshot)
    result = publish_bundle(snapshot_dir, db.app, db.a.context, store)
    assert result.chunk_count == len(bundle.chunks) == EXPECTED_CHUNK_COUNT
    return snapshot, bundle, result


def stored_chunks(db, version_id):
    with workspace_session(db.app, db.a.context) as session:
        return (
            session.execute(
                text(
                    """
                SELECT id,ordinal,text,content_hash,locator_json
                FROM chunks
                WHERE workspace_id=:workspace AND source_version_id=:version
                ORDER BY ordinal
                """
                ),
                {"workspace": db.a.w, "version": version_id},
            )
            .mappings()
            .all()
        )


def chunk_references(db, source_id, version_id):
    """Build references from the PUBLISHED rows, never from the local JSON artifact."""

    return tuple(
        EvidenceReference(
            source_id=source_id,
            source_version_id=version_id,
            chunk_id=row["id"],
            text=row["text"],
            locator=row["locator_json"],
        )
        for row in stored_chunks(db, version_id)
    )


def confirmed_run(db, url, source_urls=None):
    request_data = profile_input()
    request_data["source_urls"] = source_urls or [url]
    request = ProfileInput.model_validate(request_data)
    account_id = add_account(db)
    task_id = uuid4()
    draft = create_model_plan(
        db.app, db.a.context, task_id, request, account_id, synthetic_config(), quota()
    )
    confirmed = decide_model_plan(
        db.app,
        db.a.context,
        task_id,
        draft["revision"],
        draft["digest"],
        "confirmed",
        synthetic_config(),
    )
    lease = make_running(db, task_id, confirmed)
    return SimpleNamespace(
        task_id=task_id,
        account_id=account_id,
        run_id=lease.run_id,
        goal=lease.goal,
        urls=request_data["source_urls"],
        lease=lease,
    )


def make_running(db, task_id, confirmed):
    with workspace_session(db.app, db.a.context) as session:
        row = (
            session.execute(
                text(
                    """
                UPDATE research_runs
                SET status='running', lease_owner=:owner,
                    lease_until=now()+interval '5 minutes',
                    fencing_token=fencing_token+1,
                    started_at=coalesce(started_at,now())
                WHERE workspace_id=:workspace AND id=:run
                RETURNING task_id,id,generation,fencing_token,input_snapshot,budget
                """
                ),
                {"workspace": db.a.w, "run": confirmed["run_id"], "owner": OWNER},
            )
            .mappings()
            .one()
        )
        session.execute(
            text(
                """
            UPDATE research_tasks
            SET status='running',version=version+1,updated_at=now()
            WHERE workspace_id=:workspace AND id=:task
            """
            ),
            {"workspace": db.a.w, "task": task_id},
        )
        goal = session.scalar(
            text("SELECT goal FROM research_tasks WHERE workspace_id=:workspace AND id=:task"),
            {"workspace": db.a.w, "task": task_id},
        )
    return RunLease(
        row["task_id"],
        row["id"],
        row["generation"],
        row["fencing_token"],
        goal,
        row["input_snapshot"],
        row["budget"],
        OWNER,
    )


class ScriptedTransport:
    """SYNTHETIC model stand-in: one fixed tool call, no network, no provider."""

    def __init__(self, quotes, unknowns=()):
        self.quotes = list(quotes)
        self.unknowns = list(unknowns)
        self.posts = 0

    async def send(self, payload, config):
        self.posts += 1
        claims = [
            {
                "kind": "extract",
                "text": quote_text,
                "citations": [{"evidence_id": f"e{index}"}],
            }
            for index, quote_text in enumerate(self.quotes, 1)
        ]
        return json.dumps(
            {
                "model": config.model,
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "function": {
                                        "name": "submit_research_report",
                                        "arguments": json.dumps(
                                            {"claims": claims, "unknowns": self.unknowns},
                                            ensure_ascii=False,
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
            ensure_ascii=False,
        ).encode()


def publication_state(db, run):
    with db.owner.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT "
                    "(SELECT count(*) FROM model_report_publications WHERE run_id=:run),"
                    "(SELECT count(*) FROM research_reports WHERE run_id=:run),"
                    "(SELECT count(*) FROM research_claims c JOIN research_reports r "
                    "ON r.workspace_id=c.workspace_id AND r.id=c.report_id WHERE r.run_id=:run),"
                    "(SELECT count(*) FROM research_citations q JOIN research_reports r "
                    "ON r.workspace_id=q.workspace_id AND r.id=q.report_id WHERE r.run_id=:run),"
                    "(SELECT count(*) FROM tool_operations WHERE run_id=:run),"
                    "(SELECT count(*) FROM tool_attempts WHERE run_id=:run),"
                    "(SELECT count(*) FROM usage_ledger u JOIN tool_operations o "
                    "ON o.workspace_id=u.workspace_id AND o.id=u.operation_id WHERE o.run_id=:run)"
                ),
                {"run": run.run_id},
            ).one()
        )


def hold_state(db, run):
    """Snapshot the durable cost hold: ledger row, run budget and account counters."""

    with db.owner.connect() as conn:
        usage = conn.execute(
            text(
                "SELECT u.reserved_cost_micro,u.held_cost_micro,u.settled_cost_micro,"
                "u.cost_status,u.version FROM usage_ledger u JOIN tool_operations o "
                "ON o.workspace_id=u.workspace_id AND o.id=u.operation_id WHERE o.run_id=:run"
            ),
            {"run": run.run_id},
        ).one()
        budget = conn.execute(
            text(
                "SELECT b.requests_committed,b.held_cost_micro,b.settled_cost_micro,b.version "
                "FROM model_run_budgets b WHERE b.workspace_id=:workspace AND b.run_id=:run"
            ),
            {"workspace": db.a.w, "run": run.run_id},
        ).one()
        account = conn.execute(
            text(
                "SELECT a.requests_committed,a.held_cost_micro,a.settled_cost_micro,a.version "
                "FROM model_budget_accounts a JOIN model_run_budgets b "
                "ON b.workspace_id=a.workspace_id AND b.account_id=a.id "
                "WHERE b.workspace_id=:workspace AND b.run_id=:run"
            ),
            {"workspace": db.a.w, "run": run.run_id},
        ).one()
    return usage, budget, account


def publication_row(db, run):
    """Read the persisted publication digests and the seal manifest they claim."""

    with db.owner.connect() as conn:
        return conn.execute(
            text(
                "SELECT p.report_id,p.operation_id,p.evidence_set_id,p.result_sha256,"
                "p.readback_sha256,s.manifest_sha256 FROM model_report_publications p "
                "JOIN model_run_evidence_seals s "
                "ON s.workspace_id=p.workspace_id AND s.id=p.evidence_set_id "
                "WHERE p.workspace_id=:workspace AND p.run_id=:run"
            ),
            {"workspace": db.a.w, "run": run.run_id},
        ).one()


def run_url(snapshot):
    return snapshot.metadata.request_url


def test_real_snapshot_bytes_land_in_source_version_and_chunk_rows(db, snapshot_dir, store):
    """Acceptance 1: the imported rows carry the recorded snapshot/chunk identity."""

    snapshot, bundle, publication = published_snapshot(db, snapshot_dir, store)
    with db.owner.connect() as conn:
        version = conn.execute(
            text(
                """
                SELECT v.content_hash,v.commit_sha,v.parser_version,v.index_status,
                       v.published_at,v.storage_format,s.canonical_uri,s.status
                FROM source_versions v JOIN sources s
                  ON s.workspace_id=v.workspace_id AND s.id=v.source_id
                WHERE v.workspace_id=:workspace AND v.id=:version
                """
            ),
            {"workspace": db.a.w, "version": publication.source_version_id},
        ).one()

    assert version.content_hash == EXPECTED_CONTENT_SHA256
    assert version.content_hash == snapshot.metadata.content_sha256
    assert version.commit_sha == EXPECTED_COMMIT
    assert version.storage_format == "sha256-v1"
    assert version.index_status == "ready"
    assert version.published_at is not None
    assert version.status == "active"

    rows = stored_chunks(db, publication.source_version_id)
    assert len(rows) == EXPECTED_CHUNK_COUNT == len(bundle.chunks)
    for row, chunk in zip(rows, bundle.chunks, strict=True):
        assert row["ordinal"] == chunk.ordinal
        assert row["text"] == chunk.text
        assert row["content_hash"] == chunk.locator.chunk_sha256
        assert row["locator_json"] == chunk.locator.model_dump(mode="json")
        locator = chunk.locator
        assert snapshot.verify()[locator.char_start : locator.char_end] == chunk.text
        assert snapshot.raw[locator.byte_start : locator.byte_end] == chunk.text.encode()
        assert hashlib.sha256(chunk.text.encode()).hexdigest() == locator.chunk_sha256


def test_evidence_seal_and_read_evidence_use_the_same_real_snapshot_identity(
    db, snapshot_dir, store
):
    """Acceptance 2: sealed items and read_evidence agree with the fixture bytes."""

    snapshot, bundle, publication = published_snapshot(db, snapshot_dir, store)
    references = chunk_references(db, publication.source_id, publication.source_version_id)
    assert len(references) == EXPECTED_CHUNK_COUNT
    assert {ref.source_version_id for ref in references} == {publication.source_version_id}

    run = confirmed_run(db, run_url(snapshot))
    seal_id = seal_evidence(db.app, db.a.context, run.lease, references)
    _, items = evidence_items(db.app, db.a.context, references)

    with db.owner.connect() as conn:
        version = conn.execute(
            text(
                "SELECT v.manifest_sha256,s.canonical_uri FROM source_versions v "
                "JOIN sources s ON s.workspace_id=v.workspace_id AND s.id=v.source_id "
                "WHERE v.workspace_id=:workspace AND v.id=:version"
            ),
            {"workspace": db.a.w, "version": publication.source_version_id},
        ).one()
        seal_row = conn.execute(
            text(
                "SELECT manifest_sha256,source_scope_sha256 FROM model_run_evidence_seals "
                "WHERE workspace_id=:workspace AND id=:seal"
            ),
            {"workspace": db.a.w, "seal": seal_id},
        ).one()
        sealed = (
            conn.execute(
                text(
                    """
                SELECT ordinal,source_id,source_version_id,chunk_id,source_sha256,
                       chunk_sha256,locator_sha256,locator_json
                FROM model_run_evidence_seal_items
                WHERE workspace_id=:workspace AND seal_id=:seal
                ORDER BY ordinal
                """
                ),
                {"workspace": db.a.w, "seal": seal_id},
            )
            .mappings()
            .all()
        )

    assert len(sealed) == EXPECTED_CHUNK_COUNT
    # Rebuild the seal manifest from the recorded fixture values, then compare it
    # with the digest the database actually stored; no value is compared with an
    # expression of itself.
    locators = [chunk.locator.model_dump(mode="json") for chunk in bundle.chunks]
    expected_items = [
        {
            "ordinal": ordinal,
            "evidence_id": f"e{ordinal}",
            "source_id": str(publication.source_id),
            "source_version_id": str(publication.source_version_id),
            "chunk_id": str(reference.chunk_id),
            "source_sha256": EXPECTED_CONTENT_SHA256,
            "manifest_sha256": version.manifest_sha256,
            "chunk_sha256": locator["chunk_sha256"],
            "locator_sha256": canonical_sha256(locator),
            "locator_json": locator,
        }
        for ordinal, (reference, locator) in enumerate(zip(references, locators, strict=True), 1)
    ]
    expected_scope = [
        {
            "source_id": str(publication.source_id),
            "source_version_id": str(publication.source_version_id),
            "canonical_uri": version.canonical_uri,
            "commit_sha": EXPECTED_COMMIT,
        }
    ]
    assert items == expected_items
    assert seal_row.manifest_sha256 == seal_manifest_sha256(expected_items)
    assert seal_row.source_scope_sha256 == canonical_sha256(expected_scope)
    for row, reference, chunk in zip(sealed, references, bundle.chunks, strict=True):
        assert row["source_id"] == publication.source_id
        assert row["source_version_id"] == publication.source_version_id
        assert row["chunk_id"] == reference.chunk_id
        assert row["source_sha256"] == EXPECTED_CONTENT_SHA256
        assert row["chunk_sha256"] == chunk.locator.chunk_sha256
        assert row["locator_json"] == chunk.locator.model_dump(mode="json")
        quote = read_evidence(db.app, db.a.context, store, reference)
        assert quote == chunk.text
        assert hashlib.sha256(quote.encode()).hexdigest() == row["chunk_sha256"]
        locator = row["locator_json"]
        assert snapshot.verify()[locator["char_start"] : locator["char_end"]] == quote


def test_tampered_reference_is_refused_before_any_seal(db, snapshot_dir, store):
    """A reference whose text drifted from the real bytes must not be readable."""

    snapshot, bundle, publication = published_snapshot(db, snapshot_dir, store)
    references = chunk_references(db, publication.source_id, publication.source_version_id)
    run = confirmed_run(db, run_url(snapshot))
    tampered = references[0].model_copy(update={"text": references[0].text + " synthetic"})

    with pytest.raises(SourceError):
        read_evidence(db.app, db.a.context, store, tampered)

    with db.owner.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM model_run_evidence_seals "
                    "WHERE workspace_id=:workspace AND run_id=:run"
                ),
                {"workspace": db.a.w, "run": run.run_id},
            )
            == 0
        )


def test_publish_v2_writes_one_publication_and_a_complete_report(db, snapshot_dir, store):
    """Acceptance 3 and 4: one publication, full claims/citations, exact citations."""

    snapshot, bundle, publication = published_snapshot(db, snapshot_dir, store)
    references = chunk_references(db, publication.source_id, publication.source_version_id)
    run = confirmed_run(db, run_url(snapshot))
    transport = ScriptedTransport([ref.text for ref in references])

    result = asyncio.run(
        run_v2_once(
            db.app, db.a.context, run.lease, transport, references=references, objects=store
        )
    )
    assert result.status == "succeeded"
    assert transport.posts == 1
    assert result.report_id is not None

    counts = publication_state(db, run)
    assert counts[0] == 1, "exactly one publication"
    assert counts[1] == 1, "exactly one report"
    assert counts[2] == EXPECTED_CHUNK_COUNT, "one claim per real chunk"
    assert counts[3] == EXPECTED_CHUNK_COUNT, "one citation per real chunk"

    published = load_published_report(db.app, db.a.context, run.run_id)
    assert published["report_id"] == result.report_id
    assert published["schema_version"] == "research-report-v1"
    assert published["body_json"]["schema_version"] == "research-report-v1"
    assert published["body_json"]["adapter"] == ADAPTER_VERSION
    assert published["body_json"]["goal"] == run.goal
    assert published["body_json"]["unknowns"] == []
    assert len(published["claims"]) == EXPECTED_CHUNK_COUNT
    assert len(published["citations"]) == EXPECTED_CHUNK_COUNT

    by_chunk = {str(citation["chunk_id"]): citation for citation in published["citations"]}
    assert set(by_chunk) == {str(ref.chunk_id) for ref in references}
    for claim in published["claims"]:
        body_claim = next(
            item
            for item in published["body_json"]["claims"]
            if item["id"] == str(claim["claim_id"])
        )
        assert claim["claim_type"] == body_claim["type"] == "fact"
        assert claim["review_status"] == body_claim["review_status"] == "verified"
        assert body_claim["text"] == claim["text"]
        assert len(body_claim["citation_ids"]) == 1
        citation = by_chunk[body_claim["citation_ids"][0]]
        assert citation["quote"] == claim["text"]
        assert str(citation["source_id"]) == str(publication.source_id)
        assert str(citation["source_version_id"]) == str(publication.source_version_id)
        assert citation["ordinal"] == 0
        locator = citation["locator_json"]
        reference = next(
            ref for ref in references if str(ref.chunk_id) == str(citation["chunk_id"])
        )
        assert locator == reference.locator.model_dump(mode="json")
        assert locator["source"]["commit_sha"] == EXPECTED_COMMIT
        assert locator["source"]["path"] == "README.md"
        assert locator["snapshot_sha256"] == EXPECTED_CONTENT_SHA256
        assert hashlib.sha256(citation["quote"].encode()).hexdigest() == locator["chunk_sha256"]
        assert snapshot.verify()[locator["char_start"] : locator["char_end"]] == citation["quote"]
        assert (
            snapshot.raw[locator["byte_start"] : locator["byte_end"]] == citation["quote"].encode()
        )


def test_republish_and_readback_reuse_one_report_with_no_new_ledger_rows(db, snapshot_dir, store):
    """Acceptance 5: rerun/republish reuses the report id, no new POST/attempt/hold."""

    snapshot, bundle, publication = published_snapshot(db, snapshot_dir, store)
    references = chunk_references(db, publication.source_id, publication.source_version_id)
    run = confirmed_run(db, run_url(snapshot))
    transport = ScriptedTransport([references[0].text])
    before_publish = []

    def capture(step, _state):
        # Snapshot the hold while the paid operation is committed and the
        # publication row does not exist yet, so publishing itself is compared.
        if step == "finalize":
            before_publish.append(hold_state(db, run))

    first = asyncio.run(
        run_v2_once(
            db.app,
            db.a.context,
            run.lease,
            transport,
            references=(references[0],),
            objects=store,
            checkpoint=capture,
        )
    )
    assert first.status == "succeeded" and transport.posts == 1
    settled = publication_state(db, run)
    assert settled[0] == 1 and settled[1] == 1
    assert settled[4] == 1, "one operation"
    assert settled[5] == 1, "one attempt"
    assert settled[6] == 1, "one usage row"
    published = load_published_report(db.app, db.a.context, run.run_id)

    # One real hold, created by the single operation start: the pre-publish
    # snapshot already carries it and publishing leaves it byte-identical.
    assert len(before_publish) == 1
    hold = before_publish[0]
    usage, budget, account = hold
    assert usage.held_cost_micro > 0, "usage ledger holds real cost"
    assert usage.held_cost_micro == usage.reserved_cost_micro
    assert usage.settled_cost_micro == 0, "nothing settled before reconcile"
    assert usage.cost_status == "REPORTED"
    assert budget.requests_committed == account.requests_committed == 1
    assert budget.held_cost_micro > 0 and account.held_cost_micro > 0
    assert hold_state(db, run) == hold, "publishing adds no hold and no commit"

    seal_id = sealed_evidence_id(db.app, db.a.context, run.run_id)
    result_hash = operation_result_hash(db.app, db.a.context, first.operation_id)
    stored = publication_row(db, run)
    assert stored.result_sha256 == published["result_sha256"] == result_hash
    assert stored.readback_sha256 == published["readback_sha256"]
    assert stored.readback_sha256 == stored.manifest_sha256
    assert str(stored.report_id) == str(first.report_id)

    again = publish_v2(db.app, db.a.context, run.lease, first.operation_id, result_hash, seal_id)
    assert again["reused"] is True
    assert str(again["report_id"]) == str(first.report_id)
    assert again["result_sha256"] == stored.result_sha256
    assert again["readback_sha256"] == stored.readback_sha256
    assert hold_state(db, run) == hold, "republishing adds no hold and no commit"

    # The replay short-circuits on the published report, so the store is only
    # there to keep every call in this module on one storage boundary.
    replay = asyncio.run(run_v2_once(db.app, db.a.context, run.lease, transport, objects=store))
    assert replay.status == "succeeded"
    assert replay.report_id == first.report_id
    assert transport.posts == 1, "no further model POST on replay"

    assert len(before_publish) == 1, "the replay never re-enters the publish path"
    assert publication_state(db, run) == settled
    assert publication_row(db, run) == stored, "replay rewrites no publication digest"
    assert hold_state(db, run) == hold, "replay adds no hold and no commit"
    assert load_published_report(db.app, db.a.context, run.run_id) == published


def test_foreign_actor_and_foreign_workspace_cannot_read_the_publication(db, snapshot_dir, store):
    """Acceptance 6: wrong actor/workspace is refused; revoked evidence is refused."""

    snapshot, bundle, publication = published_snapshot(db, snapshot_dir, store)
    references = chunk_references(db, publication.source_id, publication.source_version_id)
    run = confirmed_run(db, run_url(snapshot))
    transport = ScriptedTransport([references[0].text])
    result = asyncio.run(
        run_v2_once(
            db.app,
            db.a.context,
            run.lease,
            transport,
            references=(references[0],),
            objects=store,
        )
    )
    assert result.status == "succeeded"

    other_workspace, other_actor, same_space_actor = uuid4(), uuid4(), uuid4()
    with db.owner.begin() as conn:
        for actor in (other_actor, same_space_actor):
            conn.execute(
                text(
                    "INSERT INTO users(id,issuer,external_subject) "
                    "VALUES (:u,'https://synthetic.invalid',:s)"
                ),
                {"u": actor, "s": str(actor)},
            )
        conn.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'synthetic foreign')"),
            {"w": other_workspace},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'owner')"
            ),
            {"id": uuid4(), "w": other_workspace, "u": other_actor},
        )
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member')"
            ),
            {"id": uuid4(), "w": db.a.w, "u": same_space_actor},
        )

    # Same workspace, non-owner member: membership is active, so the session
    # opens and the owner-bound publication lookup refuses.
    with pytest.raises(ReportError) as same_space:
        load_published_report(db.app, WorkspaceContext(db.a.w, same_space_actor), run.run_id)
    assert same_space.value.code == "report_not_found"

    # Foreign workspace: other_actor owns a membership there, so the tenancy
    # EXISTS check passes and the run is simply invisible under RLS. That is the
    # same owner-bound refusal, not a tenancy PermissionError.
    with pytest.raises(ReportError) as foreign:
        load_published_report(db.app, WorkspaceContext(other_workspace, other_actor), run.run_id)
    assert foreign.value.code == "report_not_found"

    # Evidence revocation refuses a fresh reference read and never rewrites the
    # already published report.
    before = load_published_report(db.app, db.a.context, run.run_id)
    with db.owner.begin() as conn:
        assert (
            conn.execute(
                text("UPDATE sources SET status='disabled' WHERE id=:source"),
                {"source": publication.source_id},
            ).rowcount
            == 1
        )
    with pytest.raises(SourceError):
        read_evidence(db.app, db.a.context, store, references[1])
    assert load_published_report(db.app, db.a.context, run.run_id) == before
    assert publication_state(db, run)[:2] == (1, 1)


def test_provenance_labels_name_real_and_synthetic_boundaries(db):
    """Acceptance 7: the module states exactly what is real and what is synthetic."""

    assert "REAL public snapshot" in LABELS
    assert "REAL isolated PostgreSQL" in LABELS
    assert "SYNTHETIC object store" in LABELS
    assert "SYNTHETIC scripted model" in LABELS
    assert "NOT quality evaluation" in LABELS
    assert db.database.startswith("cr_s1b2_test_")
