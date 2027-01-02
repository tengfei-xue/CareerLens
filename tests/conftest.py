import os
from uuid import UUID

import pytest
from ci_environment import expose_database_test_environment
from cr_api import main
from cr_api.auth_sessions import AuthSession, AuthSessions
from cr_core.tenancy import WorkspaceContext

SYNTHETIC_SESSION_TOKEN = "t" * 43
SYNTHETIC_IDENTITY = WorkspaceContext(UUID(int=1), UUID(int=2))

expose_database_test_environment(os.environ)
# Tests must not inherit a developer's .env chat model or endpoint choices via
# modules that bound get_settings at import time. An explicit process
# environment variable still wins because setdefault never overwrites it.
os.environ.setdefault("chat_provider", "qiniu")
os.environ.setdefault("chat_model", "")
os.environ.setdefault("chat_base_url", "")
os.environ.setdefault("chat_api_key", "")
# Live tests supply their own explicit credentials. A missing process variable
# would let an offline test (or a child worker) fall back to the developer .env.
for name in (
    "embedding_provider",
    "embedding_base_url",
    "embedding_model",
    "embedding_dimension",
    "embedding_api_key",
    "embedding_proxy",
    "research_model_dir",
):
    os.environ.setdefault(name, "")


@pytest.fixture(autouse=True)
def synthetic_browser_session(monkeypatch):
    """Authenticate only the explicit synthetic cookie; real tokens still use Redis."""
    original_get_session = AuthSessions.get_session
    original_auth_version = main.local_auth_version

    async def get_session(sessions, token):
        if token == SYNTHETIC_SESSION_TOKEN:
            return AuthSession(
                SYNTHETIC_IDENTITY,
                kind="local",
                auth_version=1,
                username="synthetic",
            )
        return await original_get_session(sessions, token)

    def auth_version(engine, identity):
        if identity == SYNTHETIC_IDENTITY:
            return 1
        return original_auth_version(engine, identity)

    monkeypatch.setattr(AuthSessions, "get_session", get_session)
    monkeypatch.setattr(main, "local_auth_version", auth_version)


@pytest.fixture
def authenticate_as(monkeypatch):
    """Bind explicit synthetic browser sessions to real test-created identities."""
    sessions = {}

    async def get_session(_sessions, token):
        return sessions.get(token)

    def auth_version(_engine, identity):
        return int(any(session.identity == identity for session in sessions.values()))

    def bind(identity: WorkspaceContext | None, token: str = SYNTHETIC_SESSION_TOKEN):
        if identity is None:
            sessions.pop(token, None)
        else:
            sessions[token] = AuthSession(
                identity,
                kind="local",
                auth_version=1,
                username="synthetic",
            )
        return {"Cookie": f"cr-session={token}"}

    monkeypatch.setattr(AuthSessions, "get_session", get_session)
    monkeypatch.setattr(main, "local_auth_version", auth_version)
    return bind


@pytest.fixture
def learning_cooldowns(monkeypatch):
    from cr_api import learning_routes

    windows = set()

    async def reserve(redis, key, limit, seconds):
        assert limit == 1
        if key in windows:
            raise learning_routes.RateLimitExceeded(seconds)
        windows.add(key)

    monkeypatch.setattr(learning_routes, "enforce_sliding_window", reserve)
    return windows
