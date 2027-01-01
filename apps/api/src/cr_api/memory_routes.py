"""Owner-scoped memory facts, suggestions and reuse preferences."""

import logging
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from cr_core.memory.service import (
    CorrectFact,
    CreateFact,
    FactDecision,
    MemoryError,
    Selection,
    correct_fact,
    create_fact,
    decide_fact,
    list_facts,
    select_facts,
)
from cr_core.memory.suggestions import accept_suggestion, dismiss_suggestion, list_suggestions
from cr_core.preferences import SaveMemoryReuse, get_memory_reuse, save_memory_reuse
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from cr_api.http_errors import error

logger = logging.getLogger("cr.api")


class ReviewMemorySuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    profile_revision: StrictInt = Field(ge=0, le=100000)


def create_memory_router(
    *,
    engine: Engine,
    memory_engine: Engine | None,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter(prefix="/v1/memory")

    def require_memory() -> Engine:
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        return memory_engine

    async def run_memory(
        request: Request, operation: Callable, *args, failure: str | None = None, **kwargs
    ):
        pool = require_memory()
        identity = identity_for(request)
        try:
            return await run_in_threadpool(operation, pool, identity, *args, **kwargs)
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            code = "MEMORY_UNAVAILABLE" if failure else "MEMORY_SUGGESTIONS_UNAVAILABLE"
            logger.warning("%s request_id=%s", code.lower(), request.state.request_id)
            return error(request, 503, code, failure or "Memory suggestions are unavailable")

    @router.get("/reuse")
    async def read_memory_reuse(request: Request):
        require_memory()
        return await run_in_threadpool(get_memory_reuse, engine, identity_for(request))

    @router.put("/reuse")
    async def put_memory_reuse(
        payload: SaveMemoryReuse, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        require_memory()
        return await run_in_threadpool(save_memory_reuse, engine, identity_for(request), payload)

    @router.get("/suggestions")
    async def read_memory_suggestions(request: Request, include_task_answers: bool = False):
        return await run_memory(
            request, list_suggestions, include_task_answers=include_task_answers
        )

    @router.post("/suggestions/{suggestion_id}/acceptance", status_code=201)
    async def accept_memory_suggestion(
        suggestion_id: UUID,
        payload: ReviewMemorySuggestion,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_memory(request, accept_suggestion, suggestion_id, payload.profile_revision)

    @router.post("/suggestions/{suggestion_id}/dismissal", status_code=204)
    async def dismiss_memory_suggestion(
        suggestion_id: UUID,
        payload: ReviewMemorySuggestion,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_memory(
            request, dismiss_suggestion, suggestion_id, payload.profile_revision
        )

    @router.get("/facts")
    async def read_memory_facts(request: Request, page: Annotated[int, Query(ge=0, le=100000)] = 0):
        return await run_memory(
            request,
            list_facts,
            page=page,
            failure="Memory is unavailable; enter profile facts manually",
        )

    @router.post("/facts", status_code=201)
    async def save_memory_fact(
        payload: CreateFact, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        return await run_memory(
            request, create_fact, payload, failure="Memory is unavailable; fact was not saved"
        )

    @router.post("/facts/{fact_id}/correction")
    async def correct_memory_fact(
        fact_id: UUID,
        payload: CorrectFact,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_memory(
            request,
            correct_fact,
            fact_id,
            payload,
            failure="Memory is unavailable; correction was not saved",
        )

    @router.post("/facts/{fact_id}/invalidation")
    async def invalidate_memory_fact(
        fact_id: UUID,
        payload: FactDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_memory(
            request,
            decide_fact,
            fact_id,
            payload,
            failure="Memory is unavailable; fact was not changed",
        )

    @router.post("/facts/{fact_id}/deletion")
    async def delete_memory_fact(
        fact_id: UUID,
        payload: FactDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        return await run_memory(
            request,
            decide_fact,
            fact_id,
            payload,
            delete=True,
            failure="Memory is unavailable; fact was not deleted",
        )

    @router.post("/facts/selection")
    async def choose_memory_facts(
        payload: Selection, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_write(request, origin)
        return await run_memory(
            request,
            select_facts,
            payload,
            failure="Memory is unavailable; enter profile facts manually",
        )

    return router
