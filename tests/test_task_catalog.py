"""Real isolated PostgreSQL catalog checks; synthetic tasks, no provider calls."""

import base64
import json
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from cr_api.main import create_app
from cr_core.research.catalog import (
    _filter_fingerprint,
    list_task_catalog,
    task_overview,
    uses_model_report,
)
from cr_core.research.report import ReportDraft, load_task_report, persist_report
from cr_core.research.tasks import (
    ResearchTaskError,
    claim_run,
    create_task,
    get_task,
    remove_failed_task,
)
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_api import local_headers as local_headers
from test_api import research_settings
from test_database import db as db
from test_preparation_execution import convert, preparation, source
from test_roles import new_identity
from test_source_publication import artifact as artifact
from test_task_retry import failed_task


def test_catalog_rejects_invalid_cursor_before_database_access():
    for cursor in ("bad", "x" * 513, base64.urlsafe_b64encode(b"[]").decode()):
        with pytest.raises(ResearchTaskError, match="invalid_catalog_cursor"):
            list_task_catalog(None, None, cursor=cursor)
    for values in (
        {"limit": True},
        {"limit": 101},
        {"status": "other"},
        {"query": "a" * 201},
        {"role_id": "not-a-uuid"},
        {"task_kind": "unsupported"},
        {"deliverable": "unsupported"},
        {"date_from": date(2026, 11, 16), "date_to": date(2026, 11, 15)},
        {"timezone_name": "not/a-time-zone"},
    ):
        with pytest.raises(ResearchTaskError):
            list_task_catalog(None, None, **values)


@pytest.mark.parametrize("value", [0, True, None, [], {}, 1.5])
@pytest.mark.parametrize("field", ["at", "id", "results"])
def test_catalog_cursor_rejects_wrong_json_field_types(field, value):
    data = {
        "version": 2,
        "at": "2026-11-16T00:00:00+00:00",
        "id": "00000000-0000-4000-8000-000000000001",
        "results": False,
        "filters": _filter_fingerprint(
            results_only=False,
            query="",
            status=None,
            role_id=None,
            task_kind=None,
            deliverable=None,
            date_from=None,
            date_to=None,
            timezone_name="Asia/Shanghai",
        ),
    }
    data[field] = value
    cursor = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    with pytest.raises(ResearchTaskError, match="invalid_catalog_cursor"):
        list_task_catalog(None, None, cursor=cursor)


@pytest.mark.parametrize(
    "values",
    [
        ("profile-plan-v2", False, False, "research-v1"),
        (None, True, False, "research-v1"),
        (None, False, True, "research-v1"),
        (None, False, False, "research-model-v2"),
    ],
)
def test_model_report_projection_cannot_fall_back_to_legacy(values):
    assert uses_model_report(*values)
    assert not uses_model_report("profile-plan-v1", False, False, "research-v1")


