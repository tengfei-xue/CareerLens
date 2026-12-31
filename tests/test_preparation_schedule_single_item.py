"""Single requirement import for report and role-requirement schedules."""

from datetime import datetime, timezone
from uuid import UUID

import pytest
from cr_core.preparation_schedule_service import (
    ChangeItem,
    ImportReportItem,
    RequirementItem,
    ScheduleError,
    add_requirement_item,
    change_schedule_item,
    import_report_item,
)
from cr_core.research.planning import PlanSnapshot
from cr_core.research.plans import decide_plan
from cr_core.research.preparation_context import load_preparation_context, preparation_body
from cr_core.research.report import ReportDraft, persist_report
from cr_core.research.tasks import claim_run
from cr_core.tenancy import workspace_session
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_roles import new_identity
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)


def _prepared_report(db, artifact, deliverables=None):
    owner, draft = preparation(
        db,
        deliverables=deliverables or ["gap_report", "skill_recommendations", "interview_checklist"],
    )
    source(db, owner, artifact)
    task = convert(db, owner, draft)
    task_id = UUID(task["task_id"])
    decide_plan(db.app, owner, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, owner, UUID(task["run_id"]), "schedule-single-item")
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
    return owner, draft, task_id


def test_report_item_import_adds_only_that_section_requirement(db, artifact):
    owner, _, task_id = _prepared_report(db, artifact)
    first = import_report_item(
        db.app,
        owner,
        ImportReportItem(
            expected_revision=0, task_id=task_id, section_kind="gap_report", requirement_line=1
        ),
    )
    assert first["imported_count"] == 1 and first["revision"] == 1
    assert len(first["items"]) == 1
    item = first["items"][0]
    assert item["id"] == first["item_id"]
    assert item["title"].startswith("差距自查 · ")
    assert item["origin"] == "report"
    assert item["source_task_id"] == str(task_id)
    assert item["status"] == "suggested"
    again = import_report_item(
        db.app,
        owner,
        ImportReportItem(
            expected_revision=1, task_id=task_id, section_kind="gap_report", requirement_line=1
        ),
    )
    assert again["imported_count"] == 0 and again["revision"] == 1
    assert again["items"] == first["items"]
    # The same requirement in another section is distinct practice.
    other = import_report_item(
        db.app,
        owner,
        ImportReportItem(
            expected_revision=1,
            task_id=task_id,
            section_kind="interview_checklist",
            requirement_line=1,
        ),
    )
    assert other["imported_count"] == 1 and len(other["items"]) == 2
    removed = change_schedule_item(
        db.app,
        owner,
        UUID(other["item_id"]),
        ChangeItem(expected_revision=2, action="remove"),
    )
    assert all(row["id"] != other["item_id"] for row in removed["items"])
    # The report that owns the row brings its own removed suggestion back.
    restored = import_report_item(
        db.app,
        owner,
        ImportReportItem(
            expected_revision=3,
            task_id=task_id,
            section_kind="interview_checklist",
            requirement_line=1,
        ),
    )
    assert restored["restored_count"] == 1 and restored["imported_count"] == 1
    assert restored["revision"] == 4
    row = next(item for item in restored["items"] if item["id"] == other["item_id"])
    assert row["status"] == "suggested" and row["instructions"]
    assert row["source_task_id"] == str(task_id)
    # Re-adding an active row stays idempotent: nothing is revived or duplicated.
    again = import_report_item(
        db.app,
        owner,
        ImportReportItem(
            expected_revision=4,
            task_id=task_id,
            section_kind="interview_checklist",
            requirement_line=1,
        ),
    )
    assert again["restored_count"] == 0 and again["imported_count"] == 0
    assert again["revision"] == 4 and len(again["items"]) == 2


def test_report_item_import_rejects_unknown_section_or_line(db, artifact):
    owner, _, task_id = _prepared_report(db, artifact, deliverables=["gap_report"])
    with pytest.raises(ScheduleError, match="schedule_report_item_not_found"):
        import_report_item(
            db.app,
            owner,
            ImportReportItem(
                expected_revision=0,
                task_id=task_id,
                section_kind="gap_report",
                requirement_line=99,
            ),
        )
    with pytest.raises(ScheduleError, match="schedule_report_item_not_found"):
        import_report_item(
            db.app,
            owner,
            ImportReportItem(
                expected_revision=0,
                task_id=task_id,
                section_kind="skill_recommendations",
                requirement_line=1,
            ),
        )
    for identity in (new_identity(db),):
        with pytest.raises(ScheduleError, match="schedule_report_not_found"):
            import_report_item(
                db.app,
                identity,
                ImportReportItem(
                    expected_revision=0,
                    task_id=task_id,
                    section_kind="gap_report",
                    requirement_line=1,
                ),
            )


def test_report_item_revives_removed_requirement_origin_practice(db, artifact):
    owner, draft, task_id = _prepared_report(db, artifact)
    role_id = UUID(draft["snapshot"]["role"]["id"])
    created = add_requirement_item(
        db.app, owner, RequirementItem(expected_revision=0, role_id=role_id, requirement_line=1)
    )
    change_schedule_item(
        db.app,
        owner,
        UUID(created["item_id"]),
        ChangeItem(expected_revision=1, action="remove"),
    )

    restored = import_report_item(
        db.app,
        owner,
        ImportReportItem(
            expected_revision=2,
            task_id=task_id,
            section_kind="gap_report",
            requirement_line=1,
        ),
    )

    assert restored["imported_count"] == 1 and restored["restored_count"] == 1
    row = next(item for item in restored["items"] if item["id"] == created["item_id"])
    assert row["status"] == "suggested" and row["instructions"]


def test_requirement_item_is_focus_bound_idempotent_and_removable(db, artifact):
    owner, draft, _ = _prepared_report(db, artifact)
    role_id = UUID(draft["snapshot"]["role"]["id"])
    created = add_requirement_item(
        db.app, owner, RequirementItem(expected_revision=0, role_id=role_id, requirement_line=1)
    )
    assert created["imported_count"] == 1 and created["revision"] == 1
    item = created["items"][0]
    assert item["id"] == created["item_id"]
    assert item["origin"] == "requirement"
    assert item["title"].startswith("差距自查 · ")
    assert item["focus"]["role_id"] == str(role_id)
    assert item["source_task_id"] is None and item["source_report_id"] is None
    assert item["instructions"]
    again = add_requirement_item(
        db.app, owner, RequirementItem(expected_revision=1, role_id=role_id, requirement_line=1)
    )
    assert again["imported_count"] == 0 and again["items"] == created["items"]
    removed = change_schedule_item(
        db.app,
        owner,
        UUID(created["item_id"]),
        ChangeItem(expected_revision=1, action="remove"),
    )
    assert removed["items"] == []
    restored = add_requirement_item(
        db.app, owner, RequirementItem(expected_revision=2, role_id=role_id, requirement_line=1)
    )
    assert restored["imported_count"] == 1 and restored["restored_count"] == 1
    assert restored["revision"] == 3
    restored_row = next(item for item in restored["items"] if item["id"] == created["item_id"])
    assert restored_row["status"] == "suggested" and restored_row["instructions"]
    with pytest.raises(ScheduleError, match="schedule_requirement_not_found"):
        add_requirement_item(
            db.app,
            owner,
            RequirementItem(expected_revision=3, role_id=role_id, requirement_line=99),
        )
    with pytest.raises(ScheduleError, match="schedule_role_not_found"):
        add_requirement_item(
            db.app,
            owner,
            RequirementItem(expected_revision=3, role_id=UUID(int=7), requirement_line=1),
        )
