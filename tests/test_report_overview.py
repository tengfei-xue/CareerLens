"""Report reads carry task metadata and never synthesize a verdict for old bodies."""

from uuid import UUID

import pytest
from cr_core.research.planning import PlanSnapshot
from cr_core.research.plans import decide_plan
from cr_core.research.preparation_context import load_preparation_context, preparation_body
from cr_core.research.report import ReportDraft, load_task_report, persist_report
from cr_core.research.tasks import claim_run
from cr_core.tenancy import workspace_session
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration


def test_report_read_attaches_task_metadata_and_leaves_legacy_overview_empty(db, artifact):
    owner, draft = preparation(db, deliverables=["gap_report"])
    source(db, owner, artifact)
    task = convert(db, owner, draft)
    task_id = UUID(task["task_id"])
    decide_plan(db.app, owner, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, owner, UUID(task["run_id"]), "report-overview-test")
    with workspace_session(db.app, owner, read_only=True) as session:
        context = load_preparation_context(
            session, owner, PlanSnapshot.model_validate(lease.input_snapshot)
        )
    body = {
        "schema_version": "research-report-v1",
        "adapter": "deterministic-copy-v1",
        "goal": lease.goal,
        "claims": [],
        "unknowns": ["没有可核验原文"],
        "preparation": preparation_body(context, ()),
    }
    persist_report(db.app, owner, lease, ReportDraft(body, ()), outcome="partial")

    report = load_task_report(db.app, owner, task_id)

    items = body["preparation"]["sections"][0]["items"]
    # The structured labels travel with the report body, not just the read view.
    assert all(item["short_title"] and item["category"] for item in items)
    assert report["task"]["task_id"] == str(task_id)
    assert report["task"]["status"] == "partial"
    assert report["task"]["completed_at"] is not None
    assert report["task"]["role_title"] == "LangGraph 应用工程师"
    assert report["revisions"] == [
        {
            "revision": 1,
            "run_id": lease.run_id,
            "created_at": report["revisions"][0]["created_at"],
            "published": False,
        }
    ]
    # Old reports have no model-authored verdict; the read path must not build
    # one from requirement counts or synthetic labels.
    assert report["overview"] is None
    assert "overview" not in report["body_json"]["preparation"]
