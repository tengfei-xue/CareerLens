"""Job discovery for the signed-in user and explicitly scoped workspace URLs."""

from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID

from cr_core.sources.jobs.storage import (
    JobDismissal,
    create_discovery_run,
    get_discovery_run,
    get_job_discovery_snapshot,
    get_nowcoder_comparison,
    save_nowcoder_role,
    set_job_dismissal,
)
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Path, Request
from fastapi.responses import Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
)
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from cr_api.http_errors import error


class CreateJobDiscovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    query: StrictStr = Field(min_length=1, max_length=120)
    city: StrictStr | None = Field(default=None, max_length=120)
    limit: StrictInt = Field(default=20, ge=1, le=100)
    platform: Literal["nowcoder"] = "nowcoder"

    @field_validator("query", "city")
    @classmethod
    def text_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("value must contain non-whitespace characters")
        return value


class SaveNowcoderRole(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    request_id: UUID = Field(strict=False)
    fetched_at: AwareDatetime = Field(strict=False)


def create_job_discovery_router(
    *,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter()

    def workspace_missing(request: Request):
        return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")

    async def start_discovery(identity: WorkspaceContext, payload: CreateJobDiscovery):
        return await run_in_threadpool(
            create_discovery_run,
            engine,
            identity,
            payload.request_id,
            query=payload.query,
            city=payload.city,
            limit=payload.limit,
            platform=payload.platform,
        )

    async def read_run(request: Request, identity: WorkspaceContext, run_id: UUID):
        result = await run_in_threadpool(get_discovery_run, engine, identity, run_id)
        if result is None:
            return error(request, 404, "JOB_DISCOVERY_RUN_NOT_FOUND", "Discovery run not found")
        return result

    @router.post("/v1/workspaces/{workspace_id}/jobs/discover", status_code=202)
    async def create_job_discovery(
        workspace_id: UUID,
        payload: CreateJobDiscovery,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        if workspace_id != identity.workspace_id:
            return workspace_missing(request)
        return await start_discovery(identity, payload)

    @router.get("/v1/workspaces/{workspace_id}/jobs")
    async def list_job_discovery(workspace_id: UUID, request: Request):
        identity = identity_for(request)
        if workspace_id != identity.workspace_id:
            return workspace_missing(request)
        return await run_in_threadpool(get_job_discovery_snapshot, engine, identity)

    @router.get("/v1/workspaces/{workspace_id}/jobs/discovery-runs/{run_id}")
    async def read_job_discovery_run(workspace_id: UUID, run_id: UUID, request: Request):
        identity = identity_for(request)
        if workspace_id != identity.workspace_id:
            return workspace_missing(request)
        return await read_run(request, identity, run_id)

    @router.post("/v1/jobs/discover", status_code=202)
    async def create_current_job_discovery(
        payload: CreateJobDiscovery,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await start_discovery(identity_for(request), payload)

    @router.get("/v1/jobs")
    async def read_current_job_discovery(request: Request):
        return await run_in_threadpool(get_job_discovery_snapshot, engine, identity_for(request))

    @router.post("/v1/jobs/dismissals", status_code=204)
    async def dismiss_current_job(
        payload: JobDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        await run_in_threadpool(set_job_dismissal, engine, identity_for(request), payload)
        return Response(status_code=204)

    @router.post("/v1/workspaces/{workspace_id}/jobs/dismissals", status_code=204)
    async def dismiss_workspace_job(
        workspace_id: UUID,
        payload: JobDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        if workspace_id != identity.workspace_id:
            return workspace_missing(request)
        await run_in_threadpool(set_job_dismissal, engine, identity, payload)
        return Response(status_code=204)

    @router.get("/v1/jobs/discovery-runs/{run_id}")
    async def read_current_job_discovery_run(run_id: UUID, request: Request):
        return await read_run(request, identity_for(request), run_id)

    @router.get("/v1/jobs/nowcoder/{job_id}/comparison")
    async def compare_current_nowcoder_role(
        job_id: Annotated[int, Path(ge=1, le=999999999999)],
        fetched_at: AwareDatetime,
        request: Request,
    ):
        return await run_in_threadpool(
            get_nowcoder_comparison, engine, identity_for(request), job_id, fetched_at
        )

    @router.post("/v1/jobs/nowcoder/{job_id}/save")
    async def save_current_nowcoder_role(
        job_id: Annotated[int, Path(ge=1, le=999999999999)],
        payload: SaveNowcoderRole,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            save_nowcoder_role,
            engine,
            identity_for(request),
            job_id,
            payload.fetched_at,
            payload.request_id,
        )

    return router
