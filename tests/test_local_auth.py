import asyncio
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from cr_api import local_auth_routes, main, profile_routes
from cr_api.auth_sessions import (
    LOCAL_SESSION_TTL_SECONDS,
    REMEMBER_ME_TTL_SECONDS,
    AuthSession,
    AuthSessions,
)
from cr_api.local_auth import (
    CAPTCHA_ALPHABET,
    CAPTCHA_TTL_SECONDS,
    CaptchaChallenge,
    LocalAuthStore,
    generate_recovery_code,
    hash_password,
    hash_recovery_code,
    normalize_recovery_code,
    verify_password,
)
from cr_api.local_auth_routes import local_auth_router
from cr_api.recovery_keys import LEGACY_KEY_ID, RecoveryKey, StaticRecoveryKeys
from cr_core.config import Settings
from cr_core.local_auth import LocalAuthRecord
from cr_core.tenancy import WorkspaceContext
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

ORIGIN = "https://app.example"
SECRET = b"local-auth-test-secret-that-is-long-enough"


class FakeStore:
    def __init__(self):
        self.challenges: dict[str, str] = {}
        self.failures: dict[str, int] = {}
        self.sequence = 0

    async def issue_captcha(self):
        self.sequence += 1
        challenge = CaptchaChallenge(
            captcha_id=f"captcha-{self.sequence:04d}-abcdefghijklmnop",
            answer="ABCD",
            image="data:image/png;base64,AA==",
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=CAPTCHA_TTL_SECONDS),
        )
        self.challenges[challenge.captcha_id] = challenge.answer
        return challenge

    async def consume_captcha(self, captcha_id, captcha_code):
        expected = self.challenges.pop(captcha_id, None)
        return expected is not None and captcha_code.strip().upper() == expected

    async def requires_captcha(self, username, client_ip):
        return max(self.failures.get(username, 0), self.failures.get(client_ip, 0)) >= 2

    async def record_login_failure(self, username, client_ip):
        self.failures[username] = self.failures.get(username, 0) + 1
        self.failures[client_ip] = self.failures.get(client_ip, 0) + 1
        return await self.requires_captcha(username, client_ip)

    async def clear_login_failures(self, username, client_ip):
        self.failures.pop(username, None)
        self.failures.pop(client_ip, None)


class FakeSessions:
    def __init__(self):
        self.opened = []
        self.revoked = []

    async def open_session(self, identity, **kwargs):
        token = "s" * 43
        self.opened.append((identity, kwargs, token))
        return token

    async def revoke_session(self, token):
        self.revoked.append(token)

    async def get_session(self, token):
        if not self.opened or token != self.opened[-1][2]:
            return None
        identity, options, _ = self.opened[-1]
        return AuthSession(
            identity,
            kind=options["kind"],
            remember_me=options["remember_me"],
            auth_version=options.get("auth_version"),
            username=options.get("username"),
        )


def app_for(store, sessions):
    app = FastAPI()
    app.include_router(
        local_auth_router(
            engine=object(),
            store=store,
            sessions=sessions,
            secret=SECRET,
        )
    )
    return app


def test_password_salting_and_recovery_codes_are_hashed_only():
    first = hash_password("CorrectHorse1!")
    second = hash_password("CorrectHorse1!")
    assert first != second
    assert first.startswith("scrypt$16384$8$1$")
    assert verify_password("CorrectHorse1!", first)
    assert not verify_password("WrongHorse1!", first)

    code = generate_recovery_code()
    assert re.fullmatch(r"CLRS-[A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){2}", code)
    assert normalize_recovery_code(code.lower()) == code
    digest = hash_recovery_code(SECRET, code)
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert code not in digest


def test_captcha_is_readable_four_characters_five_minutes_and_one_time():
    class Redis:
        def __init__(self):
            self.values = {}
            self.ttls = {}

        async def set(self, key, value, *, ex=None, nx=False):
            self.values[key] = value
            self.ttls[key] = ex
            return True

        async def eval(self, script, count, key):
            assert count == 1
            return self.values.pop(key, None)

    async def run():
        redis = Redis()
        store = LocalAuthStore(redis, SECRET)
        challenge = await store.issue_captcha()
        assert len(challenge.answer) == 4
        assert set(challenge.answer) <= set(CAPTCHA_ALPHABET)
        assert not set(challenge.answer) & {"0", "O", "1", "I"}
        assert challenge.image.startswith("data:image/png;base64,")
        assert list(redis.ttls.values()) == [CAPTCHA_TTL_SECONDS]
        assert await store.consume_captcha(challenge.captcha_id, challenge.answer.lower())
        assert not await store.consume_captcha(challenge.captcha_id, challenge.answer)

    asyncio.run(run())


