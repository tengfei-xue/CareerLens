"""Personal-data deletion, export and model-authorization endpoints."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from cr_core.personal_authorizations import (
    AuthorizationError,
    list_model_authorizations,
    list_model_usage,
    withdraw_model_authorization,
)
from cr_core.personal_deletion import (
    erase_personal_data,
    personal_deletion_scope_binding,
    preview_personal_deletion,
)
from cr_core.personal_export import export_personal_data
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool


class PersonalDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    scope_binding: str = Field(pattern=r"^[0-9a-f]{64}$")


def create_privacy_router(
    *,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
    error: Callable[[Request, int, str, str], JSONResponse],
    preview_slots: asyncio.Semaphore,
    deletion_slots: asyncio.Semaphore,
    export_slots: asyncio.Semaphore,
) -> APIRouter:
    router = APIRouter()

    @router.post("/v1/privacy/deletion/preview")
    async def preview_personal_data_deletion(
        request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        identity = identity_for(request)
        if preview_slots.locked():
            response = error(
                request, 429, "PERSONAL_DELETION_PREVIEW_BUSY", "An impact check is in progress"
            )
            response.headers["Retry-After"] = "3"
            return response
        async with preview_slots:
            return await run_in_threadpool(preview_personal_deletion, engine, identity)

    @router.post("/v1/privacy/deletion")
    async def delete_personal_data(
        payload: PersonalDeletionRequest,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        if payload.scope_binding != personal_deletion_scope_binding(identity):
            return error(
                request, 409, "PERSONAL_DELETION_SCOPE_CHANGED", "Deletion scope has changed"
            )
        if deletion_slots.locked():
            response = error(
                request, 429, "PERSONAL_DELETION_BUSY", "A deletion is already in progress"
            )
            response.headers["Retry-After"] = "3"
            return response
        async with deletion_slots:
            return await run_in_threadpool(
                erase_personal_data, engine, identity, payload.request_id
            )

    @router.get("/v1/privacy/model-usage")
    async def read_model_usage(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return await run_in_threadpool(
            list_model_usage, engine, identity_for(request), limit=limit, offset=offset
        )

    @router.get("/v1/privacy/model-authorizations")
    async def read_model_authorizations(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    ):
        return await run_in_threadpool(
            list_model_authorizations,
            engine,
            identity_for(request),
            limit=limit,
            offset=offset,
        )

    @router.post("/v1/privacy/model-authorizations/{run_id}/withdrawal")
    async def withdraw_authorization(
        run_id: UUID, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(
                withdraw_model_authorization, engine, identity_for(request), run_id
            )
        except AuthorizationError as exc:
            code = str(exc)
            status = 404 if code == "model_authorization_not_found" else 409
            return error(request, status, code.upper(), "Authorization could not be withdrawn")

    @router.post("/v1/privacy/export", response_class=Response)
    async def download_personal_data(
        request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        identity = identity_for(request)
        if export_slots.locked():
            response = error(request, 429, "PERSONAL_EXPORT_BUSY", "An export is being prepared")
            response.headers["Retry-After"] = "3"
            return response
        async with export_slots:
            content = await run_in_threadpool(export_personal_data, engine, identity)
        return Response(
            content=content,
            media_type="application/json",
            headers={
                "Content-Disposition": 'attachment; filename="cr-personal-data.json"',
            },
        )

    return router
