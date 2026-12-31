"""Research task queries, controls, recovery and report endpoints."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from cr_core.config import Settings
from cr_core.preparation_model_policy import load_effective_preparation_model_policy
from cr_core.research.activity import MAX_SEQUENCE, list_task_activity
from cr_core.research.catalog import list_task_catalog, task_overview
from cr_core.research.citation_summary import MAX_SUMMARY_REPORTS, summarize_report_citations
from cr_core.research.model_plans import ModelPlanError
from cr_core.research.model_resume import get_model_publish_recovery, resume_model_publish
from cr_core.research.report import (
    ReportError,
    load_interview_expressions,
    load_task_report,
    read_citation_source,
)
from cr_core.research.tasks import (
    ResearchTaskError,
    close_unrecoverable_task,
    create_task,
    get_task,
    remove_failed_task,
    request_cancel,
    request_pause,
    resume_task,
    retry_failed_task,
)
from cr_core.research.user_interaction import (
    SaveTaskAnswers,
    SubmitTaskAnswers,
    get_task_interaction,
    save_task_answers,
)
from cr_core.sources.acquire import normalize_public_markdown_urls
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import SourceError
from cr_core.storage import storage_client
from cr_core.tenancy import WorkspaceContext
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool


class ResearchBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    max_rounds: StrictInt = Field(default=1, ge=1, le=1)
    max_results: StrictInt = Field(default=10, ge=1, le=10)
    timeout_seconds: StrictInt = Field(default=1200, ge=1, le=1200)


class CreateResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID
    goal: str = Field(min_length=1, max_length=4000)
    source_urls: list[StrictStr] = Field(min_length=1, max_length=3)
    budget: ResearchBudget = Field(default_factory=ResearchBudget)

    @field_validator("goal")
    @classmethod
    def goal_must_contain_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("goal must contain non-whitespace characters")
        return value

    @field_validator("source_urls")
    @classmethod
    def source_urls_must_be_allowed(cls, value: list[str]) -> list[str]:
        try:
            return list(normalize_public_markdown_urls(value))
        except SourceError:
            raise ValueError("source URLs are not allowed") from None


class ResearchTaskCreated(BaseModel):
    task_id: UUID
    run_id: UUID
    generation: int


class RetryFailedTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_version: StrictInt = Field(ge=1, le=2147483647)
    expected_run_id: UUID = Field(strict=False)
    request_id: UUID = Field(strict=False)


class ControlResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["pause", "cancel"]
    expected_version: StrictInt = Field(ge=1, le=2147483647)


class ResumeResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: StrictInt = Field(ge=1, le=2147483647)


class CloseResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: StrictInt = Field(ge=1, le=2147483647)


class ResumeModelPublish(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    run_id: UUID = Field(strict=False)
    request_id: UUID = Field(strict=False)
    expected_resume_no: StrictInt = Field(ge=0, lt=2147483647)


def create_research_router(
    *,
    settings: Settings,
    engine: Engine,
    identity_for: Callable[[Request], WorkspaceContext],
    require_write: Callable[[Request, str | None], None],
    error: Callable[[Request, int, str, str], JSONResponse],
    error_response_model: type[BaseModel],
) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/v1/research-tasks",
        response_model=ResearchTaskCreated,
        status_code=201,
        responses={409: {"model": error_response_model}, 422: {"model": error_response_model}},
    )
    async def submit_research_task(
        payload: CreateResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        try:
            handle = await run_in_threadpool(
                create_task,
                engine,
                identity,
                payload.goal,
                task_id=payload.task_id,
                input_snapshot={"goal": payload.goal, "source_urls": payload.source_urls},
                budget=payload.budget.model_dump(),
            )
        except ResearchTaskError as exc:
            if exc.code == "task_id_conflict":
                return error(
                    request, 409, "TASK_ID_CONFLICT", "Task id conflicts with an existing request"
                )
            if exc.code == "invalid_goal":
                return error(request, 422, "INVALID_GOAL", "Invalid goal")
            if exc.code == "invalid_budget":
                return error(request, 422, "INVALID_BUDGET", "Invalid budget")
            raise
        return ResearchTaskCreated(
            task_id=handle.task_id, run_id=handle.run_id, generation=handle.generation
        )

    async def catalog_response(
        request,
        limit,
        page,
        page_size,
        cursor,
        query,
        status,
        role_id,
        task_kind,
        deliverable,
        date_from,
        date_to,
        timezone_name,
        *,
        results_only=False,
    ):
        identity = identity_for(request)
        try:
            return await run_in_threadpool(
                list_task_catalog,
                engine,
                identity,
                limit=limit,
                page=page,
                page_size=page_size,
                cursor=cursor,
                query=query,
                status=status,
                role_id=role_id,
                task_kind=task_kind,
                deliverable=deliverable,
                date_from=date_from,
                date_to=date_to,
                timezone_name=timezone_name,
                results_only=results_only,
            )
        except ResearchTaskError as exc:
            if exc.code.startswith("invalid_catalog_"):
                return error(request, 422, "INVALID_CATALOG_QUERY", "Invalid catalog query")
            raise

    @router.get("/v1/research-tasks")
    async def research_task_index(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        query: Annotated[str, Query(max_length=200)] = "",
        status: Annotated[str | None, Query(max_length=24)] = None,
        role_id: UUID | None = None,
        task_kind: Annotated[str | None, Query(max_length=32)] = None,
        deliverable: Annotated[str | None, Query(max_length=32)] = None,
        date_from: date | None = None,
        date_to: date | None = None,
        timezone: Annotated[str, Query(max_length=64)] = "Asia/Shanghai",
    ):
        return await catalog_response(
            request,
            limit,
            page,
            page_size,
            cursor,
            query,
            status,
            role_id,
            task_kind,
            deliverable,
            date_from,
            date_to,
            timezone,
        )

    @router.get("/v1/research-results")
    async def research_result_index(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        query: Annotated[str, Query(max_length=200)] = "",
        status: Annotated[str | None, Query(max_length=24)] = None,
        role_id: UUID | None = None,
        task_kind: Annotated[str | None, Query(max_length=32)] = None,
        deliverable: Annotated[str | None, Query(max_length=32)] = None,
        date_from: date | None = None,
        date_to: date | None = None,
        timezone: Annotated[str, Query(max_length=64)] = "Asia/Shanghai",
    ):
        return await catalog_response(
            request,
            limit,
            page,
            page_size,
            cursor,
            query,
            status,
            role_id,
            task_kind,
            deliverable,
            date_from,
            date_to,
            timezone,
            results_only=True,
        )

    @router.get("/v1/research-results/citation-sources")
    async def research_citation_sources(
        request: Request,
        role_id: UUID | None = None,
        report_limit: Annotated[int, Query(ge=1, le=MAX_SUMMARY_REPORTS)] = MAX_SUMMARY_REPORTS,
    ):
        return await run_in_threadpool(
            summarize_report_citations,
            engine,
            identity_for(request),
            role_id=role_id,
            report_limit=report_limit,
        )

    @router.get("/v1/research-tasks/overview")
    async def research_task_overview(request: Request):
        return await run_in_threadpool(task_overview, engine, identity_for(request))

    @router.get("/v1/research-tasks/{task_id}")
    async def research_task_status(task_id: UUID, request: Request):
        identity = identity_for(request)
        try:
            return await run_in_threadpool(get_task, engine, identity, task_id)
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Research task not found")
            raise

    @router.post("/v1/research-tasks/{task_id}/control", status_code=204)
    async def control_research_task(
        task_id: UUID,
        payload: ControlResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        operation = request_pause if payload.action == "pause" else request_cancel
        try:
            await run_in_threadpool(
                operation, engine, identity, task_id, expected_version=payload.expected_version
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "task_version_conflict",
                "task_not_pausable",
                "task_not_cancellable",
                "plan_decision_required",
            }:
                return error(request, 409, exc.code.upper(), "Task control requires a fresh status")
            raise
        return Response(status_code=204)

    @router.post("/v1/research-tasks/{task_id}/close", status_code=204)
    async def close_research_task(
        task_id: UUID,
        payload: CloseResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            await run_in_threadpool(
                close_unrecoverable_task,
                engine,
                identity_for(request),
                task_id,
                expected_version=payload.expected_version,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {"task_version_conflict", "task_not_closable"}:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be closed from the current state"
                )
            raise
        return Response(status_code=204)

    @router.post("/v1/research-tasks/{task_id}/remove", status_code=204)
    async def remove_research_task(
        task_id: UUID,
        payload: CloseResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            await run_in_threadpool(
                remove_failed_task,
                engine,
                identity_for(request),
                task_id,
                expected_version=payload.expected_version,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {"task_version_conflict", "task_not_removable", "invalid_task_version"}:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be removed from the current state"
                )
            raise
        return Response(status_code=204)

    @router.post("/v1/research-tasks/{task_id}/retry", status_code=201)
    async def retry_research_task(
        task_id: UUID,
        payload: RetryFailedTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        try:
            return await run_in_threadpool(
                retry_failed_task,
                engine,
                identity_for(request),
                task_id,
                expected_version=payload.expected_version,
                expected_run_id=payload.expected_run_id,
                request_id=payload.request_id,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "task_version_conflict",
                "task_run_conflict",
                "retry_request_conflict",
                "task_retry_not_allowed",
                "task_retry_limit",
                "interaction_answers_required",
                "interaction_questions_conflict",
            }:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be retried from the current state"
                )
            if exc.code in {"invalid_task_version", "invalid_retry_request"}:
                return error(request, 422, "INVALID_RETRY_REQUEST", "Invalid retry request")
            raise

    @router.post("/v1/research-tasks/{task_id}/resume", status_code=204)
    async def resume_research_task(
        task_id: UUID,
        payload: ResumeResearchTask,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        try:
            await run_in_threadpool(
                resume_task, engine, identity, task_id, expected_version=payload.expected_version
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "task_version_conflict",
                "task_not_resumable",
                "model_recovery_required",
                "plan_not_confirmed",
                "model_result_unknown",
                "resume_key_required",
            }:
                return error(
                    request, 409, exc.code.upper(), "Task cannot be resumed through this operation"
                )
            raise
        return Response(status_code=204)

    @router.get("/v1/research-tasks/{task_id}/model-publish-recovery")
    async def model_publish_recovery(task_id: UUID, request: Request):
        identity = identity_for(request)
        try:
            return await run_in_threadpool(get_model_publish_recovery, engine, identity, task_id)
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            raise

    @router.get("/v1/research-tasks/{task_id}/interaction")
    async def task_interaction(task_id: UUID, request: Request):
        return await run_in_threadpool(get_task_interaction, engine, identity_for(request), task_id)

    async def write_task_answers(task_id, payload, request, origin, *, submit):
        require_write(request, origin)
        identity = identity_for(request)
        try:
            model_policy = await run_in_threadpool(
                load_effective_preparation_model_policy, engine, identity, settings
            )
        except ModelPlanError:
            model_policy = None
        try:
            return await run_in_threadpool(
                save_task_answers,
                engine,
                identity,
                task_id,
                payload,
                submit=submit,
                model_policy=model_policy,
            )
        except ResearchTaskError as exc:
            status = 404 if exc.code in {"task_not_found", "interaction_not_found"} else 409
            return error(request, status, exc.code.upper(), "Reload the current task questions")
        except ValueError:
            return error(request, 422, "INVALID_ANSWERS", "Check each answer before continuing")

    @router.put("/v1/research-tasks/{task_id}/interaction/draft")
    async def save_answers_draft(
        task_id: UUID,
        payload: SaveTaskAnswers,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        return await write_task_answers(task_id, payload, request, origin, submit=False)

    @router.post("/v1/research-tasks/{task_id}/interaction/submit")
    async def submit_answers(
        task_id: UUID,
        payload: SubmitTaskAnswers,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        return await write_task_answers(task_id, payload, request, origin, submit=True)

    @router.post("/v1/research-tasks/{task_id}/model-publish-recovery")
    async def recover_model_publish(
        task_id: UUID,
        payload: ResumeModelPublish,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_write(request, origin)
        identity = identity_for(request)
        try:
            return await run_in_threadpool(
                resume_model_publish,
                engine,
                identity,
                task_id,
                payload.run_id,
                str(payload.request_id),
                expected_resume_no=payload.expected_resume_no,
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Task not found")
            if exc.code in {
                "resume_key_conflict",
                "resume_generation_conflict",
                "model_publish_not_eligible",
                "task_cancelled",
                "task_paused",
            }:
                return error(request, 409, exc.code.upper(), "Recovery requires a fresh status")
            raise

    @router.get("/v1/research-tasks/{task_id}/activity")
    async def research_task_activity(
        task_id: UUID,
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        before: Annotated[int | None, Query(ge=1, le=MAX_SEQUENCE)] = None,
    ):
        identity = identity_for(request)
        try:
            return await run_in_threadpool(
                list_task_activity, engine, identity, task_id, limit=limit, before=before
            )
        except ResearchTaskError as exc:
            if exc.code == "task_not_found":
                return error(request, 404, "TASK_NOT_FOUND", "Research task not found")
            if exc.code == "invalid_activity_query":
                return error(request, 422, "INVALID_ACTIVITY_QUERY", "Invalid activity query")
            raise

    @router.get("/v1/research-tasks/{task_id}/report")
    async def research_task_report(task_id: UUID, request: Request):
        identity = identity_for(request)
        try:

            def read_report():
                report = load_task_report(engine, identity, task_id)
                expressions = load_interview_expressions(engine, identity, report)
                return {**report, "interview_expressions": expressions} if expressions else report

            return await run_in_threadpool(read_report)
        except ReportError as exc:
            if exc.code == "report_not_found":
                return error(request, 404, "REPORT_NOT_FOUND", "Research report not found")
            raise

    @router.get("/v1/research-tasks/{task_id}/citations/{chunk_id}/source")
    async def research_citation_source(task_id: UUID, chunk_id: UUID, request: Request):
        identity = identity_for(request)
        try:
            source = await run_in_threadpool(
                read_citation_source,
                engine,
                identity,
                SnapshotObjects(storage_client(settings), settings.minio_bucket),
                task_id,
                chunk_id,
            )
            return Response(
                source.text,
                media_type="text/plain",
                headers={
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        except (ReportError, SourceError, PermissionError, ValueError):
            return error(request, 404, "CITATION_SOURCE_NOT_FOUND", "Citation source unavailable")

    return router
