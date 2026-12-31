"""Versioned Profile API and persistence contracts."""

from uuid import uuid4

import pytest
from cr_core.profile import (
    ProfileError,
    ReplaceProfile,
    get_profile,
    list_profile_changes,
    replace_profile,
)
from cr_core.tenancy import WorkspaceContext, workspace_session
from sqlalchemy import text
from test_database import db as db

pytestmark = pytest.mark.integration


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


def profile_request(revision, *, content=None, request_id=None):
    return ReplaceProfile.model_validate(
        {
            "request_id": str(request_id or uuid4()),
            "expected_revision": revision,
            "content": content or {"basics": {"name": "陈"}, "experience": []},
        }
    )


def test_profile_snapshots_are_immutable_idempotent_and_revision_checked(db):
    identity = new_identity(db)
    request = profile_request(0)
    first = replace_profile(db.app, identity, request)
    assert first["revision"] == 1
    assert first["content"] == request.content
    assert len(first["content_sha256"]) == 64
    assert replace_profile(db.app, identity, request) == first

    second = replace_profile(
        db.app,
        identity,
        profile_request(1, content={"basics": {"name": "陈", "city": "杭州"}}),
    )
    assert second["revision"] == 2
    assert get_profile(db.app, identity) == second
    with pytest.raises(ProfileError, match="profile_revision_conflict"):
        replace_profile(db.app, identity, profile_request(1, content={"basics": {"name": "旧"}}))

    with workspace_session(db.app, identity, read_only=True) as session:
        history = (
            session.execute(
                text(
                    "SELECT revision FROM profile_versions "
                    "WHERE workspace_id=:workspace AND owner_id=:owner ORDER BY revision"
                ),
                {"workspace": db.a.w, "owner": identity.actor_id},
            )
            .scalars()
            .all()
        )
    assert history == [1, 2]

    changes = list_profile_changes(db.app, identity)
    assert [item["revision"] for item in changes] == [2, 1]
    assert changes[0]["changed_sections"] == ["基本信息"]
    assert changes[1]["changed_sections"] == ["基本信息"]
    assert all("content" not in item for item in changes)
    assert list_profile_changes(db.app, identity, limit=1) == changes[:1]


def test_profile_request_id_cannot_replay_different_content(db):
    identity = new_identity(db)
    request = profile_request(0)
    replace_profile(db.app, identity, request)
    changed = profile_request(
        0, content={"basics": {"name": "different"}}, request_id=request.request_id
    )
    with pytest.raises(ProfileError, match="profile_request_id_conflict"):
        replace_profile(db.app, identity, changed)


def test_profile_is_owner_scoped_and_empty_until_saved(db):
    owner = new_identity(db)
    other = new_identity(db)
    assert get_profile(db.app, owner) == {"revision": 0, "content": None}
    replace_profile(db.app, owner, profile_request(0))
    assert get_profile(db.app, other) == {"revision": 0, "content": None}
    assert list_profile_changes(db.app, other) == []
