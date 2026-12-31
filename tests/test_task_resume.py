"""Explicit version-bound resume without replaying paid/model operations."""

from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.research.tasks import (
    ResearchTaskError,
    claim_run,
    create_task,
    dispatch_one,
    get_task,
    mark_run_finished,
    request_pause,
    resume_task,
)
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db


def test_resume_route_version_origin_and_no_model_key(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []
    task = uuid4()

    def resume(engine, identity, task_id, *, expected_version):
        calls.append((identity, task_id, expected_version))
        if expected_version == 9:
            raise ResearchTaskError("model_recovery_required")

    monkeypatch.setattr(research_routes, "resume_task", resume)
    with TestClient(create_app(research_settings())) as client:
        path = f"/v1/research-tasks/{task}/resume"
        assert (
            client.post(path, json={"expected_version": 2}, headers=local_headers).status_code
            == 204
        )
        assert calls[0][1:] == (task, 2)
        for body in (
            {"expected_version": True},
            {"expected_version": 0},
            {"expected_version": 2, "resume_key": "untrusted"},
        ):
            assert client.post(path, json=body, headers=local_headers).status_code == 422
        for headers, code in (({**local_headers, "Origin": "https://other.invalid"}, 403),):
            assert (
                client.post(path, json={"expected_version": 2}, headers=headers).status_code == code
            )
        assert len(calls) == 1
        response = client.post(path, json={"expected_version": 9}, headers=local_headers)
        assert (
            response.status_code == 409
            and response.json()["error"]["code"] == "MODEL_RECOVERY_REQUIRED"
        )


@pytest.mark.integration
@pytest.mark.parametrize("was_running", [False, True])
def test_resume_reuses_run_and_fences_old_delivery_once(
    db, local_headers, was_running, authenticate_as
):
    from cr_core.research.tasks import FencedRunError

    task = create_task(db.app, db.a.context, "synthetic versioned resume")
    lease = (
        claim_run(db.app, db.a.context, task.run_id, "synthetic-worker") if was_running else None
    )
    request_pause(db.app, db.a.context, task.task_id)
    if lease:
        mark_run_finished(db.app, db.a.context, lease, "paused")
    before = get_task(db.app, db.a.context, task.task_id)
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        resume_task(db.app, db.b.context, task.task_id, expected_version=before["version"])
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        path = f"/v1/research-tasks/{task.task_id}/resume"
        body = {"expected_version": before["version"]}
        assert client.post(path, json=body, headers=headers).status_code == 204
        after = get_task(db.app, db.a.context, task.task_id)
        assert after["status"] == after["run_status"] == "queued"
        assert after["current_run_id"] == task.run_id
        assert after["version"] == before["version"] + 1
        assert not after["pause_requested"] and not after["cancel_requested"]
        assert client.post(path, json=body, headers=headers).status_code == 409
        assert get_task(db.app, db.a.context, task.task_id) == after
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM research_task_events WHERE task_id=:t AND event_type='resumed'"
                ),
                {"t": task.task_id},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM research_outbox_events WHERE run_id=:r AND event_type='research.run.delivery'"
                ),
                {"r": task.run_id},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM research_outbox_events WHERE run_id=:r"),
                {"r": task.run_id},
            ).scalar_one()
            == 2
        )
    with pytest.raises(FencedRunError):
        claim_run(db.app, db.a.context, task.run_id, "stale-delivery")
    newer = claim_run(db.app, db.a.context, task.run_id, "resumed", expected_delivery_no=1)
    assert newer.run_id == task.run_id


@pytest.mark.integration
def test_versioned_resume_rejects_unpaused_and_accepts_paused_model_task(db):
    from test_model_graph_adapter import confirmed_run

    task = create_task(db.app, db.a.context, "synthetic unpaused")
    before = get_task(db.app, db.a.context, task.task_id)
    with pytest.raises(ResearchTaskError, match="task_not_resumable"):
        resume_task(db.app, db.a.context, task.task_id, expected_version=before["version"])
    assert get_task(db.app, db.a.context, task.task_id) == before
    model = confirmed_run(db)
    request_pause(db.app, db.a.context, model.task_id)
    mark_run_finished(db.app, db.a.context, model.lease, "paused")
    before = get_task(db.app, db.a.context, model.task_id)
    assert "resume" in before["available_actions"]
    resume_task(db.app, db.a.context, model.task_id, expected_version=before["version"])
    after = get_task(db.app, db.a.context, model.task_id)
    assert after["status"] == after["run_status"] == "queued"
    assert after["version"] == before["version"] + 1
    assert "resume" not in after["available_actions"]


