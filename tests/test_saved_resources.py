"""Real PostgreSQL bookmark boundaries; all records are synthetic."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cr_core.saved_resources import (
    SavedResourceError,
    SaveResource,
    attach_saved_file,
    create_saved_resource,
    delete_saved_file,
    delete_saved_resources,
    get_saved_file,
    get_saved_resource,
    list_saved_resources,
    normalize_resource_url,
    remove_resource,
    save_resource,
    validate_resource_file,
)
from cr_core.tenancy import workspace_session
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_database import db as db
from test_roles import new_identity


def resource_request(revision=0, **values):
    return SaveResource.model_validate(
        {
            "expected_revision": revision,
            "title": "合成资料",
            "url": "https://example.invalid/resource",
            **values,
        }
    )


@pytest.mark.parametrize(
    "name,content_type,body",
    [
        ("bad\x00.md", "text/markdown", b"valid text"),
        ("notes.md", "application/pdf", b"# valid text"),
        ("notes.txt", "text/plain", b"\xff\xfe"),
        ("notes.pdf", "application/pdf", b"not a PDF"),
        ("../notes.md", "text/markdown", b"valid text"),
        ("empty.md", "text/markdown", b""),
    ],
)
def test_saved_resource_file_validator_rejects_unsafe_or_malformed_content(
    name, content_type, body
):
    with pytest.raises(SavedResourceError, match="file_invalid"):
        validate_resource_file(name, content_type, body)


def test_saved_resource_file_validator_accepts_real_format_signatures():
    assert validate_resource_file("guide.PDF", "application/pdf", b"%PDF-1.7\nsynthetic") == (
        "guide.PDF",
        "application/pdf",
    )
    assert validate_resource_file("notes.md", "text/markdown", b"# Interview notes\n") == (
        "notes.md",
        "text/markdown",
    )


def test_saved_resource_file_validator_rejects_oversized_upload():
    with pytest.raises(SavedResourceError, match="file_invalid"):
        validate_resource_file("large.md", "text/markdown", b"x" * (2 * 1024 * 1024 + 1))


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "//example.invalid/x",
        "https://user:password@example.invalid/",
        "https://example.invalid:abc/",
        "https://example.invalid/with space",
        "https://example.invalid/" + chr(9),
        "https://example.invalid/" + chr(92),
        "https://exa%mple.invalid/",
    ],
)
def test_invalid_resource_urls_are_rejected(url):
    with pytest.raises(ValidationError):
        resource_request(url=url)


def test_normalization_preserves_query_fragment_and_path_case():
    assert (
        normalize_resource_url(" HTTPS://EXAMPLE.invalid:443/Docs?a=B#Part ")
        == "https://example.invalid/Docs?a=B#Part"
    )
    assert normalize_resource_url("https://example.invalid") == "https://example.invalid/"
    assert normalize_resource_url("http://[::1]:80/x") == "http://[::1]/x"
    assert normalize_resource_url("https://example.invalid/中文").isascii()


@pytest.mark.parametrize(
    "override",
    [
        {"title": "   "},
        {"title": "x" * 161},
        {"tags": [""]},
        {"tags": ["x" * 33]},
        {"tags": [str(i) for i in range(9)]},
        {"note": "x" * 12001},
        {"category": "x" * 49},
        {"source_id": str(uuid4())},
        {"expected_revision": True},
        {"owner_id": str(uuid4())},
        {"title": "a" + chr(0)},
        {"category": "a" + chr(10)},
    ],
)
def test_resource_validation_bounds(override):
    with pytest.raises(ValidationError):
        resource_request(**override)


def test_note_and_tags_are_plain_text_with_stable_normalization():
    request = resource_request(
        url=None, title=" 我的笔记 ", note="<script>plain text</script>", tags=[" RAG ", "RAG"]
    )
    assert request.title == "我的笔记" and request.tags == ["RAG"]
    assert request.note == "<script>plain text</script>"


@pytest.mark.integration
def test_crud_filters_pagination_conflicts_and_removal_replay(db):
    owner = new_identity(db)
    resource_id, note_id = uuid4(), uuid4()
    request = resource_request(
        url="HTTPS://EXAMPLE.invalid:443/resource", category="检索评估", note="100% 检查"
    )
    first = save_resource(db.app, owner, resource_id, request)
    assert first["revision"] == 1 and first["url"] == "https://example.invalid/resource"
    assert save_resource(db.app, owner, resource_id, request) == first
    note = save_resource(
        db.app,
        owner,
        note_id,
        resource_request(url=None, note="排查笔记", tags=["面试准备", "RAG"]),
    )
    page = list_saved_resources(db.app, owner, limit=1)
    assert page["total"] == 2 and len(page["items"]) == 1
    assert len(list_saved_resources(db.app, owner, offset=1, limit=1)["items"]) == 1
    assert list_saved_resources(db.app, owner, query="100%")["items"] == [first]
    assert list_saved_resources(db.app, owner, query="_")["items"] == []
    assert list_saved_resources(db.app, owner, category="检索评估")["items"] == [first]
    assert list_saved_resources(db.app, owner, kind="note")["items"] == [note]
    assert list_saved_resources(db.app, owner, kind="link")["items"] == [first]
    assert list_saved_resources(db.app, owner, tag="RAG")["items"] == [note]
    assert list_saved_resources(db.app, owner, tag="不存在")["items"] == []
    assert list_saved_resources(db.app, owner, query="面试准备")["items"] == [note]
    assert list_saved_resources(db.app, owner, query="RAG")["items"] == [note]
    with pytest.raises(SavedResourceError, match="filter_invalid"):
        list_saved_resources(db.app, owner, tag="x" * 33)
    assert page["categories"] == [{"name": "", "count": 1}, {"name": "检索评估", "count": 1}]
    edit = resource_request(1, category="任务恢复", note="新备注")
    second = save_resource(db.app, owner, resource_id, edit)
    assert second["revision"] == 2 and second["created_at"] == first["created_at"]
    assert save_resource(db.app, owner, resource_id, edit) == second
    assert get_saved_resource(db.app, owner, resource_id) == second
    with pytest.raises(SavedResourceError, match="revision_conflict"):
        save_resource(db.app, owner, resource_id, request)
    with pytest.raises(SavedResourceError, match="revision_conflict"):
        remove_resource(db.app, owner, resource_id, 1)
    remove_resource(db.app, owner, resource_id, 2)
    remove_resource(db.app, owner, resource_id, 2)
    assert get_saved_resource(db.app, owner, resource_id) is None
    assert list_saved_resources(db.app, owner, kind="link")["items"] == []
    with pytest.raises(SavedResourceError, match="not_found"):
        save_resource(db.app, owner, resource_id, request)
    with pytest.raises(SavedResourceError, match="not_found"):
        remove_resource(db.app, owner, uuid4(), 1)
    assert save_resource(db.app, owner, uuid4(), request)["revision"] == 1


@pytest.mark.integration
def test_saved_resource_origin_is_stored_filtered_and_exported(db):
    owner = new_identity(db)
    manual = save_resource(db.app, owner, uuid4(), resource_request(note="手动收藏"))
    discover = save_resource(
        db.app,
        owner,
        uuid4(),
        resource_request(url="https://example.invalid/discovered", origin="discover"),
    )
    report = save_resource(
        db.app,
        owner,
        uuid4(),
        resource_request(url="https://example.invalid/reported", origin="report"),
    )
    assert manual["source"] == "manual"
    assert discover["source"] == "discover"
    assert report["source"] == "report"
    assert list_saved_resources(db.app, owner, source="discover")["items"] == [discover]
    with pytest.raises(ValidationError):
        resource_request(origin="unknown")


@pytest.mark.integration
def test_batch_delete_removes_rows_in_one_revision(db):
    owner = new_identity(db)
    first = save_resource(db.app, owner, uuid4(), resource_request(url=None, note="一"))
    second = save_resource(db.app, owner, uuid4(), resource_request(url=None, note="二"))
    keep = save_resource(db.app, owner, uuid4(), resource_request(url=None, note="三"))
    with pytest.raises(SavedResourceError, match="revision_conflict"):
        delete_saved_resources(db.app, owner, [first["id"], second["id"]], 0)
    assert delete_saved_resources(db.app, owner, [first["id"], second["id"]], 1) == 2
    assert get_saved_resource(db.app, owner, first["id"]) is None
    assert get_saved_resource(db.app, owner, second["id"]) is None
    assert get_saved_resource(db.app, owner, keep["id"])["revision"] == 1
    assert delete_saved_resources(db.app, owner, [first["id"]], 1) == 1
    with pytest.raises(SavedResourceError, match="revision_conflict"):
        delete_saved_resources(db.app, owner, [first["id"]], 0)


@pytest.mark.integration
def test_create_saved_resource_accepts_link_note_and_file_together(db):
    owner = new_identity(db)
    resource_id = uuid4()
    request = resource_request(url="https://example.invalid/guide", note="面试笔记", tags=["RAG"])
    created = create_saved_resource(
        db.app,
        owner,
        resource_id,
        request,
        file_name="notes.md",
        content_type="text/markdown",
        content=b"# Notes\n",
    )
    assert created["revision"] == 1
    assert created["url"] == "https://example.invalid/guide"
    assert created["note"] == "面试笔记"
    assert created["file_name"] == "notes.md"
    assert created["file_size"] == len(b"# Notes\n")
    assert get_saved_file(db.app, owner, resource_id)["content"] == b"# Notes\n"

    edited = save_resource(
        db.app, owner, resource_id, resource_request(1, url=created["url"], note="修订笔记")
    )
    assert edited["url"] == created["url"] and edited["file_available"]
    delete_saved_file(db.app, owner, resource_id, 2)
    restored = attach_saved_file(
        db.app,
        owner,
        resource_id,
        expected_revision=3,
        title="Guide",
        file_name="notes.md",
        content_type="text/markdown",
        content=b"# Revised",
    )
    assert restored["url"] == created["url"] and restored["file_available"]

    note_only = create_saved_resource(
        db.app, owner, uuid4(), resource_request(url=None, note="仅笔记")
    )
    assert note_only["url"] is None and note_only["file_name"] is None

    with pytest.raises(SavedResourceError, match="content_required"):
        create_saved_resource(db.app, owner, uuid4(), resource_request(url=None, note=""))
    with pytest.raises(SavedResourceError, match="file_invalid"):
        create_saved_resource(
            db.app,
            owner,
            uuid4(),
            resource_request(),
            file_name="notes.md",
            content_type="text/plain",
            content=b"# Notes\n",
        )
    with pytest.raises(SavedResourceError, match="duplicate_url"):
        create_saved_resource(db.app, owner, uuid4(), request)
    with pytest.raises(SavedResourceError, match="revision_conflict"):
        create_saved_resource(db.app, owner, resource_id, request)


@pytest.mark.integration
def test_owner_workspace_isolation_applies_to_direct_sql_and_identical_ids(db):
    owner, other = new_identity(db), new_identity(db)
    resource_id = uuid4()
    first = save_resource(db.app, owner, resource_id, resource_request())
    for identity in (other, db.b.context):
        assert get_saved_resource(db.app, identity, resource_id) is None
        assert list_saved_resources(db.app, identity)["total"] == 0
        with pytest.raises(SavedResourceError, match="not_found"):
            remove_resource(db.app, identity, resource_id, 1)
        with workspace_session(db.app, identity) as session:
            assert (
                session.scalar(
                    text("SELECT count(*) FROM saved_resources WHERE id=:id"), {"id": resource_id}
                )
                == 0
            )
            assert (
                session.execute(
                    text("UPDATE saved_resources SET title='unauthorized' WHERE id=:id"),
                    {"id": resource_id},
                ).rowcount
                == 0
            )
        assert (
            save_resource(db.app, identity, resource_id, resource_request(title="独立收藏"))[
                "revision"
            ]
            == 1
        )
    assert get_saved_resource(db.app, owner, resource_id) == first
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, other) as session:
            session.execute(
                text(
                    "INSERT INTO saved_resources(workspace_id,owner_id,id,revision,title,note) VALUES (:w,:u,:i,1,'x','x')"
                ),
                {"w": owner.workspace_id, "u": owner.actor_id, "i": uuid4()},
            )


@pytest.mark.integration
def test_active_url_duplicates_and_update_collision_are_explicit(db):
    identity = new_identity(db)
    save_resource(db.app, identity, uuid4(), resource_request())
    with pytest.raises(SavedResourceError, match="duplicate_url"):
        save_resource(
            db.app, identity, uuid4(), resource_request(url="HTTPS://EXAMPLE.invalid:443/resource")
        )
    note_id = uuid4()
    save_resource(db.app, identity, note_id, resource_request(url=None, note="保留原笔记"))
    with pytest.raises(SavedResourceError, match="duplicate_url"):
        save_resource(db.app, identity, note_id, resource_request(1))
    assert get_saved_resource(db.app, identity, note_id)["note"] == "保留原笔记"


@pytest.mark.integration
def test_source_versions_remain_unchanged_and_foreign_sources_are_rejected(db):
    identity = db.a.context
    resource_id = uuid4()
    with workspace_session(db.app, identity, read_only=True) as session:
        original = session.execute(
            text("SELECT id, content_hash, index_status FROM source_versions WHERE id=:id"),
            {"id": db.a.v},
        ).one()
        source_count = session.scalar(text("SELECT count(*) FROM sources"))
    save_resource(
        db.app,
        identity,
        resource_id,
        resource_request(source_id=str(db.a.s), source_version_id=str(db.a.v)),
    )
    with pytest.raises(SavedResourceError, match="source_immutable"):
        save_resource(
            db.app,
            identity,
            resource_id,
            resource_request(
                1, url="https://example.invalid/changed", source_id=db.a.s, source_version_id=db.a.v
            ),
        )
    remove_resource(db.app, identity, resource_id, 1)
    with workspace_session(db.app, identity, read_only=True) as session:
        assert (
            session.execute(
                text("SELECT id, content_hash, index_status FROM source_versions WHERE id=:id"),
                {"id": db.a.v},
            ).one()
            == original
        )
        assert session.scalar(text("SELECT count(*) FROM sources")) == source_count
    for caller, source, version in (
        (identity, db.b.s, db.b.v),
        (identity, db.a.s, uuid4()),
        (new_identity(db), db.a.s, db.a.v),
    ):
        with pytest.raises(SavedResourceError, match="source_unavailable"):
            save_resource(
                db.app,
                caller,
                uuid4(),
                resource_request(source_id=str(source), source_version_id=str(version)),
            )
    with workspace_session(db.app, identity, read_only=True) as session:
        assert session.scalar(
            text("SELECT removed_at IS NOT NULL FROM saved_resources WHERE id=:id"),
            {"id": resource_id},
        )
    with pytest.raises(DBAPIError):
        with workspace_session(db.app, identity) as session:
            session.execute(
                text(
                    "UPDATE saved_resources SET removed_at=NULL, revision=revision+1 WHERE id=:id"
                ),
                {"id": resource_id},
            )


@pytest.mark.integration
def test_uploaded_files_are_owner_scoped_revisioned_and_separately_deletable(db):
    owner, other = new_identity(db), new_identity(db)
    with pytest.raises(SavedResourceError, match="content_required"):
        save_resource(
            db.app,
            owner,
            uuid4(),
            SaveResource(expected_revision=0, title="Empty", url=None, note=" "),
        )
    resource_id = uuid4()
    body = b"# Synthetic study notes\nRAG retrieval and evidence review."
    saved = attach_saved_file(
        db.app,
        owner,
        resource_id,
        expected_revision=0,
        title="Retrieval notes",
        file_name="retrieval.md",
        content_type="text/markdown",
        content=body,
        tags=["RAG"],
    )
    assert saved["revision"] == 1
    assert saved["file_available"] is True
    assert saved["file_size"] == len(body)
    assert len(saved["file_sha256"]) == 64
    assert "file_bytes" not in saved
    assert (
        attach_saved_file(
            db.app,
            owner,
            resource_id,
            expected_revision=0,
            title="Retrieval notes",
            file_name="retrieval.md",
            content_type="text/markdown",
            content=body,
            tags=["RAG"],
        )
        == saved
    )
    assert get_saved_file(db.app, owner, resource_id) == {
        "file_name": "retrieval.md",
        "content_type": "text/markdown",
        "content": body,
        "sha256": saved["file_sha256"],
    }
    file_search = list_saved_resources(db.app, owner, query="retrieval.md", kind="file")
    assert [row["id"] for row in file_search["items"]] == [resource_id]
    assert get_saved_file(db.app, other, resource_id) is None
    edited = save_resource(
        db.app,
        owner,
        resource_id,
        SaveResource(expected_revision=1, title="Retrieval notes v2", url=None, note=""),
    )
    assert edited["revision"] == 2 and edited["file_available"] is True
    with pytest.raises(SavedResourceError, match="already_attached"):
        attach_saved_file(
            db.app,
            owner,
            resource_id,
            expected_revision=2,
            title="Replacement",
            file_name="other.txt",
            content_type="text/plain",
            content=b"replacement text",
        )
    delete_saved_file(db.app, owner, resource_id, 2)
    delete_saved_file(db.app, owner, resource_id, 2)
    removed_file = get_saved_resource(db.app, owner, resource_id)
    assert removed_file["revision"] == 3 and removed_file["file_available"] is False
    assert removed_file["file_name"] == "retrieval.md" and removed_file["note"] == ""
    assert get_saved_file(db.app, owner, resource_id) is None
    restored = attach_saved_file(
        db.app,
        owner,
        resource_id,
        expected_revision=3,
        title="Retrieval notes",
        file_name="retrieval.md",
        content_type="text/markdown",
        content=body,
        tags=["RAG"],
    )
    assert restored["revision"] == 4 and restored["file_available"] is True


@pytest.mark.integration
def test_file_upload_does_not_overwrite_existing_bookmark_or_note(db):
    identity, resource_id = new_identity(db), uuid4()
    bookmark = save_resource(db.app, identity, resource_id, resource_request())
    with pytest.raises(SavedResourceError, match="file_target_invalid"):
        attach_saved_file(
            db.app,
            identity,
            resource_id,
            expected_revision=bookmark["revision"],
            title="Replacement document",
            file_name="notes.md",
            content_type="text/markdown",
            content=b"# Existing link must remain intact.",
        )
    current = get_saved_resource(db.app, identity, resource_id)
    assert current["url"] == bookmark["url"] and current["title"] == bookmark["title"]


@pytest.mark.integration
def test_concurrent_writes_have_one_winner(db):
    identity, resource_id = new_identity(db), uuid4()
    save_resource(db.app, identity, resource_id, resource_request())
    engines = [create_engine(db.app.url, hide_parameters=True) for _ in range(2)]

    def write(index):
        try:
            return save_resource(
                engines[index], identity, resource_id, resource_request(1, title=f"变更{index}")
            )["revision"]
        except SavedResourceError as exc:
            return exc.code

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(write, range(2)))
        assert outcomes.count(2) == 1
        assert outcomes.count("saved_resource_revision_conflict") == 1

        def duplicate(index):
            try:
                return save_resource(
                    engines[index],
                    identity,
                    uuid4(),
                    resource_request(url="https://example.invalid/race"),
                )["revision"]
            except SavedResourceError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(duplicate, range(2)))
        assert outcomes.count(1) == 1
        assert outcomes.count("saved_resource_duplicate_url") == 1
    finally:
        for engine in engines:
            engine.dispose()


@pytest.mark.integration
def test_edit_without_origin_keeps_discovery_provenance(db):
    owner, resource_id = new_identity(db), uuid4()
    save_resource(db.app, owner, resource_id, resource_request(origin="discover"))
    edited = resource_request(1, title="New title")
    for _ in range(2):
        saved = save_resource(db.app, owner, resource_id, edited)
        assert saved["revision"] == 2 and saved["source"] == "discover"