@pytest.mark.integration
def test_catalog_owner_scope_cursor_ties_and_available_reports(db, local_headers, authenticate_as):
    owner, other = new_identity(db), new_identity(db)
    handles = [create_task(db.app, owner, f"目录测试 {i} SQL") for i in range(4)]
    create_task(db.app, other, "另一用户的私人目标")
    create_task(db.app, db.b.context, "另一工作区的私人目标")
    at = datetime(2026, 11, 15, tzinfo=UTC)
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE research_tasks SET updated_at=:at WHERE owner_id=:owner"),
            {"at": at, "owner": owner.actor_id},
        )
    first = list_task_catalog(db.app, owner, limit=2)
    second = list_task_catalog(db.app, owner, limit=2, cursor=first["next_cursor"])
    ids = [item["task_id"] for page in (first, second) for item in page["items"]]
    assert ids == sorted((handle.task_id for handle in handles), reverse=True)
    assert second["next_cursor"] is None
    assert all(not item["report_available"] for item in first["items"])
    assert list_task_catalog(db.app, owner, query="另一")["items"] == []
    assert list_task_catalog(db.app, owner, query="%")["items"] == []
    assert len(list_task_catalog(db.app, other)["items"]) == 1
    with pytest.raises(ResearchTaskError, match="invalid_catalog_cursor"):
        list_task_catalog(db.app, owner, cursor=first["next_cursor"], results_only=True)

    # Persist through the real fenced publication path, not direct database fabrication.
    handle = handles[0]
    lease = claim_run(db.app, owner, handle.run_id, "catalog-test-worker")
    body = {
        "schema_version": "research-report-v1",
        "adapter": "synthetic-test",
        "goal": lease.goal,
        "claims": [],
        "unknowns": ["测试未采集外部资料"],
    }
    persist_report(db.app, owner, lease, ReportDraft(body=body, claims=()), outcome="partial")
    results = list_task_catalog(db.app, owner, results_only=True)
    assert len(results["items"]) == 1
    result = results["items"][0]
    assert result["task_id"] == handle.task_id and result["report_available"]
    assert load_task_report(db.app, owner, handle.task_id)["body_json"] == body
    assert result["completed_at"] is not None
    assert set(result) == {
        "task_id",
        "goal",
        "status",
        "current_run_id",
        "created_at",
        "updated_at",
        "completed_at",
        "task_kind",
        "role_id",
        "role_title",
        "role_company",
        "deliverables",
        "generation",
        "report_available",
        "report_revision",
    }

    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(owner.workspace_id),
        research_actor_id=str(owner.actor_id),
    )
    headers = {**local_headers, **authenticate_as(owner)}
    with TestClient(create_app(settings)) as client:
        dashboard = client.get("/v1/research-tasks/overview", headers=headers)
        assert dashboard.status_code == 200
        summary = dashboard.json()
        assert summary["current"]["status"] == "queued"
        assert summary["current"]["task_id"] in {str(other.task_id) for other in handles[1:]}
        assert summary["waiting"] == []
        assert [row["task_id"] for row in summary["results"]] == [str(handle.task_id)]
        response = client.get("/v1/research-results", headers=headers)
        assert response.status_code == 200
        assert response.json()["items"][0]["task_id"] == str(handle.task_id)
        history = client.get("/v1/research-tasks?limit=2&query=SQL", headers=headers).json()
        assert len(history["items"]) == 2 and history["next_cursor"]
        for query in ("limit=0", "limit=101", "cursor=bad", "status=invalid"):
            assert client.get(f"/v1/research-tasks?{query}", headers=headers).status_code == 422
        assert client.get("/v1/research-tasks").status_code == 401
        assert client.get("/v1/research-results?query=另一", headers=headers).json()["items"] == []

    # Forged cursor position cannot select an owner or workspace.
    cursor = base64.urlsafe_b64encode(
        json.dumps(
            {
                "at": at.isoformat(),
                "id": str(UUID(int=0)),
                "results": False,
                "owner": str(other.actor_id),
            }
        ).encode()
    ).decode()
    with pytest.raises(ResearchTaskError, match="invalid_catalog_cursor"):
        list_task_catalog(db.app, owner, cursor=cursor)


@pytest.mark.integration
def test_catalog_page_pagination_and_metadata(db):
    owner = new_identity(db)
    handles = [create_task(db.app, owner, f"分页测试 {i}") for i in range(4)]
    at = datetime(2026, 11, 15, tzinfo=UTC)
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE research_tasks SET updated_at=:at WHERE owner_id=:owner"),
            {"at": at, "owner": owner.actor_id},
        )
    ordered = sorted((handle.task_id for handle in handles), reverse=True)
    first = list_task_catalog(db.app, owner, page=1, page_size=2)
    assert {key: first[key] for key in ("page", "page_size", "total", "total_pages")} == {
        "page": 1,
        "page_size": 2,
        "total": 4,
        "total_pages": 2,
    }
    assert [item["task_id"] for item in first["items"]] == ordered[:2]
    assert first["next_cursor"] is None
    second = list_task_catalog(db.app, owner, page=2, page_size=2)
    assert [item["task_id"] for item in second["items"]] == ordered[2:]
    with pytest.raises(ResearchTaskError, match="invalid_catalog_page"):
        list_task_catalog(db.app, owner, page=0)
    with pytest.raises(ResearchTaskError, match="invalid_catalog_page_size"):
        list_task_catalog(db.app, owner, page_size=101)


@pytest.mark.integration
def test_overview_current_prefers_unshadowed_task(db, local_headers, authenticate_as):
    identity = new_identity(db)
    goal = "围绕Java后端工程师整理本次面试准备内容"
    older = create_task(db.app, identity, goal)
    newer = create_task(db.app, identity, goal)
    at = datetime(2026, 11, 15, tzinfo=UTC)
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE research_tasks SET status='reconciling',updated_at=:at WHERE id=:id"),
            {"at": at, "id": older.task_id},
        )
        connection.execute(
            text("UPDATE research_tasks SET status='succeeded',updated_at=:at WHERE id=:id"),
            {"at": at.replace(minute=30), "id": newer.task_id},
        )
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    headers = {**local_headers, **authenticate_as(identity)}
    with TestClient(create_app(settings)) as client:
        summary = client.get("/v1/research-tasks/overview", headers=headers).json()
    assert summary["current"]["task_id"] == str(newer.task_id)
    assert summary["current"]["status"] == "succeeded"
    assert summary["blocked"] == []


