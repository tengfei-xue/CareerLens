"""Personal bookmarks and notes; saving metadata never fetches external content."""

import hashlib
import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import Text, cast, func, or_, select, text

from cr_core.models import SavedResource, SourceVersion
from cr_core.tenancy import WorkspaceContext, workspace_session

MAX_RESOURCE_FILE_BYTES = 2 * 1024 * 1024
RESOURCE_FILE_TYPES = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown"}


class SavedResourceError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def plain_text(value: str, *, multiline: bool = False) -> str:
    allowed = {chr(10), chr(13), chr(9)} if multiline else set()
    if any(unicodedata.category(char) == "Cc" and char not in allowed for char in value):
        raise ValueError("control characters are not allowed")
    return value.strip()


def normalize_resource_url(value: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("control characters are not allowed")
    value = value.strip()
    if (
        any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
        or chr(92) in value
    ):
        raise ValueError("invalid URL characters")
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("an HTTP(S) URL without credentials is required")
        host = parsed.hostname.encode("idna").decode("ascii").lower()
        if any(char in host for char in "%/?#"):
            raise ValueError("invalid hostname")
        port = parsed.port
        authority = f"[{host}]" if ":" in host else host
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            authority += f":{port}"
        normalized = urlunsplit(
            (
                parsed.scheme,
                authority,
                quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~"),
                quote(parsed.query, safe="/?%:@!$&'()*+,;=-._~"),
                quote(parsed.fragment, safe="/?%:@!$&'()*+,;=-._~"),
            )
        )
        if len(normalized) > 2048:
            raise ValueError("URL is too long")
        return normalized
    except (UnicodeError, ValueError):
        raise ValueError("a valid HTTP(S) URL without credentials is required") from None


class SaveResource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_revision: StrictInt = Field(ge=0, le=100000)
    title: str = Field(min_length=1, max_length=160)
    url: str | None = Field(default=None, max_length=2048)
    category: str = Field(default="", max_length=48)
    note: str = Field(default="", max_length=12000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    source_id: UUID | None = Field(default=None, strict=False)
    source_version_id: UUID | None = Field(default=None, strict=False)
    origin: StrictStr = Field(default="manual")

    @field_validator("title", "category")
    @classmethod
    def clean_short_text(cls, value: str) -> str:
        return plain_text(value)

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str) -> str:
        return plain_text(value, multiline=True)

    @field_validator("url")
    @classmethod
    def clean_url(cls, value: str | None) -> str | None:
        return normalize_resource_url(value) if value is not None else None

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        cleaned = [plain_text(tag) for tag in value]
        if any(not tag or len(tag) > 32 for tag in cleaned):
            raise ValueError("tags must contain 1 to 32 characters")
        return list(dict.fromkeys(cleaned))

    @field_validator("origin")
    @classmethod
    def clean_origin(cls, value: str) -> str:
        if value not in {"manual", "discover", "report"}:
            raise ValueError("origin must be manual, discover or report")
        return value

    @model_validator(mode="after")
    def require_content(self):
        if not self.title:
            raise ValueError("a title is required")
        if (self.source_id is None) != (self.source_version_id is None):
            raise ValueError("source and version must be supplied together")
        if self.source_id is not None and self.url is None:
            raise ValueError("a source bookmark requires a URL")
        return self


def _view(row: SavedResource) -> dict:
    result = {
        key: getattr(row, key)
        for key in (
            "id",
            "revision",
            "title",
            "url",
            "category",
            "note",
            "tags",
            "source_id",
            "source_version_id",
            "origin",
            "created_at",
            "updated_at",
        )
    }
    result["source"] = result.pop("origin")
    result.update(
        file_name=row.file_name,
        file_content_type=row.file_content_type,
        file_size=row.file_size,
        file_sha256=row.file_sha256,
        file_deleted_at=row.file_deleted_at,
        file_available=row.file_name is not None and row.file_deleted_at is None,
    )
    return result


def _owned(identity: WorkspaceContext):
    return (
        SavedResource.workspace_id == identity.workspace_id,
        SavedResource.owner_id == identity.actor_id,
    )


def list_saved_resources(
    engine,
    identity: WorkspaceContext,
    *,
    query: str = "",
    category: str | None = None,
    kind: str | None = None,
    source: str | None = None,
    tag: str | None = None,
    sort: str = "updated_desc",
    limit: int = 25,
    offset: int = 0,
) -> dict:
    if not 1 <= limit <= 100 or not 0 <= offset <= 10000 or len(query) > 160:
        raise SavedResourceError("saved_resource_filter_invalid")
    if (
        kind not in {None, "link", "note", "file"}
        or source not in {None, "manual", "discover", "report"}
        or sort not in {"updated_desc", "title_asc", "title_desc"}
        or (category is not None and len(category) > 48)
        or (tag is not None and (not tag.strip() or len(tag.strip()) > 32))
    ):
        raise SavedResourceError("saved_resource_filter_invalid")
    with workspace_session(engine, identity, read_only=True) as session:
        active = (*_owned(identity), SavedResource.removed_at.is_(None))
        filters = list(active)
        if query.strip():
            filters.append(
                or_(
                    *(
                        column.icontains(query.strip(), autoescape=True)
                        for column in (
                            SavedResource.title,
                            SavedResource.note,
                            SavedResource.url,
                            SavedResource.file_name,
                            cast(SavedResource.tags, Text),
                        )
                    )
                )
            )
        if category is not None:
            filters.append(SavedResource.category == category)
        if kind is not None:
            if kind == "link":
                filters.append(SavedResource.url.is_not(None))
            elif kind == "note":
                filters.extend((SavedResource.url.is_(None), SavedResource.file_name.is_(None)))
            else:
                filters.append(SavedResource.file_name.is_not(None))
        if source is not None:
            filters.append(SavedResource.origin == source)
        if tag is not None:
            filters.append(SavedResource.tags.contains([tag.strip()]))
        total = session.scalar(select(func.count()).select_from(SavedResource).where(*filters))
        ordering = {
            "updated_desc": SavedResource.updated_at.desc(),
            "title_asc": SavedResource.title.asc(),
            "title_desc": SavedResource.title.desc(),
        }[sort]
        rows = session.scalars(
            select(SavedResource)
            .where(*filters)
            .order_by(ordering, SavedResource.id)
            .limit(limit)
            .offset(offset)
        ).all()
        categories = session.execute(
            select(SavedResource.category, func.count())
            .where(*active)
            .group_by(SavedResource.category)
            .order_by(SavedResource.category)
        ).all()
        return {
            "items": [_view(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
            "categories": [{"name": name, "count": count} for name, count in categories],
        }


def get_saved_resource(engine, identity: WorkspaceContext, resource_id: UUID) -> dict | None:
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.scalar(
            select(SavedResource).where(
                *_owned(identity),
                SavedResource.id == resource_id,
                SavedResource.removed_at.is_(None),
            )
        )
        return _view(row) if row else None


def validate_resource_file(file_name: str, content_type: str, content: bytes) -> tuple[str, str]:
    try:
        name = plain_text(file_name)
    except ValueError:
        raise SavedResourceError("saved_resource_file_invalid") from None
    extension = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if (
        not name
        or name != file_name
        or len(name) > 160
        or "/" in name
        or chr(92) in name
        or content_type != RESOURCE_FILE_TYPES.get(extension)
        or not isinstance(content, bytes)
        or not 0 < len(content) <= MAX_RESOURCE_FILE_BYTES
    ):
        raise SavedResourceError("saved_resource_file_invalid")
    if extension == ".pdf":
        valid_signature = content.startswith(b"%PDF-")
    else:
        try:
            if content.startswith((b"\xff\xfe", b"\xfe\xff")):
                raise UnicodeError("UTF-16 text is unsupported")
            decoded = content.decode("utf-8-sig", errors="strict")
            valid_signature = "\x00" not in decoded and not content.startswith(
                (b"PK\x03\x04", b"MZ")
            )
        except UnicodeError:
            valid_signature = False
    if not valid_signature:
        raise SavedResourceError("saved_resource_file_invalid")
    return name, content_type


def attach_saved_file(
    engine,
    identity: WorkspaceContext,
    resource_id: UUID,
    *,
    expected_revision: int,
    title: str,
    file_name: str,
    content_type: str,
    content: bytes,
    category: str = "",
    note: str = "",
    tags: list[str] | None = None,
) -> dict:
    file_name, content_type = validate_resource_file(file_name, content_type, content)
    file_sha256 = hashlib.sha256(content).hexdigest()
    try:
        request = SaveResource(
            expected_revision=expected_revision,
            title=title,
            category=category,
            note=note,
            tags=tags or [],
        )
    except ValidationError:
        raise SavedResourceError("saved_resource_file_invalid") from None
    fields = request.model_dump(exclude={"expected_revision"})
    file_fields = {
        "file_name": file_name,
        "file_content_type": content_type,
        "file_size": len(content),
        "file_sha256": file_sha256,
        "file_bytes": content,
        "file_deleted_at": None,
    }
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        row = session.scalar(
            select(SavedResource).where(*_owned(identity), SavedResource.id == resource_id)
        )
        if row is not None and row.removed_at is not None:
            raise SavedResourceError("saved_resource_not_found")
        revision = row.revision if row else 0
        if row is not None:
            if row.file_name is None and (row.url is not None or row.note):
                raise SavedResourceError("saved_resource_file_target_invalid")
            # Replacing a deleted attachment must preserve any separately saved link and binding.
            fields.update(
                url=row.url,
                origin=row.origin,
                source_id=row.source_id,
                source_version_id=row.source_version_id,
            )
        if (
            row is not None
            and expected_revision == revision - 1
            and all(getattr(row, key) == value for key, value in fields.items())
            and row.file_name == file_name
            and row.file_content_type == content_type
            and row.file_size == len(content)
            and row.file_sha256 == file_sha256
            and row.file_bytes == content
            and row.file_deleted_at is None
        ):
            return _view(row)
        if revision != expected_revision:
            raise SavedResourceError("saved_resource_revision_conflict")
        if revision >= 100000:
            raise SavedResourceError("saved_resource_revision_limit")
        if row is not None and row.file_name is not None and row.file_deleted_at is None:
            raise SavedResourceError("saved_resource_file_already_attached")
        if row is None:
            row = SavedResource(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                id=resource_id,
                revision=1,
                **fields,
                **file_fields,
            )
            session.add(row)
        else:
            for key, value in {**fields, **file_fields}.items():
                setattr(row, key, value)
            row.revision += 1
            row.updated_at = func.now()
        session.flush()
        return _view(row)


def get_saved_file(engine, identity: WorkspaceContext, resource_id: UUID) -> dict | None:
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.scalar(
            select(SavedResource).where(
                *_owned(identity),
                SavedResource.id == resource_id,
                SavedResource.removed_at.is_(None),
                SavedResource.file_bytes.is_not(None),
            )
        )
        if row is None:
            return None
        return {
            "file_name": row.file_name,
            "content_type": row.file_content_type,
            "content": row.file_bytes,
            "sha256": row.file_sha256,
        }


def delete_saved_file(
    engine, identity: WorkspaceContext, resource_id: UUID, expected_revision: int
) -> None:
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        row = session.scalar(
            select(SavedResource).where(*_owned(identity), SavedResource.id == resource_id)
        )
        if row is None or row.removed_at is not None or row.file_name is None:
            raise SavedResourceError("saved_resource_file_not_found")
        if row.file_deleted_at is not None and row.revision == expected_revision + 1:
            return
        if row.revision != expected_revision:
            raise SavedResourceError("saved_resource_revision_conflict")
        if row.file_deleted_at is not None:
            raise SavedResourceError("saved_resource_file_not_found")
        if row.revision >= 100000:
            raise SavedResourceError("saved_resource_revision_limit")
        row.file_bytes = None
        row.file_deleted_at = func.now()
        row.revision += 1
        row.updated_at = func.now()
        session.flush()


def saved_source_versions(engine, identity: WorkspaceContext, versions: set[UUID]) -> set[UUID]:
    if not versions:
        return set()
    with workspace_session(engine, identity, read_only=True) as session:
        return set(
            session.scalars(
                select(SavedResource.source_version_id).where(
                    *_owned(identity),
                    SavedResource.removed_at.is_(None),
                    SavedResource.source_version_id.in_(versions),
                )
            )
        )


def saved_resource_for_url(engine, identity: WorkspaceContext, url: str) -> dict | None:
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.scalar(
            select(SavedResource).where(
                *_owned(identity), SavedResource.removed_at.is_(None), SavedResource.url == url
            )
        )
        return _view(row) if row else None


def bind_saved_source(
    engine,
    identity: WorkspaceContext,
    url: str,
    source_id: UUID,
    source_version_id: UUID,
    *,
    resource_id: UUID | None = None,
    expected_revision: int | None = None,
) -> dict:
    """Attach a published version to an existing link-only bookmark, once, without rebinding."""
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        if not session.scalar(
            select(SourceVersion.id).where(
                SourceVersion.workspace_id == identity.workspace_id,
                SourceVersion.source_id == source_id,
                SourceVersion.id == source_version_id,
                SourceVersion.index_status == "ready",
                SourceVersion.published_at.is_not(None),
            )
        ):
            raise SavedResourceError("saved_resource_source_unavailable")
        row = session.scalar(
            select(SavedResource).where(
                *_owned(identity),
                SavedResource.removed_at.is_(None),
                SavedResource.url == url,
            )
        )
        if row is None:
            raise SavedResourceError("saved_resource_not_found")
        if resource_id is not None and resource_id != row.id:
            raise SavedResourceError("saved_resource_revision_conflict")
        if (row.source_id, row.source_version_id) == (source_id, source_version_id):
            return _view(row)
        if expected_revision is not None and expected_revision != row.revision:
            raise SavedResourceError("saved_resource_revision_conflict")
        if row.source_id is not None or row.source_version_id is not None:
            raise SavedResourceError("saved_resource_source_immutable")
        if row.revision >= 100000:
            raise SavedResourceError("saved_resource_revision_limit")
        row.source_id = source_id
        row.source_version_id = source_version_id
        row.revision += 1
        row.updated_at = func.now()
        session.flush()
        return _view(row)


def _lock(session, identity):
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"saved:{identity.workspace_id}:{identity.actor_id}"},
    )


def save_resource(
    engine, identity: WorkspaceContext, resource_id: UUID, request: SaveResource
) -> dict:
    content = request.model_dump(exclude={"expected_revision"})
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        row = session.scalar(
            select(SavedResource).where(*_owned(identity), SavedResource.id == resource_id)
        )
        if row is not None and row.removed_at is not None:
            raise SavedResourceError("saved_resource_not_found")
        if request.url is None and not request.note and not (row and row.file_name):
            raise SavedResourceError("saved_resource_content_required")
        if row is not None:
            if "origin" not in request.model_fields_set:
                content["origin"] = row.origin
            if row.source_id is not None and row.url != request.url:
                raise SavedResourceError("saved_resource_source_immutable")
            if row.file_name is not None and row.url is None and request.url is not None:
                raise SavedResourceError("saved_resource_file_target_invalid")
        revision = row.revision if row else 0
        if (
            row is not None
            and request.expected_revision == revision - 1
            and all(getattr(row, key) == value for key, value in content.items())
        ):
            return _view(row)
        if revision != request.expected_revision:
            raise SavedResourceError("saved_resource_revision_conflict")
        if revision >= 100000:
            raise SavedResourceError("saved_resource_revision_limit")
        if row is not None and (row.source_id, row.source_version_id) != (
            request.source_id,
            request.source_version_id,
        ):
            raise SavedResourceError("saved_resource_source_immutable")
        if request.source_version_id is not None and not session.scalar(
            select(SourceVersion.id).where(
                SourceVersion.workspace_id == identity.workspace_id,
                SourceVersion.source_id == request.source_id,
                SourceVersion.id == request.source_version_id,
            )
        ):
            raise SavedResourceError("saved_resource_source_unavailable")
        if request.url is not None and session.scalar(
            select(SavedResource.id).where(
                *_owned(identity),
                SavedResource.removed_at.is_(None),
                SavedResource.url == request.url,
                SavedResource.id != resource_id,
            )
        ):
            raise SavedResourceError("saved_resource_duplicate_url")
        if row is None:
            # A composite primary key keeps unseen IDs independent across owners.
            row = SavedResource(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                id=resource_id,
                revision=1,
                **content,
            )
            session.add(row)
        else:
            for key, value in content.items():
                setattr(row, key, value)
            row.revision += 1
            row.updated_at = func.now()
        session.flush()
        return _view(row)


def create_saved_resource(
    engine,
    identity: WorkspaceContext,
    resource_id: UUID,
    request: SaveResource,
    *,
    file_name: str | None = None,
    content_type: str | None = None,
    content: bytes | None = None,
) -> dict:
    """Create one bookmark from link/note metadata and an optional attachment together.

    A single write keeps the two halves consistent: the file is validated before
    the row is inserted, and the URL uniqueness/source binding checks match the
    separate save and attach paths.
    """
    if request.expected_revision != 0:
        raise SavedResourceError("saved_resource_revision_conflict")
    file_fields: dict = {}
    if file_name is not None or content_type is not None or content is not None:
        if file_name is None or content_type is None or content is None:
            raise SavedResourceError("saved_resource_file_invalid")
        file_name, content_type = validate_resource_file(file_name, content_type, content)
        file_fields = {
            "file_name": file_name,
            "file_content_type": content_type,
            "file_size": len(content),
            "file_sha256": hashlib.sha256(content).hexdigest(),
            "file_bytes": content,
            "file_deleted_at": None,
        }
    if request.url is None and not request.note and not file_fields:
        raise SavedResourceError("saved_resource_content_required")
    fields = request.model_dump(exclude={"expected_revision"})
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        existing = session.scalar(
            select(SavedResource).where(*_owned(identity), SavedResource.id == resource_id)
        )
        if existing is not None:
            if (
                existing.removed_at is None
                and existing.revision == 1
                and all(getattr(existing, key) == value for key, value in fields.items())
                and existing.file_name == file_name
                and existing.file_content_type == content_type
                and existing.file_sha256 == file_fields.get("file_sha256")
            ):
                return _view(existing)
            raise SavedResourceError("saved_resource_revision_conflict")
        if request.source_version_id is not None and not session.scalar(
            select(SourceVersion.id).where(
                SourceVersion.workspace_id == identity.workspace_id,
                SourceVersion.source_id == request.source_id,
                SourceVersion.id == request.source_version_id,
            )
        ):
            raise SavedResourceError("saved_resource_source_unavailable")
        if request.url is not None and session.scalar(
            select(SavedResource.id).where(
                *_owned(identity),
                SavedResource.removed_at.is_(None),
                SavedResource.url == request.url,
            )
        ):
            raise SavedResourceError("saved_resource_duplicate_url")
        row = SavedResource(
            workspace_id=identity.workspace_id,
            owner_id=identity.actor_id,
            id=resource_id,
            revision=1,
            **fields,
            **file_fields,
        )
        session.add(row)
        session.flush()
        return _view(row)


def remove_resource(
    engine, identity: WorkspaceContext, resource_id: UUID, expected_revision: int
) -> None:
    delete_saved_resources(engine, identity, [resource_id], expected_revision)


class SavedResourceRemoval(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: UUID
    revision: StrictInt = Field(ge=0, le=100000)
    delete_file: bool = Field(default=False, strict=True)


def delete_saved_resources(
    engine, identity: WorkspaceContext, resource_ids: list[UUID], expected_revision: int
) -> int:
    return remove_saved_selection(
        engine,
        identity,
        [SavedResourceRemoval(id=item, revision=expected_revision) for item in resource_ids],
    )


def remove_saved_selection(
    engine, identity: WorkspaceContext, items: list[SavedResourceRemoval]
) -> int:
    """Validate the whole owner-scoped selection before removing any attachment or bookmark."""
    expected = {item.id: item for item in items}
    if not 1 <= len(items) <= 100 or len(expected) != len(items):
        raise SavedResourceError("saved_resource_filter_invalid")
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        rows = session.scalars(
            select(SavedResource).where(*_owned(identity), SavedResource.id.in_(expected))
        ).all()
        if len(rows) != len(expected):
            raise SavedResourceError("saved_resource_not_found")
        for row in rows:
            item = expected[row.id]
            if row.removed_at is not None and row.revision == item.revision + 1:
                continue
            if row.removed_at is not None or row.revision != item.revision:
                raise SavedResourceError("saved_resource_revision_conflict")
            if row.file_name is not None and row.file_deleted_at is None and not item.delete_file:
                raise SavedResourceError("saved_resource_file_must_be_deleted_first")
        for row in rows:
            if row.removed_at is not None:
                continue
            if row.file_name is not None and row.file_deleted_at is None:
                row.file_bytes = None
                row.file_deleted_at = func.now()
            row.removed_at = func.now()
            row.updated_at = func.now()
            row.revision += 1
        session.flush()
        return len(rows)