@pytest.mark.integration
def test_versioned_model_resume_emits_claimable_delivery(db, monkeypatch):
    from test_model_graph_adapter import confirmed_run
    from test_model_v2_resume_dispatch import isolated_pending_outbox, worker_entry

    model = confirmed_run(db)
    request_pause(db.app, db.a.context, model.task_id)
    mark_run_finished(db.app, db.a.context, model.lease, "paused")
    before = get_task(db.app, db.a.context, model.task_id)
    resume_task(db.app, db.a.context, model.task_id, expected_version=before["version"])
    after = get_task(db.app, db.a.context, model.task_id)
    assert after["status"] == after["run_status"] == "queued"
    with db.owner.connect() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT delivery_no,resume_no,payload,published_at "
                    "FROM research_outbox_events WHERE run_id=:run "
                    "AND event_type='research.run.delivery' "
                    "ORDER BY delivery_no DESC LIMIT 1"
                ),
                {"run": model.run_id},
            )
            .mappings()
            .one()
        )
    assert row["delivery_no"] == 1
    assert row["resume_no"] == 0
    assert row["payload"]["delivery_no"] == 1
    assert "resume_no" not in row["payload"]
    assert row["published_at"] is None

    sent = []
    with isolated_pending_outbox(db, model):
        assert dispatch_one(db.app, db.a.context, sent.append, owner="resume-dispatcher")
    assert len(sent) == 1
    assert sent[0]["delivery_no"] == 1
    claimed = worker_entry(db, monkeypatch)(sent[0])
    assert claimed.run_id == model.run_id


@pytest.mark.integration
def test_versioned_model_resume_after_publish_recovery_keeps_generation(db, monkeypatch):
    from test_model_v2_resume_dispatch import (
        isolated_pending_outbox,
        stopped_run,
        worker_entry,
    )
    from test_model_v2_resume_dispatch import (
        resume as resume_publish,
    )

    run, _, _ = stopped_run(db)
    resume_publish(db, run, uuid4().hex)
    lease = claim_run(
        db.app,
        db.a.context,
        run.run_id,
        "publish-resume-worker",
        expected_resume_no=1,
    )
    request_pause(db.app, db.a.context, run.task_id)
    mark_run_finished(db.app, db.a.context, lease, "paused")
    before = get_task(db.app, db.a.context, run.task_id)
    assert "resume" in before["available_actions"]
    resume_task(db.app, db.a.context, run.task_id, expected_version=before["version"])

    with db.owner.connect() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT delivery_no,payload FROM research_outbox_events "
                    "WHERE run_id=:run AND event_type='research.run.delivery' "
                    "ORDER BY delivery_no DESC LIMIT 1"
                ),
                {"run": run.run_id},
            )
            .mappings()
            .one()
        )
    assert row["delivery_no"] == 1
    assert row["payload"]["resume_no"] == 1
    assert row["payload"]["delivery_no"] == 1

    sent = []
    with isolated_pending_outbox(db, run):
        assert dispatch_one(db.app, db.a.context, sent.append, owner="publish-resume-dispatcher")
    assert len(sent) == 1
    assert sent[0]["resume_no"] == 1
    assert sent[0]["delivery_no"] == 1
    claimed = worker_entry(db, monkeypatch)(sent[0])
    assert claimed.run_id == run.run_id


@pytest.mark.integration
def test_model_resume_delivery_redispatch_is_backed_off(db, monkeypatch):
    from test_model_graph_adapter import confirmed_run
    from test_model_v2_resume_dispatch import isolated_pending_outbox

    model = confirmed_run(db)
    request_pause(db.app, db.a.context, model.task_id)
    mark_run_finished(db.app, db.a.context, model.lease, "paused")
    before = get_task(db.app, db.a.context, model.task_id)
    resume_task(db.app, db.a.context, model.task_id, expected_version=before["version"])
    monkeypatch.setattr("cr_core.research.outbox.LOST_MODEL_MESSAGE_AFTER_SECONDS", 0)

    sent = []
    with isolated_pending_outbox(db, model):
        assert dispatch_one(db.app, db.a.context, sent.append, owner="resume-dispatcher")
        assert dispatch_one(db.app, db.a.context, sent.append, owner="resume-redispatcher")
        assert not dispatch_one(db.app, db.a.context, sent.append, owner="immediate-redispatcher")
    assert len(sent) == 2
    assert all(payload["delivery_no"] == 1 for payload in sent)
