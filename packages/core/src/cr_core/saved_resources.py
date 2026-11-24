"""Personal bookmarks and notes; saving metadata never fetches external content."""

import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import Text, cast, func, or_, select, text

from cr_core.models import SavedResource, SourceVersion
from cr_core.tenancy import WorkspaceContext, workspace_session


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

    @model_validator(mode="after")
    def require_content(self):
        if not self.title or (self.url is None and not self.note):
            raise ValueError("a title and either a URL or a note are required")
        if (self.source_id is None) != (self.source_version_id is None):
            raise ValueError("source and version must be supplied together")
        if self.source_id is not None and self.url is None:
            raise ValueError("a source bookmark requires a URL")
        return self


def _view(row: SavedResource) -> dict:
    return {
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
            "created_at",
            "updated_at",
        )
    }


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
    tag: str | None = None,
    limit: int = 25,
    offset: int = 0,
) -> dict:
    if not 1 <= limit <= 100 or not 0 <= offset <= 10000 or len(query) > 160:
        raise SavedResourceError("saved_resource_filter_invalid")
    if (
        kind not in {None, "link", "note"}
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
                            cast(SavedResource.tags, Text),
                        )
                    )
                )
            )
        if category is not None:
            filters.append(SavedResource.category == category)
        if kind is not None:
            filters.append(
                SavedResource.url.is_(None) if kind == "note" else SavedResource.url.is_not(None)
            )
        if tag is not None:
            filters.append(SavedResource.tags.contains([tag.strip()]))
        total = session.scalar(select(func.count()).select_from(SavedResource).where(*filters))
        rows = session.scalars(
            select(SavedResource)
            .where(*filters)
            .order_by(SavedResource.updated_at.desc(), SavedResource.id)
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


def active_saved_urls(engine, identity: WorkspaceContext, urls: list[str]) -> set[str]:
    if not urls:
        return set()
    with workspace_session(engine, identity, read_only=True) as session:
        return set(
            session.scalars(
                select(SavedResource.url).where(
                    *_owned(identity),
                    SavedResource.removed_at.is_(None),
                    SavedResource.url.in_(urls),
                )
            )
        )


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


def remove_resource(
    engine, identity: WorkspaceContext, resource_id: UUID, expected_revision: int
) -> None:
    with workspace_session(engine, identity) as session:
        _lock(session, identity)
        row = session.scalar(
            select(SavedResource).where(*_owned(identity), SavedResource.id == resource_id)
        )
        if row is None:
            raise SavedResourceError("saved_resource_not_found")
        if row.removed_at is not None and row.revision == expected_revision + 1:
            return
        if row.removed_at is not None or row.revision != expected_revision:
            raise SavedResourceError("saved_resource_revision_conflict")
        row.removed_at = func.now()
        row.updated_at = func.now()
        row.revision += 1
        session.flush()
