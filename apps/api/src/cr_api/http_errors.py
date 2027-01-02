"""API error envelopes and domain-to-HTTP exception mappings."""

import json
import logging

from cr_core.learning_discovery import LearningDiscoveryError
from cr_core.memory.service import MemoryError
from cr_core.personal_deletion import PersonalDeletionError
from cr_core.personal_export import PersonalExportError
from cr_core.preferences import PreferenceConflict
from cr_core.preparation import PreparationError
from cr_core.preparation_plans import PreparationPlanError
from cr_core.preparation_schedule_service import ScheduleError
from cr_core.profile import ProfileError
from cr_core.requirement_decisions import RequirementDecisionError
from cr_core.research.errors import ResearchTaskError
from cr_core.resume_import import ResumeImportError
from cr_core.role_import import RoleImportError
from cr_core.roles import RoleError
from cr_core.saved_resources import SavedResourceError
from cr_core.sources.jobs.storage import JobDiscoveryError
from cr_core.sources.library import SourceLibraryError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException

from cr_api.diagnostic_routes import DiagnosticPersistenceError, diagnostic_error_status

logger = logging.getLogger("cr.api")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
    request_id: str


def error(request: Request, status: int, code: str, message: str):
    return JSONResponse(
        status_code=status,
        content=ErrorResponse(
            error=ErrorDetail(code=code, message=message), request_id=request.state.request_id
        ).model_dump(),
        headers={"X-Request-ID": request.state.request_id},
    )


VALIDATION_LABELS = {
    "base_url": "API 地址",
    "api_key": "API Key",
    "models": "模型列表",
    "active_model": "当前模型",
    "enabled": "启用状态",
    "expected_revision": "配置版本",
    "provider": "服务商",
    "display_name": "显示昵称",
    "email": "邮箱",
    "code": "验证码",
    "current_password": "当前密码",
    "new_password": "新密码",
    "time_budget_seconds": "每日时间预算",
    "timezone": "时区",
    "feedback_tone": "反馈语气",
    "daily_minutes": "每日准备时长",
    "preferred_days": "准备日",
    "global_note": "全局备注",
    "notify_report_done": "报告完成通知",
    "notify_overdue": "逾期提醒",
    "use_personal_background": "使用个人背景",
    "use_saved_sources": "使用已保存资料",
}