@pytest.mark.integration
def test_overview_lists_unsuperseded_reconciling_task_as_blocked(
    db, local_headers, authenticate_as
):
    identity = new_identity(db)
    task = create_task(db.app, identity, "核对没有返回结果的准备")
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "UPDATE research_tasks SET status='reconciling',"
                "updated_at='2026-11-15T00:00:00Z' WHERE id=:id"
            ),
            {"id": task.task_id},
        )
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    headers = {**local_headers, **authenticate_as(identity)}
    with TestClient(create_app(settings)) as client:
        summary = client.get("/v1/research-tasks/overview", headers=headers).json()
    assert [(row["task_id"], row["status"]) for row in summary["blocked"]] == [
        (str(task.task_id), "reconciling")
    ]


@pytest.mark.integration
def test_catalog_role_kind_date_filters_and_filter_bound_cursor(
    db, artifact, local_headers, authenticate_as
):
    identity = new_identity(db)
    tasks = [create_task(db.app, identity, f"目录筛选 {i}") for i in range(3)]
    start = datetime(2026, 11, 15, tzinfo=UTC)
    with db.owner.begin() as connection:
        for index, task in enumerate(tasks):
            connection.execute(
                text("UPDATE research_tasks SET updated_at=:at WHERE id=:id"),
                {"at": start.replace(hour=index), "id": task.task_id},
            )

    dated = list_task_catalog(
        db.app,
        identity,
        task_kind="source_research",
        date_from=date(2026, 11, 15),
        date_to=date(2026, 11, 15),
        timezone_name="UTC",
    )
    assert {item["task_id"] for item in dated["items"]} == {task.task_id for task in tasks}
    assert all(item["task_kind"] == "source_research" for item in dated["items"])
    assert all(item["role_id"] is None and item["deliverables"] == [] for item in dated["items"])
    assert list_task_catalog(db.app, identity, task_kind="profile_report")["items"] == []
    assert list_task_catalog(db.app, identity, role_id=uuid4())["items"] == []

    first = list_task_catalog(db.app, identity, limit=1, task_kind="source_research")
    assert first["next_cursor"]
    list_task_catalog(
        db.app,
        identity,
        limit=1,
        cursor=first["next_cursor"],
        task_kind="source_research",
    )
    with pytest.raises(ResearchTaskError, match="invalid_catalog_cursor"):
        list_task_catalog(
            db.app,
            identity,
            limit=1,
            cursor=first["next_cursor"],
            task_kind="profile_report",
        )

    prep_identity, draft = preparation(db, identity=identity)
    source(db, prep_identity, artifact)
    prepared = convert(db, prep_identity, draft)
    role_id = UUID(draft["snapshot"]["role"]["id"])
    selected = list_task_catalog(
        db.app,
        identity,
        role_id=role_id,
        task_kind="interview_preparation",
    )
    assert [item["task_id"] for item in selected["items"]] == [UUID(prepared["task_id"])]
    item = selected["items"][0]
    assert item["role_title"] == draft["snapshot"]["role"]["title"]
    assert item["role_company"] == draft["snapshot"]["role"]["company"]
    assert item["deliverables"] == draft["snapshot"]["deliverables"]
    assert item["generation"] == 1 and item["report_revision"] is None

    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    headers = {**local_headers, **authenticate_as(identity)}
    with TestClient(create_app(settings)) as client:
        overview = client.get("/v1/research-tasks/overview", headers=headers)
        assert overview.status_code == 200
        expected_task = prepared["task_id"]
        assert overview.json()["current"]["task_id"] == expected_task
        assert [(row["task_id"], row["pending_action"]) for row in overview.json()["waiting"]] == [
            (expected_task, "confirmation")
        ]
        response = client.get(
            "/v1/research-tasks?task_kind=source_research&date_from=2026-11-15"
            "&date_to=2026-11-15&timezone=UTC",
            headers=headers,
        )
        assert response.status_code == 200
        assert {row["task_id"] for row in response.json()["items"]} == {
            str(task.task_id) for task in tasks
        }
        assert (
            client.get("/v1/research-tasks?timezone=not/a-time-zone", headers=headers).status_code
            == 422
        )


