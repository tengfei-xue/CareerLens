"""Bounded automatic GitHub learning discovery for explicitly opted-in owners."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select

from cr_core.learning_discovery import (
    LearningDiscoveryError,
    discovery_topics,
    learning_search_page,
    normalize_learning_url,
    search_learning_repositories,
)
from cr_core.learning_pagination import paginate_learning_items
from cr_core.learning_results import learning_bookmarks, store_learning_result
from cr_core.models import LearningRefresh, LearningResult, UserPreference
from cr_core.preferences import PreferenceConflict, _locked_preferences
from cr_core.preparation import PreparationError, get_role_preparation_context
from cr_core.roles import list_roles
from cr_core.tenancy import workspace_session

SCAN_INTERVAL = timedelta(minutes=5)
RETRY_INTERVAL = timedelta(hours=1)
REFRESH_INTERVAL = timedelta(days=1)


def _key(identity):
    return identity.workspace_id, identity.actor_id


def dismissed_learning_urls(engine, identity):
    with workspace_session(engine, identity, read_only=True) as session:
        row = session.get(UserPreference, _key(identity))
        return set(row.learning_dismissed_urls) if row else set()


def set_learning_dismissal(engine, identity, url, dismissed):
    url = normalize_learning_url(url)
    with workspace_session(engine, identity) as session:
        row = _locked_preferences(session, identity)
        urls = set(row.learning_dismissed_urls) if row else set()
        if dismissed == (url in urls):
            return
        if dismissed:
            if len(urls) >= 1000:
                raise LearningDiscoveryError("learning_dismissal_limit")
            urls.add(url)
        else:
            urls.remove(url)
        if row is None:
            row = UserPreference(
                workspace_id=identity.workspace_id,
                owner_id=identity.actor_id,
                revision=1,
                time_budget_seconds=600,
                timezone="Asia/Shanghai",
            )
            session.add(row)
        else:
            if row.revision >= 100001:
                raise PreferenceConflict("preferences_revision_conflict")
            row.revision += 1
            row.updated_at = func.now()
        row.learning_dismissed_urls = sorted(urls)


def visible_learning_items(items, dismissed):
    return [item for item in items if normalize_learning_url(item["url"]) not in dismissed]


def refresh_due(engine, identity):
    with workspace_session(engine, identity, read_only=True) as session:
        pref = session.get(UserPreference, _key(identity))
        if pref is None or not pref.learning_auto_enabled:
            return False
        row = session.get(LearningRefresh, _key(identity))
        return row is None or row.next_due_at <= session.scalar(func.now())


def _resolve_context(engine, identity, *, role_id=None, topic=None) -> tuple[str, dict | None]:
    ids = (
        [role_id] if role_id is not None else [role["id"] for role in list_roles(engine, identity)]
    )
    found_role = False
    for selected_id in ids:
        try:
            current = get_role_preparation_context(engine, identity, selected_id)
        except PreparationError as exc:
            if exc.code == "role_not_found":
                continue
            if exc.code == "profile_not_found":
                return "profile_missing", None
            raise
        found_role = True
        topics = discovery_topics(current)
        if topics and (topic is None or topic in topics):
            return "available", {
                "role_id": str(current["role"]["id"]),
                "role_revision": current["role"]["revision"],
                "profile_revision": current["profile"]["revision"],
                "topic": topic if topic is not None else topics[0],
            }
    return ("topic_missing" if found_role else "role_missing"), None


def _context(engine, identity, *, role_id=None, topic=None):
    return _resolve_context(engine, identity, role_id=role_id, topic=topic)[1]


def refresh_context_status(engine, identity, *, role_id=None, topic=None) -> str:
    return _resolve_context(engine, identity, role_id=role_id, topic=topic)[0]


def refresh_context_available(engine, identity) -> bool:
    """Explicit refresh only works when a role, a saved profile and a topic all exist."""
    return refresh_context_status(engine, identity) == "available"


def _claim(engine, identity):
    with workspace_session(engine, identity) as session:
        pref = _locked_preferences(session, identity)
        if pref is None or not pref.learning_auto_enabled:
            return None
        now = session.scalar(func.now())
        row = session.get(LearningRefresh, _key(identity))
        if row is not None and row.next_due_at > now:
            return None
        if row is None:
            row = LearningRefresh(workspace_id=identity.workspace_id, owner_id=identity.actor_id)
            session.add(row)
        row.next_due_at = now + SCAN_INTERVAL
        row.claim_id = uuid4()
        return row.claim_id


def _new_urls(items: list[dict], previous: list[dict] | None) -> list[str]:
    if previous is None:
        return []
    known = {normalize_learning_url(item["url"]) for item in previous}
    urls = [normalize_learning_url(item["url"]) for item in items]
    return [url for url in urls if url not in known]


def _store_result(row: LearningRefresh, result: dict) -> None:
    previous = row.result
    same_context = previous and all(
        previous[key] == result[key]
        for key in ("role_id", "topic", "role_revision", "profile_revision")
    )
    new_urls = _new_urls(result["items"], previous["items"] if same_context else None)
    row.new_count = len(new_urls)
    row.result = {**result, "new_urls": new_urls}


def refresh(engine, identity):
    claim_id = _claim(engine, identity)
    if claim_id is None:
        return "skipped"
    context = _context(engine, identity)
    result = None
    failed = False
    if context:
        try:
            found = search_learning_repositories(context["topic"])
            failed = found["incomplete"]
            found.pop("_search_page", None)
            found.pop("_search_pages", None)
            if not failed:
                result = {**found, **context}
        except LearningDiscoveryError:
            failed = True
    if context != _context(engine, identity):
        context, result, failed = None, None, False
    with workspace_session(engine, identity) as session:
        pref = _locked_preferences(session, identity)
        row = session.get(LearningRefresh, _key(identity)) if pref else None
        now = session.scalar(func.now()) if row else None
        if (
            not row
            or not pref.learning_auto_enabled
            or row.claim_id != claim_id
            or row.next_due_at <= now
        ):
            return "skipped"
        row.claim_id = None
        row.failed = failed
        row.next_due_at = now + (
            RETRY_INTERVAL if failed else REFRESH_INTERVAL if result else SCAN_INTERVAL
        )
        if result is not None:
            _store_result(row, result)
        return "unavailable" if failed else "ready" if result else "waiting"


def read_refresh(engine, identity, *, page: int = 1, page_size: int = 8):
    with workspace_session(engine, identity, read_only=True) as session:
        pref = session.get(UserPreference, _key(identity))
        if pref is None or not pref.learning_auto_enabled:
            return {"status": "disabled", "result": None, "new_count": 0}
        row = session.get(LearningRefresh, _key(identity))
        if row is None:
            return {"status": "waiting", "result": None, "new_count": 0}
        dismissed = set(pref.learning_dismissed_urls)
        result, failed, count = (
            row.result,
            row.failed,
            row.new_count if pref.learning_notify_new else 0,
        )
    if result:
        context = _context(engine, identity)
        if context is None or any(result[key] != value for key, value in context.items()):
            result, count = None, 0
    if result:
        result = dict(result)
        new_urls = result.pop("new_urls", None)
        result.pop("_search_page", None)
        result.pop("_search_pages", None)
        items = visible_learning_items(result["items"], dismissed)
        if count and dismissed:
            if new_urls is not None:
                count = sum(url not in dismissed for url in new_urls)
            else:
                count = max(0, count - (len(result["items"]) - len(items)))
        page_items, pagination = paginate_learning_items(items, page=page, page_size=page_size)
        result["items"] = learning_bookmarks(engine, identity, page_items)
        result.update(pagination)
    status = "unavailable" if failed else "ready" if result else "waiting"
    return {"status": status, "result": result, "new_count": count}


def refresh_learning_now(
    engine,
    identity,
    *,
    role_id=None,
    topic=None,
    page: int = 1,
    page_size: int = 8,
):
    """Search the selected role/topic and commit its cursor with its latest results."""
    context = _context(engine, identity, role_id=role_id, topic=topic)
    waiting = {"status": "waiting", "result": None, "new_count": 0}
    if context is None:
        return waiting
    with workspace_session(engine, identity, read_only=True) as session:
        previous = session.execute(
            select(LearningResult.next_search_page, LearningResult.items).where(
                LearningResult.workspace_id == identity.workspace_id,
                LearningResult.owner_id == identity.actor_id,
                LearningResult.role_id == context["role_id"],
                LearningResult.topic == context["topic"],
                LearningResult.role_revision == context["role_revision"],
                LearningResult.profile_revision == context["profile_revision"],
            )
        ).one_or_none()
    requested_page = previous.next_search_page if previous else 1
    try:
        with learning_search_page(requested_page):
            found = search_learning_repositories(context["topic"])
    except LearningDiscoveryError:
        found = None
    if context != _context(engine, identity, role_id=role_id, topic=topic):
        return waiting
    if not found or found["incomplete"]:
        return {"status": "unavailable", "result": None, "new_count": 0}
    # A filtered search must not replace another role's scheduled feed, claim or due time.
    update_feed = (role_id is None and topic is None) or context == _context(engine, identity)
    result = {**found, **context}
    result.setdefault("_search_page", requested_page)
    with workspace_session(engine, identity) as session:
        pref = _locked_preferences(session, identity)
        dismissed = set(pref.learning_dismissed_urls) if pref else set()
        store_learning_result(session, identity, result)
        result.pop("_search_page", None)
        result.pop("_search_pages", None)
        if update_feed:
            if pref is None:
                pref = UserPreference(
                    workspace_id=identity.workspace_id,
                    owner_id=identity.actor_id,
                    revision=1,
                    time_budget_seconds=600,
                    timezone="Asia/Shanghai",
                )
                session.add(pref)
            row = session.get(LearningRefresh, _key(identity))
            if row is None:
                row = LearningRefresh(
                    workspace_id=identity.workspace_id, owner_id=identity.actor_id
                )
                session.add(row)
            row.claim_id = None
            row.failed = False
            row.next_due_at = func.now() + REFRESH_INTERVAL
            _store_result(row, result)
    new_urls = _new_urls(result["items"], previous.items if previous else None)
    items = visible_learning_items(result["items"], dismissed)
    page_items, pagination = paginate_learning_items(items, page=page, page_size=page_size)
    count = sum(url not in dismissed for url in new_urls)
    result["items"] = learning_bookmarks(engine, identity, page_items)
    result.update(pagination)
    return {"status": "ready", "result": result, "new_count": count}
