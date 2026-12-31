"""Owner-scoped recovery dispatch; real PostgreSQL, synthetic model transport."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.research.model_recovery import stop_model_publish_for_evidence
from cr_core.research.model_resume import get_model_publish_recovery, resume_model_publish
from cr_core.research.tasks import ResearchTaskError, claim_run, request_cancel, request_pause
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_model_v2_recovery_stop import preserved
from test_model_v2_resume_dispatch import ledger, resume_rows, stopped_run


def test_recovery_routes_validate_origin_body_and_server_identity(monkeypatch, local_headers):
    from cr_api import research_routes

    task, run, request_id = uuid4(), uuid4(), uuid4()
    calls = []

    def recover(engine, identity, task_id, run_id, key, *, expected_resume_no):
        calls.append((identity, task_id, run_id, key, expected_resume_no))
        return {"event_id": uuid4(), "task_id": task_id, "run_id": run_id, "resume_no": 1}

    monkeypatch.setattr(research_routes, "resume_model_publish", recover)
    body = {"run_id": str(run), "request_id": str(request_id), "expected_resume_no": 0}
    with TestClient(create_app(research_settings())) as client:
        path = f"/v1/research-tasks/{task}/model-publish-recovery"
        response = client.post(path, json=body, headers=local_headers)
        assert response.status_code == 200
        assert response.json()["resume_no"] == 1
        assert response.headers["cache-control"] == "private, no-store"
        assert calls[0][1:] == (task, run, str(request_id), 0)
        assert str(calls[0][0].actor_id) == "00000000-0000-0000-0000-000000000002"
        for invalid in (
            {**body, "expected_resume_no": True},
            {**body, "expected_resume_no": -1},
            {**body, "expected_resume_no": "0"},
            {**body, "request_id": "not-a-uuid"},
            {**body, "owner_id": str(uuid4())},
        ):
            assert client.post(path, json=invalid, headers=local_headers).status_code == 422
        for headers, code in (({**local_headers, "Origin": "https://other.invalid"}, 403),):
            assert client.post(path, json=body, headers=headers).status_code == code
        assert len(calls) == 1


@pytest.mark.integration
def test_recovery_api_replays_original_receipt_and_preserves_model_ledger(
    db, local_headers, authenticate_as
):
    run, _, transport = stopped_run(db)
    before = ledger(db, run)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        path = f"/v1/research-tasks/{run.task_id}/model-publish-recovery"
        preview = client.get(path, headers=headers)
        assert preview.status_code == 200
        assert preview.json() == {
            "task_id": str(run.task_id),
            "run_id": str(run.run_id),
            "resume_no": 0,
            "eligible": True,
            "reason": "ready",
        }
        body = {"run_id": str(run.run_id), "request_id": str(uuid4()), "expected_resume_no": 0}
        first = client.post(path, json=body, headers=headers)
        assert first.status_code == 200, first.text
        run.lease = claim_run(
            db.app, db.a.context, run.run_id, "recovery-api-worker", expected_resume_no=1
        )
        replay = client.post(path, json=body, headers=headers)
        assert replay.status_code == 200 and replay.json() == first.json()
        assert client.get(path, headers=headers).json()["reason"] == "not_stopped"
        stop_model_publish_for_evidence(db.app, db.a.context, run.lease)
        # A stale tab with a fresh key cannot accidentally start a new cycle.
        stale = client.post(path, json={**body, "request_id": str(uuid4())}, headers=headers)
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "RESUME_GENERATION_CONFLICT"
        assert client.post(path, json=body, headers=headers).json() == first.json()
        assert len(resume_rows(db, run)) == 2
    assert ledger(db, run) == before
    assert transport.posts == 1


@pytest.mark.integration
@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_version_bound_dispatch_creates_only_one_cycle(db, same_key):
    run, _, _ = stopped_run(db)
    key = str(uuid4())

    def invoke(index):
        try:
            return resume_model_publish(
                db.app,
                db.a.context,
                run.task_id,
                run.run_id,
                key if same_key or index == 0 else str(uuid4()),
                expected_resume_no=0,
            )
        except ResearchTaskError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(invoke, [0, 1]))
    if same_key:
        assert results[0] == results[1]
    else:
        assert sum(isinstance(value, dict) for value in results) == 1
        assert "resume_generation_conflict" in results
    assert len(resume_rows(db, run)) == 2


@pytest.mark.integration
@pytest.mark.parametrize("control", [request_pause, request_cancel])
def test_control_flags_disable_recovery_without_changing_model_data(db, control):
    run, _, _ = stopped_run(db)
    control(db.app, db.a.context, run.task_id)
    assert (
        get_model_publish_recovery(db.app, db.a.context, run.task_id)["reason"]
        == "control_requested"
    )
    before = preserved(db, run)
    with pytest.raises(ResearchTaskError, match="task_paused|task_cancelled"):
        resume_model_publish(
            db.app, db.a.context, run.task_id, run.run_id, str(uuid4()), expected_resume_no=0
        )
    assert preserved(db, run) == before


@pytest.mark.integration
def test_recovery_does_not_expose_another_owner_or_accept_wrong_run(
    db, local_headers, authenticate_as
):
    from cr_core.tenancy import WorkspaceContext

    run, _, _ = stopped_run(db)
    with db.owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'member')"
            ),
            {"id": uuid4(), "w": db.a.w, "u": db.b.u},
        )
    for identity in (db.b.context, WorkspaceContext(db.a.w, db.b.u)):
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            get_model_publish_recovery(db.app, identity, run.task_id)
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            resume_model_publish(
                db.app, identity, run.task_id, run.run_id, str(uuid4()), expected_resume_no=0
            )
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        path = f"/v1/research-tasks/{run.task_id}/model-publish-recovery"
        assert (
            client.post(
                path,
                json={
                    "run_id": str(uuid4()),
                    "request_id": str(uuid4()),
                    "expected_resume_no": 0,
                },
                headers=headers,
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/v1/research-tasks/{uuid4()}/model-publish-recovery", headers=headers
            ).status_code
            == 404
        )
    assert len(resume_rows(db, run)) == 1


@pytest.mark.integration
def test_unknown_model_result_is_read_only_and_cannot_be_recovered(db):
    from test_model_v2_recovery import unknown_v2_run
    from test_model_v2_recovery_stop import state

    run, _ = unknown_v2_run(db)
    before = state(db, run), preserved(db, run)
    value = get_model_publish_recovery(db.app, db.a.context, run.task_id)
    assert value["reason"] == "result_unknown" and value["eligible"] is False
    with pytest.raises(ResearchTaskError, match="model_publish_not_eligible"):
        resume_model_publish(
            db.app, db.a.context, run.task_id, run.run_id, str(uuid4()), expected_resume_no=0
        )
    assert (state(db, run), preserved(db, run)) == before


@pytest.mark.integration
def test_legacy_task_has_no_model_recovery_affordance(db):
    from cr_core.research.tasks import create_task

    run = create_task(db.app, db.a.context, "Synthetic interview preparation")
    value = get_model_publish_recovery(db.app, db.a.context, run.task_id)
    assert value["reason"] == "unsupported" and value["eligible"] is False


@pytest.mark.integration
def test_recovery_query_uses_read_only_transaction(db):
    from sqlalchemy import event

    run, _, _ = stopped_run(db)
    observed = []

    def inspect(connection, cursor, statement, parameters, context, executemany):
        if "AS result_unknown" in statement:
            cursor.execute("SHOW transaction_read_only")
            observed.append(cursor.fetchone()[0])

    event.listen(db.app, "before_cursor_execute", inspect)
    try:
        assert get_model_publish_recovery(db.app, db.a.context, run.task_id)["eligible"]
    finally:
        event.remove(db.app, "before_cursor_execute", inspect)
    assert observed == ["on"]


@pytest.mark.integration
@pytest.mark.parametrize("principal", ["membership", "user", "workspace"])
def test_version_bound_receipt_rechecks_revoked_principal(db, principal):
    run, _, _ = stopped_run(db)
    key = str(uuid4())
    resume_model_publish(db.app, db.a.context, run.task_id, run.run_id, key, expected_resume_no=0)
    before = preserved(db, run)
    table, predicate, inactive = {
        "membership": ("memberships", "workspace_id=:w AND user_id=:u", "revoked"),
        "user": ("users", "id=:u", "disabled"),
        "workspace": ("workspaces", "id=:w", "disabled"),
    }[principal]
    sql = text(f"UPDATE {table} SET status=:status WHERE {predicate}")
    with db.owner.begin() as conn:
        conn.execute(sql, {"w": db.a.w, "u": db.a.u, "status": inactive})
    try:
        with pytest.raises(PermissionError):
            resume_model_publish(
                db.app, db.a.context, run.task_id, run.run_id, key, expected_resume_no=0
            )
        with pytest.raises(PermissionError):
            get_model_publish_recovery(db.app, db.a.context, run.task_id)
    finally:
        with db.owner.begin() as conn:
            conn.execute(sql, {"w": db.a.w, "u": db.a.u, "status": "active"})
    assert preserved(db, run) == before
