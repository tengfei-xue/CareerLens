"""Versioned owner-scoped role snapshot contracts."""

from uuid import uuid4

import pytest
from cr_core.roles import RoleError, SaveRole, SaveUserRole, get_role, list_roles, save_role
from cr_core.tenancy import WorkspaceContext, workspace_session
from pydantic import ValidationError
from sqlalchemy import event, text
from test_database import db as db


def role_request(role_id, revision, *, request_id=None, title="后端工程师", url=None):
    return SaveRole.model_validate(
        {
            "request_id": str(request_id or uuid4()),
            "role_id": str(role_id),
            "expected_revision": revision,
            "title": title,
            "company": "示例公司",
            "location": "杭州",
            "source_kind": "manual" if url is None else "user_url",
            "source_url": url,
            "description": "负责服务端开发与系统设计",
        }
    )


def test_role_input_requires_http_url_without_credentials():
    role_id = uuid4()
    for url in ("javascript:alert(1)", "https://user:pass@example.com/job", "//example.com/job"):
        with pytest.raises(ValidationError):
            role_request(role_id, 0, url=url)
    with pytest.raises(ValidationError):
        role_request(role_id, 0, title="   ")
    assert (
        role_request(role_id, 0, url="https://example.com/job/1").source_url
        == "https://example.com/job/1"
    )
    assert (
        role_request(role_id, 0, url=" HTTPS://example.com/job/1?a=B#Details ").source_url
        == "https://example.com/job/1?a=B#Details"
    )


def test_public_role_write_cannot_claim_platform_discovery():
    payload = role_request(uuid4(), 0).model_dump()
    assert SaveUserRole.model_validate(payload).source_kind == "manual"
    with pytest.raises(ValidationError):
        SaveUserRole.model_validate({**payload, "source_kind": "platform"})
    # The internal connector contract and historical reads remain compatible.
    assert SaveRole.model_validate({**payload, "source_kind": "platform"}).source_kind == "platform"


@pytest.mark.parametrize("field", ["title", "company", "location", "description", "source_url"])
@pytest.mark.parametrize("invalid", ["\x00", "\ud800", "\udfff"])
def test_role_text_rejects_unstorable_characters(field, invalid):
    payload = role_request(uuid4(), 0).model_dump()
    payload[field] = "https://example.com/" + invalid
    with pytest.raises(ValidationError):
        SaveUserRole.model_validate(payload)


def new_identity(db):
    user_id = uuid4()
    with db.owner.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users(id,issuer,external_subject) "
                "VALUES (:id,'https://synthetic.invalid',:subject)"
            ),
            {"id": user_id, "subject": str(user_id)},
        )
        connection.execute(
            text(
                "INSERT INTO memberships(id,workspace_id,user_id,role) "
                "VALUES (:id,:workspace,:user,'owner')"
            ),
            {"id": uuid4(), "workspace": db.a.w, "user": user_id},
        )
    return WorkspaceContext(db.a.w, user_id)


@pytest.mark.integration
def test_role_snapshots_are_idempotent_revisioned_and_owner_scoped(db):
    owner = new_identity(db)
    other = new_identity(db)
    role_id = uuid4()
    first_request = role_request(role_id, 0, url="HTTPS://example.com/job/1")
    first = save_role(db.app, owner, first_request)
    assert first["id"] == role_id
    assert first["revision"] == 1
    assert first["source_url"] == "https://example.com/job/1"
    assert len(first["content_sha256"]) == 64
    assert save_role(db.app, owner, first_request) == first

    second = save_role(db.app, owner, role_request(role_id, 1, title="高级后端工程师"))
    assert second["revision"] == 2
    assert get_role(db.app, owner, role_id) == second
    assert list_roles(db.app, owner) == [second]
    assert get_role(db.app, other, role_id) is None
    assert list_roles(db.app, other) == []

    with pytest.raises(RoleError, match="role_revision_conflict"):
        save_role(db.app, owner, role_request(role_id, 1, title="旧版本"))

    with workspace_session(db.app, owner, read_only=True) as session:
        revisions = (
            session.execute(
                text(
                    "SELECT revision FROM role_versions "
                    "WHERE workspace_id=:workspace AND owner_id=:owner ORDER BY revision"
                ),
                {"workspace": owner.workspace_id, "owner": owner.actor_id},
            )
            .scalars()
            .all()
        )
    assert revisions == [1, 2]


