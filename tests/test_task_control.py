"""Version-bound HTTP controls; database tests use disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.research.tasks import (
    ResearchTaskError,
    claim_run,
    create_task,
    get_task,
    mark_run_finished,
    request_cancel,
    request_pause,
)
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db


def test_control_route_checks_origin_identity_version_and_errors(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []
    task = uuid4()

    def operation(action):
        def run(engine, identity, task_id, *, expected_version):
            calls.append((action, identity, task_id, expected_version))
            if expected_version == 9:
                raise ResearchTaskError("task_version_conflict")
            if task_id != task:
                raise ResearchTaskError("task_not_found")

        return run

    monkeypatch.setattr(research_routes, "request_pause", operation("pause"))
    monkeypatch.setattr(research_routes, "request_cancel", operation("cancel"))
    with TestClient(create_app(research_settings())) as client:
        path = f"/v1/research-tasks/{task}/control"
        for action in ("pause", "cancel"):
            response = client.post(
                path, json={"action": action, "expected_version": 2}, headers=local_headers
            )
            assert response.status_code == 204 and response.content == b""
        assert calls == [
            (action, WorkspaceContext(UUID(int=1), UUID(int=2)), task, 2)
            for action in ("pause", "cancel")
        ]
        count = len(calls)
        for body in (
            {"action": "resume", "expected_version": 2},
            {"action": "pause", "expected_version": True},
            {"action": "pause", "expected_version": "2"},
            {"action": "pause", "expected_version": 0},
            {"action": "pause", "expected_version": 2147483648},
            {"action": "pause", "expected_version": 2, "owner_id": str(uuid4())},
        ):
            assert client.post(path, json=body, headers=local_headers).status_code == 422
        for headers, expected in (
            ({**local_headers, "Origin": "https://other.invalid"}, 403),
            ({"Origin": "http://127.0.0.1:3000"}, 401),
        ):
            assert (
                client.post(
                    path, json={"action": "cancel", "expected_version": 2}, headers=headers
                ).status_code
                == expected
            )
        assert len(calls) == count
        stale = client.post(
            path, json={"action": "pause", "expected_version": 9}, headers=local_headers
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "TASK_VERSION_CONFLICT"
        missing = client.post(
            f"/v1/research-tasks/{uuid4()}/control",
            json={"action": "cancel", "expected_version": 2},
            headers=local_headers,
        )
        assert missing.status_code == 404


def test_close_route_checks_origin_identity_version_and_errors(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []
    task = uuid4()

    def close(engine, identity, task_id, *, expected_version):
        calls.append((identity, task_id, expected_version))
        if expected_version == 9:
            raise ResearchTaskError("task_version_conflict")
        if task_id != task:
            raise ResearchTaskError("task_not_found")
        if expected_version == 8:
            raise ResearchTaskError("task_not_closable")

    monkeypatch.setattr(research_routes, "close_unrecoverable_task", close)
    with TestClient(create_app(research_settings())) as client:
        path = f"/v1/research-tasks/{task}/close"
        response = client.post(path, json={"expected_version": 2}, headers=local_headers)
        assert response.status_code == 204 and response.content == b""
        assert calls == [(WorkspaceContext(UUID(int=1), UUID(int=2)), task, 2)]
        count = len(calls)
        for body in (
            {"expected_version": True},
            {"expected_version": "2"},
            {"expected_version": 0},
            {"expected_version": 2, "owner_id": str(uuid4())},
        ):
            assert client.post(path, json=body, headers=local_headers).status_code == 422
        for headers, expected in (({**local_headers, "Origin": "https://other.invalid"}, 403),):
            assert (
                client.post(path, json={"expected_version": 2}, headers=headers).status_code
                == expected
            )
        assert len(calls) == count
        for version, code in ((9, "TASK_VERSION_CONFLICT"), (8, "TASK_NOT_CLOSABLE")):
            stale = client.post(path, json={"expected_version": version}, headers=local_headers)
            assert stale.status_code == 409 and stale.json()["error"]["code"] == code
        missing = client.post(
            f"/v1/research-tasks/{uuid4()}/close",
            json={"expected_version": 2},
            headers=local_headers,
        )
        assert missing.status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize("action", ["pause", "cancel"])
def test_control_is_owner_bound_versioned_and_not_replayed(
    db, local_headers, action, authenticate_as
):
    task = create_task(db.app, db.a.context, "synthetic versioned control")
    before = get_task(db.app, db.a.context, task.task_id)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:w,:u,'member') ON CONFLICT DO NOTHING"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    operation = request_pause if action == "pause" else request_cancel
    for identity in (WorkspaceContext(db.a.w, db.b.u), db.b.context):
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            operation(db.app, identity, task.task_id, expected_version=before["version"])
    with pytest.raises(ResearchTaskError, match="task_version_conflict"):
        operation(db.app, db.a.context, task.task_id, expected_version=before["version"] + 1)
    assert get_task(db.app, db.a.context, task.task_id) == before
    app = create_app(
        research_settings(
            database_url=db.app.url.render_as_string(hide_password=False),
            research_workspace_id=str(db.a.w),
            research_actor_id=str(db.a.u),
        )
    )
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(app) as client:
        path = f"/v1/research-tasks/{task.task_id}/control"
        body = {"action": action, "expected_version": before["version"]}
        assert client.post(path, json=body, headers=headers).status_code == 204
        after = get_task(db.app, db.a.context, task.task_id)
        assert after["status"] == ("paused" if action == "pause" else "cancelled")
        assert after["version"] == before["version"] + 1
        assert client.post(path, json=body, headers=headers).status_code == 409
        assert get_task(db.app, db.a.context, task.task_id) == after
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM research_task_events WHERE task_id=:t AND event_type=:e"
                ),
                {"t": task.task_id, "e": action + "_requested"},
            ).scalar_one()
            == 1
        )


@pytest.mark.integration
def test_running_control_request_is_not_completion_and_competing_version_loses(db):
    task = create_task(db.app, db.a.context, "synthetic competing control")
    claim_run(db.app, db.a.context, task.run_id, "synthetic-worker")
    before = get_task(db.app, db.a.context, task.task_id)
    concurrent_engine = create_engine(db.app.url, pool_size=2, max_overflow=0, hide_parameters=True)

    def control(operation):
        try:
            operation(
                concurrent_engine, db.a.context, task.task_id, expected_version=before["version"]
            )
            return "accepted"
        except ResearchTaskError as exc:
            return exc.code

    # Separate concurrent requests, same displayed version; one succeeds.
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(control, (request_pause, request_cancel)))
    finally:
        concurrent_engine.dispose()
    assert sorted(results) == ["accepted", "task_version_conflict"]
    after = get_task(db.app, db.a.context, task.task_id)
    assert after["status"] == "running"
    assert after["version"] == before["version"] + 1
    assert after["pause_requested"] != after["cancel_requested"]


@pytest.mark.integration
def test_unconfirmed_plan_must_use_plan_decision(db):
    from cr_core.research.planning import ProfileInput
    from cr_core.research.plans import create_plan
    from test_research_planning import profile_input

    task_id = uuid4()
    create_plan(db.app, db.a.context, task_id, ProfileInput.model_validate(profile_input()))
    before = get_task(db.app, db.a.context, task_id)
    for operation, code in (
        (request_pause, "task_not_pausable"),
        (request_cancel, "plan_decision_required"),
    ):
        with pytest.raises(ResearchTaskError, match=code):
            operation(db.app, db.a.context, task_id, expected_version=before["version"])
        assert get_task(db.app, db.a.context, task_id) == before


@pytest.mark.integration
@pytest.mark.parametrize("was_running", [False, True])
def test_cancel_paused_task_finishes_without_waiting_for_a_worker(db, was_running):
    task = create_task(db.app, db.a.context, "synthetic paused cancellation")
    lease = claim_run(db.app, db.a.context, task.run_id, "pause-worker") if was_running else None
    request_pause(db.app, db.a.context, task.task_id)
    if lease:
        mark_run_finished(db.app, db.a.context, lease, "paused")
    before = get_task(db.app, db.a.context, task.task_id)
    assert before["status"] == before["run_status"] == "paused"
    request_cancel(db.app, db.a.context, task.task_id, expected_version=before["version"])
    after = get_task(db.app, db.a.context, task.task_id)
    assert after["status"] == after["run_status"] == "cancelled"
    assert after["version"] == before["version"] + 1
    assert after["error_code"] == "task_cancelled"
