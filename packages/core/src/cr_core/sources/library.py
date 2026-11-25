"""Owner-scoped, metadata-only source library queries."""

from urllib.parse import urlsplit

from sqlalchemy import func, or_, select

from cr_core.models import Source, SourceVersion
from cr_core.tenancy import WorkspaceContext, workspace_session


class SourceLibraryError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def list_sources(
    engine,
    identity: WorkspaceContext,
    *,
    query: str = "",
    kind: str | None = None,
    access_scope: str = "all",
    status: str = "active",
    sort: str = "updated_desc",
    limit: int = 25,
    offset: int = 0,
) -> dict:
    kinds = {"jd", "personal_file", "web", "paper", "repository"}
    if (
        len(query) > 160
        or kind not in {None, *kinds}
        or access_scope not in {"all", "private", "workspace"}
        or status not in {"active", "disabled", "all"}
        or sort not in {"updated_desc", "name_asc", "name_desc"}
        or not 1 <= limit <= 100
        or not 0 <= offset <= 10000
    ):
        raise SourceLibraryError("source_filter_invalid")

    filters = [
        Source.workspace_id == identity.workspace_id,
        Source.status != "deleted",
        or_(Source.access_scope == "workspace", Source.owner_id == identity.actor_id),
    ]
    if kind:
        filters.append(Source.kind == kind)
    if access_scope != "all":
        filters.append(Source.access_scope == access_scope)
    if status != "all":
        filters.append(Source.status == status)
    if query.strip():
        filters.append(Source.canonical_uri.icontains(query.strip(), autoescape=True))

    ordering = {
        "updated_desc": (Source.updated_at.desc(), Source.id),
        "name_asc": (Source.canonical_uri.asc().nulls_last(), Source.id),
        "name_desc": (Source.canonical_uri.desc().nulls_last(), Source.id),
    }[sort]
    with workspace_session(engine, identity, read_only=True) as session:
        total = session.scalar(select(func.count()).select_from(Source).where(*filters))
        rows = session.execute(
            select(Source, SourceVersion)
            .outerjoin(
                SourceVersion,
                (SourceVersion.workspace_id == Source.workspace_id)
                & (SourceVersion.id == Source.active_version_id),
            )
            .where(*filters)
            .order_by(*ordering)
            .limit(limit)
            .offset(offset)
        ).all()
        kind_counts = session.execute(
            select(Source.kind, func.count())
            .where(
                Source.workspace_id == identity.workspace_id,
                Source.status != "deleted",
                or_(Source.access_scope == "workspace", Source.owner_id == identity.actor_id),
            )
            .group_by(Source.kind)
            .order_by(Source.kind)
        ).all()

    items = []
    for source, version in rows:
        uri = source.canonical_uri or ""
        # URL query parameters and credentials are not catalog metadata.
        try:
            parsed = urlsplit(uri)
            display_name = (parsed.fragment or parsed.path).rstrip("/").rsplit("/", 1)[-1]
            url = (
                parsed._replace(query="", fragment="").geturl()
                if parsed.scheme in {"http", "https"}
                and parsed.hostname
                and parsed.username is None
                and parsed.password is None
                else None
            )
        except ValueError:
            display_name, url = "", None
        items.append(
            {
                "id": str(source.id),
                "display_name": display_name[:240] or "未命名资料",
                "kind": source.kind,
                "url": url,
                "access_scope": source.access_scope,
                "status": source.status,
                "updated_at": source.updated_at.isoformat(),
                "active_version": (
                    {
                        "id": str(version.id),
                        "index_status": version.index_status,
                        "fetched_at": version.fetched_at.isoformat(),
                        "published_at": version.published_at.isoformat()
                        if version.published_at
                        else None,
                        "commit_sha": version.commit_sha,
                    }
                    if version
                    else None
                ),
            }
        )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "kinds": [{"kind": name, "count": count} for name, count in kind_counts],
    }
