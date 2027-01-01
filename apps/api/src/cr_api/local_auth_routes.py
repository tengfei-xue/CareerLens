"""Local browser authentication: captcha, registration, login, and recovery."""

from __future__ import annotations

import logging
from uuid import uuid4

from cr_core.local_auth import (
    read_local_auth,
    register_local_account,
    reset_local_password,
)
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from cr_api.auth_sessions import REMEMBER_ME_TTL_SECONDS, AuthSessions
from cr_api.local_auth import (
    AUTH_HEADERS,
    CAPTCHA_TTL_SECONDS,
    CaptchaStore,
    generate_recovery_code,
    hash_password,
    hash_recovery_code,
    is_trusted_origin,
    normalize_recovery_code,
    normalize_username,
    password_problem,
    read_session_cookie,
    request_cookie_config,
    verify_password,
)
from cr_api.recovery_keys import (
    LEGACY_KEY_ID,
    RecoveryKey,
    RecoveryKeySource,
    RecoveryKeyUnavailable,
    StaticRecoveryKeys,
)

_DUMMY_PASSWORD_HASH = "scrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA$" + "0" * 64


logger = logging.getLogger(__name__)
USERNAME_ERROR = "用户名须以英文字母开头，限 3–32 位，可含数字、点、下划线和短横线"


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    username: str = ""
    password: str = ""
    captcha_id: str | None = None
    captcha_code: str | None = None


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    username: str = ""
    password: str = ""
    remember_me: bool = False
    captcha_id: str | None = None
    captcha_code: str | None = None


class RecoverPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    username: str = ""
    recovery_code: str = ""
    captcha_id: str | None = None
    captcha_code: str | None = None
    new_password: str = ""


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", None) or uuid4())


def _auth_error(
    request: Request,
    status: int,
    code: str,
    message: str,
    *,
    captcha_required: bool | None = None,
) -> JSONResponse:
    content: dict[str, object] = {
        "error": {"code": code, "message": message},
        "request_id": _request_id(request),
    }
    if captcha_required is not None:
        content["captcha_required"] = captcha_required
    return JSONResponse(status_code=status, content=content, headers=AUTH_HEADERS)


def _origin_error(request: Request) -> JSONResponse | None:
    if not is_trusted_origin(request.headers.get("origin"), str(request.url)):
        return _auth_error(request, 403, "ORIGIN_REJECTED", "请求来源不被允许")
    return None


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else ""


async def _consume_required_captcha(
    store: CaptchaStore,
    captcha_id: str | None,
    captcha_code: str | None,
) -> tuple[str, str] | None:
    if not captcha_id or not captcha_id.strip() or not captcha_code or not captcha_code.strip():
        return "CAPTCHA_REQUIRED", "请先完成图形验证码校验"
    if not await store.consume_captcha(captcha_id.strip(), captcha_code.strip()):
        return "CAPTCHA_INVALID", "验证码不正确或已过期"
    return None