def test_register_requires_captcha_and_returns_recovery_code_with_session(monkeypatch):
    store = FakeStore()
    sessions = FakeSessions()
    identity = WorkspaceContext(uuid4(), uuid4())
    recorded = {}

    def register_db(engine, username, password_hash, recovery_hash, recovery_key_id):
        recorded.update(
            username=username,
            password_hash=password_hash,
            recovery_hash=recovery_hash,
            recovery_key_id=recovery_key_id,
        )
        return ("exists", None) if username == "taken" else ("created", identity)

    monkeypatch.setattr(local_auth_routes, "register_local_account", register_db)

    async def run():
        app = app_for(store, sessions)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as client:
            headers = {"origin": ORIGIN}
            missing = await client.post(
                "/v1/auth/register",
                headers=headers,
                json={"username": "Alice", "password": "password1"},
            )
            assert missing.status_code == 400
            assert missing.json()["error"]["message"] == "请先完成图形验证码校验"

            captcha = (await client.get("/v1/auth/captcha")).json()
            created = await client.post(
                "/v1/auth/register",
                headers=headers,
                json={
                    "username": "Alice",
                    "password": "password1",
                    "captcha_id": captcha["captcha_id"],
                    "captcha_code": "ABCD",
                },
            )
            assert created.status_code == 201
            body = created.json()
            assert body["session_created"] is True
            assert body["username"] == "alice"
            assert re.fullmatch(
                r"CLRS-[A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){2}", body["recovery_code"]
            )
            assert recorded["password_hash"].startswith("scrypt$")
            assert body["recovery_code"] not in recorded["recovery_hash"]
            assert len(recorded["recovery_hash"]) == 64
            assert recorded["recovery_key_id"] == "legacy-redis-v1"
            assert sessions.opened[0][0] == identity
            assert sessions.opened[0][1]["kind"] == "local"
            assert sessions.opened[0][1]["remember_me"] is False
            cookie = created.headers["set-cookie"]
            assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Secure" in cookie
            assert "Max-Age" not in cookie and "Expires" not in cookie

            captcha = (await client.get("/v1/auth/captcha")).json()
            duplicate = await client.post(
                "/v1/auth/register",
                headers=headers,
                json={
                    "username": "taken",
                    "password": "password1",
                    "captcha_id": captcha["captcha_id"],
                    "captcha_code": "ABCD",
                },
            )
            assert duplicate.status_code == 409
            assert duplicate.json()["error"]["message"] == "用户名已存在"

    asyncio.run(run())


def test_registration_keeps_one_time_code_if_session_creation_fails(monkeypatch):
    class UnavailableSessions:
        async def open_session(self, identity, **kwargs):
            raise RedisError("session unavailable")

    committed = {}

    def register_db(engine, username, password_hash, recovery_hash, recovery_key_id):
        committed[username] = recovery_hash
        return "created", WorkspaceContext(uuid4(), uuid4())

    monkeypatch.setattr(local_auth_routes, "register_local_account", register_db)
    with TestClient(app_for(FakeStore(), UnavailableSessions()), base_url=ORIGIN) as client:
        captcha = client.get("/v1/auth/captcha").json()
        result = client.post(
            "/v1/auth/register",
            headers={"origin": ORIGIN},
            json={
                "username": "Alice.01",
                "password": "password1",
                "captcha_id": captcha["captcha_id"],
                "captcha_code": "ABCD",
            },
        )
    assert result.status_code == 201
    assert "set-cookie" not in result.headers
    body = result.json()
    assert body["session_created"] is False
    assert body["username"] == "alice.01"
    assert committed["alice.01"] == hash_recovery_code(SECRET, body["recovery_code"])


