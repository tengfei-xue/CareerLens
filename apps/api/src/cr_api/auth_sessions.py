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

LOGIN_TTL_SECONDS = 600
SESSION_TTL_SECONDS = 28800
LOGIN_RATE_LIMIT = 20
LOGIN_RATE_WINDOW_SECONDS = 600
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_CONSUME = """
local value = redis.call('GET', KEYS[1])
if value then redis.call('DEL', KEYS[1]) end
return value
"""
_LOGIN_RATE_LIMIT = """
local now_parts = redis.call('TIME')
local now_ms = (tonumber(now_parts[1]) * 1000) + math.floor(tonumber(now_parts[2]) / 1000)
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', KEYS[1])
if count >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local retry_ms = tonumber(oldest[2]) + window_ms - now_ms
  if retry_ms < 1 then retry_ms = 1 end
  return {0, retry_ms}
end
redis.call('ZADD', KEYS[1], now_ms, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window_ms)
return {1, 0}
"""


def _key(kind: str, token: str) -> str:
    return f"cr:auth:{kind}:{sha256(token.encode('ascii')).hexdigest()}"


def _login_rate_key(client_host: str) -> str:
    digest = sha256(client_host.encode()).hexdigest()
    return f"cr:auth:login-rate:{digest}"


@dataclass(frozen=True)
class LoginAttempt:
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    nonce: str = field(repr=False)


class LoginRateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        super().__init__("Login rate limit exceeded")
        self.retry_after = retry_after


class AuthSessions:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def begin_login(self, client_host: str) -> LoginAttempt:
        result = await self.redis.eval(
            _LOGIN_RATE_LIMIT,
            1,
            _login_rate_key(client_host),
            LOGIN_RATE_WINDOW_SECONDS * 1000,
            LOGIN_RATE_LIMIT,
            token_urlsafe(16),
        )
        allowed, retry_after_ms = result
        if int(allowed) != 1:
            retry_after = max(1, (int(retry_after_ms) + 999) // 1000)
            raise LoginRateLimitExceeded(retry_after)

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
        value = await self.redis.get(_key("session", token))
        if value is None:
            return None
        workspace, actor = json.loads(value)
        return WorkspaceContext(UUID(workspace), UUID(actor))

    async def revoke_session(self, token: str) -> None:
        if _TOKEN.fullmatch(token):
            await self.redis.delete(_key("session", token))
