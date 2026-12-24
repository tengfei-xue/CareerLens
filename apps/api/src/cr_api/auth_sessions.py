"""Short-lived login attempts and revocable browser sessions in Redis."""

import json
import re
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from typing import Literal
from uuid import UUID

from cr_core.tenancy import WorkspaceContext
from redis.asyncio import Redis

from cr_api.rate_limit import RateLimitExceeded, enforce_sliding_window, hashed_key

LOGIN_TTL_SECONDS = 600
SESSION_TTL_SECONDS = 3 * 24 * 60 * 60
LOCAL_SESSION_TTL_SECONDS = 24 * 60 * 60
REMEMBER_ME_TTL_SECONDS = 30 * 24 * 60 * 60
LOGIN_RATE_LIMIT = 20
LOGIN_RATE_WINDOW_SECONDS = 600
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_CONSUME = """
local value = redis.call('GET', KEYS[1])
if value then redis.call('DEL', KEYS[1]) end
return value
"""


def _key(kind: str, token: str) -> str:
    return f"cr:auth:{kind}:{sha256(token.encode('ascii')).hexdigest()}"


def _login_rate_key(client_host: str) -> str:
    return hashed_key("cr:auth:login-rate", client_host)


@dataclass(frozen=True)
class LoginAttempt:
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    nonce: str = field(repr=False)


class LoginRateLimitExceeded(RateLimitExceeded):
    """Login attempts from one client exceeded the sliding window."""


@dataclass(frozen=True)
class AuthSession:
    identity: WorkspaceContext
    kind: Literal["oidc", "local"] = "oidc"
    remember_me: bool = False
    auth_version: int | None = None
    username: str | None = None

    @property
    def ttl_seconds(self) -> int:
        if self.kind == "oidc":
            return SESSION_TTL_SECONDS
        return REMEMBER_ME_TTL_SECONDS if self.remember_me else LOCAL_SESSION_TTL_SECONDS

    @property
    def cookie_max_age(self) -> int | None:
        if self.kind == "oidc":
            return SESSION_TTL_SECONDS
        return REMEMBER_ME_TTL_SECONDS if self.remember_me else None


class AuthSessions:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def begin_login(self, client_host: str) -> LoginAttempt:
        try:
            await enforce_sliding_window(
                self.redis,
                _login_rate_key(client_host),
                LOGIN_RATE_LIMIT,
                LOGIN_RATE_WINDOW_SECONDS,
            )
        except RateLimitExceeded as exceeded:
            raise LoginRateLimitExceeded(exceeded.retry_after) from None

        attempt = LoginAttempt(token_urlsafe(32), token_urlsafe(32), token_urlsafe(32))
        stored = await self.redis.set(
            _key("login", attempt.state),
            json.dumps([attempt.verifier, attempt.nonce]),
            ex=LOGIN_TTL_SECONDS,
            nx=True,
        )
        if not stored:
            raise RuntimeError("Could not reserve a login attempt")
        return attempt

    async def consume_login(self, state: str, browser_state: str) -> LoginAttempt | None:
        if not _TOKEN.fullmatch(state) or not _TOKEN.fullmatch(browser_state):
            return None
        if not compare_digest(state, browser_state):
            return None
        value = await self.redis.eval(_CONSUME, 1, _key("login", state))
        if value is None:
            return None
        verifier, nonce = json.loads(value)
        return LoginAttempt(state, verifier, nonce)

    async def open_session(
        self,
        identity: WorkspaceContext,
        *,
        kind: Literal["oidc", "local"] = "oidc",
        remember_me: bool = False,
        auth_version: int | None = None,
        username: str | None = None,
    ) -> str:
        token = token_urlsafe(32)
        if kind == "local" and (auth_version is None or auth_version < 1):
            raise ValueError("Local sessions require an auth version")
        record = {
            "kind": kind,
            "workspace_id": str(identity.workspace_id),
            "actor_id": str(identity.actor_id),
            "remember_me": remember_me,
            "auth_version": auth_version,
            "username": username,
        }
        ttl = (
            SESSION_TTL_SECONDS
            if kind == "oidc"
            else REMEMBER_ME_TTL_SECONDS
            if remember_me
            else LOCAL_SESSION_TTL_SECONDS
        )
        stored = await self.redis.set(
            _key("session", token),
            json.dumps(record),
            ex=ttl,
            nx=True,
        )
        if not stored:
            raise RuntimeError("Could not reserve a session")
        return token

    async def get_session(self, token: str) -> AuthSession | None:
        if not _TOKEN.fullmatch(token):
            return None
        key = _key("session", token)
        value = await self.redis.get(key)
        if value is None:
            return None
        decoded = json.loads(value)
        if isinstance(decoded, list) and len(decoded) == 2:
            session = AuthSession(
                WorkspaceContext(UUID(decoded[0]), UUID(decoded[1])),
                kind="oidc",
            )
        elif isinstance(decoded, dict):
            kind = decoded.get("kind", "oidc")
            if kind not in {"oidc", "local"}:
                return None
            auth_version = decoded.get("auth_version")
            if kind == "local" and (not isinstance(auth_version, int) or auth_version < 1):
                return None
            session = AuthSession(
                WorkspaceContext(
                    UUID(str(decoded["workspace_id"])),
                    UUID(str(decoded["actor_id"])),
                ),
                kind=kind,
                remember_me=bool(decoded.get("remember_me", False)),
                auth_version=auth_version,
                username=decoded.get("username"),
            )
        else:
            return None
        await self.redis.expire(key, session.ttl_seconds)
        return session

    async def get_identity(self, token: str) -> WorkspaceContext | None:
        session = await self.get_session(token)
        return session.identity if session is not None else None

    async def revoke_session(self, token: str) -> None:
        if _TOKEN.fullmatch(token):
            await self.redis.delete(_key("session", token))
