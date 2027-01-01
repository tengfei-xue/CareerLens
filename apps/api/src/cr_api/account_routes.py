"""Account settings, credential maintenance and account deletion endpoints."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Annotated, Literal

from cr_core.account_settings import (
    MAX_AVATAR_BYTES,
    AccountSettingsError,
    ChangePassword,
    RequestEmailChange,
    SaveAccountProfile,
    VerifyEmailChange,
    account_settings_capabilities,
    clear_research_history,
    delete_account,
    delete_account_avatar,
    get_account_avatar,
    get_account_settings,
    request_email_change,
    save_account_avatar,
    save_account_profile,
    verify_email_change,
)
from cr_core.config import Settings
from cr_core.local_auth import change_local_password, read_local_auth
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, File, Header, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from cr_api.auth_sessions import AuthSessions
from cr_api.local_auth import (
    hash_password,
    read_session_cookie,
    request_cookie_config,
    verify_password,
)

logger = logging.getLogger("cr.api")


class ConfirmAccountDeletion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmation: Literal["DELETE"]


def create_account_router(
    *,
    settings: Settings,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
    error: Callable[[Request, int, str, str], JSONResponse],
    sessions: AuthSessions,
    identity_mode: str,
) -> APIRouter:
    router = APIRouter()

    def account_settings_failure(request: Request, exc: AccountSettingsError):
        messages = {
            "account_revision_conflict": (409, "账户设置已在其他位置更新"),
            "avatar_size_invalid": (413, "头像文件过大，不能超过 5 MB"),
            "avatar_type_invalid": (
                422,
                "无法识别为图片，请上传 JPG、PNG、WebP、BMP 或 GIF 图片",
            ),
            "email_service_not_configured": (503, "当前部署尚未配置发信服务，无法更换邮箱"),
            "email_delivery_failed": (502, "验证码邮件发送失败，请稍后重试"),
            "email_verification_invalid": (422, "邮箱验证码无效或已过期"),
            "tasks_must_stop": (409, "仍有任务正在运行，请先停止或等待任务结束"),
            "model_request_in_flight": (409, "仍有模型请求尚未结束，请稍后重试"),
            "model_usage_requires_reconciliation": (409, "仍有模型用量等待核对，请稍后重试"),
            "linked_sources_require_ownership_review": (409, "存在共享资料关联，需先解除关联"),
            "background_work_must_finish": (409, "仍有后台任务尚未结束，请稍后重试"),
            "linked_records_require_ownership_review": (409, "存在需要核对的关联记录"),
            "account_operation_busy": (409, "数据正在被其他操作使用，请稍后重试"),
            "account_operation_unavailable": (503, "账户数据操作暂不可用"),
            "account_access_denied": (403, "当前账户无权执行该操作"),
        }
        status, message = messages.get(exc.code, (422, "账户设置操作未完成"))
        return error(request, status, exc.code.upper(), message)

    def account_settings_view(value: dict) -> dict:
        return {
            **value,
            "auth_method": identity_mode,
            **account_settings_capabilities(settings),
        }

    @router.get("/v1/settings/account")
    async def read_account_settings(request: Request):
        try:
            value = await run_in_threadpool(get_account_settings, engine, identity_for(request))
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.put("/v1/settings/account")
    async def put_account_settings(
        payload: SaveAccountProfile,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            value = await run_in_threadpool(
                save_account_profile, engine, identity_for(request), payload
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.post("/v1/settings/account/avatar")
    async def put_account_avatar(
        request: Request,
        file: UploadFile = File(...),
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        content = await file.read(MAX_AVATAR_BYTES + 1)
        try:
            value = await run_in_threadpool(
                save_account_avatar,
                engine,
                identity_for(request),
                content,
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.get("/v1/settings/account/avatar")
    async def read_account_avatar(request: Request):
        avatar = await run_in_threadpool(get_account_avatar, engine, identity_for(request))
        if avatar is None:
            return error(request, 404, "ACCOUNT_AVATAR_NOT_FOUND", "尚未上传头像")
        return Response(
            content=avatar["content"],
            media_type=avatar["content_type"],
            headers={
                "Cache-Control": "private, no-store",
                "ETag": f'"{avatar["sha256"]}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.delete("/v1/settings/account/avatar")
    async def remove_account_avatar(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            value = await run_in_threadpool(delete_account_avatar, engine, identity_for(request))
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.post("/v1/settings/account/email/change")
    async def start_email_change(
        payload: RequestEmailChange,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            value = await run_in_threadpool(
                request_email_change,
                engine,
                identity_for(request),
                settings,
                payload.email,
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.post("/v1/settings/account/email/verify")
    async def finish_email_change(
        payload: VerifyEmailChange,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            value = await run_in_threadpool(
                verify_email_change,
                engine,
                identity_for(request),
                payload.email,
                payload.code,
            )
            return account_settings_view(value)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.post("/v1/settings/account/password")
    async def change_account_password(
        payload: ChangePassword,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        auth_session = getattr(request.state, "auth_session", None)
        if (
            auth_session is None
            or auth_session.kind != "local"
            or auth_session.username is None
            or auth_session.auth_version is None
        ):
            return error(request, 401, "LOGIN_REQUIRED", "请先登录")
        identity = identity_for(request)
        try:
            record = await run_in_threadpool(read_local_auth, engine, auth_session.username)
        except SQLAlchemyError:
            return error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        if record is None or not record.active or record.auth_version != auth_session.auth_version:
            return error(request, 401, "LOGIN_REQUIRED", "登录状态已失效，请重新登录")
        if not await run_in_threadpool(
            verify_password, payload.current_password, record.password_hash
        ):
            return error(request, 400, "INVALID_CURRENT_PASSWORD", "当前密码不正确")
        try:
            value = await run_in_threadpool(get_account_settings, engine, identity)
            new_password_hash = await run_in_threadpool(hash_password, payload.new_password)
            outcome, new_version = await run_in_threadpool(
                change_local_password,
                engine,
                auth_session.username,
                identity,
                record.auth_version,
                new_password_hash,
            )
        except SQLAlchemyError:
            return error(request, 503, "AUTH_UNAVAILABLE", "认证服务暂时不可用")
        if outcome == "conflict":
            return error(
                request,
                409,
                "PASSWORD_CHANGED_ELSEWHERE",
                "密码已在其他位置修改，请重新登录",
            )
        if outcome != "updated" or new_version is None:
            return error(request, 401, "LOGIN_REQUIRED", "登录状态已失效，请重新登录")
        try:
            await sessions.revoke_session(read_session_cookie(request.cookies))
            token = await sessions.open_session(
                identity,
                kind="local",
                remember_me=auth_session.remember_me,
                auth_version=new_version,
                username=auth_session.username,
            )
        except (RedisError, RuntimeError):
            logger.warning("password_changed_session_unavailable")
            token = None
        response = JSONResponse(
            content={**account_settings_view(value), "session_created": token is not None}
        )
        session_cookie, cookie_options = request_cookie_config(
            request.url.scheme, request.url.hostname or ""
        )
        if token is None:
            response.delete_cookie(session_cookie, **cookie_options)
            return response
        max_age = auth_session.cookie_max_age
        if max_age is not None:
            response.set_cookie(session_cookie, token, max_age=max_age, **cookie_options)
        else:
            response.set_cookie(session_cookie, token, **cookie_options)
        return response

    @router.post("/v1/settings/privacy/clear-history")
    async def clear_account_research_history(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(clear_research_history, engine, identity_for(request))
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)

    @router.delete("/v1/settings/account")
    async def remove_account(
        request: Request,
        payload: ConfirmAccountDeletion | None = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        try:
            result = await run_in_threadpool(delete_account, engine, identity)
        except AccountSettingsError as exc:
            return account_settings_failure(request, exc)
        response = JSONResponse(content=result)
        token = read_session_cookie(request.cookies)
        try:
            await sessions.revoke_session(token)
        except RedisError:
            logger.warning("account session token cleanup deferred to revoked membership")
        session_cookie, cookie_options = request_cookie_config(
            request.url.scheme, request.url.hostname or ""
        )
        response.delete_cookie(session_cookie, **cookie_options)
        return response

    return router