def local_auth_router(
    *,
    engine: Engine,
    store: CaptchaStore,
    sessions: AuthSessions,
    secret: bytes,
    recovery_keys: RecoveryKeySource | None = None,
) -> APIRouter:
    router = APIRouter()
    recovery_keys = recovery_keys or StaticRecoveryKeys(RecoveryKey(LEGACY_KEY_ID, secret))

    def set_session_cookie(
        response: Response, request: Request, token: str, *, remember_me: bool
    ) -> None:
        session_cookie, cookie_options = request_cookie_config(
            request.url.scheme, request.url.hostname or ""
        )
        if remember_me:
            response.set_cookie(
                session_cookie,
                token,
                max_age=REMEMBER_ME_TTL_SECONDS,
                **cookie_options,
            )
        else:
            response.set_cookie(session_cookie, token, **cookie_options)

    @router.get("/v1/auth/captcha")
    async def captcha(request: Request):
        try:
            challenge = await store.issue_captcha()
        except (RedisError, RuntimeError):
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        return JSONResponse(
            {
                "captcha_id": challenge.captcha_id,
                "image": challenge.image,
                "expires_at": challenge.expires_at.isoformat().replace("+00:00", "Z"),
                "expires_in_seconds": CAPTCHA_TTL_SECONDS,
            },
            headers=AUTH_HEADERS,
        )

    @router.post("/v1/auth/register", status_code=201)
    async def register(payload: RegisterRequest, request: Request):
        rejected = _origin_error(request)
        if rejected is not None:
            return rejected
        username = normalize_username(payload.username)
        if username is None:
            return _auth_error(
                request,
                422,
                "USERNAME_INVALID",
                USERNAME_ERROR,
            )
        if (problem := password_problem(payload.password)) is not None:
            return _auth_error(
                request,
                422,
                "PASSWORD_TOO_WEAK" if problem == "too_short" else "PASSWORD_TOO_LONG",
                "密码至少 8 位" if problem == "too_short" else "密码过长",
            )
        try:
            captcha_error = await _consume_required_captcha(
                store, payload.captcha_id, payload.captcha_code
            )
        except RedisError:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        if captcha_error is not None:
            code, message = captcha_error
            return _auth_error(request, 400, code, message, captcha_required=True)

        recovery_code = generate_recovery_code()
        try:

            def create_credentials():
                key = recovery_keys.active_key()
                return (
                    hash_password(payload.password),
                    hash_recovery_code(key.secret, recovery_code),
                    key.key_id,
                )

            password_hash, recovery_hash, recovery_key_id = await run_in_threadpool(
                create_credentials
            )
            outcome, identity = await run_in_threadpool(
                register_local_account,
                engine,
                username,
                password_hash,
                recovery_hash,
                recovery_key_id,
            )
        except RecoveryKeyUnavailable:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        except SQLAlchemyError:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        if outcome == "exists":
            return _auth_error(request, 409, "USERNAME_EXISTS", "用户名已存在")
        if identity is None:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        try:
            token = await sessions.open_session(
                identity,
                kind="local",
                remember_me=False,
                auth_version=1,
                username=username,
            )
        except (RedisError, RuntimeError):
            # Registration has committed. The one-time code cannot be read back later.
            logger.warning("registration_session_unavailable request_id=%s", _request_id(request))
            token = None
        response = JSONResponse(
            status_code=201,
            content={
                "user_id": str(identity.actor_id),
                "workspace_id": str(identity.workspace_id),
                "username": username,
                "recovery_code": recovery_code,
                "session_created": token is not None,
                "message": "注册成功，请妥善保存恢复码"
                if token
                else "注册成功，请保存恢复码后登录",
            },
            headers=AUTH_HEADERS,
        )
        if token is not None:
            set_session_cookie(response, request, token, remember_me=False)
        return response

    @router.post("/v1/auth/login")
    async def login(payload: LoginRequest, request: Request):
        rejected = _origin_error(request)
        if rejected is not None:
            return rejected
        username = normalize_username(payload.username)
        failure_name = (username or payload.username.strip().lower())[:64]
        client_ip = _client_ip(request)
        try:
            required = await store.requires_captcha(failure_name, client_ip)
            if required:
                captcha_error = await _consume_required_captcha(
                    store, payload.captcha_id, payload.captcha_code
                )
                if captcha_error is not None:
                    code, message = captcha_error
                    return _auth_error(request, 400, code, message, captcha_required=True)
        except RedisError:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")

        record = None
        if username is not None:
            try:
                record = await run_in_threadpool(read_local_auth, engine, username)
            except SQLAlchemyError:
                return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        stored_hash = record.password_hash if record is not None else _DUMMY_PASSWORD_HASH
        password_matches = await run_in_threadpool(verify_password, payload.password, stored_hash)
        if record is None or not record.active or not password_matches:
            try:
                captcha_now_required = await store.record_login_failure(failure_name, client_ip)
            except RedisError:
                return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
            return _auth_error(
                request,
                401,
                "INVALID_CREDENTIALS",
                "用户名或密码错误",
                captcha_required=captcha_now_required,
            )
        try:
            await store.clear_login_failures(failure_name, client_ip)
            token = await sessions.open_session(
                record.identity,
                kind="local",
                remember_me=payload.remember_me,
                auth_version=record.auth_version,
                username=username,
            )
        except (RedisError, RuntimeError):
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        response = JSONResponse(
            {
                "user_id": str(record.user_id),
                "workspace_id": str(record.workspace_id),
                "username": username,
                "remember_me": payload.remember_me,
                "captcha_required": False,
            },
            headers=AUTH_HEADERS,
        )
        set_session_cookie(response, request, token, remember_me=payload.remember_me)
        return response

    @router.post("/v1/auth/recover-password")
    async def recover_password(payload: RecoverPasswordRequest, request: Request):
        rejected = _origin_error(request)
        if rejected is not None:
            return rejected
        username = normalize_username(payload.username)
        if username is None:
            return _auth_error(
                request,
                422,
                "USERNAME_INVALID",
                USERNAME_ERROR,
            )
        if (problem := password_problem(payload.new_password)) is not None:
            return _auth_error(
                request,
                422,
                "PASSWORD_TOO_WEAK" if problem == "too_short" else "PASSWORD_TOO_LONG",
                "新密码至少 8 位" if problem == "too_short" else "新密码过长",
            )
        recovery_code = normalize_recovery_code(payload.recovery_code)
        if recovery_code is None:
            return _auth_error(request, 400, "RECOVERY_CODE_INVALID", "恢复码无效或已使用")
        try:
            captcha_error = await _consume_required_captcha(
                store, payload.captcha_id, payload.captcha_code
            )
        except RedisError:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        if captcha_error is not None:
            code, message = captcha_error
            return _auth_error(request, 400, code, message, captcha_required=True)

        new_recovery_code = generate_recovery_code()
        try:

            def reset_credentials():
                record = read_local_auth(engine, username)
                old_key = (
                    recovery_keys.active_key()
                    if record is None
                    else recovery_keys.key(record.recovery_key_id)
                )
                new_key = recovery_keys.active_key()
                return (
                    hash_password(payload.new_password),
                    hash_recovery_code(old_key.secret, recovery_code),
                    hash_recovery_code(new_key.secret, new_recovery_code),
                    old_key.key_id,
                    new_key.key_id,
                )

            (
                password_hash,
                old_recovery_hash,
                new_recovery_hash,
                old_recovery_key_id,
                new_recovery_key_id,
            ) = await run_in_threadpool(reset_credentials)
            outcome, _ = await run_in_threadpool(
                reset_local_password,
                engine,
                username,
                old_recovery_hash,
                password_hash,
                new_recovery_hash,
                old_recovery_key_id,
                new_recovery_key_id,
            )
        except RecoveryKeyUnavailable:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        except SQLAlchemyError:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        if outcome != "updated":
            return _auth_error(request, 400, "RECOVERY_CODE_INVALID", "恢复码无效或已使用")
        return JSONResponse(
            {
                "username": username,
                "recovery_code": new_recovery_code,
                "message": "密码已重置，请妥善保存新的恢复码",
            },
            headers=AUTH_HEADERS,
        )

    @router.post("/v1/auth/logout")
    @router.post("/auth/logout")
    async def logout(request: Request):
        rejected = _origin_error(request)
        if rejected is not None:
            return rejected
        try:
            await sessions.revoke_session(read_session_cookie(request.cookies))
        except RedisError:
            return _auth_error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        session_cookie, cookie_options = request_cookie_config(
            request.url.scheme, request.url.hostname or ""
        )
        response = Response(status_code=204, headers=AUTH_HEADERS)
        response.delete_cookie(session_cookie, **cookie_options)
        return response

    return router
