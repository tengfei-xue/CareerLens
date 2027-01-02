from datetime import UTC, datetime
from uuid import uuid4

import pytest
from cr_core import learning_refresh
from cr_core.learning_discovery import (
    _SEARCH_PAGE_CONTEXT,
    LearningDiscoveryError,
    normalize_learning_url,
)
from cr_core.learning_results import latest_learning_results
from cr_core.preferences import SavePreferences, save_preferences
from cr_core.preparation import get_role_preparation_context
from cr_core.profile import ReplaceProfile, replace_profile
from cr_core.roles import save_role
from sqlalchemy import text
from test_database import db as db
from test_roles import new_identity, role_request


def test_learning_refresh_preferences_require_opt_in():
    value = SavePreferences(
        expected_revision=0,
        time_budget_seconds=600,
        timezone="UTC",
        learning_updates={"enabled": True, "notify_new": True},
    )
    assert value.learning_updates.enabled and value.learning_updates.notify_new


def test_normalize_learning_url_accepts_common_variants_and_rejects_foreign_parts():
    assert (
        normalize_learning_url("https://github.com/Example/Repo")
        == "https://github.com/example/repo"
    )
    assert (
        normalize_learning_url("https://github.com/Example/Repo/")
        == "https://github.com/example/repo"
    )
    assert (
        normalize_learning_url("https://github.com/Example/Repo.git")
        == "https://github.com/example/repo"
    )
    for invalid in (
        "https://github.com/example/repo?token=x",
        "https://github.com/example/repo#readme",
        "https://gitlab.com/example/repo",
        "https://github.com/example/repo/extra",
    ):
        with pytest.raises(LearningDiscoveryError):
            normalize_learning_url(invalid)
    with pytest.raises(ValueError):
        SavePreferences(
            expected_revision=0,
            time_budget_seconds=600,
            timezone="UTC",
            learning_updates={"enabled": False, "notify_new": True},
        )


@pytest.mark.integration
def test_automatic_learning_claim_replay_and_failure(db, monkeypatch):
    owner, other = new_identity(db), new_identity(db)
    assert learning_refresh.read_refresh(db.app, owner)["status"] == "disabled"
    assert not learning_refresh.refresh_due(db.app, owner)

    def prefs(revision, enabled=True):
        return save_preferences(
            db.app,
            owner,
            SavePreferences(
                expected_revision=revision,
                time_budget_seconds=600,
                timezone="UTC",
                learning_updates={"enabled": enabled, "notify_new": enabled},
            ),
        )

    prefs(0)
    assert learning_refresh.refresh_due(db.app, owner)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "API 工作经历"}},
        ),
    )
    role = save_role(
        db.app,
        owner,
        role_request(uuid4(), 0).model_copy(
            update={"description": "FastAPI 持久化服务经验"},
        ),
    )
    calls = []
    items = ["example/first"]

    def search(topic):
        calls.append(topic)
        assert not learning_refresh.refresh_due(db.app, owner)
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": datetime.now(UTC).isoformat(),
            "incomplete": False,
            "items": [
                {
                    "title": i,
                    "url": "https://github.com/" + i,
                    "description": "",
                    "language": None,
                    "updated_at": datetime.now(UTC).isoformat(),
                }
                for i in items
            ],
        }

    def due_again():
        with db.owner.begin() as connection:
            connection.execute(text("UPDATE learning_refreshes SET next_due_at=now()"))

    monkeypatch.setattr(learning_refresh, "search_learning_repositories", search)
    assert learning_refresh.refresh(db.app, owner) == "ready"
    first = learning_refresh.read_refresh(db.app, owner)
    assert first["result"]["role_id"] == str(role["id"]) and first["new_count"] == 0
    assert learning_refresh.refresh(db.app, owner) == "skipped" and calls == ["FastAPI"]
    assert learning_refresh.read_refresh(db.app, other)["result"] is None
    items.append("example/second")
    due_again()
    assert learning_refresh.refresh(db.app, owner) == "ready"
    assert learning_refresh.read_refresh(db.app, owner)["new_count"] == 1
    paged = learning_refresh.read_refresh(db.app, owner, page=2, page_size=1)
    assert [item["title"] for item in paged["result"]["items"]] == ["example/second"]
    assert {key: paged["result"][key] for key in ("page", "page_size", "total", "total_pages")} == {
        "page": 2,
        "page_size": 1,
        "total": 2,
        "total_pages": 2,
    }
    second_url = "https://github.com/EXAMPLE/second"
    learning_refresh.set_learning_dismissal(db.app, owner, second_url, True)
    learning_refresh.set_learning_dismissal(db.app, owner, second_url, True)
    hidden = learning_refresh.read_refresh(db.app, owner)
    assert [item["title"] for item in hidden["result"]["items"]] == ["example/first"]
    assert hidden["new_count"] == 0
    assert learning_refresh.dismissed_learning_urls(db.app, other) == set()
    learning_refresh.set_learning_dismissal(db.app, owner, second_url, False)
    assert learning_refresh.read_refresh(db.app, owner)["new_count"] == 1

    def fails(_):
        raise LearningDiscoveryError("learning_search_rate_limited")

    monkeypatch.setattr(learning_refresh, "search_learning_repositories", fails)
    due_again()
    assert learning_refresh.refresh(db.app, owner) == "unavailable"
    retained = learning_refresh.read_refresh(db.app, owner)
    assert retained["status"] == "unavailable" and len(retained["result"]["items"]) == 2
    prefs(3, False)
    assert learning_refresh.read_refresh(db.app, owner) == {
        "status": "disabled",
        "result": None,
        "new_count": 0,
    }


