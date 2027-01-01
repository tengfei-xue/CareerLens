import asyncio
import json
import logging
import math
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from cr_core.config import Settings, get_settings
from cr_core.database import create_db_engine
from cr_core.learning_discovery import (
    LearningDiscoveryError,
    discovery_topic_reasons,
    discovery_topics,
    read_learning_preview,
    search_learning_repositories,
)
from cr_core.learning_pagination import paginate_learning_items
from cr_core.learning_refresh import (
    dismissed_learning_urls,
    read_refresh,
    refresh_context_status,
    refresh_learning_now,
    set_learning_dismissal,
    visible_learning_items,
)
from cr_core.learning_results import latest_learning_results, save_learning_result
from cr_core.local_auth import local_auth_version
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
from cr_core.personal_deletion import PersonalDeletionError
from cr_core.personal_export import PersonalExportError
from cr_core.preferences import (
    PreferenceConflict,
    SaveMemoryReuse,
    SavePreferences,
    get_memory_reuse,
    get_preferences,
    save_memory_reuse,
    save_preferences,
)
from cr_core.preparation import (
    PreparationError,
    get_role_preparation_context,
    get_role_profile_comparison,
)
from cr_core.preparation_execution import (
    ConvertPreparationPlan,
    PreparationSourceMissing,
    convert_preparation_plan,
)
from cr_core.preparation_model_policy import load_effective_preparation_model_policy
from cr_core.preparation_plans import (
    CreatePreparationPlan,
    PreparationDraftSummary,
    PreparationPlanError,
    create_preparation_plan,
    get_preparation_plan,
    list_preparation_drafts,
)
from cr_core.preparation_schedule_service import (
    ScheduleError,
)
from cr_core.profile import ProfileError
from cr_core.requirement_decisions import (
    RequirementDecisionError,
    SaveRequirementDecision,
    save_requirement_decision,
)
from cr_core.research.model_plans import ModelPlanError, decide_model_plan, get_model_plan
from cr_core.research.plan_reader import get_research_plan
from cr_core.research.plan_writer import decide_research_plan, revise_research_plan
from cr_core.research.planning import PlanContent, ProfileInput
from cr_core.research.plans import create_plan
from cr_core.research.reminders import list_task_reminders
from cr_core.research.tasks import (
    ResearchTaskError,
)
from cr_core.resume_import import ResumeImportError
from cr_core.role_diagnostics import role_diagnostic_aggregate
from cr_core.role_import import RoleImportError, parse_role_url
from cr_core.roles import RoleError, SaveUserRole, get_role, list_roles, save_role
from cr_core.saved_resources import (
    SavedResourceError,
    active_saved_urls,
    bind_saved_source,
    get_saved_resource,
)
from cr_core.sources.jobs.storage import (
    JobDiscoveryError,
    JobDismissal,
    create_discovery_run,
    get_discovery_run,
    get_job_discovery_snapshot,
    get_nowcoder_comparison,
    save_nowcoder_role,
    set_job_dismissal,
)
from cr_core.sources.library import SourceLibraryError
from cr_core.sources.publication import SnapshotObjects
from cr_core.sources.snapshot import SourceError
from cr_core.storage import storage_client
from cr_core.tenancy import (
    WorkspaceContext,
    personal_data_operation,
)
from fastapi import APIRouter, FastAPI, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
)
from redis.asyncio import Redis as AsyncRedis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from cr_api.account_routes import create_account_router
from cr_api.auth_sessions import AuthSessions
from cr_api.diagnostic_routes import (
    DiagnosticPersistenceError,
    create_diagnostic_router,
    diagnostic_error_status,
)
from cr_api.local_auth import (
    LocalAuthStore,
    is_trusted_origin,
    load_or_create_local_auth_secret,
    read_legacy_recovery_secret,
    read_session_cookie,
    request_cookie_config,
)
from cr_api.local_auth_routes import local_auth_router
from cr_api.model_settings_routes import create_model_settings_router
from cr_api.operations_routes import create_operations_router
from cr_api.preparation_schedule_routes import create_preparation_schedule_router
from cr_api.privacy_routes import create_privacy_router
from cr_api.profile_routes import create_profile_router
from cr_api.rate_limit import RateLimitExceeded, enforce_sliding_window, hashed_key
from cr_api.recovery_keys import LocalRecoveryKeys
from cr_api.research_routes import create_research_router
from cr_api.saved_resource_routes import create_saved_resource_router

logger = logging.getLogger("cr.api")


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


class ParseRoleUrl(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    url: StrictStr = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def url_must_have_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("url must contain non-whitespace characters")
        return value


class LearningDismissal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    url: str = Field(max_length=220)
    dismissed: bool


class DiscoverLearningResources(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    role_id: UUID = Field(strict=False)
    topic: StrictStr | None = Field(default=None, min_length=1, max_length=32)
    page: StrictInt = Field(default=1, ge=1, le=10000)
    page_size: StrictInt = Field(default=8, ge=1, le=8)


class LearningPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    role_id: UUID = Field(strict=False)
    topic: StrictStr = Field(min_length=1, max_length=32)
    repository: StrictStr = Field(pattern=r"^[A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def saved_github_repository(url: str | None) -> str | None:
    """Extract an owner/repository pair from a saved GitHub link, or None."""
    if not url:
        return None
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]{1,100}/[A-Za-z0-9_.-]{1,100})/?", url)
    if match is None or match[1].split("/")[1] in {".", ".."}:
        return None
    return match[1]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
    request_id: str


class RoleRequirementDecisionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    role_id: UUID
    requirement_line: StrictInt = Field(ge=1)
    revision: StrictInt = Field(ge=1, le=100000)
    requirement_sha256: StrictStr = Field(pattern=r"^[a-f0-9]{64}$")
    role_revision: StrictInt = Field(ge=1)
    role_sha256: StrictStr = Field(pattern=r"^[a-f0-9]{64}$")
    profile_revision: StrictInt = Field(ge=1)
    profile_sha256: StrictStr = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["has_experience", "no_experience", "unsure"] | None
    detail: StrictStr
    origin: Literal["user_self_report"]
    created_at: datetime


class CreateProfilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID
    input: ProfileInput


class EditProfilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=1, le=20)
    content: PlanContent


class DecideProfilePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=1, le=20)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["confirmed", "rejected"]


AUTHENTICATION_READ_ATTEMPTS = 2
AUTHENTICATION_READ_RETRY_DELAY_SECONDS = 0.05


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # Redis 保存会话和验证码密钥。账号恢复码使用独立的持久密钥环。
    local_auth_secret = load_or_create_local_auth_secret(settings.redis_url.get_secret_value())
    engine = create_db_engine(settings)
    recovery_keys = LocalRecoveryKeys(
        engine,
        settings.recovery_key_file,
        lambda: read_legacy_recovery_secret(settings.redis_url.get_secret_value()),
    )
    memory_engine = create_db_engine(settings, pool_size=1, max_overflow=0)
    app_redis = AsyncRedis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=2,
        socket_timeout=2,
        retry=Retry(NoBackoff(), 0),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await app_redis.aclose()
            engine.dispose()
            if memory_engine is not None:
                memory_engine.dispose()

    app = FastAPI(title="CR API", version="0.1.0", lifespan=lifespan)
    sessions = AuthSessions(app_redis)
    local_store = LocalAuthStore(app_redis, local_auth_secret)
    app.include_router(
        local_auth_router(
            engine=engine,
            store=local_store,
            sessions=sessions,
            secret=local_auth_secret,
            recovery_keys=recovery_keys,
        )
    )

    def verify_local_session(identity: WorkspaceContext, expected_version: int) -> bool:
        return local_auth_version(engine, identity) == expected_version

    async def read_authenticated_session(request: Request):
        token = read_session_cookie(request.cookies)
        for attempt in range(AUTHENTICATION_READ_ATTEMPTS):
            try:
                auth_session = await sessions.get_session(token)
                if auth_session is None:
                    return None
                identity = auth_session.identity
                if auth_session.kind != "local" or auth_session.auth_version is None:
                    return None
                if not await run_in_threadpool(
                    verify_local_session, identity, auth_session.auth_version
                ):
                    return None
                return auth_session
            except (RedisError, SQLAlchemyError):
                if attempt + 1 >= AUTHENTICATION_READ_ATTEMPTS:
                    raise
                logger.warning(
                    "authentication_read_retry request_id=%s",
                    request.state.request_id,
                )
                await asyncio.sleep(AUTHENTICATION_READ_RETRY_DELAY_SECONDS)
        return None

    resume_slots = asyncio.Semaphore(2)
    personal_export_slots = asyncio.Semaphore(1)
    personal_deletion_preview_slots = asyncio.Semaphore(1)
    personal_deletion_slots = asyncio.Semaphore(1)
    operations_slots = asyncio.Semaphore(2)
    learning_search_slots = asyncio.Semaphore(2)
    preparation_source_slots = asyncio.Semaphore(1)
    next_learning_preview = 0.0
    next_learning_publish = 0.0
    learning_search_cooldowns: dict[tuple[str, str], float] = {}

    def learning_search_retry_after(identity: WorkspaceContext) -> int:
        """Per-owner cooldown: one account's refresh must never throttle another account."""
        now = time.monotonic()
        key = (str(identity.workspace_id), str(identity.actor_id))
        remaining = learning_search_cooldowns.get(key, 0.0) - now
        if remaining <= 0:
            learning_search_cooldowns.pop(key, None)
            return 0
        if len(learning_search_cooldowns) > 2048:
            for stale in [
                item for item, until in learning_search_cooldowns.items() if until <= now
            ]:
                learning_search_cooldowns.pop(stale, None)
        return max(1, math.ceil(remaining))

    def mark_learning_search(identity: WorkspaceContext, seconds: float) -> None:
        learning_search_cooldowns[(str(identity.workspace_id), str(identity.actor_id))] = (
            time.monotonic() + seconds
        )

    identity_mode = "local"

    def controlled_identity(request: Request) -> WorkspaceContext:
        identity = getattr(request.state, "identity", None)
        if identity is None:
            raise HTTPException(status_code=401, detail="Login required")
        return identity

    def require_local_write_origin(request: Request, origin: str | None) -> None:
        if not is_trusted_origin(origin, str(request.url)):
            raise HTTPException(status_code=403, detail="Request origin rejected")

    def error(request: Request, status: int, code: str, message: str):
        return JSONResponse(
            status_code=status,
            content=ErrorResponse(
                error=ErrorDetail(code=code, message=message), request_id=request.state.request_id
            ).model_dump(),
            headers={"X-Request-ID": request.state.request_id},
        )

    async def authenticated_response(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and (
            request.headers.get("sec-fetch-site") == "cross-site"
            or not is_trusted_origin(request.headers.get("origin"), str(request.url))
        ):
            return error(request, 403, "ORIGIN_REJECTED", "Request origin rejected")
        try:
            auth_session = await read_authenticated_session(request)
            if auth_session is None:
                return error(request, 401, "LOGIN_REQUIRED", "Login required")
        except PermissionError:
            return error(request, 403, "ACCESS_DENIED", "No active workspace membership")
        except (RedisError, SQLAlchemyError):
            return error(request, 503, "AUTH_UNAVAILABLE", "Authentication temporarily unavailable")
        request.state.identity = auth_session.identity
        request.state.auth_session = auth_session
        response = await call_next(request)
        if auth_session.cookie_max_age is not None:
            session_cookie, cookie_options = request_cookie_config(
                request.url.scheme, request.url.hostname or ""
            )
            # A password change or account removal already rotated or cleared it.
            if any(
                header.startswith(session_cookie + "=")
                for header in response.headers.getlist("set-cookie")
            ):
                return response
            response.set_cookie(
                session_cookie,
                request.cookies.get(session_cookie, ""),
                max_age=auth_session.cookie_max_age,
                **cookie_options,
            )
        return response

    public_local_auth = {
        "/v1/auth/captcha",
        "/v1/auth/register",
        "/v1/auth/login",
        "/v1/auth/recover-password",
        "/v1/auth/logout",
    }

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        try:
            request.state.request_id = str(UUID(request.headers.get("x-request-id", "")))
        except ValueError:
            request.state.request_id = str(uuid4())
        protected = (
            request.url.path.startswith("/v1/") and request.url.path not in public_local_auth
        )
        try:
            with personal_data_operation():
                response = (
                    await authenticated_response(request, call_next)
                    if protected
                    else await call_next(request)
                )
        except Exception:
            logger.error("request_failed request_id=%s", request.state.request_id)
            response = error(request, 500, "INTERNAL_ERROR", "Internal service error")
        response.headers["X-Request-ID"] = request.state.request_id
        if (
            protected
            or request.url.path.startswith("/v1/auth/")
            or request.url.path == "/auth/logout"
            or request.url.path == "/v1/roles"
            or request.url.path.startswith(
                (
                    "/v1/privacy/",
                    "/v1/admin/",
                    "/v1/learning-resources/",
                    "/v1/memory/",
                    "/v1/roles/",
                    "/v1/jobs/",
                    "/v1/workspaces/",
                )
            )
            or request.url.path.endswith(
                (
                    "/model-publish-recovery",
                    "/interaction",
                    "/interaction/draft",
                    "/interaction/submit",
                    "/report",
                )
            )
        ):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # 登录始终启用：跨域时反射回环来源；同源部署不依赖 CORS。
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost|\[::1\]|::1)(:\d+)?$",
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
        expose_headers=["Content-Disposition", "X-File-SHA256"],
        allow_credentials=True,
    )

    validation_labels = {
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
            label = validation_labels.get(field, field or "请求参数")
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
        if exc.code in {"role_revision_conflict", "role_request_id_conflict"}:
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

    class ReviewMemorySuggestion(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
        profile_revision: StrictInt = Field(ge=0, le=100000)

    def require_memory(request: Request) -> None:
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")

    memory_routes = APIRouter()

    @memory_routes.get("/v1/memory/reuse")
    async def read_memory_reuse(request: Request):
        require_memory(request)
        return await run_in_threadpool(get_memory_reuse, engine, controlled_identity(request))

    @memory_routes.put("/v1/memory/reuse")
    async def put_memory_reuse(
        payload: SaveMemoryReuse, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        require_memory(request)
        return await run_in_threadpool(
            save_memory_reuse, engine, controlled_identity(request), payload
        )

    @memory_routes.get("/v1/memory/suggestions")
    async def read_memory_suggestions(request: Request, include_task_answers: bool = False):
        require_memory(request)
        try:
            return await run_in_threadpool(
                list_suggestions,
                memory_engine,
                controlled_identity(request),
                include_task_answers=include_task_answers,
            )
        except (HTTPException, PermissionError):
            raise
        except Exception:
            logger.warning("memory_suggestions_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_SUGGESTIONS_UNAVAILABLE", "Memory suggestions are unavailable"
            )

    @memory_routes.post("/v1/memory/suggestions/{suggestion_id}/acceptance", status_code=201)
    async def accept_memory_suggestion(
        suggestion_id: UUID,
        payload: ReviewMemorySuggestion,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        require_memory(request)
        try:
            return await run_in_threadpool(
                accept_suggestion,
                memory_engine,
                controlled_identity(request),
                suggestion_id,
                payload.profile_revision,
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_suggestions_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_SUGGESTIONS_UNAVAILABLE", "Memory suggestions are unavailable"
            )

    @memory_routes.post("/v1/memory/suggestions/{suggestion_id}/dismissal", status_code=204)
    async def dismiss_memory_suggestion(
        suggestion_id: UUID,
        payload: ReviewMemorySuggestion,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        require_memory(request)
        try:
            await run_in_threadpool(
                dismiss_suggestion,
                memory_engine,
                controlled_identity(request),
                suggestion_id,
                payload.profile_revision,
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_suggestions_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_SUGGESTIONS_UNAVAILABLE", "Memory suggestions are unavailable"
            )
        return Response(status_code=204)

    @memory_routes.get("/v1/memory/facts")
    async def read_memory_facts(request: Request, page: Annotated[int, Query(ge=0, le=100000)] = 0):
        require_memory(request)
        try:
            return await run_in_threadpool(
                list_facts, memory_engine, controlled_identity(request), page=page
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request,
                503,
                "MEMORY_UNAVAILABLE",
                "Memory is unavailable; enter profile facts manually",
            )

    @memory_routes.post("/v1/memory/facts", status_code=201)
    async def save_memory_fact(
        payload: CreateFact, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                create_fact, memory_engine, controlled_identity(request), payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_UNAVAILABLE", "Memory is unavailable; fact was not saved"
            )

    @memory_routes.post("/v1/memory/facts/{fact_id}/correction")
    async def correct_memory_fact(
        fact_id: UUID,
        payload: CorrectFact,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                correct_fact, memory_engine, controlled_identity(request), fact_id, payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request,
                503,
                "MEMORY_UNAVAILABLE",
                "Memory is unavailable; correction was not saved",
            )

    @memory_routes.post("/v1/memory/facts/{fact_id}/invalidation")
    async def invalidate_memory_fact(
        fact_id: UUID,
        payload: FactDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                decide_fact, memory_engine, controlled_identity(request), fact_id, payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_UNAVAILABLE", "Memory is unavailable; fact was not changed"
            )

    @memory_routes.post("/v1/memory/facts/{fact_id}/deletion")
    async def delete_memory_fact(
        fact_id: UUID,
        payload: FactDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                decide_fact,
                memory_engine,
                controlled_identity(request),
                fact_id,
                payload,
                delete=True,
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request, 503, "MEMORY_UNAVAILABLE", "Memory is unavailable; fact was not deleted"
            )

    @memory_routes.post("/v1/memory/facts/selection")
    async def choose_memory_facts(
        payload: Selection, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        if memory_engine is None:
            raise HTTPException(status_code=404, detail="Not found")
        try:
            return await run_in_threadpool(
                select_facts, memory_engine, controlled_identity(request), payload
            )
        except (HTTPException, MemoryError, PermissionError):
            raise
        except Exception:
            logger.warning("memory_unavailable request_id=%s", request.state.request_id)
            return error(
                request,
                503,
                "MEMORY_UNAVAILABLE",
                "Memory is unavailable; enter profile facts manually",
            )

    app.include_router(memory_routes)

    @app.get("/v1/preferences")
    async def read_preferences(request: Request):
        return await run_in_threadpool(get_preferences, engine, controlled_identity(request))

    @app.get("/v1/task-reminders")
    async def read_task_reminders(request: Request):
        return await run_in_threadpool(list_task_reminders, engine, controlled_identity(request))

    @app.put("/v1/preferences")
    async def put_preferences(
        payload: SavePreferences,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_preferences, engine, controlled_identity(request), payload
        )

    @app.get("/v1/learning-resources/context/{role_id}")
    async def learning_resource_context(role_id: UUID, request: Request):
        identity = controlled_identity(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        reasons = discovery_topic_reasons(context)
        recent = await run_in_threadpool(
            latest_learning_results, engine, identity, role_id, context
        )
        return {
            "provider": "github-public-repositories",
            "role_id": role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
            "topics": list(reasons),
            "topic_reasons": reasons,
            "recent_results": [recent[topic] for topic in reasons if topic in recent],
        }

    @app.get("/v1/learning-resources/context/{role_id}/snapshot")
    async def read_learning_snapshot(
        role_id: UUID, request: Request, topic: Annotated[str, Query(min_length=1, max_length=32)]
    ):
        from cr_core.learning_publication import reviewed_snapshot_status

        identity = controlled_identity(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        if topic not in discovery_topics(context):
            raise LearningDiscoveryError("learning_topic_invalid")
        return await run_in_threadpool(reviewed_snapshot_status, engine, identity, topic)

    @app.post("/v1/learning-resources/context/{role_id}/snapshot")
    async def import_learning_snapshot(
        role_id: UUID,
        request: Request,
        topic: Annotated[str, Query(min_length=1, max_length=32)],
        origin: Annotated[str | None, Header()] = None,
    ):
        from cr_core.learning_catalog import reviewed_learning_document
        from cr_core.learning_publication import reviewed_snapshot_status

        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        context = await run_in_threadpool(get_role_preparation_context, engine, identity, role_id)
        if topic not in discovery_topics(context) or reviewed_learning_document(topic) is None:
            raise LearningDiscoveryError("learning_topic_invalid")
        current = await run_in_threadpool(reviewed_snapshot_status, engine, identity, topic)
        if current and current["source_version_id"]:
            return current
        await publish_preparation_source(identity, topic)
        return await run_in_threadpool(reviewed_snapshot_status, engine, identity, topic)

    @app.get("/v1/learning-resources/automatic")
    async def read_automatic_learning_resources(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=8)] = 8,
    ):
        return await run_in_threadpool(
            read_refresh,
            engine,
            controlled_identity(request),
            page=page,
            page_size=page_size,
        )

    @app.post("/v1/learning-resources/dismissals", status_code=204)
    async def update_learning_dismissal(
        payload: LearningDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        await run_in_threadpool(
            set_learning_dismissal,
            engine,
            controlled_identity(request),
            payload.url,
            payload.dismissed,
        )
        return Response(status_code=204)

    @app.post("/v1/learning-resources/discover")
    async def discover_learning_resources(
        payload: DiscoverLearningResources,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        context = await run_in_threadpool(
            get_role_preparation_context, engine, identity, payload.role_id
        )
        topics = discovery_topics(context)
        topic = payload.topic or next(iter(topics), None)
        if topic is None or topic not in topics:
            raise LearningDiscoveryError("learning_topic_invalid")
        # Anonymous provider quota: one new search per owner every 10s; the concurrency
        # semaphore protects the shared upstream without letting one account block another.
        retry_after = learning_search_retry_after(identity)
        if retry_after or learning_search_slots.locked():
            code = "LEARNING_SEARCH_RATE_LIMITED" if retry_after else "LEARNING_SEARCH_BUSY"
            response = error(request, 429, code, "Retry search later")
            response.headers["Retry-After"] = str(retry_after or 2)
            return response
        mark_learning_search(identity, 10)
        async with learning_search_slots:
            result = await run_in_threadpool(search_learning_repositories, topic)
        result = {
            **result,
            "role_id": payload.role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
        }
        await run_in_threadpool(save_learning_result, engine, identity, result)
        items = result["items"]
        if items:
            dismissed = await run_in_threadpool(dismissed_learning_urls, engine, identity)
            items = visible_learning_items(items, dismissed)
        page_items, pagination = paginate_learning_items(
            items, page=payload.page, page_size=payload.page_size
        )
        saved = await run_in_threadpool(
            active_saved_urls, engine, identity, [item["url"] for item in page_items]
        )
        return {
            **result,
            "items": [{**item, "saved": item["url"] in saved} for item in page_items],
            **pagination,
            "role_id": payload.role_id,
            "role_revision": context["role"]["revision"],
            "profile_revision": context["profile"]["revision"],
        }

    @app.post("/v1/learning-resources/refresh")
    async def refresh_learning_resources(
        request: Request,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        page_size: Annotated[int, Query(ge=1, le=8)] = 8,
        role_id: UUID | None = None,
        topic: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
        origin: Annotated[str | None, Header()] = None,
    ):
        """Re-run discovery for the owner's current role instead of replaying the last result."""
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if role_id is None and topic is None:
            context_status = await run_in_threadpool(refresh_context_status, engine, identity)
        else:
            context_status = await run_in_threadpool(
                refresh_context_status,
                engine,
                identity,
                role_id=role_id,
                topic=topic,
            )
        if context_status != "available":
            failures = {
                "profile_missing": (
                    "LEARNING_PROFILE_MISSING",
                    "Complete and save your background before refreshing learning resources",
                ),
                "role_missing": (
                    "LEARNING_ROLE_MISSING",
                    "Add a target role before refreshing learning resources",
                ),
                "topic_missing": (
                    "LEARNING_TOPIC_MISSING",
                    "The target role has no recognized technical topic for learning discovery",
                ),
            }
            code, detail = failures[context_status]
            return error(request, 409, code, detail)
        retry_after = learning_search_retry_after(identity)
        if retry_after or learning_search_slots.locked():
            code = "LEARNING_SEARCH_RATE_LIMITED" if retry_after else "LEARNING_SEARCH_BUSY"
            response = error(request, 429, code, "Retry search later")
            response.headers["Retry-After"] = str(retry_after or 2)
            return response
        mark_learning_search(identity, 10)
        async with learning_search_slots:
            selection = (
                {"role_id": role_id, "topic": topic}
                if role_id is not None or topic is not None
                else {}
            )
            return await run_in_threadpool(
                refresh_learning_now,
                engine,
                identity,
                **selection,
                page=page,
                page_size=page_size,
            )

    @app.post("/v1/learning-resources/preview")
    async def preview_learning_resource(
        payload: LearningPreviewInput,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        nonlocal next_learning_preview
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        context = await run_in_threadpool(
            get_role_preparation_context, engine, identity, payload.role_id
        )
        if payload.topic not in discovery_topics(context):
            raise LearningDiscoveryError("learning_topic_invalid")
        role_revision = context["role"]["revision"]
        profile_revision = context["profile"]["revision"]
        recent = await run_in_threadpool(
            latest_learning_results, engine, identity, payload.role_id, context
        )
        items = recent.get(payload.topic, {}).get("items", [])
        if not any(item["title"] == payload.repository for item in items):
            automatic = (await run_in_threadpool(read_refresh, engine, identity))["result"]
            if (
                not automatic
                or str(automatic["role_id"]) != str(payload.role_id)
                or automatic["role_revision"] != role_revision
                or automatic["profile_revision"] != profile_revision
                or automatic["topic"] != payload.topic
                or not any(item["title"] == payload.repository for item in automatic["items"])
            ):
                raise LearningDiscoveryError("learning_candidate_missing")
        if learning_search_slots.locked() or time.monotonic() < next_learning_preview:
            raise LearningDiscoveryError("learning_search_rate_limited")
        next_learning_preview = time.monotonic() + 2
        async with learning_search_slots:
            return await run_in_threadpool(read_learning_preview, payload.repository)

    @app.post("/v1/learning-resources/publish")
    async def publish_learning_candidate(
        payload: LearningPreviewInput,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        from cr_core.learning_publication import publish_candidate_document

        nonlocal next_learning_publish
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        context = await run_in_threadpool(
            get_role_preparation_context, engine, identity, payload.role_id
        )
        if payload.topic not in discovery_topics(context):
            raise LearningDiscoveryError("learning_topic_invalid")
        role_revision = context["role"]["revision"]
        profile_revision = context["profile"]["revision"]
        recent = await run_in_threadpool(
            latest_learning_results, engine, identity, payload.role_id, context
        )
        items = recent.get(payload.topic, {}).get("items", [])
        if not any(item["title"] == payload.repository for item in items):
            automatic = (await run_in_threadpool(read_refresh, engine, identity))["result"]
            if (
                not automatic
                or str(automatic["role_id"]) != str(payload.role_id)
                or automatic["role_revision"] != role_revision
                or automatic["profile_revision"] != profile_revision
                or automatic["topic"] != payload.topic
                or not any(item["title"] == payload.repository for item in automatic["items"])
            ):
                raise LearningDiscoveryError("learning_candidate_missing")
        if learning_search_slots.locked() or time.monotonic() < next_learning_publish:
            raise LearningDiscoveryError("learning_search_rate_limited")
        next_learning_publish = time.monotonic() + 2

        def publish():
            client = storage_client(settings)
            try:
                result = publish_candidate_document(
                    engine,
                    identity,
                    SnapshotObjects(client, settings.minio_bucket),
                    payload.repository,
                )
            finally:
                client.close()
            bind_saved_source(
                engine,
                identity,
                f"https://github.com/{payload.repository}",
                result.source_id,
                result.source_version_id,
            )
            return {
                "repository": payload.repository,
                "source_id": str(result.source_id),
                "source_version_id": str(result.source_version_id),
                "reused": result.reused,
            }

        try:
            async with learning_search_slots:
                return await run_in_threadpool(publish)
        except SourceError as exc:
            learning_codes = {
                "learning_readme_missing",
                "learning_readme_too_large",
                "learning_search_rate_limited",
                "learning_search_invalid_response",
                "learning_search_unavailable",
            }
            if exc.code in learning_codes:
                raise LearningDiscoveryError(exc.code) from None
            logger.warning("Learning candidate publication failed: %s", exc.code)
            raise LearningDiscoveryError("learning_search_unavailable") from None

    @app.post("/v1/saved-resources/{resource_id}/publish")
    async def publish_saved_resource(
        resource_id: UUID,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        from cr_core.learning_publication import publish_candidate_document

        nonlocal next_learning_publish
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if learning_search_slots.locked() or time.monotonic() < next_learning_publish:
            raise LearningDiscoveryError("learning_search_rate_limited")
        next_learning_publish = time.monotonic() + 2

        def publish():
            row = get_saved_resource(engine, identity, resource_id)
            repository = saved_github_repository(row["url"])
            if repository is None:
                raise LearningDiscoveryError("learning_repository_invalid")
            if row["source_version_id"] is not None:
                return row
            client = storage_client(settings)
            try:
                result = publish_candidate_document(
                    engine,
                    identity,
                    SnapshotObjects(client, settings.minio_bucket),
                    repository,
                )
            finally:
                client.close()
            bind_saved_source(
                engine, identity, row["url"], result.source_id, result.source_version_id
            )
            return get_saved_resource(engine, identity, resource_id)

        try:
            async with learning_search_slots:
                return await run_in_threadpool(publish)
        except SourceError as exc:
            if exc.code.startswith("learning_"):
                raise LearningDiscoveryError(exc.code) from None
            logger.warning("Saved resource publication failed: %s", exc.code)
            raise LearningDiscoveryError("learning_search_unavailable") from None

    @app.get("/v1/roles")
    async def read_roles(request: Request, archived: bool = False):
        return await run_in_threadpool(
            list_roles, engine, controlled_identity(request), archived=archived
        )

    @app.post("/v1/workspaces/{workspace_id}/jobs/discover", status_code=202)
    async def create_job_discovery(
        workspace_id: UUID,
        payload: CreateJobDiscovery,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        result = await run_in_threadpool(
            create_discovery_run,
            engine,
            identity,
            payload.request_id,
            query=payload.query,
            city=payload.city,
            limit=payload.limit,
            platform=payload.platform,
        )
        return JSONResponse(
            status_code=202,
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/workspaces/{workspace_id}/jobs")
    async def list_job_discovery(workspace_id: UUID, request: Request):
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        return await run_in_threadpool(get_job_discovery_snapshot, engine, identity)

    @app.get("/v1/workspaces/{workspace_id}/jobs/discovery-runs/{run_id}")
    async def read_job_discovery_run(workspace_id: UUID, run_id: UUID, request: Request):
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        result = await run_in_threadpool(get_discovery_run, engine, identity, run_id)
        if result is None:
            return error(request, 404, "JOB_DISCOVERY_RUN_NOT_FOUND", "Discovery run not found")
        return result

    @app.post("/v1/jobs/discover", status_code=202)
    async def create_current_job_discovery(
        payload: CreateJobDiscovery,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        result = await run_in_threadpool(
            create_discovery_run,
            engine,
            identity,
            payload.request_id,
            query=payload.query,
            city=payload.city,
            limit=payload.limit,
            platform=payload.platform,
        )
        return JSONResponse(
            status_code=202,
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/jobs")
    async def read_current_job_discovery(request: Request):
        result = await run_in_threadpool(
            get_job_discovery_snapshot, engine, controlled_identity(request)
        )
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.post("/v1/jobs/dismissals", status_code=204)
    async def dismiss_current_job(
        payload: JobDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        await run_in_threadpool(set_job_dismissal, engine, controlled_identity(request), payload)
        return Response(status_code=204)

    @app.post("/v1/workspaces/{workspace_id}/jobs/dismissals", status_code=204)
    async def dismiss_workspace_job(
        workspace_id: UUID,
        payload: JobDismissal,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if workspace_id != identity.workspace_id:
            return error(request, 404, "WORKSPACE_NOT_FOUND", "Workspace not found")
        await run_in_threadpool(set_job_dismissal, engine, identity, payload)
        return Response(status_code=204)

    @app.get("/v1/jobs/discovery-runs/{run_id}")
    async def read_current_job_discovery_run(run_id: UUID, request: Request):
        identity = controlled_identity(request)
        result = await run_in_threadpool(get_discovery_run, engine, identity, run_id)
        if result is None:
            return error(request, 404, "JOB_DISCOVERY_RUN_NOT_FOUND", "Discovery run not found")
        return JSONResponse(
            content=result,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/jobs/nowcoder/{job_id}/comparison")
    async def compare_current_nowcoder_role(
        job_id: Annotated[int, Path(ge=1, le=999999999999)],
        fetched_at: AwareDatetime,
        request: Request,
    ):
        return await run_in_threadpool(
            get_nowcoder_comparison, engine, controlled_identity(request), job_id, fetched_at
        )

    @app.post("/v1/jobs/nowcoder/{job_id}/save")
    async def save_current_nowcoder_role(
        job_id: Annotated[int, Path(ge=1, le=999999999999)],
        payload: SaveNowcoderRole,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_nowcoder_role,
            engine,
            controlled_identity(request),
            job_id,
            payload.fetched_at,
            payload.request_id,
        )

    @app.post("/v1/roles/discover", include_in_schema=False)
    @app.post("/v1/roles/discover/save", include_in_schema=False)
    async def retired_role_discovery(
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        controlled_identity(request)
        response = error(request, 410, "ROLE_DISCOVERY_RETIRED", "Use Nowcoder job discovery")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/v1/roles/parse")
    async def parse_role(
        request: Request,
        payload: ParseRoleUrl,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        try:
            await enforce_sliding_window(
                app_redis,
                hashed_key("cr:roles:parse-rate", f"{identity.workspace_id}:{identity.actor_id}"),
                settings.role_parse_rate_limit,
                settings.role_parse_rate_window_seconds,
            )
        except RateLimitExceeded as exceeded:
            response = error(request, 429, "ROLE_PARSE_RATE_LIMITED", "Retry job parsing later")
            response.headers["Retry-After"] = str(exceeded.retry_after)
            return response
        except RedisError:
            return error(
                request, 503, "ROLE_PARSE_RATE_LIMIT_UNAVAILABLE", "Job parsing is unavailable"
            )
        return await run_in_threadpool(parse_role_url, payload.url)

    @app.get("/v1/roles/{role_id}")
    async def read_role(role_id: UUID, request: Request):
        role = await run_in_threadpool(get_role, engine, controlled_identity(request), role_id)
        if role is None:
            raise HTTPException(status_code=404, detail="Not found")
        return role

    @app.put("/v1/roles/{role_id}")
    async def put_role(
        role_id: UUID,
        payload: SaveUserRole,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if payload.role_id != role_id:
            raise HTTPException(status_code=422, detail="Role id mismatch")
        return await run_in_threadpool(save_role, engine, controlled_identity(request), payload)

    @app.get("/v1/roles/{role_id}/profile-comparison")
    async def compare_role_profile(role_id: UUID, request: Request):
        return await run_in_threadpool(
            get_role_profile_comparison, engine, controlled_identity(request), role_id
        )

    @app.get("/v1/diagnostics/aggregate")
    async def read_role_diagnostic_aggregate(request: Request):
        return await run_in_threadpool(
            role_diagnostic_aggregate, engine, controlled_identity(request)
        )

    @app.get("/v1/roles/{role_id}/preparation-context")
    async def role_preparation_context(role_id: UUID, request: Request):
        return await run_in_threadpool(
            get_role_preparation_context, engine, controlled_identity(request), role_id
        )

    @app.put(
        "/v1/roles/{role_id}/requirements/{line}/decision",
        response_model=RoleRequirementDecisionReceipt,
    )
    async def save_role_requirement_decision_route(
        role_id: UUID,
        line: Annotated[int, Path(ge=1, le=12000)],
        payload: SaveRequirementDecision,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            save_requirement_decision,
            engine,
            controlled_identity(request),
            role_id,
            line,
            payload,
        )

    @app.post("/v1/interview-preparation-plans", status_code=201)
    async def submit_interview_preparation_plan(
        payload: CreatePreparationPlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        if payload.memory_references and memory_engine is None:
            raise MemoryError("memory_reuse_disabled")
        return await run_in_threadpool(
            create_preparation_plan, engine, controlled_identity(request), payload
        )

    @app.get("/v1/interview-preparation-plans", response_model=list[PreparationDraftSummary])
    async def read_interview_preparation_drafts(request: Request):
        return await run_in_threadpool(
            list_preparation_drafts, engine, controlled_identity(request)
        )

    @app.get("/v1/interview-preparation-plans/{plan_id}")
    async def read_interview_preparation_plan(plan_id: UUID, request: Request):
        return await run_in_threadpool(
            get_preparation_plan, engine, controlled_identity(request), plan_id
        )

    @app.post("/v1/interview-preparation-plans/{plan_id}/research-plan", status_code=201)
    async def convert_interview_preparation_plan(
        plan_id: UUID,
        payload: ConvertPreparationPlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        if not payload.use_model:
            # A user explicitly chose the existing evidence-only workflow. Do
            # not fetch new documents or bind a paid model to this draft.
            plan = await run_in_threadpool(
                convert_preparation_plan,
                engine,
                identity,
                plan_id,
                payload.digest,
                memory_enabled=memory_engine is not None,
                allow_source_fallback=True,
            )
            if plan["snapshot"]["schema_version"] != "profile-plan-v1":
                raise PreparationPlanError("preparation_plan_conflict")
            return plan
        policy = await run_in_threadpool(
            load_effective_preparation_model_policy, engine, identity, settings
        )
        if policy is None:
            raise ModelPlanError("preparation_model_unavailable")
        options = {
            "model_account_id": policy.account_id,
            "model_config": policy.config,
            "model_quota": policy.quota,
        }

        async def convert(*, allow_fallback: bool = False):
            return await run_in_threadpool(
                convert_preparation_plan,
                engine,
                identity,
                plan_id,
                payload.digest,
                memory_enabled=memory_engine is not None,
                allow_source_fallback=allow_fallback,
                **options,
            )

        attempted: set[str] = set()
        while True:
            try:
                return await convert()
            except PreparationSourceMissing as missing:
                if missing.topic is None or preparation_source_slots.locked():
                    raise
                topic = missing.topic
            if topic in attempted or len(attempted) >= 4:
                # Every candidate this role names was tried more than once.
                # Keep the honest zero-citation report instead of looping.
                return await convert(allow_fallback=True)
            attempted.add(topic)
            try:
                await publish_preparation_source(identity, topic)
            except LearningDiscoveryError:
                raise PreparationPlanError("no_relevant_published_source") from None

    async def publish_preparation_source(identity: WorkspaceContext, topic: str):
        if preparation_source_slots.locked():
            raise LearningDiscoveryError("learning_search_rate_limited")
        async with preparation_source_slots:

            def publish():
                from cr_core.learning_publication import publish_learning_document
                from cr_core.sources.publication import SnapshotObjects

                client = storage_client(settings)
                try:
                    publish_learning_document(
                        engine, identity, SnapshotObjects(client, settings.minio_bucket), topic
                    )
                finally:
                    client.close()

            try:
                await run_in_threadpool(publish)
            except SourceError as exc:
                logger.warning("Preparation source publication failed: %s", exc.code)
                raise LearningDiscoveryError("learning_search_unavailable") from None

    @app.post("/v1/research-plans", status_code=201)
    async def submit_profile_plan(
        payload: CreateProfilePlan, request: Request, origin: Annotated[str | None, Header()] = None
    ):
        require_local_write_origin(request, origin)
        return await run_in_threadpool(
            create_plan, engine, controlled_identity(request), payload.task_id, payload.input
        )

    @app.get("/v1/research-tasks/{task_id}/plan")
    async def read_profile_plan(task_id: UUID, request: Request):
        return await run_in_threadpool(
            get_research_plan, engine, controlled_identity(request), task_id
        )

    @app.get("/v1/research-tasks/{task_id}/model-plan")
    async def read_model_plan(task_id: UUID, request: Request):
        return await run_in_threadpool(
            get_model_plan, engine, controlled_identity(request), task_id
        )

    @app.post("/v1/research-tasks/{task_id}/model-plan/decision")
    async def decide_preparation_model_plan(
        task_id: UUID,
        payload: DecideProfilePlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)
        policy = None
        if payload.decision == "confirmed":
            policy = await run_in_threadpool(
                load_effective_preparation_model_policy, engine, identity, settings
            )
            if policy is None:
                raise ModelPlanError("preparation_model_unavailable")
        return await run_in_threadpool(
            decide_model_plan,
            engine,
            identity,
            task_id,
            payload.revision,
            payload.digest,
            payload.decision,
            policy.config if policy is not None else None,
        )

    @app.post("/v1/research-tasks/{task_id}/plan")
    async def edit_profile_plan(
        task_id: UUID,
        payload: EditProfilePlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)

        def load_policy():
            return load_effective_preparation_model_policy(engine, identity, settings)

        return await run_in_threadpool(
            revise_research_plan,
            engine,
            identity,
            task_id,
            payload.revision,
            payload.content,
            load_policy,
        )

    @app.post("/v1/research-tasks/{task_id}/plan/decision")
    async def decide_profile_plan(
        task_id: UUID,
        payload: DecideProfilePlan,
        request: Request,
        origin: Annotated[str | None, Header()] = None,
    ):
        require_local_write_origin(request, origin)
        identity = controlled_identity(request)

        def load_policy():
            return load_effective_preparation_model_policy(engine, identity, settings)

        return await run_in_threadpool(
            decide_research_plan,
            engine,
            identity,
            task_id,
            payload.revision,
            payload.digest,
            payload.decision,
            load_policy if payload.decision == "confirmed" else None,
        )

    app.include_router(
        create_account_router(
            settings=settings,
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
            error=error,
            sessions=sessions,
            identity_mode=identity_mode,
        )
    )

    app.include_router(
        create_privacy_router(
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
            error=error,
            preview_slots=personal_deletion_preview_slots,
            deletion_slots=personal_deletion_slots,
            export_slots=personal_export_slots,
        )
    )

    app.include_router(
        create_model_settings_router(
            settings=settings,
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
            error=error,
        )
    )

    app.include_router(
        create_preparation_schedule_router(
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
        )
    )

    app.include_router(
        create_profile_router(
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
            error=error,
            resume_slots=resume_slots,
        )
    )

    app.include_router(
        create_saved_resource_router(
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
        )
    )

    app.include_router(
        create_operations_router(
            settings=settings,
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
            error=error,
            error_response_model=ErrorResponse,
            identity_mode=identity_mode,
            operations_slots=operations_slots,
            ensure_recovery_keys=recovery_keys.ensure_ready,
        )
    )

    app.include_router(
        create_research_router(
            settings=settings,
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
            error=error,
            error_response_model=ErrorResponse,
        )
    )

    app.include_router(
        create_diagnostic_router(
            engine,
            controlled_identity,
            require_local_write_origin,
        )
    )

    return app
