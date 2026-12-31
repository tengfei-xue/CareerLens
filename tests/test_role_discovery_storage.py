"""Real PostgreSQL persistence for server-resolved synthetic provider fixtures."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cr_core.role_discovery import save_discovered_role
from cr_core.roles import RoleError, SaveRole, SaveUserRole, get_role, list_roles, save_role
from test_database import db as db
from test_roles import new_identity


@pytest.mark.integration
def test_discovered_save_is_concurrent_owner_scoped_and_preserves_edits(db):
    owner = new_identity(db)
    other = new_identity(db)
    candidate = {
        "source_url": "https://jobicy.com/jobs/123-synthetic-storage-test",
        "title": "Synthetic backend listing",
        "company": "Synthetic employer",
        "location": "Europe",
        "description": "Synthetic Python requirement for integration testing.",
        "provider": "jobicy",
        "provider_id": "123",
        "published_at": "2026-01-01T00:00:00Z",
        "fetched_at": "2026-01-02T00:00:00Z",
        "availability": "listed_at_fetch",
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(
            pool.map(lambda _: save_discovered_role(db.app, owner, candidate, uuid4()), range(4))
        )
    assert all(row == rows[0] for row in rows)
    first = rows[0]
    assert first["source_kind"] == "platform"
    assert first["source_url"] == candidate["source_url"]
    assert first["description"] == candidate["description"]
    assert first["revision"] == 1
    assert first["discovery_provider"] == "jobicy"
    assert first["provider_job_id"] == "123"
    assert first["published_at"].isoformat() == "2026-01-01T00:00:00+00:00"
    assert first["fetched_at"].isoformat() == "2026-01-02T00:00:00+00:00"
    assert list_roles(db.app, owner) == [first]
    assert get_role(db.app, other, first["id"]) is None
    assert save_discovered_role(db.app, other, candidate, uuid4())["revision"] == 1
    edited = save_role(
        db.app,
        owner,
        SaveRole(
            request_id=uuid4(),
            role_id=first["id"],
            expected_revision=1,
            title="My edited title",
            company=first["company"],
            location=first["location"],
            source_kind="user_url",
            source_url=first["source_url"],
            description=first["description"],
            archived=True,
        ),
    )
    assert save_discovered_role(db.app, owner, candidate, uuid4()) == edited
    assert list_roles(db.app, owner) == []
    assert list_roles(db.app, owner, archived=True) == [edited]


@pytest.mark.integration
def test_public_archive_retains_only_unchanged_platform_content_and_retry(db):
    owner = new_identity(db)
    other = new_identity(db)
    candidate = {
        "source_url": "https://jobicy.com/jobs/456-synthetic-archive-test",
        "title": "Synthetic backend listing",
        "company": "Synthetic employer",
        "location": "Europe",
        "description": "Synthetic Python requirement for integration testing.",
        "provider": "jobicy",
        "provider_id": "456",
        "published_at": "2026-01-01T00:00:00Z",
        "fetched_at": "2026-01-02T00:00:00Z",
        "availability": "listed_at_fetch",
    }
    first = save_discovered_role(db.app, owner, candidate, uuid4())
    public = {
        key: first[key] for key in ("title", "company", "location", "source_url", "description")
    }
    archive = SaveUserRole(
        **public,
        role_id=first["id"],
        request_id=uuid4(),
        expected_revision=1,
        source_kind="user_url",
        archived=True,
    )
    archived = save_role(db.app, owner, archive)
    assert archived["source_kind"] == "platform" and archived["archived"] is True
    assert save_role(db.app, owner, archive) == archived
    assert list_roles(db.app, owner, archived=True) == [archived]
    # Another owner using the same role id cannot borrow its provenance.
    other_request = archive.model_copy(
        update={"request_id": uuid4(), "expected_revision": 0, "archived": False}
    )
    assert save_role(db.app, other, other_request)["source_kind"] == "user_url"
    restore = archive.model_copy(
        update={"request_id": uuid4(), "expected_revision": 2, "archived": False}
    )
    restored = save_role(db.app, owner, restore)
    assert restored["source_kind"] == "platform" and restored["archived"] is False
    assert archived["provider_job_id"] == restored["provider_job_id"] == "456"
    assert restored["fetched_at"] == first["fetched_at"]
    assert save_role(db.app, owner, archive) == archived
    assert list_roles(db.app, owner) == [restored]
    # Edited text is a user version, not platform-authored content.
    edit = restore.model_copy(
        update={"request_id": uuid4(), "expected_revision": 3, "description": "My own requirements"}
    )
    edited = save_role(db.app, owner, edit)
    assert edited["source_kind"] == "user_url"
    assert edited["discovery_provider"] is None
    assert edited["fetched_at"] is None
    assert save_role(db.app, owner, restore) == restored
    with pytest.raises(RoleError, match="role_request_id_conflict"):
        save_role(db.app, owner, restore.model_copy(update={"title": "tampered retry"}))
