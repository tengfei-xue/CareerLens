"""Bounded automatic GitHub learning discovery for explicitly opted-in owners."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func

from cr_core.learning_discovery import (
    LearningDiscoveryError,
    discovery_topics,
    learning_search_page,
    normalize_learning_url,
    search_learning_repositories,
)
from cr_core.learning_pagination import paginate_learning_items
from cr_core.learning_results import save_learning_result
from cr_core.models import LearningRefresh, UserPreference
from cr_core.preferences import PreferenceConflict, _locked_preferences
from cr_core.preparation import PreparationError, get_role_preparation_context
from cr_core.roles import list_roles
from cr_core.saved_resources import active_saved_urls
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


def _context(engine, identity, *, role_id=None, topic=None):
    roles = list_roles(engine, identity)
    if not roles:
        return None
    for role in roles:
        if role_id is not None and str(role["id"]) != str(role_id):
            continue
        try:
            current = get_role_preparation_context(engine, identity, role["id"])
        except PreparationError as exc:
            if exc.code == "role_not_found":
                continue
            if exc.code == "profile_not_found":
                return None
            raise
        topics = discovery_topics(current)
        if topics and (topic is None or topic in topics):
            return {
                "role_id": str(current["role"]["id"]),
                "role_revision": current["role"]["revision"],
                "profile_revision": current["profile"]["revision"],
                "topic": topic if topic is not None else topics[0],
            }
    return None


def refresh_context_status(engine, identity, *, role_id=None, topic=None) -> str:
    roles = list_roles(engine, identity)
    if not roles:
        return "role_missing"
    for role in roles:
        if role_id is not None and str(role["id"]) != str(role_id):
            continue
        try:
            current = get_role_preparation_context(engine, identity, role["id"])
        except PreparationError as exc:
            if exc.code == "role_not_found":
                continue
            if exc.code == "profile_not_found":
                return "profile_missing"
            raise
        topics = discovery_topics(current)
        if topics and (topic is None or topic in topics):
            return "available"
    return "topic_missing"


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
            search_page = found.pop("_search_page", 1)
            search_pages = found.pop("_search_pages", 1)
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
            previous = row.result
            same_topic = previous and all(
                previous[key] == result[key] for key in ("role_id", "topic")
            )
            urls = {item["url"].casefold() for item in previous["items"]} if same_topic else set()
            new_urls = [
                item["url"].lower()
                for item in result["items"]
                if same_topic and item["url"].lower() not in urls
            ]
            row.new_count = len(new_urls)
            row.result = {
                **result,
                "new_urls": new_urls,
                "_search_page": search_page,
                "_search_pages": search_pages,
            }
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
        saved = active_saved_urls(engine, identity, [item["url"] for item in page_items])
        result["items"] = [{**item, "saved": item["url"] in saved} for item in page_items]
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
    """Re-run discovery against the owner's current role and persist the result.

    Unlike the automatic scheduler this is an explicit user action: it always
    calls the provider for the current context instead of replaying the last
    stored result, and it writes the fresh result back so the automatic feed
    reflects the newly found material.
    """
    context = _context(engine, identity, role_id=role_id, topic=topic)
    failed = False
    found = None
    requested_page = 1
    search_page = 1
    search_pages = 1
    if context is not None:
        with workspace_session(engine, identity, read_only=True) as session:
            previous_row = session.get(LearningRefresh, _key(identity))
            previous = previous_row.result if previous_row is not None else None
        if previous and all(previous.get(key) == context[key] for key in ("role_id", "topic")):
            requested_page = int(previous.get("_search_page", 1))
            previous_pages = max(1, int(previous.get("_search_pages", 1)))
            if requested_page >= previous_pages:
                requested_page = 1
            else:
                requested_page += 1
        try:
            with learning_search_page(requested_page):
                found = search_learning_repositories(context["topic"])
            failed = found["incomplete"]
            search_page = found.pop("_search_page", requested_page)
            search_pages = found.pop("_search_pages", 1)
        except LearningDiscoveryError:
            failed = True
    with workspace_session(engine, identity) as session:
        pref = _locked_preferences(session, identity)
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
        now = session.scalar(func.now())
        if row is None:
            row = LearningRefresh(workspace_id=identity.workspace_id, owner_id=identity.actor_id)
            session.add(row)
        row.claim_id = None
        row.failed = failed
        row.next_due_at = now + (RETRY_INTERVAL if failed else REFRESH_INTERVAL)
        result = None
        if found is not None and not failed:
            payload = {**found, **context}
            previous = row.result
            same_topic = previous and all(
                previous[key] == payload[key] for key in ("role_id", "topic")
            )
            urls = {item["url"].casefold() for item in previous["items"]} if same_topic else set()
            new_urls = [
                item["url"].lower()
                for item in payload["items"]
                if same_topic and item["url"].lower() not in urls
            ]
            row.new_count = len(new_urls)
            row.result = {
                **payload,
                "new_urls": new_urls,
                "_search_page": search_page,
                "_search_pages": search_pages,
            }
            result = dict(payload)
    if result is None:
        return {"status": "unavailable", "result": None, "new_count": 0}
    save_learning_result(engine, identity, result)
    new_urls = result.pop("new_urls", None)
    dismissed = dismissed_learning_urls(engine, identity)
    items = visible_learning_items(result["items"], dismissed)
    count = sum(url not in dismissed for url in new_urls) if new_urls is not None else len(items)
    page_items, pagination = paginate_learning_items(items, page=page, page_size=page_size)
    saved = active_saved_urls(engine, identity, [item["url"] for item in page_items])
    result["items"] = [{**item, "saved": item["url"] in saved} for item in page_items]
    result.update(pagination)
    return {"status": "ready", "result": result, "new_count": count}