def test_login_forces_captcha_after_two_failures_and_honors_remember_me(monkeypatch):
    store = FakeStore()
    sessions = FakeSessions()
    identity = WorkspaceContext(uuid4(), uuid4())
    record = LocalAuthRecord(
        user_id=identity.actor_id,
        workspace_id=identity.workspace_id,
        password_hash=hash_password("CorrectHorse1!"),
        auth_version=3,
        status="active",
    )
    monkeypatch.setattr(local_auth_routes, "read_local_auth", lambda engine, username: record)

    async def run():
        app = app_for(store, sessions)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as client:
            headers = {"origin": ORIGIN}
            wrong = {"username": "alice", "password": "wrong-password"}
            first = await client.post("/v1/auth/login", headers=headers, json=wrong)
            assert first.status_code == 401
            assert first.json()["error"]["message"] == "用户名或密码错误"
            assert first.json()["captcha_required"] is False
            second = await client.post("/v1/auth/login", headers=headers, json=wrong)
            assert second.status_code == 401
            assert second.json()["captcha_required"] is True
            blocked = await client.post("/v1/auth/login", headers=headers, json=wrong)
            assert blocked.status_code == 400
            assert blocked.json()["error"]["message"] == "请先完成图形验证码校验"

            challenge = (await client.get("/v1/auth/captcha")).json()
            remembered = await client.post(
                "/v1/auth/login",
                headers=headers,
                json={
                    "username": "alice",
                    "password": "CorrectHorse1!",
                    "remember_me": True,
                    "captcha_id": challenge["captcha_id"],
                    "captcha_code": "ABCD",
                },
            )
            assert remembered.status_code == 200
            assert remembered.json()["captcha_required"] is False
            assert f"Max-Age={REMEMBER_ME_TTL_SECONDS}" in remembered.headers["set-cookie"]
            assert sessions.opened[-1][1]["remember_me"] is True
            assert sessions.opened[-1][1]["auth_version"] == 3

            regular = await client.post(
                "/v1/auth/login",
                headers=headers,
                json={"username": "alice", "password": "CorrectHorse1!"},
            )
            assert regular.status_code == 200
            assert "Max-Age" not in regular.headers["set-cookie"]

    asyncio.run(run())


def test_recover_password_requires_captcha_and_rotates_recovery_code(monkeypatch):
    store = FakeStore()
    sessions = FakeSessions()
    old_code = generate_recovery_code()
    calls = []

    def reset_db(
        engine,
        username,
        recovery_hash,
        password_hash,
        new_recovery_hash,
        old_recovery_key_id,
        new_recovery_key_id,
    ):
        calls.append(
            (
                username,
                recovery_hash,
                password_hash,
                new_recovery_hash,
                old_recovery_key_id,
                new_recovery_key_id,
            )
        )
        if recovery_hash == hash_recovery_code(SECRET, old_code):
            return "updated", 2
        return "invalid", None

    monkeypatch.setattr(local_auth_routes, "reset_local_password", reset_db)
    monkeypatch.setattr(
        local_auth_routes,
        "read_local_auth",
        lambda _engine, _username: LocalAuthRecord(
            user_id=uuid4(),
            workspace_id=uuid4(),
            password_hash="unused",
            auth_version=1,
            status="active",
            recovery_key_id=LEGACY_KEY_ID,
        ),
    )

    async def run():
        app = app_for(store, sessions)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as client:
            headers = {"origin": ORIGIN}
            payload = {
                "username": "alice",
                "recovery_code": old_code,
                "new_password": "new-password",
            }
            missing = await client.post("/v1/auth/recover-password", headers=headers, json=payload)
            assert missing.status_code == 400
            assert missing.json()["error"]["message"] == "请先完成图形验证码校验"

            challenge = (await client.get("/v1/auth/captcha")).json()
            wrong = await client.post(
                "/v1/auth/recover-password",
                headers=headers,
                json={
                    **payload,
                    "recovery_code": "CLRS-AAAA-BBBB-CCCC",
                    "captcha_id": challenge["captcha_id"],
                    "captcha_code": "ABCD",
                },
            )
            assert wrong.status_code == 400
            assert wrong.json()["error"]["message"] == "恢复码无效或已使用"

            challenge = (await client.get("/v1/auth/captcha")).json()
            reset = await client.post(
                "/v1/auth/recover-password",
                headers=headers,
                json={
                    **payload,
                    "captcha_id": challenge["captcha_id"],
                    "captcha_code": "ABCD",
                },
            )
            assert reset.status_code == 200
            new_code = reset.json()["recovery_code"]
            assert new_code != old_code
            assert re.fullmatch(r"CLRS-[A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){2}", new_code)
            username, old_hash, password_hash, new_hash, old_key, new_key = calls[-1]
            assert username == "alice"
            assert old_hash == hash_recovery_code(SECRET, old_code)
            assert new_hash == hash_recovery_code(SECRET, new_code)
            assert old_hash != new_hash
            assert old_key == new_key == "legacy-redis-v1"
            assert verify_password("new-password", password_hash)

    asyncio.run(run())


