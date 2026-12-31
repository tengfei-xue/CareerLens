"""Owner-scoped profile, resume import and job-discovery scheduling endpoints."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from cr_core.job_intent import derive_job_intent
from cr_core.profile import (
    ReplaceProfile,
    get_profile,
    list_profile_changes,
    replace_profile,
)
from cr_core.resume_import import MAX_FILE_BYTES, ResumeImportError, parse_resume
from cr_core.resume_profile import ConfirmResume, confirm_resume
from cr_core.sources.jobs.automation import ensure_profile_discovery
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger("cr.api")


def schedule_profile_discovery(engine: Engine, identity: WorkspaceContext, profile: dict) -> None:
    try:
        ensure_profile_discovery(engine, identity, profile)
    except Exception:
        logger.exception("profile_job_discovery_schedule_failed")


def create_profile_router(
    *,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
    error: Callable[[Request, int, str, str], JSONResponse],
    resume_slots: asyncio.Semaphore,
) -> APIRouter:
    router = APIRouter()

    @router.post("/v1/profile/parse-resume")
    async def preview_resume(
        request: Request,
        file_format: Literal["pdf", "txt", "md"],
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity_for(request)
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        expected = "application/pdf" if file_format == "pdf" else "text/plain"
        if content_type != expected:
            raise ResumeImportError("resume_unsupported_format")

        async def collect():
            result = bytearray()
            async for chunk in request.stream():
                if len(result) + len(chunk) > MAX_FILE_BYTES:
                    raise ResumeImportError("resume_file_too_large")
                result.extend(chunk)
            return bytes(result)

        try:
            await asyncio.wait_for(resume_slots.acquire(), timeout=1)
        except TimeoutError:
            return error(request, 429, "RESUME_BUSY", "Resume parser is busy; retry later")
        try:
            try:
                data = await asyncio.wait_for(collect(), timeout=10)
            except TimeoutError:
                return error(request, 408, "RESUME_UPLOAD_TIMEOUT", "Resume upload timed out")
            preview = await run_in_threadpool(parse_resume, data, file_format)
            return JSONResponse(preview, headers={"Cache-Control": "no-store"})
        finally:
            resume_slots.release()

    @router.post("/v1/profile/import-resume")
    async def save_reviewed_resume(
        payload: ConfirmResume,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)

        def persist():
            saved = confirm_resume(engine, identity, payload)
            schedule_profile_discovery(engine, identity, saved)
            return saved

        value = await run_in_threadpool(persist)
        return JSONResponse(jsonable_encoder(value), headers={"Cache-Control": "no-store"})

    @router.get("/v1/profile")
    async def read_profile(request: Request):
        return await run_in_threadpool(get_profile, engine, identity_for(request))

    @router.get("/v1/profile/job-intent")
    async def read_profile_job_intent(request: Request):
        profile = await run_in_threadpool(get_profile, engine, identity_for(request))
        result = derive_job_intent(profile)
        return JSONResponse(content=result, headers={"Cache-Control": "private, no-store"})

    @router.get("/v1/profile/changes")
    async def read_profile_changes(request: Request, limit: Annotated[int, Query(ge=1, le=20)] = 8):
        return await run_in_threadpool(
            list_profile_changes, engine, identity_for(request), limit=limit
        )

    @router.put("/v1/profile")
    async def save_profile(
        payload: ReplaceProfile,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)

        def persist():
            saved = replace_profile(engine, identity, payload)
            schedule_profile_discovery(engine, identity, saved)
            return saved

        return await run_in_threadpool(persist)

    return router
