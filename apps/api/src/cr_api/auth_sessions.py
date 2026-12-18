"""Short-lived login attempts and revocable browser sessions in Redis."""

import json
import re
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe
from uuid import UUID

from cr_core.tenancy import WorkspaceContext
from redis.asyncio import Redis

from cr_api.rate_limit import RateLimitExceeded, enforce_sliding_window, hashed_key

LOGIN_TTL_SECONDS = 600
SESSION_TTL_SECONDS = 3 * 24 * 60 * 60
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

    async def open_session(self, identity: WorkspaceContext) -> str:
        token = token_urlsafe(32)
        stored = await self.redis.set(
            _key("session", token),
            json.dumps([str(identity.workspace_id), str(identity.actor_id)]),
            ex=SESSION_TTL_SECONDS,
            nx=True,
        )
        if not stored:
            raise RuntimeError("Could not reserve a session")
        return token

    async def get_identity(self, token: str) -> WorkspaceContext | None:
        if not _TOKEN.fullmatch(token):
            return None
        key = _key("session", token)
        value = await self.redis.get(key)
        if value is None:
            return None
        workspace, actor = json.loads(value)
        await self.redis.expire(key, SESSION_TTL_SECONDS)
        return WorkspaceContext(UUID(workspace), UUID(actor))

    async def revoke_session(self, token: str) -> None:
        if _TOKEN.fullmatch(token):
            await self.redis.delete(_key("session", token))
