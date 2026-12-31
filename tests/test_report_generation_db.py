"""Isolated real PostgreSQL/cr_app, SYNTHETIC provider and S3; no paid calls."""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from cr_core.models import Source
from cr_core.research.generation import DeepSeekReportGenerator, GenerationConfig, GenerationError
from cr_core.research.report import (
    ReportDraft,
    ReportError,
    VerifiedClaim,
    load_report,
    persist_report,
)
from cr_core.research.tasks import FencedRunError, claim_run, create_task, get_task
from cr_core.sources.publication import publish_bundle
from cr_core.sources.retrieval import read_evidence
from cr_core.tenancy import workspace_session
from sqlalchemy import text
from test_database import db as db
from test_report_generation import SyntheticModel, budget, output
from test_source_publication import artifact as artifact
from test_source_retrieval import reference
from test_source_retrieval import store as store

pytestmark = pytest.mark.integration


def test_generated_report_keeps_db_citations_reviews_and_fencing(db, artifact, store):
    published = publish_bundle(
        artifact("SYNTHETIC PostgreSQL report source", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
    )
    ref = reference(db, published)
    result = output(ref)
    result["claims"] += [
        {
            "kind": "synthesis",
            "text": "合成综合结论，仍未复核",
            "citations": [{"evidence_id": "e1"}],
        },
        {
            "kind": "inference",
            "text": "合成推断，仍未复核",
            "citations": [{"evidence_id": "e1"}],
        },
        {"kind": "unknown", "text": "仍缺少更多来源", "citations": []},
    ]
    transport = SyntheticModel(result)
    generator = DeepSeekReportGenerator(transport, GenerationConfig(), budget())
    draft = asyncio.run(
        generator.generate(
            "合成目标", (ref,), lambda item: read_evidence(db.app, db.a.context, store, item)
        )
    )
    assert len(transport.calls) == 1
    task = create_task(db.app, db.a.context, "合成目标", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "synthetic-model-report-writer")
    with pytest.raises(FencedRunError):
        persist_report(
            db.app,
            db.a.context,
            replace(lease, fencing_token=lease.fencing_token + 1),
            draft,
            outcome="succeeded",
        )
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_reports WHERE run_id=:run"),
                {"run": task.run_id},
            )
            == 0
        )
    report_id = persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")
    saved = load_report(db.app, db.a.context, task.task_id)
    assert saved["id"] == report_id and saved["body_json"] == draft.body
    assert len(saved["citations"]) == 3
    for citation in saved["citations"]:
        assert (citation["source_id"], citation["source_version_id"], citation["chunk_id"]) == (
            ref.source_id,
            ref.source_version_id,
            ref.chunk_id,
        )
        assert citation["quote"] == ref.text and citation["locator_json"] == ref.locator.model_dump(
            mode="json"
        )
    with workspace_session(db.app, db.a.context) as session:
        rows = session.execute(
            text(
                "SELECT id,claim_type,review_status,text FROM research_claims WHERE report_id=:report"
            ),
            {"report": report_id},
        ).all()
    wanted = {c.claim_id: (c.claim_type, c.review_status, c.text) for c in draft.claims}
    assert {row.id: (row.claim_type, row.review_status, row.text) for row in rows} == wanted
    assert sorted(row.review_status for row in rows) == [
        "unknown",
        "unverified",
        "unverified",
        "verified",
    ]
    with pytest.raises(ReportError, match="report_not_found"):
        load_report(db.app, db.b.context, task.task_id)


def test_ordinary_unknown_with_verified_claim_remains_succeeded(db, artifact, store):
    published = publish_bundle(
        artifact("SYNTHETIC ordinary unknown", max_chars=100)[0],
        db.app,
        db.a.context,
        store,
    )
    ref = reference(db, published)
    claim = VerifiedClaim(uuid4(), ref.text, "fact", "verified", (ref,))
    draft = ReportDraft(
        {
            "schema_version": "research-report-v1",
            "adapter": "deterministic-copy-v1",
            "goal": "合成目标",
            "claims": [
                {
                    "id": str(claim.claim_id),
                    "type": claim.claim_type,
                    "review_status": claim.review_status,
                    "text": claim.text,
                    "citation_ids": [str(ref.chunk_id)],
                }
            ],
            "unknowns": ["普通未决说明，不代表来源缺失"],
        },
        (claim,),
    )
    task = create_task(db.app, db.a.context, "合成目标", task_id=uuid4())
    lease = claim_run(db.app, db.a.context, task.run_id, "ordinary-unknown-writer")
    report_id = persist_report(db.app, db.a.context, lease, draft, outcome="succeeded")
    assert get_task(db.app, db.a.context, task.task_id)["status"] == "succeeded"
    saved = load_report(db.app, db.a.context, task.task_id)
    assert saved["id"] == report_id
    assert saved["body_json"]["unknowns"] == ["普通未决说明，不代表来源缺失"]
    assert len(saved["citations"]) == 1


def test_revocation_during_model_wait_rejects_draft_on_real_authorization(db, artifact, store):
    published = publish_bundle(
        artifact("SYNTHETIC revocation", max_chars=100)[0], db.app, db.a.context, store
    )
    ref = reference(db, published)

    class RevokingModel(SyntheticModel):
        async def send(self, payload, config):
            result = await super().send(payload, config)
            with workspace_session(db.app, db.a.context) as session:
                session.get(Source, published.source_id).status = "disabled"
            return result

    transport = RevokingModel(output(ref))
    generator = DeepSeekReportGenerator(transport, GenerationConfig(), budget())
    with pytest.raises(GenerationError, match="model_evidence_unavailable") as error:
        asyncio.run(
            generator.generate(
                "合成目标", (ref,), lambda item: read_evidence(db.app, db.a.context, store, item)
            )
        )
    assert error.value.outcome == "rejected" and len(transport.calls) == 1
