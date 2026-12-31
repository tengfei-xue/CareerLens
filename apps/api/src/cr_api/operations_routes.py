"""Health checks and workspace operations endpoints."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from cr_core.access_audit import list_access_events, record_access_decision
from cr_core.config import Settings
from cr_core.database import database_health
from cr_core.operations import get_operations_access, get_operations_snapshot
from cr_core.tenancy import WorkspaceContext
from cr_core.worker_presence import read_worker_presence
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger("cr.api")


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    service: str = "cr-api"


class OperationsAccess(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: bool
    scope: Literal["current_workspace"]
    workspace_name: str
    role: Literal["owner", "admin", "member"]
    identity_mode: Literal["local", "controlled_local"]


def redis_reachable(settings: Settings) -> bool:
    """One bounded connectivity check; no keys, credentials or broker payloads."""
    try:
        with Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_connect_timeout=1,
            socket_timeout=1,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            return client.ping() is True
    except (RedisError, ValueError):
        return False


def create_operations_router(
    *,
    settings: Settings,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
    error: Callable[[Request, int, str, str], JSONResponse],
    error_response_model: type[BaseModel],
    identity_mode: str,
    operations_slots: asyncio.Semaphore,
    ensure_recovery_keys: Callable[[], None] | None = None,
) -> APIRouter:
    router = APIRouter()

    def require_admin_origin(request: Request) -> None:
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(status_code=403, detail="Request origin rejected")
        origin = request.headers.get("origin")
        if origin is not None:
            require_write(request, origin)

    @router.get("/health/live", response_model=Health)
    def live():
        return Health(status="ok")

    @router.get("/health", response_model=Health)
    def health():
        return Health(status="ok")

    @router.get("/v1/admin/access", response_model=OperationsAccess)
    async def admin_access(request: Request):
        require_admin_origin(request)
        identity = identity_for(request)
        try:
            access = await run_in_threadpool(get_operations_access, engine, identity)
        except SQLAlchemyError:
            return error(request, 503, "OPERATIONS_UNAVAILABLE", "Access check unavailable")
        return {**access, "identity_mode": identity_mode}

    @router.get("/v1/admin/operations")
    async def admin_operations(request: Request):
        require_admin_origin(request)
        identity = identity_for(request)
        if operations_slots.locked():
            response = error(request, 429, "OPERATIONS_BUSY", "Operations check is busy")
            response.headers["Retry-After"] = "3"
            return response
        async with operations_slots:
            try:
                if not await run_in_threadpool(
                    record_access_decision, engine, identity, "operations_view"
                ):
                    raise HTTPException(status_code=403, detail="Workspace administrator required")
                snapshot = await run_in_threadpool(get_operations_snapshot, engine, identity)
            except SQLAlchemyError:
                return error(request, 503, "OPERATIONS_UNAVAILABLE", "Operations check unavailable")
            redis_ok = await run_in_threadpool(redis_reachable, settings)
            worker_presence = (
                await run_in_threadpool(read_worker_presence, settings.redis_url.get_secret_value())
                if redis_ok
                else "unavailable"
            )
        return {
            **snapshot,
            "identity_mode": identity_mode,
            "services": {
                "api": "ready",
                "database": "ready",
                "redis": "ready" if redis_ok else "unavailable",
                "worker_heartbeat": worker_presence,
            },
            "connections": {
                "recruitment": "nowcoder_public",
                "learning_search": "github_public_repositories",
            },
            "access_audit": "ready",
        }

    @router.get("/v1/admin/access-audit")
    async def admin_access_audit(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        decision: Literal["allowed", "denied"] | None = None,
        action: Literal["operations_view", "audit_view"] | None = None,
    ):
        require_admin_origin(request)
        identity = identity_for(request)
        if operations_slots.locked():
            response = error(request, 429, "OPERATIONS_BUSY", "Operations check is busy")
            response.headers["Retry-After"] = "3"
            return response
        async with operations_slots:
            try:
                if not await run_in_threadpool(
                    record_access_decision, engine, identity, "audit_view"
                ):
                    raise HTTPException(status_code=403, detail="Workspace administrator required")
                result = await run_in_threadpool(
                    list_access_events,
                    engine,
                    identity,
                    limit=limit,
                    cursor=cursor,
                    decision=decision,
                    action=action,
                )
            except SQLAlchemyError:
                return error(request, 503, "OPERATIONS_UNAVAILABLE", "Access audit unavailable")
            except ValueError:
                return error(request, 422, "INVALID_AUDIT_QUERY", "Invalid access audit query")
        return {**result, "identity_mode": identity_mode}

    @router.get(
        "/health/ready",
        response_model=Health,
        responses={503: {"model": error_response_model}},
    )
    async def ready(request: Request):
        try:
            await run_in_threadpool(database_health, engine)
        except Exception:
            logger.warning("database_not_ready request_id=%s", request.state.request_id)
            return error(request, 503, "DATABASE_NOT_READY", "Database or migration unavailable")
        if ensure_recovery_keys is not None:
            try:
                await run_in_threadpool(ensure_recovery_keys)
            except Exception:
                logger.warning("recovery_keys_not_ready request_id=%s", request.state.request_id)
                return error(
                    request,
                    503,
                    "RECOVERY_KEY_NOT_READY",
                    "Persistent account recovery keys are unavailable",
                )
        return Health(status="ready")

    return router