def validation_error_message(exc: RequestValidationError) -> str:
    messages: list[str] = []
    for item in exc.errors():
        location = item.get("loc") or ()
        field = next(
            (str(part) for part in reversed(location) if not isinstance(part, int)),
            "",
        )
        label = VALIDATION_LABELS.get(field, field or "请求参数")
        validator = str((item.get("ctx") or {}).get("error", ""))
        if validator == "model_provider_active_model_not_in_list":
            message = "当前模型必须位于模型列表中，请先获取模型列表并重新选择"
        elif validator == "model_provider_model_invalid":
            message = "模型 ID 只能包含可见 ASCII 字符，且长度不超过 200"
        elif validator == "model_provider_active_model_invalid":
            message = "当前模型 ID 格式无效"
        elif item.get("type") == "missing":
            message = f"缺少必填字段：{label}"
        elif item.get("type") == "extra_forbidden":
            message = f"请求包含不支持的字段：{field or label}"
        elif item.get("type") in {"string_too_short", "too_short"}:
            message = f"{label}不能为空或长度不足"
        elif item.get("type") in {"string_too_long", "too_long"}:
            message = f"{label}过长"
        else:
            message = f"{label}格式无效"
        if message not in messages:
            messages.append(message)
    return "；".join(messages) or "请求参数校验失败，请检查填写内容"


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/v1/settings/model-providers"):
            return error(request, 422, "MODEL_PROVIDER_INVALID", validation_error_message(exc))
        if request.url.path.startswith("/v1/settings/account"):
            return error(request, 422, "ACCOUNT_SETTINGS_INVALID", validation_error_message(exc))
        if request.url.path == "/v1/preferences":
            return error(request, 422, "PREFERENCES_INVALID", validation_error_message(exc))
        # Only location and type: custom validator messages may echo the input value.
        details = [
            {
                "field": ".".join(str(part) for part in item["loc"]),
                "type": item["type"],
            }
            for item in exc.errors()
        ]
        return error(request, 422, "INVALID_REQUEST", json.dumps(details))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        detail = exc.detail
        message = detail if isinstance(detail, str) else json.dumps(detail)
        return error(request, exc.status_code, "HTTP_ERROR", message)

    @app.exception_handler(PermissionError)
    async def denied(request: Request, exc: PermissionError):
        return error(request, 403, "ACCESS_DENIED", "No active membership for this operation")

    @app.exception_handler(DBAPIError)
    async def database_error(request: Request, exc: DBAPIError):
        if (
            getattr(exc.orig, "sqlstate", None) == "40001"
            and getattr(getattr(exc.orig, "diag", None), "message_primary", None)
            == "personal data transaction is stale"
        ):
            return error(
                request,
                409,
                "PERSONAL_DATA_OPERATION_EXPIRED",
                "Personal data changed; refresh before starting a new operation",
            )
        original = exc.orig
        logger.error(
            "database_request_failed request_id=%s sqlstate=%s driver=%s path=%s",
            request.state.request_id,
            getattr(original, "sqlstate", None),
            type(original).__name__,
            request.url.path,
        )
        return error(request, 500, "INTERNAL_ERROR", "Internal service error")

    @app.exception_handler(PersonalExportError)
    async def personal_export_error(request: Request, exc: PersonalExportError):
        statuses = {
            "personal_export_too_large": (413, "Personal data exceeds the download limit"),
            "personal_export_timeout": (503, "Personal data export timed out; retry later"),
            "personal_export_unavailable": (503, "Personal data export is unavailable"),
        }
        code = str(exc) if str(exc) in statuses else "personal_export_unavailable"
        status, message = statuses[code]
        return error(request, status, code.upper(), message)

    @app.exception_handler(PersonalDeletionError)
    async def personal_deletion_error(request: Request, exc: PersonalDeletionError):
        code = str(exc)
        blockers = {
            "tasks_must_stop": "Tasks must finish before your data can be deleted",
            "model_request_in_flight": "A model request must finish before your data can be deleted",
            "model_usage_requires_reconciliation": "Model usage must be reconciled before your data can be deleted",
            "linked_sources_require_ownership_review": "Linked source ownership must be reviewed before deletion",
            "background_work_must_finish": "Background processing must finish before deletion",
            "linked_records_require_ownership_review": "Linked records require an ownership review before deletion",
        }
        if code in blockers:
            return error(request, 409, code.upper(), blockers[code])
        if code == "personal_deletion_busy":
            response = error(
                request,
                409,
                "PERSONAL_DELETION_BUSY",
                "Personal data is being changed; retry shortly",
            )
            response.headers["Retry-After"] = "3"
            return response
        if code == "personal_deletion_unavailable":
            return error(
                request,
                503,
                "PERSONAL_DELETION_UNAVAILABLE",
                "Personal data deletion is unavailable",
            )
        if code not in {
            "personal_deletion_preview_timeout",
            "personal_deletion_preview_unavailable",
        }:
            code = "personal_deletion_preview_unavailable"
        return error(request, 503, code.upper(), "Deletion impact could not be checked")

    @app.exception_handler(LearningDiscoveryError)
    async def learning_discovery_error(request: Request, exc: LearningDiscoveryError):
        statuses = {
            "learning_topic_invalid": 422,
            "learning_repository_invalid": 422,
            "learning_candidate_missing": 404,
            "learning_readme_missing": 404,
            "learning_readme_too_large": 422,
            "learning_url_invalid": 422,
            "learning_dismissal_limit": 409,
            "learning_search_rate_limited": 429,
            "learning_search_invalid_response": 502,
            "learning_search_unavailable": 503,
        }
        code = exc.code if exc.code in statuses else "learning_search_unavailable"
        return error(request, statuses[code], code.upper(), "Learning resource search failed")

    @app.exception_handler(DiagnosticPersistenceError)
    async def diagnostic_error(request: Request, exc: DiagnosticPersistenceError):
        status, message = diagnostic_error_status(exc.code)
        return error(request, status, exc.code.upper(), message)

    @app.exception_handler(SourceLibraryError)
    async def source_library_error(request: Request, exc: SourceLibraryError):
        return error(request, 422, exc.code.upper(), "Source library filters are invalid")

    @app.exception_handler(ResearchTaskError)
    async def plan_error(request: Request, exc: ResearchTaskError):
        messages = {
            "preparation_model_unavailable": (503, "Model preparation is unavailable"),
            "model_authorization_not_found": (403, "Model authorization is unavailable"),
            "model_quota_exceeded": (409, "Model allowance is insufficient"),
            "plan_authorization_denied": (403, "Plan authorization was denied"),
            "model_consent_invalid": (409, "Model consent changed; review the plan again"),
            "interaction_answers_required": (
                409,
                "Complete the background questions before confirming the plan",
            ),
            "plan_not_found": (404, "Research plan not found"),
            "task_not_found": (404, "Research task not found"),
            "task_id_conflict": (409, "Task id conflicts with an existing request"),
            "plan_not_confirmed": (409, "Confirm the current research plan before execution"),
            "plan_not_editable": (409, "Only a pending plan can be edited or decided"),
            "plan_version_conflict": (409, "Plan changed; reload and review the current version"),
            "plan_revision_limit": (409, "Plan revision limit reached; create a new task"),
        }
        status, message = messages.get(exc.code, (422, "Research plan request is invalid"))
        return error(request, status, exc.code.upper(), message)

    @app.exception_handler(MemoryError)
    async def memory_error(request: Request, exc: MemoryError):
        statuses = {
            "memory_not_found": (404, "Memory fact not found"),
            "memory_id_conflict": (409, "Memory request id conflicts with saved content"),
            "memory_suggestion_stale": (409, "Memory suggestion changed; reload the suggestions"),
            "memory_reuse_disabled": (409, "Enable Memory reuse before selecting facts"),
            "memory_revision_conflict": (409, "Memory fact changed; reload before editing"),
            "memory_duplicate_or_conflict": (409, "An equivalent Memory fact already exists"),
            "memory_invalid_selection": (422, "Memory selection is invalid"),
            "memory_selection_stale": (409, "Selected Memory changed or is unavailable"),
            "memory_selection_budget": (422, "Selected Memory exceeds the input budget"),
        }
        status, message = statuses.get(exc.code, (422, "Memory request is invalid"))
        return error(request, status, exc.code.upper(), message)

    @app.exception_handler(ProfileError)
    async def profile_error(request: Request, exc: ProfileError):
        if exc.code in {"profile_revision_conflict", "profile_request_id_conflict"}:
            return error(
                request,
                409,
                exc.code.upper(),
                "Personal background changed or the request id was reused; reload before saving",
            )
        if exc.code == "profile_source_not_found":
            return error(request, 422, "PROFILE_SOURCE_NOT_FOUND", "Source version is unavailable")
        return error(request, 422, exc.code.upper(), "Personal background request is invalid")

    @app.exception_handler(ResumeImportError)
    async def resume_error(request: Request, exc: ResumeImportError):
        status = 413 if exc.code == "resume_file_too_large" else 422
        response = error(request, status, exc.code.upper(), "Resume preview could not be created")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(JobDiscoveryError)
    async def job_discovery_error(request: Request, exc: JobDiscoveryError):
        status = (
            404
            if exc.code in {"run_not_found", "job_posting_not_found"}
            else 409
            if exc.code.endswith(
                ("conflict", "required", "limit", "query", "in_progress", "platform")
            )
            else 503
        )
        return error(request, status, exc.code.upper(), "Job discovery could not be completed")

    @app.exception_handler(RoleError)
    async def role_error(request: Request, exc: RoleError):
        if exc.code in {"active_role_not_found", "review_not_found"}:
            return error(request, 404, exc.code.upper(), "Role or review not found")
        if exc.code in {
            "role_revision_conflict",
            "role_request_id_conflict",
            "progress_conflict",
            "review_conflict",
        }:
            return error(
                request,
                409,
                exc.code.upper(),
                "Role changed or the request id was reused; reload before saving",
            )
        return error(request, 422, exc.code.upper(), "Role request is invalid")

    @app.exception_handler(ScheduleError)
    async def schedule_error(request: Request, exc: ScheduleError):
        code = str(exc)
        status = (
            404
            if code
            in {
                "schedule_item_not_found",
                "schedule_report_not_found",
                "schedule_role_not_found",
                "schedule_report_item_not_found",
                "schedule_requirement_not_found",
            }
            else (
                409
                if code
                in {
                    "schedule_revision_conflict",
                    "schedule_preview_expired",
                    "schedule_item_exists",
                    "schedule_invalid_transition",
                    "schedule_profile_not_found",
                    "schedule_role_focus_stale",
                }
                else 422
            )
        )
        return error(
            request,
            status,
            code.upper(),
            "Preparation plan changed or is invalid; reload before retrying",
        )

    @app.exception_handler(PreferenceConflict)
    async def preference_conflict(request: Request, exc: PreferenceConflict):
        return error(
            request,
            409,
            "PREFERENCES_REVISION_CONFLICT",
            "Preferences changed; reload before saving",
        )

    @app.exception_handler(SavedResourceError)
    async def saved_resource_error(request: Request, exc: SavedResourceError):
        status = (
            404
            if exc.code
            in {
                "saved_resource_not_found",
                "saved_resource_file_not_found",
            }
            else (
                409
                if exc.code
                in {
                    "saved_resource_revision_conflict",
                    "saved_resource_source_immutable",
                    "saved_resource_duplicate_url",
                    "saved_resource_file_already_attached",
                    "saved_resource_file_must_be_deleted_first",
                    "saved_resource_file_preview_stale",
                }
                else 422
            )
        )
        return error(
            request, status, exc.code.upper(), "Saved resource request could not be completed"
        )

    @app.exception_handler(RoleImportError)
    async def role_import_error(request: Request, exc: RoleImportError):
        status = (
            422
            if exc.code
            in {
                "unsupported_url",
                "invalid_url",
                "robots_disallowed",
                "job_details_not_found",
                "not_html",
                "unsafe_address",
                "job_unavailable",
                "multiple_jobs_found",
                "job_details_too_long",
            }
            else 502
        )
        messages = {
            "unsupported_url": "Only public Nowcoder HTTPS job pages are supported",
            "invalid_url": "The recruitment URL is invalid",
            "robots_disallowed": "The platform does not permit automated reading of this page; enter the job details manually",
            "robots_unavailable": "The platform's access policy could not be verified; enter the job details manually",
            "redirect_denied": "The page redirected; open the latest recruitment link and try again",
            "job_unavailable": "This job page is unavailable or has expired",
            "job_details_not_found": "Could not identify job details; enter them manually",
        }
        return error(
            request,
            status,
            exc.code.upper(),
            messages.get(exc.code, "Could not read this recruitment page"),
        )

    @app.exception_handler(PreparationError)
    async def preparation_error(request: Request, exc: PreparationError):
        if exc.code == "role_not_found":
            return error(request, 404, "ROLE_NOT_FOUND", "Target role is unavailable")
        if exc.code == "profile_not_found":
            return error(request, 409, "PROFILE_NOT_FOUND", "Save your personal background first")
        return error(request, 422, "PREPARATION_INVALID", "Preparation request is invalid")

    @app.exception_handler(RequirementDecisionError)
    async def requirement_decision_error(request: Request, exc: RequirementDecisionError):
        statuses = {
            "role_not_found": (404, "ROLE_NOT_FOUND", "Target role is unavailable"),
            "profile_not_found": (409, "PROFILE_NOT_FOUND", "Save your personal background first"),
            "requirement_not_found": (
                404,
                "REQUIREMENT_NOT_FOUND",
                "Role requirement is unavailable",
            ),
            "requirement_decision_context_stale": (
                409,
                "REQUIREMENT_DECISION_CONTEXT_STALE",
                "Role, background, or requirement changed; reload the role context",
            ),
            "requirement_decision_revision_conflict": (
                409,
                "REQUIREMENT_DECISION_REVISION_CONFLICT",
                "This decision changed elsewhere; reload the role context",
            ),
            "requirement_decision_request_conflict": (
                409,
                "REQUIREMENT_DECISION_REQUEST_CONFLICT",
                "Request id was reused for a different decision",
            ),
        }
        status, code, message = statuses.get(
            exc.code, (422, "REQUIREMENT_DECISION_INVALID", "Requirement decision is invalid")
        )
        return error(request, status, code, message)

    @app.exception_handler(PreparationPlanError)
    async def preparation_plan_error(request: Request, exc: PreparationPlanError):
        statuses = {
            "preparation_plan_not_found": (404, "Preparation draft is unavailable"),
            "no_relevant_published_source": (422, "No relevant published sources are available"),
            "preparation_background_unsupported": (
                422,
                "Saved background exceeds the task input limits",
            ),
            "role_not_found": (404, "Target role is unavailable"),
            "profile_not_found": (409, "Save your personal background first"),
            "preparation_context_stale": (
                409,
                "Role or personal background changed; reload the preparation context",
            ),
            "preparation_request_id_conflict": (
                409,
                "Request id was reused for different preparation settings",
            ),
            "preparation_plan_conflict": (
                409,
                "Preparation draft conflicts with an existing request",
            ),
        }
        status, message = statuses.get(exc.code, (422, "Preparation request is invalid"))
        return error(request, status, exc.code.upper(), message)
