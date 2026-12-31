"""Persisted report actions import once and retain user decisions across replanning."""

from datetime import datetime, timezone
from uuid import UUID, uuid4, uuid5

import pytest
from cr_core.preparation_schedule_service import (
    ApplyPreview,
    ChangeItem,
    ImportReport,
    PreviewRequest,
    ScheduleError,
    apply_plan_preview,
    change_schedule_item,
    get_schedule,
    import_report_actions,
    preview_plan,
)
from cr_core.research.planning import PlanSnapshot
from cr_core.research.plans import decide_plan
from cr_core.research.preparation_context import load_preparation_context, preparation_body
from cr_core.research.report import ReportDraft, persist_report
from cr_core.research.tasks import claim_run
from cr_core.tenancy import workspace_session
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_preparation_schedule import MONDAY, availability
from test_roles import new_identity
from test_source_publication import artifact as artifact

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 16, 10, tzinfo=timezone.utc)


@pytest.mark.parametrize("legacy_first", [False, True])
@pytest.mark.parametrize("report_key", ["id", "report_id"])
def test_report_import_is_stable_preserves_removed_completed_and_edited_actions(
    db, artifact, monkeypatch, legacy_first, report_key
):
    from cr_core import preparation_schedule_service as service

    owner, draft = preparation(
        db, deliverables=["gap_report", "skill_recommendations", "interview_checklist"]
    )
    source(db, owner, artifact)
    task = convert(db, owner, draft)
    task_id = UUID(task["task_id"])
    decide_plan(db.app, owner, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, owner, UUID(task["run_id"]), "schedule-import-test")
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
    report_id = persist_report(db.app, owner, lease, ReportDraft(body, ()), outcome="partial")
    for identity in (new_identity(db), db.b.context):
        with pytest.raises(ScheduleError, match="report_not_found"):
            import_report_actions(
                db.app, identity, ImportReport(expected_revision=0, task_id=task_id)
            )
        assert get_schedule(db.app, identity)["revision"] == 0
    with monkeypatch.context() as patch:
        if legacy_first:
            # Exercise data written by the original report-ID-based importer.
            patch.setattr(service, "uuid5", lambda namespace, key: uuid5(report_id, key))
        first = import_report_actions(
            db.app, owner, ImportReport(expected_revision=0, task_id=task_id)
        )
    assert first["imported_count"] == 6 and first["revision"] == 1
    assert all(
        row["status"] == "suggested" and row["completed_at"] is None for row in first["items"]
    )
    assert all(
        row["instructions"] and row["source_task_id"] == str(task_id) for row in first["items"]
    )
    source_role_id = draft["snapshot"]["role"]["id"]
    assert all(
        row["focus"]["role_id"] == source_role_id and len(row["focus"]["requirement_sha256"]) == 64
        for row in first["items"]
    )
    again = import_report_actions(db.app, owner, ImportReport(expected_revision=1, task_id=task_id))
    assert (
        again["items"] == first["items"] and again["revision"] == 1 and again["imported_count"] == 0
    )
    removed, completed, edited = [UUID(row["id"]) for row in first["items"][:3]]
    change_schedule_item(db.app, owner, removed, ChangeItem(expected_revision=1, action="remove"))
    change_schedule_item(
        db.app, owner, completed, ChangeItem(expected_revision=2, action="complete"), now=NOW
    )
    change_schedule_item(
        db.app,
        owner,
        edited,
        ChangeItem(
            expected_revision=3, action="edit", title="用户自己的练习", scheduled_date=MONDAY
        ),
    )
    imported = import_report_actions(
        db.app, owner, ImportReport(expected_revision=4, task_id=task_id)
    )
    # The report that owns the row brings its own removal back; the completed and
    # edited decisions survive the re-import.
    assert imported["restored_count"] == 1 and imported["imported_count"] == 1
    reimported_ids = {row["id"]: row for row in imported["items"]}
    assert len(reimported_ids) == 6
    assert reimported_ids[str(removed)]["status"] == "suggested"
    assert reimported_ids[str(completed)]["status"] == "completed"
    assert reimported_ids[str(edited)]["title"] == "用户自己的练习"
    # Tombstone it again so the later revision still has a removal to respect.
    change_schedule_item(db.app, owner, removed, ChangeItem(expected_revision=5, action="remove"))
    request = PreviewRequest(expected_revision=6, availability=availability())
    preview = preview_plan(db.app, owner, request, now=NOW)
    assert len(preview["changes"]) == 3
    applied = apply_plan_preview(
        db.app,
        owner,
        ApplyPreview(**request.model_dump(), preview_digest=preview["preview_digest"]),
        now=NOW,
    )
    by_id = {row["id"]: row for row in applied["items"]}
    assert str(removed) not in by_id
    assert by_id[str(completed)]["status"] == "completed"
    assert (
        by_id[str(edited)]["title"] == "用户自己的练习"
        and by_id[str(edited)]["scheduled_date"] == MONDAY.isoformat()
    )
    assert all(row["instructions"] for row in by_id.values())
    read_report = service.load_task_report

    def revised_publication(*args):
        # The reader's v2 envelope uses report_id. An explicit re-import of a
        # newer report for the same role may re-add a removed suggestion, but
        # must still preserve completed and edited decisions.
        report = read_report(*args)
        report.pop("id")
        return {**report, report_key: uuid4()}

    monkeypatch.setattr(service, "load_task_report", revised_publication)
    reimported = import_report_actions(
        db.app, owner, ImportReport(expected_revision=7, task_id=task_id)
    )
    assert reimported["restored_count"] == 1 and reimported["revision"] == 8
    reimported_by_id = {row["id"]: row for row in reimported["items"]}
    assert reimported_by_id[str(removed)]["status"] == "suggested"
    assert reimported_by_id[str(completed)]["status"] == "completed"
    assert reimported_by_id[str(edited)]["title"] == "用户自己的练习"


def test_report_import_revives_its_own_removed_actions_and_keeps_other_decisions(db, artifact):
    """Whole-report import closes the add/remove/re-add loop for the same report."""

    owner, draft = preparation(
        db, deliverables=["gap_report", "skill_recommendations", "interview_checklist"]
    )
    source(db, owner, artifact)
    task = convert(db, owner, draft)
    task_id = UUID(task["task_id"])
    decide_plan(db.app, owner, task_id, 1, task["digest"], "confirmed")
    lease = claim_run(db.app, owner, UUID(task["run_id"]), "schedule-import-revive")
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
    first = import_report_actions(db.app, owner, ImportReport(expected_revision=0, task_id=task_id))
    assert first["imported_count"] == 6 and first["restored_count"] == 0
    removed_ids = [UUID(row["id"]) for row in first["items"][:2]]
    kept_id = UUID(first["items"][2]["id"])
    revision = first["revision"]
    for item_id in removed_ids:
        change_schedule_item(
            db.app, owner, item_id, ChangeItem(expected_revision=revision, action="remove")
        )
        revision += 1
    change_schedule_item(
        db.app, owner, kept_id, ChangeItem(expected_revision=revision, action="complete"), now=NOW
    )
    again = import_report_actions(
        db.app, owner, ImportReport(expected_revision=revision + 1, task_id=task_id)
    )
    assert again["restored_count"] == 2 and again["imported_count"] == 2
    assert again["revision"] == revision + 2
    by_id = {row["id"]: row for row in again["items"]}
    assert len(by_id) == 6
    for item_id in removed_ids:
        row = by_id[str(item_id)]
        assert row["status"] == "suggested" and row["completed_at"] is None
        assert row["source_task_id"] == str(task_id)
    assert by_id[str(kept_id)]["status"] == "completed"
