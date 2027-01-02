"""Persist manual learning searches against the role and profile versions used."""

from datetime import datetime

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from cr_core.learning_discovery import normalize_learning_url
from cr_core.learning_pagination import paginate_learning_items
from cr_core.models import LearningResult, SavedResource, UserPreference
from cr_core.tenancy import WorkspaceContext, workspace_session


def latest_learning_results(engine, identity: WorkspaceContext, role_id, context: dict) -> dict:
    with workspace_session(engine, identity, read_only=True) as session:
        rows = session.scalars(
            select(LearningResult).where(
                LearningResult.workspace_id == identity.workspace_id,
                LearningResult.owner_id == identity.actor_id,
                LearningResult.role_id == role_id,
                LearningResult.role_revision == context["role"]["revision"],
                LearningResult.profile_revision == context["profile"]["revision"],
            )
        )
        results = {}
        rows = rows.all()
        urls = {item["url"] for row in rows for item in row.items}
        saved = _saved_versions(session, identity, urls)
        dismissed = _dismissed_urls(session, identity, urls)
        for row in rows:
            visible = [
                item for item in row.items if normalize_learning_url(item["url"]) not in dismissed
            ]
            page_items, pagination = paginate_learning_items(visible)
            results[row.topic] = {
                "provider": "github-public-repositories",
                "role_id": row.role_id,
                "role_revision": row.role_revision,
                "profile_revision": row.profile_revision,
                "topic": row.topic,
                "checked_at": row.checked_at.isoformat(),
                "incomplete": row.incomplete,
                "items": _with_bookmarks(page_items, saved),
                **pagination,
            }
        return results


def save_learning_result(engine, identity: WorkspaceContext, result: dict) -> None:
    with workspace_session(engine, identity) as session:
        store_learning_result(session, identity, result)


def store_learning_result(session: Session, identity: WorkspaceContext, result: dict) -> None:
    page = result.get("_search_page", 1)
    values = {
        "workspace_id": identity.workspace_id,
        "owner_id": identity.actor_id,
        "role_id": result["role_id"],
        "topic": result["topic"],
        "role_revision": result["role_revision"],
        "profile_revision": result["profile_revision"],
        "checked_at": datetime.fromisoformat(result["checked_at"]),
        "incomplete": result["incomplete"],
        "items": result["items"],
        "next_search_page": page + 1 if page < result.get("_search_pages", 1) else 1,
    }
    statement = insert(LearningResult).values(**values)
    incoming = tuple_(
        statement.excluded.role_revision,
        statement.excluded.profile_revision,
        statement.excluded.checked_at,
    )
    stored = tuple_(
        LearningResult.role_revision,
        LearningResult.profile_revision,
        LearningResult.checked_at,
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=["workspace_id", "owner_id", "role_id", "topic"],
            set_={
                "role_revision": statement.excluded.role_revision,
                "profile_revision": statement.excluded.profile_revision,
                "checked_at": statement.excluded.checked_at,
                "incomplete": statement.excluded.incomplete,
                "items": statement.excluded["items"],
                "next_search_page": statement.excluded.next_search_page,
            },
            where=incoming > stored,
        )
    )


def _saved_versions(session, identity: WorkspaceContext, urls: set[str]) -> dict:
    if not urls:
        return {}
    rows = session.execute(
        select(SavedResource.url, SavedResource.id, SavedResource.source_version_id).where(
            SavedResource.workspace_id == identity.workspace_id,
            SavedResource.owner_id == identity.actor_id,
            SavedResource.removed_at.is_(None),
            SavedResource.url.in_(urls),
        )
    )
    return {
        row.url: {"saved_resource_id": row.id, "source_version_id": row.source_version_id}
        for row in rows
    }


def _with_bookmarks(items: list[dict], saved: dict) -> list[dict]:
    return [{**item, "saved": item["url"] in saved, **saved.get(item["url"], {})} for item in items]


def learning_bookmarks(engine, identity: WorkspaceContext, items: list[dict]) -> list[dict]:
    if not items:
        return []
    with workspace_session(engine, identity, read_only=True) as session:
        return _with_bookmarks(
            items, _saved_versions(session, identity, {item["url"] for item in items})
        )


def _dismissed_urls(session, identity: WorkspaceContext, urls: set[str]) -> set[str]:
    if not urls:
        return set()
    preference = session.get(UserPreference, (identity.workspace_id, identity.actor_id))
    dismissed = {url.lower() for url in preference.learning_dismissed_urls} if preference else set()
    return dismissed & {normalize_learning_url(url) for url in urls}