@pytest.mark.integration
def test_remove_failed_task_hides_catalog_but_keeps_records(
    db, artifact, local_headers, authenticate_as
):
    identity, task_id, run_id = failed_task(db, artifact)
    before = get_task(db.app, identity, task_id)
    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )
    headers = {**local_headers, **authenticate_as(identity)}
    with TestClient(create_app(settings)) as client:
        removed = client.post(
            f"/v1/research-tasks/{task_id}/remove",
            headers=headers,
            json={"expected_version": before["version"]},
        )
        assert removed.status_code == 204
        history = client.get("/v1/research-tasks", headers=headers).json()
        assert str(task_id) not in {row["task_id"] for row in history["items"]}
        overview = client.get("/v1/research-tasks/overview", headers=headers).json()
        assert overview["current"] is None
        assert (
            client.post(
                f"/v1/research-tasks/{task_id}/remove",
                headers=headers,
                json={"expected_version": before["version"] + 1},
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/v1/research-tasks/{uuid4()}/remove",
                headers=headers,
                json={"expected_version": 1},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/v1/research-tasks/{task_id}/remove",
                headers={**headers, "Origin": "https://public.invalid"},
                json={"expected_version": before["version"] + 1},
            ).status_code
            == 403
        )
    after = get_task(db.app, identity, task_id)
    assert after["status"] == "failed" and after["version"] == before["version"] + 1
    assert task_overview(db.app, identity)["current"] is None
    with db.owner.connect() as connection:
        marker = connection.execute(
            text("SELECT removed_at FROM research_tasks WHERE workspace_id=:w AND id=:t"),
            {"w": identity.workspace_id, "t": task_id},
        ).one()
        assert marker.removed_at is not None
        event = connection.execute(
            text("""SELECT event_type,run_id FROM research_task_events
                WHERE workspace_id=:w AND task_id=:t ORDER BY seq DESC LIMIT 1"""),
            {"w": identity.workspace_id, "t": task_id},
        ).one()
        assert event.event_type == "task_removed" and event.run_id is None
        assert (
            connection.scalar(
                text("SELECT count(*) FROM research_runs WHERE workspace_id=:w AND task_id=:t"),
                {"w": identity.workspace_id, "t": task_id},
            )
            == 1
        )
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM research_task_events WHERE workspace_id=:w AND task_id=:t"
                ),
                {"w": identity.workspace_id, "t": task_id},
            )
            > 1
        )


@pytest.mark.integration
def test_remove_failed_task_rejects_wrong_owner_state_and_version(db, artifact):
    identity, task_id, _ = failed_task(db, artifact)
    other = new_identity(db)
    version = get_task(db.app, identity, task_id)["version"]
    with pytest.raises(ResearchTaskError, match="task_not_found"):
        remove_failed_task(db.app, other, task_id, expected_version=version)
    with pytest.raises(ResearchTaskError, match="task_version_conflict"):
        remove_failed_task(db.app, identity, task_id, expected_version=version + 1)
    with pytest.raises(ResearchTaskError, match="invalid_task_version"):
        remove_failed_task(db.app, identity, task_id, expected_version=0)
    queued = create_task(db.app, identity, "仍在排队的准备不能被移除")
    with pytest.raises(ResearchTaskError, match="task_not_removable"):
        remove_failed_task(db.app, identity, queued.task_id, expected_version=1)
    assert list_task_catalog(db.app, identity)["items"]
    with db.owner.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT removed_at FROM research_tasks WHERE workspace_id=:w AND id=:t"),
                {"w": identity.workspace_id, "t": task_id},
            )
            is None
        )


@pytest.mark.integration
def test_overview_counts_all_readable_reports_but_only_returns_the_latest_three(db):
    owner, other = new_identity(db), new_identity(db)
    for actor in [owner, owner, owner, owner, other]:
        handle = create_task(db.app, actor, "SQL 准备")
        lease = claim_run(db.app, actor, handle.run_id, "catalog-test-worker")
        body = {
            "schema_version": "research-report-v1",
            "adapter": "synthetic-test",
            "goal": lease.goal,
            "claims": [],
            "unknowns": ["测试未采集外部资料"],
        }
        persist_report(db.app, actor, lease, ReportDraft(body=body, claims=()), outcome="partial")
    summary = task_overview(db.app, owner)
    assert summary["report_count"] == 4 and len(summary["results"]) == 3
    assert task_overview(db.app, other)["report_count"] == 1