def test_session_store_applies_local_lifetimes():
    class Redis:
        def __init__(self):
            self.values = {}
            self.ttls = {}

        async def set(self, key, value, *, ex=None, nx=False):
            self.values[key] = value
            self.ttls[key] = ex
            return True

        async def get(self, key):
            return self.values.get(key)

        async def expire(self, key, ttl):
            self.ttls[key] = ttl
            return 1

    async def run():
        redis = Redis()
        sessions = AuthSessions(redis)
        identity = WorkspaceContext(uuid4(), uuid4())
        local_token = await sessions.open_session(
            identity, kind="local", remember_me=False, auth_version=1, username="alice"
        )
        local_session = await sessions.get_session(local_token)
        assert local_session.ttl_seconds == LOCAL_SESSION_TTL_SECONDS
        assert local_session.cookie_max_age is None

        remembered_token = await sessions.open_session(
            identity, kind="local", remember_me=True, auth_version=1, username="alice"
        )
        remembered = await sessions.get_session(remembered_token)
        assert remembered.ttl_seconds == REMEMBER_ME_TTL_SECONDS
        assert remembered.cookie_max_age == REMEMBER_ME_TTL_SECONDS

    asyncio.run(run())


def test_register_session_authorizes_protected_routes(monkeypatch):
    identity = WorkspaceContext(uuid4(), uuid4())
    store = FakeStore()
    sessions = FakeSessions()

    class Redis:
        async def aclose(self):
            pass

    class Engine:
        def dispose(self):
            pass

    monkeypatch.setattr(main, "create_db_engine", lambda _settings, **_kwargs: Engine())
    monkeypatch.setattr(main.AsyncRedis, "from_url", lambda *_args, **_kwargs: Redis())
    monkeypatch.setattr(main, "AuthSessions", lambda _redis: sessions)
    monkeypatch.setattr(main, "LocalAuthStore", lambda _redis, _secret: store)
    monkeypatch.setattr(
        main,
        "LocalRecoveryKeys",
        lambda _engine, _path, _loader: StaticRecoveryKeys(RecoveryKey(LEGACY_KEY_ID, SECRET)),
    )
    monkeypatch.setattr(main, "local_auth_version", lambda _engine, _identity: 1)
    monkeypatch.setattr(
        local_auth_routes,
        "register_local_account",
        lambda _engine, _username, _password_hash, _recovery_hash, _key_id: (
            "created",
            identity,
        ),
    )
    monkeypatch.setattr(profile_routes, "get_profile", lambda _engine, _identity: {"revision": 1})
    settings = Settings(
        _env_file=None,
        database_url="postgresql://synthetic:synthetic@127.0.0.1:1/cr_test",
        redis_url="redis://127.0.0.1:1",
        minio_endpoint="http://127.0.0.1:1",
        minio_access_key="synthetic",
        minio_secret_key="synthetic",
    )
    app = main.create_app(settings)

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        captcha = client.get("/v1/auth/captcha")
        assert captcha.status_code == 200
        registered = client.post(
            "/v1/auth/register",
            headers={"origin": "http://127.0.0.1:3000"},
            json={
                "username": "alice",
                "password": "password1",
                "captcha_id": captcha.json()["captcha_id"],
                "captcha_code": "ABCD",
            },
        )
        assert registered.status_code == 201
        assert client.get("/v1/profile").status_code == 200
