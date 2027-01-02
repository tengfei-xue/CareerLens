"""Workspace citation aggregation over the owner's completed reports."""

from uuid import uuid4

import pytest
from cr_api.main import create_app
from cr_core.research import citation_summary
from cr_core.research.citation_summary import MAX_SUMMARY_REPORTS, summarize_report_citations
from cr_core.research.report import ReportError
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings
from test_citation_source_api import _published_reference_report
from test_database import db as db
from test_roles import new_identity
from test_source_publication import artifact as artifact


def _entry(task_id, available=True):
    return {"task_id": task_id, "goal": f"目标 {task_id}", "report_available": available}


def _citation(claim_id, chunk_id, version, path=None, source="source-1"):
    locator = {"source": {"path": path}} if path else {}
    return {
        "claim_id": claim_id,
        "ordinal": 0,
        "source_id": source,
        "source_version_id": version,
        "chunk_id": chunk_id,
        "quote": "quote",
        "locator_json": locator,
    }


def _patch(monkeypatch, pages, reports):
    calls, loads = [], []

    def catalog(engine, identity, **kwargs):
        calls.append(kwargs)
        return pages[len(calls) - 1]

    def load(engine, identity, task_id):
        loads.append(task_id)
        report = reports[task_id]
        if isinstance(report, Exception):
            raise report
        return report

    monkeypatch.setattr(citation_summary, "list_task_catalog", catalog)
    monkeypatch.setattr(citation_summary, "load_task_report", load)
    monkeypatch.setattr(citation_summary, "saved_source_versions", lambda *args: {"v1"})
    return calls, loads


def test_summary_groups_bound_citations_across_pages(monkeypatch):
    role = uuid4()
    pages = [
        {"items": [_entry("t1"), _entry("t-none", False), _entry("t2")], "next_cursor": "c1"},
        {"items": [_entry("t3")], "next_cursor": None},
    ]
    reports = {
        "t1": {
            "body_json": {"claims": [{"id": "c1", "citation_ids": ["k1", "k2", "k4"]}]},
            "citations": [
                _citation("c1", "k1", "v1", "src/a.py"),
                _citation("c1", "k2", "v1", "src/a.py"),
                _citation("c1", "k3", "v1", "src/unbound.py"),
                _citation("c1", "k4", "v2", source="source-2"),
            ],
        },
        "t2": ReportError("report_not_found"),
        "t3": {
            "body_json": {"claims": [{"id": "c3", "citation_ids": ["k5"]}]},
            "citations": [_citation("c3", "k5", "v1", "src/a.py")],
        },
    }
    calls, loads = _patch(monkeypatch, pages, reports)

    summary = summarize_report_citations(None, None, role_id=role)

    assert loads == ["t1", "t2", "t3"]
    assert [call["cursor"] for call in calls] == [None, "c1"]
    assert all(call["results_only"] and call["role_id"] == role for call in calls)
    assert summary["reports_scanned"] == 2
    assert summary["reports_unreadable"] == 1
    assert summary["truncated"] is False
    first, second = summary["items"]
    assert (first["file"], first["source_version_id"], first["citation_count"]) == (
        "src/a.py",
        "v1",
        3,
    )
    assert [task["task_id"] for task in first["tasks"]] == ["t1", "t3"]
    assert first["saved"] and not second["saved"]
    assert (second["file"], second["citation_count"]) == ("source-2", 1)
    assert all(item["file"] != "src/unbound.py" for item in summary["items"])


def test_summary_reports_truncation_only_when_more_reports_exist(monkeypatch):
    empty = {"body_json": {"claims": []}, "citations": []}
    pages = [{"items": [_entry("t1"), _entry("t2")], "next_cursor": None}]
    _, loads = _patch(monkeypatch, pages, {"t1": empty, "t2": empty})
    assert summarize_report_citations(None, None, report_limit=1)["truncated"] is True
    assert loads == ["t1"]

    pages = [{"items": [_entry("t1"), _entry("t-none", False)], "next_cursor": None}]
    _patch(monkeypatch, pages, {"t1": empty})
    summary = summarize_report_citations(None, None, report_limit=1)
    assert summary == {
        "items": [],
        "reports_scanned": 1,
        "reports_unreadable": 0,
        "truncated": False,
    }


