"""Account-owned application board and interview reviews."""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from cr_core.role_insights import role_insights
from cr_core.role_progress import (
    BoardChanges,
    SaveReview,
    delete_review,
    get_board,
    list_reviews,
    practice_from_review,
    save_board,
    save_review,
)
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool


def create_role_progress_router(
    *,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter(prefix="/v1/roles")

    @router.get("/insights")
    async def insights(request: Request):
        return await run_in_threadpool(role_insights, engine, identity_for(request))

    @router.get("/board")
    async def board(request: Request):
        return await run_in_threadpool(get_board, engine, identity_for(request))

    @router.put("/board")
    async def change_board(
        payload: BoardChanges, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        return await run_in_threadpool(save_board, engine, identity_for(request), payload)

    @router.get("/{role_id}/reviews")
    async def reviews(
        role_id: UUID, request: Request, offset: Annotated[int, Query(ge=0, le=2147483647)] = 0
    ):
        return await run_in_threadpool(list_reviews, engine, identity_for(request), role_id, offset)

    @router.put("/{role_id}/reviews/{review_id}")
    async def put_review(
        role_id: UUID,
        review_id: UUID,
        payload: SaveReview,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            save_review, engine, identity_for(request), role_id, review_id, payload
        )

    @router.delete("/{role_id}/reviews/{review_id}", status_code=204)
    async def remove_review(
        role_id: UUID,
        review_id: UUID,
        expected_revision: Annotated[int, Query(ge=1)],
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        await run_in_threadpool(
            delete_review, engine, identity_for(request), role_id, review_id, expected_revision
        )

    @router.post("/{role_id}/reviews/{review_id}/practice")
    async def practice(
        role_id: UUID,
        review_id: UUID,
        expected_revision: Annotated[int, Query(ge=1)],
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            practice_from_review,
            engine,
            identity_for(request),
            role_id,
            review_id,
            expected_revision,
        )

    return router
