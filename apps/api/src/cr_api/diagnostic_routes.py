from collections.abc import Callable
from typing import Literal
from uuid import UUID

from cr_core.diagnostic import DiagnosticInput
from cr_core.diagnostic_persistence import (
    DiagnosticPersistenceError,
    confirm_persisted_review,
    execute_persisted_diagnostic,
    inspect_review,
    mark_reviewed,
    read_result,
    revise_review,
    submit_input,
)
from cr_core.diagnostic_snapshots import RecordSnapshot, list_snapshots, record_snapshot
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictStr, model_validator
from sqlalchemy.engine import Engine
from starlette.concurrency import run_in_threadpool


class DiagnosticReviewChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    normalized_text: StrictStr | None = Field(default=None, min_length=1, max_length=500)
    category: (
        Literal["skill", "responsibility", "experience", "domain_knowledge", "constraint", "other"]
        | None
    ) = None
    priority: (
        Literal["required", "preferred", "responsibility", "constraint", "unspecified"] | None
    ) = None
    decision: Literal["accepted", "excluded"] | None = None
    exclusion_reason: StrictStr | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def non_empty(self):
        if not self.model_fields_set:
            raise ValueError("review change cannot be empty")
        if self.decision == "excluded" and not self.exclusion_reason:
            raise ValueError("exclusion reason is required")
        return self


class ReviseDiagnosticReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    changes: dict[str, DiagnosticReviewChange] = Field(min_length=1, max_length=40)


class DiagnosticDigestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def create_diagnostic_router(
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_host: Callable[[Request], None],
    require_write: Callable[[Request, str | None], None],
) -> APIRouter:
    router = APIRouter()

    @router.post("/v1/diagnostics", status_code=201)
    async def submit_diagnostic(
        payload: DiagnosticInput,
        request: Request,
        origin: str | None = Header(default=None),
    ):
        require_write(request, origin)
        identity = identity_for(request)
        result = await run_in_threadpool(submit_input, engine, identity, payload)
        return await run_in_threadpool(inspect_review, engine, identity, result["session_id"])

    @router.get("/v1/diagnostics")
    async def list_diagnostics(
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10000),
    ):
        from cr_core.diagnostic_persistence import list_diagnostic_sessions

        require_host(request)
        return await run_in_threadpool(
            list_diagnostic_sessions, engine, identity_for(request), limit=limit, offset=offset
        )

    @router.get("/v1/diagnostics/snapshots")
    async def read_diagnostic_snapshots(request: Request):
        require_host(request)
        return await run_in_threadpool(list_snapshots, engine, identity_for(request))

    @router.post("/v1/diagnostics/snapshots", status_code=201)
    async def save_diagnostic_snapshot(
        payload: RecordSnapshot,
        request: Request,
        origin: str | None = Header(default=None),
    ):
        require_write(request, origin)
        return await run_in_threadpool(record_snapshot, engine, identity_for(request), payload)

    @router.get("/v1/diagnostics/{session_id}")
    async def read_diagnostic(session_id: UUID, request: Request):
        require_host(request)
        return await run_in_threadpool(inspect_review, engine, identity_for(request), session_id)

    @router.patch("/v1/diagnostics/{session_id}/review")
    async def edit_diagnostic_review(
        session_id: UUID,
        payload: ReviseDiagnosticReview,
        request: Request,
        origin: str | None = Header(default=None),
    ):
        require_write(request, origin)
        identity = identity_for(request)
        await run_in_threadpool(
            revise_review,
            engine,
            identity,
            session_id,
            expected_digest=payload.expected_digest,
            changes={
                key: value.model_dump(exclude_unset=True) for key, value in payload.changes.items()
            },
        )
        return await run_in_threadpool(inspect_review, engine, identity, session_id)

    @router.post("/v1/diagnostics/{session_id}/reviewed")
    async def review_diagnostic(
        session_id: UUID,
        payload: DiagnosticDigestRequest,
        request: Request,
        origin: str | None = Header(default=None),
    ):
        require_write(request, origin)
        identity = identity_for(request)
        await run_in_threadpool(
            mark_reviewed, engine, identity, session_id, expected_digest=payload.expected_digest
        )
        return await run_in_threadpool(inspect_review, engine, identity, session_id)

    @router.post("/v1/diagnostics/{session_id}/confirmed")
    async def confirm_diagnostic(
        session_id: UUID,
        payload: DiagnosticDigestRequest,
        request: Request,
        origin: str | None = Header(default=None),
    ):
        require_write(request, origin)
        identity = identity_for(request)
        await run_in_threadpool(
            confirm_persisted_review,
            engine,
            identity,
            session_id,
            expected_digest=payload.expected_digest,
        )
        return await run_in_threadpool(inspect_review, engine, identity, session_id)

    @router.post("/v1/diagnostics/{session_id}/execute")
    async def execute_diagnostic(
        session_id: UUID,
        payload: DiagnosticDigestRequest,
        request: Request,
        origin: str | None = Header(default=None),
    ):
        require_write(request, origin)
        return await run_in_threadpool(
            execute_persisted_diagnostic,
            engine,
            identity_for(request),
            session_id,
            expected_digest=payload.expected_digest,
        )

    @router.get("/v1/diagnostics/{session_id}/result")
    async def read_diagnostic_result(session_id: UUID, request: Request):
        require_host(request)
        return await run_in_threadpool(read_result, engine, identity_for(request), session_id)

    return router


def diagnostic_error_status(code: str) -> tuple[int, str]:
    statuses = {
        "diagnostic_session_not_found": (404, "Diagnostic session not found"),
        "diagnostic_review_not_found": (404, "Diagnostic review not found"),
        "diagnostic_result_not_found": (404, "Diagnostic result not found"),
        "stale_or_invalid_confirmation": (
            409,
            "Diagnostic review changed; reload before continuing",
        ),
        "review_draft_required": (409, "Review the current diagnostic requirements first"),
        "reviewed_state_required": (409, "Mark the current diagnostic review as reviewed first"),
        "confirmed_state_required": (409, "Confirm the current diagnostic review before execution"),
        "review_unknown_requirement": (422, "Review contains an unknown requirement"),
        "invalid_review_changes": (422, "Diagnostic review changes are invalid"),
        "stored_snapshot_invalid": (422, "Stored diagnostic input is invalid"),
        "stored_review_invalid": (422, "Stored diagnostic review is invalid"),
        "stored_result_invalid": (422, "Stored diagnostic result is invalid"),
    }
    return statuses.get(code, (422, "Diagnostic request is invalid"))


__all__ = ["DiagnosticPersistenceError", "create_diagnostic_router", "diagnostic_error_status"]