@pytest.mark.parametrize("limit", [0, MAX_SUMMARY_REPORTS + 1, True, 1.5])
def test_summary_rejects_invalid_limit_before_database_access(limit):
    with pytest.raises(ReportError, match="invalid_citation_summary_limit"):
        summarize_report_citations(None, None, report_limit=limit)


def test_citation_summary_route_validates_query(monkeypatch, local_headers):
    from cr_api import research_routes

    calls = []
    role = uuid4()

    def summarize(engine, identity, **kwargs):
        calls.append(kwargs)
        return {"items": [], "reports_scanned": 0, "reports_unreadable": 0, "truncated": False}

    monkeypatch.setattr(research_routes, "summarize_report_citations", summarize)
    path = "/v1/research-results/citation-sources"
    with TestClient(create_app(research_settings())) as client:
        response = client.get(f"{path}?role_id={role}&report_limit=5", headers=local_headers)
        assert response.status_code == 200
        assert response.json()["truncated"] is False
        assert client.get(path, headers=local_headers).status_code == 200
        for query in ("report_limit=0", f"report_limit={MAX_SUMMARY_REPORTS + 1}", "role_id=bad"):
            assert client.get(f"{path}?{query}", headers=local_headers).status_code == 422
        assert client.get(path).status_code == 401
    assert calls == [
        {"role_id": role, "report_limit": 5},
        {"role_id": None, "report_limit": MAX_SUMMARY_REPORTS},
    ]


@pytest.mark.integration
def test_citation_summary_reads_real_report_for_owner_only(
    db, artifact, local_headers, authenticate_as
):
    fixture = _published_reference_report(db, artifact, "汇总引用的原文")

    summary = summarize_report_citations(db.app, db.a.context)
    assert summary["reports_scanned"] == 1 and summary["reports_unreadable"] == 0
    assert summary["truncated"] is False
    [group] = summary["items"]
    assert group["source_id"] == fixture.reference.source_id
    assert group["source_version_id"] == fixture.reference.source_version_id
    assert group["citation_count"] == 1
    assert group["saved"] is False
    assert [task["task_id"] for task in group["tasks"]] == [fixture.task.task_id]

    assert summarize_report_citations(db.app, new_identity(db))["items"] == []
    assert summarize_report_citations(db.app, db.b.context)["items"] == []
    assert summarize_report_citations(db.app, db.a.context, role_id=uuid4())["items"] == []

    settings = research_settings(
        database_url=db.app.url.render_as_string(hide_password=False),
        research_workspace_id=str(db.a.w),
        research_actor_id=str(db.a.u),
    )
    headers = {**local_headers, **authenticate_as(db.a.context)}
    with TestClient(create_app(settings)) as client:
        response = client.get("/v1/research-results/citation-sources", headers=headers)
    assert response.status_code == 200
    [item] = response.json()["items"]
    assert item["citation_count"] == 1
    assert item["saved"] is False
    from cr_core.saved_resources import SaveResource, remove_resource, save_resource

    resource_id = uuid4()
    save_resource(
        db.app,
        db.a.context,
        resource_id,
        SaveResource(
            expected_revision=0,
            title="Synthetic",
            url="https://example.invalid/test",
            source_id=fixture.reference.source_id,
            source_version_id=fixture.reference.source_version_id,
        ),
    )
    assert summarize_report_citations(db.app, db.a.context)["items"][0]["saved"] is True
    remove_resource(db.app, db.a.context, resource_id, 1)
    assert summarize_report_citations(db.app, db.a.context)["items"][0]["saved"] is False
    assert item["tasks"] == [{"task_id": str(fixture.task.task_id), "goal": "读取已保存原文"}]
