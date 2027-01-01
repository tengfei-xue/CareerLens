"""Task reminder coverage with a real isolated database and synthetic task data."""

import pytest
from cr_api.main import create_app
from cr_core.preferences import SavePreferences, TaskReminders, save_preferences
from cr_core.research.reminders import list_task_reminders
from cr_core.research.report import ReportDraft, persist_report
from cr_core.research.tasks import claim_run, create_task, get_task, mark_run_finished
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity
from test_task_user_question_storage import insert_questions


@pytest.mark.integration
def test_reminders_are_optional_owner_scoped_and_do_not_duplicate(
    db, local_headers, authenticate_as
):
    owner, other = new_identity(db), new_identity(db)
    waiting = insert_questions(db, owner)
    mark_run_finished(
        db.app, owner, claim_run(db.app, owner, waiting.run_id, "test"), "waiting_user"
    )
    assert get_task(db.app, owner, waiting.task_id)["status"] == "waiting_user"
    draft = create_task(db.app, owner, "等待但没有问题")
    mark_run_finished(db.app, owner, claim_run(db.app, owner, draft.run_id, "test"), "waiting_user")
    failed = create_task(db.app, owner, "已中断")
    mark_run_finished(
        db.app, owner, claim_run(db.app, owner, failed.run_id, "test"), "failed", "fixture_failure"
    )
    partial = create_task(db.app, owner, "已有成果")
    lease = claim_run(db.app, owner, partial.run_id, "test")
    persist_report(
        db.app,
        owner,
        lease,
        ReportDraft(
            body={
                "schema_version": "research-report-v1",
                "adapter": "synthetic-test",
                "goal": lease.goal,
                "claims": [],
                "unknowns": ["仅用于测试"],
            },
            claims=(),
        ),
        outcome="partial",
    )
    assert list_task_reminders(db.app, owner) == {"items": []}
    fields = {"time_budget_seconds": 600, "timezone": "UTC"}
    opt_in = TaskReminders(questions=True, results=True, interrupted=True)
    first = save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=0,
            reminders=opt_in,
            **fields,
        ),
    )
    assert first["reminders"] == opt_in.model_dump()
    assert (
        save_preferences(db.app, owner, SavePreferences(expected_revision=1, **fields))["reminders"]
        == first["reminders"]
    )
    expected = {
        "questions": waiting.task_id,
        "results": partial.task_id,
        "interrupted": failed.task_id,
    }
    result = list_task_reminders(db.app, owner)
    assert len(result["items"]) == 3
    assert {row["kind"]: row["task_id"] for row in result["items"]} == expected
    assert list_task_reminders(db.app, owner) == result

    save_preferences(
        db.app, other, SavePreferences(expected_revision=0, reminders=opt_in, **fields)
    )
    assert list_task_reminders(db.app, other) == {"items": []}
    assert list_task_reminders(db.app, db.b.context) == {"items": []}
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(
        create_app(
            research_settings(
                database_url=db.app.url.render_as_string(hide_password=False),
                research_workspace_id=str(owner.workspace_id),
                research_actor_id=str(owner.actor_id),
            )
        )
    ) as client:
        response = client.get("/v1/task-reminders", headers=headers)
        assert response.status_code == 200
        assert {row["kind"]: row["task_id"] for row in response.json()["items"]} == {
            kind: str(task_id) for kind, task_id in expected.items()
        }
        assert client.get("/v1/task-reminders").status_code == 401
    save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=2,
            reminders=TaskReminders(questions=False, results=True, interrupted=False),
            **fields,
        ),
    )
    assert [row["kind"] for row in list_task_reminders(db.app, owner)["items"]] == ["results"]
    disabled = save_preferences(
        db.app, owner, SavePreferences(expected_revision=3, notify_report_done=False)
    )
    assert not disabled["reminders"]["results"]
    assert list_task_reminders(db.app, owner)["items"] == []
    enabled = save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=4,
            notify_report_done=True,
            reminders=TaskReminders(**disabled["reminders"]),
        ),
    )
    assert enabled["reminders"]["results"] and enabled["preparation"]["notify_report_done"]
    assert [row["task_id"] for row in list_task_reminders(db.app, owner)["items"]] == [
        partial.task_id
    ]
