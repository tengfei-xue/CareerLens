import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from cr_core.config import Settings, get_settings
from cr_core.database import create_db_engine
from cr_core.learning_discovery import LearningDiscoveryError
from cr_core.local_auth import local_auth_version
from cr_core.memory.service import (
    MemoryError,
)
from cr_core.preferences import (
    SavePreferences,
    get_preferences,
    save_preferences,
)
from cr_core.preparation import (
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
from cr_core.requirement_decisions import (
    SaveRequirementDecision,
    save_requirement_decision,
)
from cr_core.research.model_plans import ModelPlanError, decide_model_plan, get_model_plan
from cr_core.research.plan_reader import get_research_plan
from cr_core.research.plan_writer import decide_research_plan, revise_research_plan
from cr_core.research.planning import PlanContent, ProfileInput
from cr_core.research.plans import create_plan
from cr_core.research.reminders import list_task_reminders
from cr_core.role_diagnostics import role_diagnostic_aggregate
from cr_core.role_import import parse_role_url
from cr_core.roles import SaveUserRole, get_role, list_roles, save_role
from cr_core.tenancy import (
    WorkspaceContext,
    personal_data_operation,
)
from fastapi import FastAPI, Header, Path, Request
from pydantic import (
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
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from cr_api.account_routes import create_account_router
from cr_api.auth_sessions import AuthSessions
from cr_api.diagnostic_routes import (
    create_diagnostic_router,
)
from cr_api.http_errors import ErrorResponse, error, register_error_handlers
from cr_api.job_discovery_routes import create_job_discovery_router
from cr_api.learning_routes import LearningPublisher, create_learning_router
from cr_api.local_auth import (
    LocalAuthStore,
    is_trusted_origin,
    load_or_create_local_auth_secret,
    read_legacy_recovery_secret,
    read_session_cookie,
    request_cookie_config,
)
from cr_api.local_auth_routes import local_auth_router
from cr_api.memory_routes import create_memory_router
from cr_api.model_settings_routes import create_model_settings_router
from cr_api.operations_routes import create_operations_router
from cr_api.preparation_schedule_routes import create_preparation_schedule_router
from cr_api.privacy_routes import create_privacy_router
from cr_api.profile_routes import create_profile_router
from cr_api.rate_limit import RateLimitExceeded, enforce_sliding_window, hashed_key
from cr_api.recovery_keys import LocalRecoveryKeys
from cr_api.research_routes import create_research_router
from cr_api.role_progress_routes import create_role_progress_router
from cr_api.saved_resource_routes import create_saved_resource_router

logger = logging.getLogger("cr.api")


class ParseRoleUrl(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    url: StrictStr = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def url_must_have_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("url must contain non-whitespace characters")
        return value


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
    register_error_handlers(app)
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
    publisher = LearningPublisher(engine, settings)

    identity_mode = "local"

    def controlled_identity(request: Request) -> WorkspaceContext:
        identity = getattr(request.state, "identity", None)
        if identity is None:
            raise HTTPException(status_code=401, detail="Login required")
        return identity

    def require_local_write_origin(request: Request, origin: str | None) -> None:
        if not is_trusted_origin(origin, str(request.url)):
            raise HTTPException(status_code=403, detail="Request origin rejected")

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

    app.include_router(
        create_memory_router(
            engine=engine,
            memory_engine=memory_engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
        )
    )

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

    app.include_router(
        create_learning_router(
            engine=engine,
            redis=app_redis,
            publisher=publisher,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
        )
    )

    @app.get("/v1/roles")
    async def read_roles(request: Request, archived: bool = False):
        return await run_in_threadpool(
            list_roles, engine, controlled_identity(request), archived=archived
        )

    app.include_router(
        create_role_progress_router(
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
        )
    )

    app.include_router(
        create_job_discovery_router(
            engine=engine,
            identity_for=controlled_identity,
            require_write=require_local_write_origin,
        )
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
    async def read_role_diagnostic_aggregate(request: Request, include_requirements: bool = False):
        return await run_in_threadpool(
            role_diagnostic_aggregate,
            engine,
            controlled_identity(request),
            include_requirements=include_requirements,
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
        options = {}
        if payload.use_model:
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

        if not payload.use_model:
            # Only model-backed requests may publish missing documents.
            return await convert(allow_fallback=True)

        attempted: set[str] = set()
        while True:
            try:
                return await convert()
            except PreparationSourceMissing as missing:
                if missing.topic is None or publisher.slots.locked():
                    raise
                topic = missing.topic
            if topic in attempted or len(attempted) >= 4:
                # Every candidate this role names was tried more than once.
                # Keep the honest zero-citation report instead of looping.
                return await convert(allow_fallback=True)
            attempted.add(topic)
            try:
                await publisher.reviewed(identity, topic)
            except LearningDiscoveryError:
                raise PreparationPlanError("no_relevant_published_source") from None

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
