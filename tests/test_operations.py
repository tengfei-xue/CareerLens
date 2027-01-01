"""Real database administrator authorization, aggregation and content exclusion."""

import json
from uuid import uuid4

import pytest
from cr_core.operations import get_operations_access, get_operations_snapshot
from cr_core.research.tasks import create_task, request_cancel, request_pause, resume_task
from cr_core.tenancy import WorkspaceContext
from sqlalchemy import event, text
from test_database import db as db
from test_roles import new_identity

pytestmark = pytest.mark.integration
SOURCE = (
    "https://raw.githubusercontent.com/langchain-ai/langgraph/"
    "0123456789abcdef0123456789abcdef01234567/README.md"
)


def change_role(db, identity, role):
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET role=:role WHERE workspace_id=:w AND user_id=:u"),
            {"role": role, "w": identity.workspace_id, "u": identity.actor_id},
        )


def seed_task(db, identity, goal="synthetic private goal must never leave operations"):
    return create_task(
        db.app, identity, goal, input_snapshot={"goal": goal, "source_urls": [SOURCE]}, budget={}
    )


def seed_ingested_source(db, identity):
    """Mirror what the Worker persists after fetching; create_task alone never writes sources."""
    source_id, version_id = uuid4(), uuid4()
    with db.owner.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO sources(id,workspace_id,owner_id,kind,canonical_uri,access_scope)
                VALUES (:id,:workspace,:owner,'repository','https://example.invalid/synthetic','workspace')
            """),
            {"id": source_id, "workspace": identity.workspace_id, "owner": identity.actor_id},
        )
        connection.execute(
            text("""
                INSERT INTO source_versions(
                    id,workspace_id,source_id,content_hash,object_key,parser_version,
                    index_config_version,index_status
                ) VALUES (:id,:workspace,:source,:hash,:object_key,'test-v1','test-v1','pending')
            """),
            {
                "id": version_id,
                "workspace": identity.workspace_id,
                "source": source_id,
                "hash": "c" * 64,
                "object_key": f"synthetic/{version_id}",
            },
        )
    return source_id


def test_snapshot_counts_all_workspace_owners_without_content_or_identifiers(db):
    admin, other = new_identity(db), new_identity(db)
    seed_task(db, admin)
    seed_ingested_source(db, other)
    seed_task(db, other)
    seed_task(db, db.b.context, "OTHER WORKSPACE PRIVATE")
    result = get_operations_snapshot(db.app, admin)
    assert result["schema_version"] == "cr-operations-v1"
    assert result["scope"] == "current_workspace" and result["window_hours"] == 24
    assert result["tasks"] == {"total": 2, "counts": {"queued": 2}}
    assert result["outbox"]["pending"] == 2
    assert result["outbox"]["ready"] == 2
    assert result["outbox"]["oldest_pending_at"] <= result["checked_at"]
    assert result["ingestion"] == {"sources": 1, "versions": 1, "indexing": 0, "failed": 0}
    encoded = json.dumps(result, default=str)
    for private in ("private", "OTHER WORKSPACE", str(other.actor_id), SOURCE, "payload", "goal"):
        assert private not in encoded
    with db.app.connect() as connection:
        assert connection.scalar(text("SHOW transaction_read_only")) == "off"
        assert connection.scalar(text("SHOW statement_timeout")) == "3s"


@pytest.mark.parametrize("role", ["owner", "admin", "member"])
def test_every_call_uses_current_database_role_and_rejects_revocation(db, role):
    identity = new_identity(db)
    change_role(db, identity, role)
    assert get_operations_access(db.app, identity) == {
        "allowed": role != "member",
        "scope": "current_workspace",
        "workspace_name": "synthetic",
        "role": role,
    }
    if role == "member":
        with pytest.raises(PermissionError):
            get_operations_snapshot(db.app, identity)
    else:
        assert get_operations_snapshot(db.app, identity)["scope"] == "current_workspace"
        change_role(db, identity, "member")
        with pytest.raises(PermissionError):
            get_operations_snapshot(db.app, identity)
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE memberships SET status='revoked' WHERE workspace_id=:w AND user_id=:u"),
            {"w": identity.workspace_id, "u": identity.actor_id},
        )
    with pytest.raises(PermissionError):
        get_operations_access(db.app, identity)


def test_outbox_partitions_and_empty_snapshot_are_truthful(db):
    identity = new_identity(db)
    workspace = uuid4()
    with db.owner.begin() as connection:
        connection.execute(
            text("INSERT INTO workspaces(id,name) VALUES (:w,'isolated operations fixture')"),
            {"w": workspace},
        )
        connection.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) VALUES (:id,:w,:u,'admin')"
            ),
            {"id": uuid4(), "w": workspace, "u": identity.actor_id},
        )
    identity = WorkspaceContext(workspace, identity.actor_id)
    result = get_operations_snapshot(db.app, identity)
    assert result["tasks"] == {"total": 0, "counts": {}}
    assert result["outbox"]["oldest_pending_at"] is None
    task = seed_task(db, identity)
    request_pause(db.app, identity, task.task_id)
    assert get_operations_snapshot(db.app, identity)["outbox"]["pending"] == 0
    resume_task(db.app, identity, task.task_id)
    assert get_operations_snapshot(db.app, identity)["outbox"]["pending"] == 1
    request_cancel(db.app, identity, task.task_id)
    empty = get_operations_snapshot(db.app, identity)["outbox"]
    assert empty["pending"] == empty["oldest_pending_wait_seconds"] == 0
    tasks = [seed_task(db, identity) for _ in range(5)]
    with db.owner.begin() as connection:
        for index, handle in enumerate(tasks):
            if index == 0:
                assignment = "published_at=now()"
            elif index == 1:
                assignment = "claim_owner='private-worker',claim_until=now()+interval '1 hour'"
            elif index == 2:
                assignment = "claim_owner='private-worker',claim_until=now()-interval '1 hour'"
            elif index == 3:
                assignment = "next_attempt_at=now()+interval '1 hour'"
            else:
                continue
            connection.execute(
                text(f"UPDATE research_outbox_events SET {assignment} WHERE run_id=:run"),
                {"run": handle.run_id},
            )
    outbox = get_operations_snapshot(db.app, identity)["outbox"]
    assert {
        k: v
        for k, v in outbox.items()
        if k not in {"oldest_pending_at", "oldest_pending_wait_seconds"}
    } == {
        "pending": 4,
        "claimed": 1,
        "expired_claims": 1,
        "retry_wait": 1,
        "ready": 1,
    }


def test_member_is_rejected_before_any_private_table_query(db):
    identity = new_identity(db)
    change_role(db, identity, "member")
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.app, "before_cursor_execute", capture)
    try:
        with pytest.raises(PermissionError):
            get_operations_snapshot(db.app, identity)
    finally:
        event.remove(db.app, "before_cursor_execute", capture)
    assert not any("FROM research_" in sql or "FROM source" in sql for sql in statements)