@pytest.mark.integration
def test_refresh_learning_now_re_searches_current_context(db, monkeypatch):
    owner = new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "API 工作经历"}},
        ),
    )
    role = save_role(
        db.app,
        owner,
        role_request(uuid4(), 0).model_copy(
            update={"description": "FastAPI 持久化服务经验"},
        ),
    )
    calls = []

    def search(topic):
        calls.append((topic, _SEARCH_PAGE_CONTEXT.get()))
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": datetime.now(UTC).isoformat(),
            "incomplete": False,
            "_search_pages": 3,
            "items": [
                {
                    "title": "example/first",
                    "url": "https://github.com/example/first",
                    "description": "",
                    "language": None,
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            ],
        }

    monkeypatch.setattr(learning_refresh, "search_learning_repositories", search)
    outcome = learning_refresh.refresh_learning_now(db.app, owner)
    assert outcome["new_count"] == 0
    assert outcome["status"] == "ready"
    assert calls == [("FastAPI", 1)]
    assert outcome["result"]["role_id"] == str(role["id"])
    assert [item["title"] for item in outcome["result"]["items"]] == ["example/first"]
    context = get_role_preparation_context(db.app, owner, role["id"])
    stored = latest_learning_results(db.app, owner, role["id"], context)
    assert [item["title"] for item in stored["FastAPI"]["items"]] == ["example/first"]

    assert learning_refresh.refresh_learning_now(db.app, owner)["new_count"] == 0
    assert calls[-1] == ("FastAPI", 2)
    assert {
        key: outcome["result"][key] for key in ("page", "page_size", "total", "total_pages")
    } == {
        "page": 1,
        "page_size": 8,
        "total": 1,
        "total_pages": 1,
    }

    def fails(_):
        raise LearningDiscoveryError("learning_search_rate_limited")

    monkeypatch.setattr(learning_refresh, "search_learning_repositories", fails)
    assert learning_refresh.refresh_learning_now(db.app, owner)["status"] == "unavailable"

    save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=1,
            time_budget_seconds=600,
            timezone="UTC",
            learning_updates={"enabled": True, "notify_new": True},
        ),
    )
    monkeypatch.setattr(learning_refresh, "search_learning_repositories", search)
    learning_refresh.refresh_learning_now(db.app, owner)
    assert learning_refresh.read_refresh(db.app, owner)["status"] == "ready"


def test_manual_refresh_discards_results_if_preparation_context_changes(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    contexts = iter(
        [
            {"role_id": "one", "topic": "Python", "role_revision": 1, "profile_revision": 1},
            {"role_id": "one", "topic": "Python", "role_revision": 1, "profile_revision": 2},
        ]
    )
    monkeypatch.setattr(learning_refresh, "_context", lambda *args, **kwargs: next(contexts))

    def session(engine, identity, *, read_only):
        assert read_only
        return nullcontext(
            SimpleNamespace(execute=lambda *_: SimpleNamespace(one_or_none=lambda: None))
        )

    monkeypatch.setattr(learning_refresh, "workspace_session", session)
    monkeypatch.setattr(
        learning_refresh,
        "search_learning_repositories",
        lambda topic: {"incomplete": False, "items": []},
    )
    identity = SimpleNamespace(workspace_id=uuid4(), actor_id=uuid4())
    assert learning_refresh.refresh_learning_now(None, identity) == {
        "status": "waiting",
        "result": None,
        "new_count": 0,
    }


@pytest.mark.integration
def test_filtered_refresh_preserves_automatic_recommendations_and_rolls_back_on_write_failure(
    db, monkeypatch
):
    owner = new_identity(db)
    replace_profile(
        db.app,
        owner,
        ReplaceProfile(
            request_id=uuid4(),
            expected_revision=0,
            content={"basics": {"summary": "API"}},
        ),
    )
    role = save_role(
        db.app, owner, role_request(uuid4(), 0).model_copy(update={"description": "FastAPI Redis"})
    )
    save_preferences(
        db.app,
        owner,
        SavePreferences(
            expected_revision=0,
            time_budget_seconds=600,
            timezone="UTC",
            learning_updates={"enabled": True, "notify_new": True},
        ),
    )
    calls = []

    def search(topic):
        calls.append((topic, _SEARCH_PAGE_CONTEXT.get()))
        return {
            "provider": "github-public-repositories",
            "topic": topic,
            "checked_at": datetime.now(UTC).isoformat(),
            "incomplete": False,
            "items": [],
            "_search_pages": 3,
        }

    monkeypatch.setattr(learning_refresh, "search_learning_repositories", search)
    assert learning_refresh.refresh(db.app, owner) == "ready"
    baseline = learning_refresh.read_refresh(db.app, owner)
    other = next(topic for topic in ("FastAPI", "Redis") if topic != baseline["result"]["topic"])
    manual = learning_refresh.refresh_learning_now(db.app, owner, topic=other)
    assert manual["result"]["topic"] == other
    assert learning_refresh.read_refresh(db.app, owner) == baseline
    context = get_role_preparation_context(db.app, owner, role["id"])
    assert other in latest_learning_results(db.app, owner, role["id"], context)

    learning_refresh.refresh_learning_now(db.app, owner, role_id=role["id"], topic=other)
    assert calls[-2:] == [(other, 1), (other, 2)]

    def fail(*args):
        raise RuntimeError("write failed")

    monkeypatch.setattr(learning_refresh, "_store_result", fail)
    with pytest.raises(RuntimeError, match="write failed"):
        learning_refresh.refresh_learning_now(db.app, owner)
    assert learning_refresh.read_refresh(db.app, owner) == baseline
    assert list(latest_learning_results(db.app, owner, role["id"], context)) == [other]
