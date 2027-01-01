"""Diagnostic history persisted per workspace owner and capped for safe export."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from cr_api.main import create_app
from cr_core.config import Settings
from cr_core.diagnostic_snapshots import RecordSnapshot, list_snapshots, record_snapshot
from cr_core.personal_export import export_personal_data
from fastapi.testclient import TestClient
from test_database import db as db
from test_profile import new_identity

pytestmark = pytest.mark.integration

HEADERS = {
    "Origin": "http://127.0.0.1:3000",
    "Sec-Fetch-Site": "same-site",
    "Host": "127.0.0.1:8000",
}


def settings_for(db, identity):
    return Settings(
        _env_file=None,
        database_url=db.app.url.render_as_string(hide_password=False),
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
        research_workspace_id=str(identity.workspace_id),
        research_actor_id=str(identity.actor_id),
    )


def snapshot(score=60, roles=2, hits=3, gaps=2, scope="全部岗位"):
    return RecordSnapshot(score=score, roles=roles, hits=hits, gaps=gaps, scope=scope)


def test_snapshot_api_persists_dedupes_and_isolates_owners(db, authenticate_as):
    owner = new_identity(db)
    request_headers = {**HEADERS, **authenticate_as(owner)}
    with TestClient(create_app(settings_for(db, owner))) as client:
        first = client.post(
            "/v1/diagnostics/snapshots", json=snapshot().model_dump(), headers=request_headers
        )
        assert first.status_code == 201, first.text
        created = first.json()
        assert created["created"] is True
        assert created["revision"] == 1
        assert created["items"][0]["score"] == 60
        assert created["items"][0]["scope"] == "全部岗位"

        duplicate = client.post(
            "/v1/diagnostics/snapshots", json=snapshot().model_dump(), headers=request_headers
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["created"] is False
        assert duplicate.json()["revision"] == 1
        assert len(duplicate.json()["items"]) == 1

        newer = client.post(
            "/v1/diagnostics/snapshots",
            json=snapshot(score=72, hits=5).model_dump(),
            headers=request_headers,
        )
        assert newer.status_code == 201
        assert newer.json()["revision"] == 2
        listed = client.get("/v1/diagnostics/snapshots", headers=request_headers)
        assert listed.status_code == 200
        assert [item["score"] for item in listed.json()["items"]] == [72, 60]

        rejected = client.post(
            "/v1/diagnostics/snapshots",
            json=snapshot(score=75).model_dump(),
            headers={**request_headers, "Origin": "https://attacker.invalid"},
        )
        assert rejected.status_code == 403

    other = new_identity(db)
    authenticate_as(other)
    with TestClient(create_app(settings_for(db, other))) as other_owner:
        assert (
            other_owner.get("/v1/diagnostics/snapshots", headers=request_headers).json()["items"]
            == []
        )

    exported = json.loads(export_personal_data(db.app, owner))
    saved = exported["sections"]["preferences"][0]["diagnostic_snapshots"]
    assert [item["score"] for item in saved] == [72, 60]


def test_snapshot_history_keeps_only_latest_fifty(db):
    owner = new_identity(db)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for offset in range(51):
        result = record_snapshot(
            db.app,
            owner,
            snapshot(roles=offset, hits=offset),
            now=base + timedelta(seconds=offset),
        )
    assert result["created"] is True
    assert len(result["items"]) == 50
    assert result["items"][0]["hits"] == 50
    assert result["items"][-1]["hits"] == 1
    assert result["revision"] == 51
    assert len(list_snapshots(db.app, owner)["items"]) == 50


def test_snapshot_only_deduplicates_the_latest_value_in_each_scope(db):
    owner = new_identity(db)
    record_snapshot(db.app, owner, snapshot(60))
    record_snapshot(db.app, owner, snapshot(72))
    record_snapshot(db.app, owner, snapshot(45, scope="已投递"))
    assert not record_snapshot(db.app, owner, snapshot(72))["created"]
    reverted = record_snapshot(db.app, owner, snapshot(60))
    assert reverted["created"]
    assert [item["score"] for item in reverted["items"]] == [60, 45, 72, 60]
