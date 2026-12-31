import asyncio
import json
import os
from uuid import uuid4

import pytest
from cr_api import auth_sessions
from cr_api.auth_sessions import (
    LOCAL_SESSION_TTL_SECONDS,
    LOGIN_RATE_LIMIT,
    LOGIN_RATE_WINDOW_SECONDS,
    AuthSessions,
    LoginRateLimitExceeded,
)
from cr_core.tenancy import WorkspaceContext
from redis.asyncio import Redis


def test_session_ttl_is_one_day_and_each_valid_read_restarts_it():
    assert LOCAL_SESSION_TTL_SECONDS == 24 * 60 * 60

    workspace_id, actor_id, token = uuid4(), uuid4(), "a" * 43
    key = auth_sessions._key("session", token)
    renewed = []

    class Redis:
        async def get(self, actual_key):
            assert actual_key == key
            return json.dumps(
                {
                    "kind": "local",
                    "workspace_id": str(workspace_id),
                    "actor_id": str(actor_id),
                    "remember_me": False,
                    "auth_version": 1,
                    "username": "tester",
                }
            )

        async def expire(self, actual_key, ttl):
            renewed.append((actual_key, ttl))
            return 1

    sessions = AuthSessions(Redis())
    assert asyncio.run(sessions.get_identity(token)) == WorkspaceContext(workspace_id, actor_id)
    assert renewed == [(key, 24 * 60 * 60)]


def test_invalid_session_token_does_not_renew_any_key():
    class Redis:
        async def get(self, _key):
            raise AssertionError("invalid tokens must not touch Redis")

        async def expire(self, _key, _ttl):
            raise AssertionError("invalid tokens must not extend any session")

    assert asyncio.run(AuthSessions(Redis()).get_identity("invalid")) is None


@pytest.mark.integration
def test_login_and_session_lifecycle(monkeypatch):
    redis_url = os.getenv("AUTH_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("AUTH_TEST_REDIS_URL must point to an isolated Redis instance")
    monkeypatch.setattr(auth_sessions, "LOCAL_SESSION_TTL_SECONDS", 1)

    async def run():
        async with Redis.from_url(redis_url, socket_timeout=2, socket_connect_timeout=2) as redis:
            sessions = AuthSessions(redis)
            client_host = f"test-client-{uuid4().hex}"
            attempt = await sessions.begin_login(client_host)
            other_attempt = await sessions.begin_login(client_host)
            assert await sessions.consume_login(attempt.state, other_attempt.state) is None
            consumed = await asyncio.gather(
                sessions.consume_login(attempt.state, attempt.state),
                sessions.consume_login(attempt.state, attempt.state),
            )
            assert consumed.count(attempt) == 1
            assert consumed.count(None) == 1
            assert await sessions.consume_login(other_attempt.state, other_attempt.state) == (
                other_attempt
            )

            identity = WorkspaceContext(uuid4(), uuid4())
            token = await sessions.open_session(identity, auth_version=1, username="tester")
            assert await sessions.get_identity(token) == identity
            await sessions.revoke_session(token)
            assert await sessions.get_identity(token) is None

            expiring_token = await sessions.open_session(
                identity, auth_version=1, username="tester"
            )
            assert expiring_token != token
            await asyncio.sleep(1.1)
            assert await sessions.get_identity(expiring_token) is None

    asyncio.run(run())


def test_login_rate_limit_uses_hashed_client_key_and_retry_after():
    class LimitedRedis:
        args = None

        async def eval(self, *args):
            self.args = args
            return [0, 1245]

        async def set(self, *args, **kwargs):
            raise AssertionError("limited login must not create an attempt")

    async def run():
        client_host = "198.51.100.24"
        redis = LimitedRedis()
        sessions = AuthSessions(redis)
        with pytest.raises(LoginRateLimitExceeded) as caught:
            await sessions.begin_login(client_host)

        assert caught.value.retry_after == 2
        script, key_count, key, window_ms, limit, _ = redis.args
        assert key_count == 1
        assert key == auth_sessions._login_rate_key(client_host)
        assert client_host not in key
        assert window_ms == LOGIN_RATE_WINDOW_SECONDS * 1000
        assert limit == LOGIN_RATE_LIMIT
        assert "ZREMRANGEBYSCORE" in script and "PEXPIRE" in script

    asyncio.run(run())


@pytest.mark.integration
def test_login_rate_limit_is_atomic_and_isolated_by_client(monkeypatch):
    redis_url = os.getenv("AUTH_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("AUTH_TEST_REDIS_URL must point to an isolated Redis instance")
    monkeypatch.setattr(auth_sessions, "LOGIN_RATE_LIMIT", 2)
    limited_client = f"test-client-{uuid4().hex}"
    other_client = f"test-client-{uuid4().hex}"

    async def run():
        async with Redis.from_url(redis_url, socket_timeout=2, socket_connect_timeout=2) as redis:
            sessions = AuthSessions(redis)
            limited_key = auth_sessions._login_rate_key(limited_client)
            other_key = auth_sessions._login_rate_key(other_client)
            await redis.delete(limited_key, other_key)
            attempts = []
            other_attempts = []
            try:
                results = await asyncio.gather(
                    *(sessions.begin_login(limited_client) for _ in range(3)),
                    return_exceptions=True,
                )
                attempts = [
                    result for result in results if isinstance(result, auth_sessions.LoginAttempt)
                ]
                limited = [
                    result for result in results if isinstance(result, LoginRateLimitExceeded)
                ]
                unexpected = [
                    result
                    for result in results
                    if not isinstance(result, (auth_sessions.LoginAttempt, LoginRateLimitExceeded))
                ]
                assert len(attempts) == auth_sessions.LOGIN_RATE_LIMIT
                assert len(limited) == 1
                assert not unexpected
                assert 1 <= limited[0].retry_after <= LOGIN_RATE_WINDOW_SECONDS

                other_attempts.append(await sessions.begin_login(other_client))
                keys = {key.decode() for key in await redis.keys("cr:auth:login-rate:*")}
                assert limited_key in keys
                assert other_key in keys
                assert all(limited_client not in key for key in keys)
                assert all(other_client not in key for key in keys)
            finally:
                await redis.delete(
                    limited_key,
                    other_key,
                    *(auth_sessions._key("login", attempt.state) for attempt in attempts),
                    *(auth_sessions._key("login", attempt.state) for attempt in other_attempts),
                )

    asyncio.run(run())
