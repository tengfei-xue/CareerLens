"""Bounded automatic GitHub learning discovery for explicitly opted-in owners."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func

from cr_core.learning_discovery import (
    LearningDiscoveryError,
    discovery_topics,
    search_learning_repositories,
)
from cr_core.models import LearningRefresh, UserPreference
from cr_core.preferences import _locked_preferences
from cr_core.preparation import PreparationError, get_role_preparation_context
from cr_core.roles import list_roles
from cr_core.saved_resources import active_saved_urls
from cr_core.tenancy import workspace_session

SCAN_INTERVAL = timedelta(minutes=5)
RETRY_INTERVAL = timedelta(hours=1)
REFRESH_INTERVAL = timedelta(days=1)


def _key(identity):
    return identity.workspace_id, identity.actor_id


def refresh_due(engine, identity):
    with workspace_session(engine, identity, read_only=True) as session:
        pref = session.get(UserPreference, _key(identity))
        if pref is None or not pref.learning_auto_enabled:
            return False
        row = session.get(LearningRefresh, _key(identity))
        return row is None or row.next_due_at <= session.scalar(func.now())


def _context(engine, identity):
    roles = list_roles(engine, identity)
    if not roles:
        return None
    try:
        current = get_role_preparation_context(engine, identity, roles[0]["id"])
    except PreparationError as exc:
        if exc.code not in {"role_not_found", "profile_not_found"}:
            raise
        return None
    topics = discovery_topics(current)
    if not topics:
        return None
    return {
        "role_id": str(current["role"]["id"]),
        "role_revision": current["role"]["revision"],
        "profile_revision": current["profile"]["revision"],
        "topic": topics[0],
    }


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
            row.new_count = (
                sum(item["url"].casefold() not in urls for item in result["items"])
                if same_topic
                else 0
            )
            row.result = result
        return "unavailable" if failed else "ready" if result else "waiting"


def read_refresh(engine, identity):
    with workspace_session(engine, identity, read_only=True) as session:
        pref = session.get(UserPreference, _key(identity))
        if pref is None or not pref.learning_auto_enabled:
            return {"status": "disabled", "result": None, "new_count": 0}
        row = session.get(LearningRefresh, _key(identity))
        if row is None:
            return {"status": "waiting", "result": None, "new_count": 0}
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
        saved = active_saved_urls(engine, identity, [item["url"] for item in result["items"]])
        result = {
            **result,
            "items": [{**item, "saved": item["url"] in saved} for item in result["items"]],
        }
    status = "unavailable" if failed else "ready" if result else "waiting"
    return {"status": status, "result": result, "new_count": count}
