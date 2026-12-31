"""Payload-free lifecycle API; integration cases use isolated real PostgreSQL."""

import json
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.research.activity import ACTIVITY_TYPES, MAX_SEQUENCE, list_task_activity
from cr_core.research.tasks import (
    ResearchTaskError,
    claim_run,
    create_task,
    mark_run_finished,
    resume_task,
)
from cr_core.tenancy import WorkspaceContext
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_roles import new_identity


@pytest.mark.parametrize(
    "query",
    [
        {"limit": True},
        {"limit": 0},
        {"limit": 101},
        {"before": True},
        {"before": 0},
        {"before": MAX_SEQUENCE + 1},
        {"before": "1"},
    ],
)
def test_activity_rejects_invalid_query_before_database(query):
    with pytest.raises(ResearchTaskError, match="invalid_activity_query"):
        list_task_activity(None, None, uuid4(), **query)


def test_activity_route_identity_bounds_and_hidden_errors(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []
    task = uuid4()

    def read(engine, identity, task_id, **query):
        calls.append((identity, task_id, query))
        if task_id != task:
            raise ResearchTaskError("task_not_found")
        return {"task_id": task, "current_run_id": None, "items": [], "next_before": None}

    monkeypatch.setattr(research_routes, "list_task_activity", read)
    with TestClient(create_app(research_settings())) as client:
        path = f"/v1/research-tasks/{task}/activity"
        response = client.get(path + "?limit=2&before=7", headers=local_headers)
        assert response.status_code == 200
        assert response.json() == {
            "task_id": str(task),
            "current_run_id": None,
            "items": [],
            "next_before": None,
        }
        assert calls == [
            (WorkspaceContext(UUID(int=1), UUID(int=2)), task, {"limit": 2, "before": 7})
        ]
        for query in ("limit=0", "limit=101", "before=0", f"before={MAX_SEQUENCE + 1}", "before=x"):
            assert client.get(path + "?" + query, headers=local_headers).status_code == 422
        assert len(calls) == 1
        assert client.get(path).status_code == 401
        assert len(calls) == 1
        missing = client.get(f"/v1/research-tasks/{uuid4()}/activity", headers=local_headers)
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "TASK_NOT_FOUND"


@pytest.mark.integration
def test_activity_persists_pages_filters_payload_and_isolates_owners(
    db, local_headers, authenticate_as
):
    owner, other = new_identity(db), new_identity(db)
    handle = create_task(db.app, owner, "fixture private goal must not reach activity")
    claim_run(db.app, owner, handle.run_id, "fixture private worker")
    with db.owner.begin() as conn:
        # Explicit synthetic event fixtures test allowlist/privacy, never production data.
        conn.execute(
            text("""INSERT INTO research_task_events
                (workspace_id,task_id,seq,run_id,event_type,payload) VALUES
                (:w,:t,3,:r,'unknown_future_private_event',CAST(:p AS jsonb)),
                (:w,:t,4,:r,'plan_confirmed',CAST(:p AS jsonb)),
                (:w,:t,5,:r,'partial',CAST(:p AS jsonb)),
                (:w,:t,6,:r,'model_operation_state',CAST(:p AS jsonb))"""),
            {
                "w": owner.workspace_id,
                "t": handle.task_id,
                "r": handle.run_id,
                "p": json.dumps(
                    {
                        "resume": "private resume",
                        "prompt": "private prompt",
                        "credential": "fixture-only-secret",
                    }
                ),
            },
        )
    first = list_task_activity(db.app, owner, handle.task_id, limit=2)
    second = list_task_activity(db.app, owner, handle.task_id, limit=2, before=first["next_before"])
    assert first["current_run_id"] == handle.run_id
    assert [row["seq"] for row in first["items"] + second["items"]] == [5, 4, 2, 1]
    assert first["next_before"] == 4 and second["next_before"] is None
    assert "model_publish_resumed" in ACTIVITY_TYPES
    assert list_task_activity(db.app, owner, handle.task_id, before=1)["items"] == []
    for row in first["items"] + second["items"]:
        assert set(row) == {"seq", "event_type", "run_id", "created_at"}
        assert row["created_at"].tzinfo is not None
    for identity in (other, db.b.context):
        with pytest.raises(ResearchTaskError, match="task_not_found"):
            list_task_activity(db.app, identity, handle.task_id, before=6)
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        list_task_activity(db.app, owner, uuid4())

    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings)) as client:
        path = f"/v1/research-tasks/{handle.task_id}/activity"
        response = client.get(path + "?limit=2", headers=headers)
        assert response.status_code == 200
        assert response.json()["items"][0]["seq"] == 5
        assert not any(
            word in response.text for word in ("payload", "private", "secret", "credential")
        )
        assert set(response.json()) == {"task_id", "current_run_id", "items", "next_before"}

    # Generate guarded delivery events through actual pause/resume operations.
    resumed = create_task(db.app, owner, "synthetic resume activity")
    lease = claim_run(db.app, owner, resumed.run_id, "resume-fixture")
    mark_run_finished(db.app, owner, lease, "paused", "task_paused")
    resume_task(db.app, owner, resumed.task_id)
    visible = list_task_activity(db.app, owner, resumed.task_id)
    assert [row["event_type"] for row in visible["items"]] == [
        "resumed",
        "paused",
        "running",
        "queued",
    ]
    with db.owner.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM research_task_events WHERE task_id=:t "
                    "AND event_type='research_delivery_scheduled'"
                ),
                {"t": resumed.task_id},
            ).scalar_one()
            == 1
        )
