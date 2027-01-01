"""Interview-preparation schedule HTTP endpoints."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from cr_core.preparation_schedule_service import (
    AddGaps,
    AddManual,
    ApplyPreview,
    ChangeItem,
    ImportReport,
    ImportReportItem,
    PreviewRequest,
    RemoveItems,
    RequirementItem,
    add_diagnostic_gaps,
    add_manual_item,
    add_requirement_item,
    apply_plan_preview,
    change_schedule_item,
    get_schedule,
    import_report_actions,
    import_report_item,
    preview_plan,
    remove_schedule_items,
)
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Request
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool


def create_preparation_schedule_router(
    *,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/preparation-schedule")
    async def read_preparation_schedule(request: Request):
        return await run_in_threadpool(get_schedule, engine, identity_for(request))

    @router.post("/v1/preparation-schedule/items")
    async def create_schedule_item(
        payload: AddManual,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(add_manual_item, engine, identity_for(request), payload)

    @router.patch("/v1/preparation-schedule/items/{item_id}")
    async def patch_schedule_item(
        item_id: UUID,
        payload: ChangeItem,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            change_schedule_item, engine, identity_for(request), item_id, payload
        )

    @router.post("/v1/preparation-schedule/remove-items")
    async def remove_items(
        payload: RemoveItems, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            remove_schedule_items, engine, identity_for(request), payload
        )

    @router.post("/v1/preparation-schedule/diagnostic-gaps")
    async def add_gaps(
        payload: AddGaps, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        return await run_in_threadpool(add_diagnostic_gaps, engine, identity_for(request), payload)

    @router.post("/v1/preparation-schedule/preview")
    async def preview_preparation_schedule(
        payload: PreviewRequest,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(preview_plan, engine, identity_for(request), payload)

    @router.post("/v1/preparation-schedule/import-report")
    async def import_preparation_report(
        payload: ImportReport,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            import_report_actions, engine, identity_for(request), payload
        )

    @router.post("/v1/preparation-schedule/import-report-item")
    async def import_preparation_report_item(
        payload: ImportReportItem,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(import_report_item, engine, identity_for(request), payload)

    @router.post("/v1/preparation-schedule/requirement-items")
    async def create_requirement_schedule_item(
        payload: RequirementItem,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(add_requirement_item, engine, identity_for(request), payload)

    @router.post("/v1/preparation-schedule/apply")
    async def apply_preparation_schedule(
        payload: ApplyPreview,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(apply_plan_preview, engine, identity_for(request), payload)

    return router