@pytest.mark.integration
def test_role_request_id_cannot_replay_different_content(db):
    identity = new_identity(db)
    role_id = uuid4()
    request = role_request(role_id, 0)
    save_role(db.app, identity, request)
    changed = role_request(role_id, 0, request_id=request.request_id, title="不同内容")
    with pytest.raises(RoleError, match="role_request_id_conflict"):
        save_role(db.app, identity, changed)


@pytest.mark.integration
def test_archive_and_restore_keep_history_and_replay_identity(db):
    identity = new_identity(db)
    other = new_identity(db)
    role_id = uuid4()
    first_request = role_request(role_id, 0)
    first = save_role(db.app, identity, first_request)
    archive = role_request(role_id, 1).model_copy(update={"archived": True})
    archived = save_role(db.app, identity, archive)
    assert archived["revision"] == 2 and archived["archived"] is True
    assert list_roles(db.app, identity) == []
    assert list_roles(db.app, identity, archived=True) == [archived]
    assert list_roles(db.app, other, archived=True) == []
    assert get_role(db.app, other, role_id) is None
    assert save_role(db.app, identity, archive) == archived
    # An old lost response is replayed without restoring the archived role.
    assert save_role(db.app, identity, first_request) == first
    assert list_roles(db.app, identity) == []
    restored = save_role(db.app, identity, role_request(role_id, 2))
    assert restored["revision"] == 3 and restored["archived"] is False
    assert list_roles(db.app, identity) == [restored]
    assert list_roles(db.app, identity, archived=True) == []
    with pytest.raises(RoleError, match="role_revision_conflict"):
        save_role(db.app, identity, role_request(role_id, 1))
    with workspace_session(db.app, identity, read_only=True) as session:
        assert session.scalar(text("SELECT count(*) FROM role_versions")) == 3


@pytest.mark.integration
def test_role_revision_limit_and_archive_missing_are_domain_errors(db):
    identity = new_identity(db)
    role_id = uuid4()
    missing = role_request(role_id, 0).model_copy(update={"archived": True})
    with pytest.raises(RoleError, match="role_not_found"):
        save_role(db.app, identity, missing)
    save_role(db.app, identity, role_request(role_id, 0))
    with db.owner.begin() as connection:
        connection.execute(
            text("UPDATE role_versions SET revision=100000 WHERE role_id=:id"),
            {"id": role_id},
        )
    with pytest.raises(RoleError, match="role_revision_limit"):
        save_role(db.app, identity, role_request(role_id, 100000))


@pytest.mark.integration
def test_role_list_reads_only_latest_revisions_and_filters_after_selection(db):
    identity = new_identity(db)
    role_id, active_id = uuid4(), uuid4()
    for revision in range(25):
        last = save_role(
            db.app, identity, role_request(role_id, revision, title=f"Revision {revision + 1}")
        )
    archived = save_role(
        db.app, identity, role_request(role_id, 25).model_copy(update={"archived": True})
    )
    active = save_role(db.app, identity, role_request(active_id, 0))
    queries = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        if "FROM role_versions" in statement:
            queries.append(statement)

    event.listen(db.app, "before_cursor_execute", capture)
    try:
        assert list_roles(db.app, identity) == [active]
        assert list_roles(db.app, identity, archived=True) == [archived]
    finally:
        event.remove(db.app, "before_cursor_execute", capture)
    assert last["revision"] == 25
    assert len(queries) == 2 and all(
        "DISTINCT ON (role_versions.role_id)" in query for query in queries
    )
